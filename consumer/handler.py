"""Atomically project each immutable usage event into the reporting table."""

import asyncio
import hashlib
import json
from datetime import datetime, timedelta, timezone
import os
from functools import lru_cache

import boto3
from gateway.cloud import dynamo_options
from boto3.dynamodb.types import TypeSerializer
from botocore.exceptions import ClientError

from gateway.models import UsageEvent, VERSIONED_USAGE_FIELDS


class ProjectionConflict(ValueError):
    """Durable evidence shows that another payload owns the immutable identity."""


@lru_cache(maxsize=1)
def _client():
    return boto3.client("dynamodb", **dynamo_options())


def _values(mapping):
    serializer = TypeSerializer()
    return {k: serializer.serialize(v) for k, v in mapping.items()}


def _get(client, table, key):
    return client.get_item(TableName=table, Key=key, ConsistentRead=True).get(
        "Item", {}
    )


def _write(client, table, writes, marker, digest):
    try:
        client.transact_write_items(TransactItems=writes)
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "TransactionCanceledException":
            raise
        existing = _get(client, table, marker).get("digest")
        if existing == {"S": digest}:
            return
        if existing is not None:
            raise ProjectionConflict(
                "Immutable event conflicts with its projection"
            ) from None
        raise


def _scope(event):
    identity = (
        event.request_id,
        event.key_id,
        event.provider,
        event.model,
        event.reservation_month,
        event.price_version,
    )
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def _check_marker(table, key, scope=None):
    check = {"TableName": table, "Key": key}
    if scope is None:
        check["ConditionExpression"] = "attribute_not_exists(PK)"
    else:
        check["ConditionExpression"] = "pricing_scope = :scope"
        check["ExpressionAttributeValues"] = _values({":scope": scope})
    return {"ConditionCheck": check}


def _project_pending(
    client, table, item, settled_key, pending_key, digest, scope, month
):
    # The pending marker survives a price update and remembers the original
    # row key, so replay can verify either order without rewriting usage.
    pending = {
        "Put": {
            "TableName": table,
            "Item": {
                **pending_key,
                **_values(
                    {"digest": digest, "pricing_scope": scope, "usage_sk": item["SK"]}
                ),
            },
            "ConditionExpression": "attribute_not_exists(PK)",
        }
    }
    settled = _get(client, table, settled_key)
    if settled:
        if "pricing_scope" in settled and settled["pricing_scope"] != {"S": scope}:
            raise ProjectionConflict("Pending identity conflicts with settled usage")
        _write(
            client,
            table,
            [_check_marker(table, settled_key, scope), pending],
            pending_key,
            digest,
        )
        return

    _write(
        client,
        table,
        [
            _check_marker(table, settled_key),
            pending,
            {
                "Put": {
                    "TableName": table,
                    "Item": _values(item),
                    "ConditionExpression": "attribute_not_exists(PK)",
                }
            },
            {
                "Update": {
                    "TableName": table,
                    "Key": {"PK": settled_key["PK"], "SK": {"S": "SPEND#" + month}},
                    "UpdateExpression": "ADD total_requests :one, pending_requests :one",
                    "ExpressionAttributeValues": _values({":one": 1}),
                }
            },
        ],
        pending_key,
        digest,
    )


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
    marker_key = _values(marker)
    month = event.reservation_month or event.timestamp[:7]
    optional = VERSIONED_USAGE_FIELDS | {"event_id", "reservation_month", "cost_nano"}
    omitted = {name for name in optional if getattr(event, name) is None}
    digest = hashlib.sha256(event.model_dump_json(exclude=omitted).encode()).hexdigest()
    marker_data = dict(marker, digest=digest)
    pending_key = None
    pending = {}
    scope = None
    if event.schema_version is not None:
        scope = _scope(event)
        marker_data["pricing_scope"] = scope
        pending_key = _values({**marker, "SK": "PRICING_PENDING#" + attempt_id})
        if event.status == "pending":
            _project_pending(
                client, table, item, marker_key, pending_key, digest, scope, month
            )
            return
        pending = _get(client, table, pending_key)
        if pending and pending.get("pricing_scope") != {"S": scope}:
            raise ProjectionConflict("Settlement identity conflicts with pending usage")

    guard = {
        "TableName": table,
        "Item": _values(marker_data),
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
                "SK": "SPEND#" + month,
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
    writes = [
        {"ConditionCheck": legacy_guard},
        {"Put": guard},
        {"Put": log},
        {"Update": aggregate},
    ]
    if pending_key is not None:
        writes.append(_check_marker(table, pending_key, scope if pending else None))
    if pending:
        aggregate["UpdateExpression"] = (
            "ADD pending_requests :minus_one, total_tokens :tokens, total_spend_usd :cost"
        )
        aggregate["ConditionExpression"] = "pending_requests >= :one"
        aggregate["ExpressionAttributeValues"][":minus_one"] = {"N": "-1"}
        previous_sk = pending["usage_sk"]["S"]
        previous_condition = "pricing_status = :pending"
        previous_values = _values({":pending": "pending"})
        if previous_sk == item["SK"]:
            log["ConditionExpression"] = previous_condition
            log["ExpressionAttributeValues"] = previous_values
        else:
            writes.append(
                {
                    "Delete": {
                        "TableName": table,
                        "Key": _values({"PK": item["PK"], "SK": previous_sk}),
                        "ConditionExpression": previous_condition,
                        "ExpressionAttributeValues": previous_values,
                    }
                }
            )
    _write(client, table, writes, marker_key, digest)


async def handle_event(event: UsageEvent):
    await asyncio.to_thread(
        project, _client(), os.getenv("DYNAMODB_TABLE", "aperture_data"), event
    )
