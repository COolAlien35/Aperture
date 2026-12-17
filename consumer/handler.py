"""Atomically project each immutable usage event into the reporting table."""

import asyncio
import hashlib
from datetime import datetime, timedelta, timezone
import os
from functools import lru_cache

import boto3
from boto3.dynamodb.types import TypeSerializer
from botocore.exceptions import ClientError

from gateway.models import UsageEvent, VERSIONED_USAGE_FIELDS


@lru_cache(maxsize=1)
def _client():
    return boto3.client("dynamodb", endpoint_url=os.getenv("DYNAMODB_ENDPOINT"))


def _values(mapping):
    serializer = TypeSerializer()
    return {k: serializer.serialize(v) for k, v in mapping.items()}


def project(client, table, event):
    item = event.to_dynamodb_usage_item()
    projected = datetime.now(timezone.utc)
    item["projected_at"] = projected.isoformat()
    try:
        created = datetime.fromisoformat(event.timestamp)
        if created.tzinfo is not None and created <= projected:
            item["reporting_lag_ms"] = (projected - created) // timedelta(
                milliseconds=1
            )
    except ValueError:
        pass  # Legacy timestamps may have no usable clock.
    attempt_id = event.attempt_id or event.request_id
    item["SK"] += "#" + attempt_id
    item["pricing_status"] = "priced" if "actual_cost_usd" in item else "pending"
    marker = {"PK": "TEAM#" + event.team_id, "SK": "PROCESSED#" + attempt_id}
    optional = VERSIONED_USAGE_FIELDS | {"event_id", "reservation_month", "cost_nano"}
    omitted = {name for name in optional if getattr(event, name) is None}
    digest = hashlib.sha256(event.model_dump_json(exclude=omitted).encode()).hexdigest()
    guard = {
        "TableName": table,
        "Item": _values(dict(marker, digest=digest)),
        "ConditionExpression": "attribute_not_exists(PK)",
    }
    log = {
        "TableName": table,
        "Item": _values(item),
        "ConditionExpression": "attribute_not_exists(PK)",
    }
    increments = ["total_requests :one", "total_tokens :tokens"]
    values = {":one": 1, ":tokens": event.total_tokens}
    if event.status == "blocked":
        increments.append("requests_blocked :one")
    elif "actual_cost_usd" not in item:
        increments.append("pending_requests :one")
    else:
        increments.append("total_spend_usd :cost")
        values[":cost"] = item["actual_cost_usd"]
    aggregate = {
        "TableName": table,
        "Key": _values(
            {
                "PK": marker["PK"],
                "SK": "SPEND#" + (event.reservation_month or event.timestamp[:7]),
            }
        ),
        "UpdateExpression": "ADD " + ", ".join(increments),
        "ExpressionAttributeValues": _values(values),
    }
    legacy_guard = {
        "TableName": table,
        "Key": _values({"PK": "PROCESSED#" + attempt_id, "SK": "MARKER"}),
        "ConditionExpression": "attribute_not_exists(PK)",
    }
    try:
        client.transact_write_items(
            TransactItems=[
                {"ConditionCheck": legacy_guard},
                {"Put": guard},
                {"Put": log},
                {"Update": aggregate},
            ]
        )
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "TransactionCanceledException":
            raise
        saved = client.get_item(
            TableName=table, Key=_values(marker), ConsistentRead=True
        )
        if saved.get("Item", {}).get("digest") != {"S": digest}:
            raise


async def handle_event(event: UsageEvent):
    await asyncio.to_thread(
        project, _client(), os.getenv("DYNAMODB_TABLE", "aperture_data"), event
    )
