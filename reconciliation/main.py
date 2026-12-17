"""Retry durable provider evidence. Age alone never releases a hold."""

import argparse
import logging
import os
import signal
from datetime import datetime, timezone
from threading import Event

import boto3
from gateway.cloud import cache_options, dynamo_options
import redis
from boto3.dynamodb.types import TypeDeserializer

from gateway.budget.ledger import encode, integer, restore_hold
from gateway.budget.policy import monthly_amounts, usd_to_nano

logger = logging.getLogger(__name__)


def recover(client, table, key, now):
    result = client.get_item(TableName=table, Key=key, ConsistentRead=True)
    decoder = TypeDeserializer()
    row = {k: decoder.deserialize(v) for k, v in result.get("Item", {}).items()}
    if row.get("state") != "held":
        return "closed"
    if row.get("reason") == "provider_usage_over_bound":
        return "review"
    age = now - datetime.fromisoformat(row["created_at"])
    if "reported_input" not in row or "reported_output" not in row:
        if age.total_seconds() < 300:
            return "waiting"
        if row.get("reason") != "provider_evidence_missing":
            client.update_item(
                TableName=table,
                Key=key,
                ConditionExpression=(
                    "#s = :held AND attribute_not_exists(reported_input) "
                    "AND attribute_not_exists(reported_output)"
                ),
                UpdateExpression="SET reason = :reason, recovery_owner = :owner, flagged_at = :now",
                ExpressionAttributeNames={"#s": "state"},
                ExpressionAttributeValues=encode(
                    {
                        ":held": "held",
                        ":reason": "provider_evidence_missing",
                        ":owner": "billing-operations",
                        ":now": now.isoformat(),
                    }
                ),
            )
        return "review"

    hold = restore_hold(row)
    cost = hold.settle(
        client, table, integer(row["reported_input"]), integer(row["reported_output"])
    )
    return "settled" if cost is not None else "review"


def run_once(client, table):
    counts = dict(settled=0, review=0, waiting=0, closed=0, failed=0)
    pages = client.get_paginator("scan").paginate(
        TableName=table,
        ProjectionExpression="PK, SK",
        FilterExpression="begins_with(SK, :prefix) AND #s = :held",
        ExpressionAttributeNames={"#s": "state"},
        ExpressionAttributeValues=encode({":prefix": "ATTEMPT#", ":held": "held"}),
        PaginationConfig={"PageSize": 100},
    )
    for page in pages:
        for key in page["Items"]:
            try:
                counts[recover(client, table, key, datetime.now(timezone.utc))] += 1
            except Exception as exc:
                counts["failed"] += 1
                logger.warning("Hold recovery deferred after %s", type(exc).__name__)
    return counts


def inspect_month(client, cache, table, team, month):
    """Check one tenant on demand to keep the repair worker's read cost bounded."""
    pk = "TEAM#" + team
    key = encode({"PK": pk, "SK": "BUDGET#" + month})
    balance = client.get_item(TableName=table, Key=key, ConsistentRead=True).get(
        "Item", {}
    )
    limit = sum(monthly_amounts(balance).values())
    current = cache.get("budget:limit:" + team)
    try:
        text = current.decode() if isinstance(current, bytes) else current
        mirrored_limit = usd_to_nano(text) if isinstance(text, str) else None
    except (ValueError, TypeError):
        mirrored_limit = None

    attempts, outbox = set(), set()
    pages = client.get_paginator("query").paginate(
        TableName=table,
        KeyConditionExpression="PK = :pk",
        ExpressionAttributeValues=encode({":pk": pk}),
        ProjectionExpression="SK, #month, #state",
        ExpressionAttributeNames={"#month": "month", "#state": "state"},
        ConsistentRead=True,
    )
    for page in pages:
        for row in page["Items"]:
            if row.get("month") != {"S": month}:
                continue
            sk = row["SK"]["S"]
            if sk.startswith("ATTEMPT#") and row.get("state") == {"S": "settled"}:
                attempts.add(sk.removeprefix("ATTEMPT#"))
            elif sk.startswith("OUTBOX#"):
                outbox.add(sk.removeprefix("OUTBOX#"))
    return {
        "missing_outbox": len(attempts - outbox),
        "redis_limit_drift": mirrored_limit != limit,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true")
    parser.add_argument(
        "--inspect-team", help="Read-only inspection of the current UTC month"
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    client = boto3.client("dynamodb", **dynamo_options())
    table = os.getenv("DYNAMODB_TABLE", "aperture_data")
    if args.inspect_team:
        url, options = cache_options("reconciliation")
        with redis.from_url(url, **options) as cache:
            result = inspect_month(
                client,
                cache,
                table,
                args.inspect_team,
                datetime.now(timezone.utc).strftime("%Y-%m"),
            )
        logger.info("Budget inspection %s", result)
        return int(any(result.values()))
    stop = Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    while not stop.is_set():
        counts = run_once(client, table)
        logger.info("Hold recovery %s", counts)
        if args.once:
            return int(counts["failed"] > 0)
        stop.wait(60)


if __name__ == "__main__":
    raise SystemExit(main())
