"""Deliver pending settlement records with indexed, time-limited leases."""

import argparse
import asyncio
import json
import logging
import os
import signal
import time
import uuid
from decimal import Decimal

import boto3
from gateway.cloud import dynamo_options
from consumer.kafka import connection_options
from aiokafka import AIOKafkaProducer
from boto3.dynamodb.types import TypeDeserializer
from botocore.exceptions import ClientError

from gateway.telemetry import operation, trace, kafka_headers
from gateway.budget.ledger import (
    OUTBOX_CAPACITY,
    OUTBOX_INDEX,
    OUTBOX_INDEX_PARTITIONS,
    encode,
    outbox_due_key,
    outbox_index_keys,
)
from gateway.events.producer import KAFKA_BROKER, KAFKA_TOPIC
from gateway.models import UsageEvent, VERSIONED_USAGE_FIELDS

logger = logging.getLogger(__name__)
LEASE_SECONDS = 60
MAX_DELIVERIES = 12
PAGE_SIZE = 100


def payload(row):
    request_id = row.get("request_id")
    identity = (
        {
            "schema_version": 1,
            "attempt_id": row["attempt_id"],
            "provider": row["provider"],
            "price_version": row["price_version"],
            "currency": "USD",
            "traceparent": row.get("traceparent"),
        }
        if request_id
        else {}
    )
    event = UsageEvent(
        **identity,
        event_id=row["event_id"],
        request_id=request_id or row["attempt_id"],
        key_id=row["key_id"],
        team_id=row["team_id"],
        model=row["model"],
        timestamp=row["created_at"],
        reservation_month=row["month"],
        prompt_tokens=int(row["input_tokens"]),
        completion_tokens=int(row["output_tokens"]),
        cost_nano=int(row["cost_nano"]),
        usage_source=row.get("usage_source", "provider"),
        actual_cost_usd=float(Decimal(row["cost_nano"]).scaleb(-9)),
        estimated_cost_usd=float(Decimal(row["held_nano"]).scaleb(-9)),
    )
    return event.model_dump(
        mode="json", exclude=VERSIONED_USAGE_FIELDS if not identity else None
    )


async def deliver(client, table, key, producer):
    now = int(time.time())
    token = uuid.uuid4().hex
    try:
        claim = await asyncio.to_thread(
            client.update_item,
            TableName=table,
            Key=key,
            ConditionExpression=(
                "#s = :pending AND attribute_exists(GSI1PK) "
                "AND (attribute_not_exists(lease_until) OR lease_until <= :now) "
                "AND (attribute_not_exists(cycle_deliveries) OR cycle_deliveries < :maximum)"
            ),
            UpdateExpression=(
                "SET lease_until = :until, lease_token = :token, "
                "GSI1SK = :due ADD deliveries :one, cycle_deliveries :one"
            ),
            ExpressionAttributeNames={"#s": "state"},
            ExpressionAttributeValues=encode(
                {
                    ":pending": "pending",
                    ":now": now,
                    ":until": now + LEASE_SECONDS,
                    ":due": outbox_due_key(now + LEASE_SECONDS),
                    ":token": token,
                    ":one": 1,
                    ":maximum": MAX_DELIVERIES,
                }
            ),
            ReturnValues="ALL_NEW",
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
            await asyncio.to_thread(park_exhausted, client, table, key, now)
            return
        raise

    decoder = TypeDeserializer()
    row = {k: decoder.deserialize(v) for k, v in claim["Attributes"].items()}
    with operation(
        "relay",
        "usage.publish",
        kind=trace.SpanKind.PRODUCER,
        parent=row.get("traceparent"),
        request_id=row.get("request_id") or row["attempt_id"],
        event_id=row["event_id"],
    ):
        await asyncio.wait_for(
            producer.send_and_wait(
                KAFKA_TOPIC,
                key=row["team_id"],
                value=payload(row),
                headers=kafka_headers(),
            ),
            timeout=30,
        )
        await asyncio.to_thread(mark_sent, client, table, key, token, row)


def mark_sent(client, table, key, token, row):
    now = int(time.time())
    mark = {
        "TableName": table,
        "Key": key,
        "ConditionExpression": "lease_token = :token AND #s = :pending AND lease_until > :now",
        "UpdateExpression": (
            "SET #s = :sent, sent_at = :now REMOVE lease_token, lease_until, GSI1PK, GSI1SK"
        ),
        "ExpressionAttributeNames": {"#s": "state"},
        "ExpressionAttributeValues": encode(
            {
                ":token": token,
                ":pending": "pending",
                ":sent": "sent",
                ":now": now,
            }
        ),
    }
    if "delivery_age_key" not in row:
        client.update_item(**mark)
        return
    # Release capacity only with the fenced sent mark, even on an ambiguous ack.
    client.transact_write_items(
        TransactItems=[
            {"Update": mark},
            {
                "Update": {
                    "TableName": table,
                    "Key": {"PK": key["PK"], "SK": {"S": OUTBOX_CAPACITY}},
                    "UpdateExpression": "ADD outstanding :debit",
                    "ConditionExpression": "outstanding >= :one",
                    "ExpressionAttributeValues": encode({":one": 1, ":debit": -1}),
                }
            },
            {
                "Delete": {
                    "TableName": table,
                    "Key": {"PK": key["PK"], "SK": {"S": row["delivery_age_key"]}},
                    "ConditionExpression": "attribute_exists(PK)",
                }
            },
        ]
    )


def park_exhausted(client, table, key, now):
    try:
        client.update_item(
            TableName=table,
            Key=key,
            ConditionExpression=(
                "#s = :pending AND attribute_exists(GSI1PK) AND "
                "cycle_deliveries >= :maximum AND (attribute_not_exists(lease_until) OR lease_until <= :now)"
            ),
            UpdateExpression=(
                "SET delivery_blocked_at = :now REMOVE GSI1PK, GSI1SK, lease_token, lease_until"
            ),
            ExpressionAttributeNames={"#s": "state"},
            ExpressionAttributeValues=encode(
                {":pending": "pending", ":maximum": MAX_DELIVERIES, ":now": now}
            ),
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
    else:
        logger.error("Settlement delivery paused after retry limit")


async def drain(client, table, producer, stop):
    for partition in OUTBOX_INDEX_PARTITIONS:
        options = dict(
            TableName=table,
            IndexName=OUTBOX_INDEX,
            Limit=PAGE_SIZE,
            ProjectionExpression="PK, SK",
            KeyConditionExpression="GSI1PK = :partition AND GSI1SK BETWEEN :first AND :last",
            ExpressionAttributeValues=encode(
                {
                    ":partition": partition,
                    ":first": outbox_due_key(0),
                    ":last": outbox_due_key(int(time.time())),
                }
            ),
        )
        while not stop.is_set():
            page = await asyncio.to_thread(client.query, **options)
            for key in page["Items"]:
                if stop.is_set():
                    return
                try:
                    await deliver(client, table, key, producer)
                except Exception as exc:
                    logger.warning("Delivery pending after %s", type(exc).__name__)
            cursor = page.get("LastEvaluatedKey")
            if not cursor:
                break
            options["ExclusiveStartKey"] = cursor


def index_legacy(client, table):
    pages = client.get_paginator("scan").paginate(
        TableName=table,
        ConsistentRead=True,
        ProjectionExpression="PK, SK",
        FilterExpression=(
            "begins_with(SK, :prefix) AND #s = :pending AND "
            "attribute_not_exists(GSI1PK) AND attribute_not_exists(delivery_blocked_at)"
        ),
        ExpressionAttributeNames={"#s": "state"},
        ExpressionAttributeValues=encode({":prefix": "OUTBOX#", ":pending": "pending"}),
        PaginationConfig={"PageSize": PAGE_SIZE},
    )
    indexed = 0
    for page in pages:
        for key in page["Items"]:
            attempt = key["SK"]["S"].removeprefix("OUTBOX#")
            fields = outbox_index_keys(attempt)
            try:
                client.update_item(
                    TableName=table,
                    Key=key,
                    ConditionExpression=(
                        "#s = :pending AND attribute_not_exists(GSI1PK) "
                        "AND attribute_not_exists(delivery_blocked_at)"
                    ),
                    UpdateExpression="SET GSI1PK = :partition, GSI1SK = :due",
                    ExpressionAttributeNames={"#s": "state"},
                    ExpressionAttributeValues=encode(
                        {
                            ":pending": "pending",
                            ":partition": fields["GSI1PK"],
                            ":due": fields["GSI1SK"],
                        }
                    ),
                )
            except ClientError as exc:
                if exc.response["Error"]["Code"] != "ConditionalCheckFailedException":
                    raise
            else:
                indexed += 1
    return indexed


def resume_blocked(client, table, team, attempt):
    fields = outbox_index_keys(attempt)
    client.update_item(
        TableName=table,
        Key=encode({"PK": "TEAM#" + team, "SK": "OUTBOX#" + attempt}),
        ConditionExpression="#s = :pending AND attribute_exists(delivery_blocked_at)",
        UpdateExpression=(
            "SET GSI1PK = :partition, GSI1SK = :due REMOVE delivery_blocked_at, cycle_deliveries"
        ),
        ExpressionAttributeNames={"#s": "state"},
        ExpressionAttributeValues=encode(
            {
                ":pending": "pending",
                ":partition": fields["GSI1PK"],
                ":due": fields["GSI1SK"],
            }
        ),
    )


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    maintenance = parser.add_mutually_exclusive_group()
    maintenance.add_argument("--index-legacy", action="store_true")
    maintenance.add_argument("--resume-blocked", nargs=2, metavar=("TEAM", "ATTEMPT"))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    client = boto3.client("dynamodb", **dynamo_options())
    table = os.getenv("DYNAMODB_TABLE", "aperture_data")
    if args.index_legacy:
        logger.info("Indexed %d pending settlements", index_legacy(client, table))
        return
    if args.resume_blocked:
        resume_blocked(client, table, *args.resume_blocked)
        return

    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        asyncio.get_running_loop().add_signal_handler(sig, stop.set)
    async with AIOKafkaProducer(
        **connection_options(KAFKA_BROKER),
        acks="all",
        enable_idempotence=True,
        key_serializer=lambda key: key.encode(),
        value_serializer=lambda event: json.dumps(event).encode(),
    ) as producer:
        while not stop.is_set():
            await drain(client, table, producer, stop)
            try:
                await asyncio.wait_for(stop.wait(), timeout=5)
            except TimeoutError:
                pass


if __name__ == "__main__":
    asyncio.run(main())
