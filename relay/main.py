"""Deliver pending settlement records with a renewable-on-retry ownership token."""

import asyncio
import json
import logging
import os
import signal
import time
import uuid
from decimal import Decimal

import boto3
from aiokafka import AIOKafkaProducer
from boto3.dynamodb.types import TypeDeserializer
from botocore.exceptions import ClientError

from gateway.telemetry import operation, trace, kafka_headers
from gateway.budget.ledger import OUTBOX_CAPACITY, encode
from gateway.events.producer import KAFKA_BROKER, KAFKA_TOPIC
from gateway.models import UsageEvent, VERSIONED_USAGE_FIELDS

logger = logging.getLogger(__name__)
LEASE_SECONDS = 60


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
            ConditionExpression="#s = :pending AND (attribute_not_exists(lease_until) OR lease_until <= :now)",
            UpdateExpression="SET lease_until = :until, lease_token = :token ADD deliveries :one",
            ExpressionAttributeNames={"#s": "state"},
            ExpressionAttributeValues=encode(
                {
                    ":pending": "pending",
                    ":now": now,
                    ":until": now + LEASE_SECONDS,
                    ":token": token,
                    ":one": 1,
                }
            ),
            ReturnValues="ALL_NEW",
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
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
    mark = {
        "TableName": table,
        "Key": key,
        "ConditionExpression": "lease_token = :token AND #s = :pending",
        "UpdateExpression": "SET #s = :sent, sent_at = :now REMOVE lease_token, lease_until",
        "ExpressionAttributeNames": {"#s": "state"},
        "ExpressionAttributeValues": encode(
            {
                ":token": token,
                ":pending": "pending",
                ":sent": "sent",
                ":now": int(time.time()),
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


async def drain(client, table, producer, stop):
    options = dict(
        TableName=table,
        Limit=100,
        ProjectionExpression="PK, SK",
        FilterExpression="begins_with(SK, :prefix) AND #s = :pending",
        ExpressionAttributeNames={"#s": "state"},
        ExpressionAttributeValues=encode({":prefix": "OUTBOX#", ":pending": "pending"}),
    )
    while not stop.is_set():
        page = await asyncio.to_thread(client.scan, **options)
        for key in page["Items"]:
            if stop.is_set():
                return
            try:
                await deliver(client, table, key, producer)
            except Exception as exc:
                logger.warning("Delivery pending after %s", type(exc).__name__)
        if not page.get("LastEvaluatedKey"):
            return
        options["ExclusiveStartKey"] = page["LastEvaluatedKey"]


async def main():
    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        asyncio.get_running_loop().add_signal_handler(sig, stop.set)
    client = boto3.client("dynamodb", endpoint_url=os.getenv("DYNAMODB_ENDPOINT"))
    table = os.getenv("DYNAMODB_TABLE", "aperture_data")
    async with AIOKafkaProducer(
        bootstrap_servers=KAFKA_BROKER,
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
