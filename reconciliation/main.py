"""Retry durable provider evidence. Age alone never releases a hold."""
import argparse
import logging
import os
import signal
from datetime import datetime, timezone
from threading import Event

import boto3
from boto3.dynamodb.types import TypeDeserializer

from gateway.budget.ledger import Hold, Price, encode

logger = logging.getLogger(__name__)


def integer(value):
    if value != int(value) or value < 0:
        raise ValueError("Invalid ledger integer")
    return int(value)


def recover(client, table, key, now):
    result = client.get_item(TableName=table, Key=key, ConsistentRead=True)
    decoder = TypeDeserializer()
    row = {k: decoder.deserialize(v) for k, v in result.get("Item", {}).items()}
    if row.get("state") != "held":
        return "closed"
    age = now - datetime.fromisoformat(row["created_at"])
    if "reported_input" not in row or "reported_output" not in row:
        if age.total_seconds() < 300:
            return "waiting"
        if row.get("reason") != "provider_evidence_missing":
            client.update_item(
                TableName=table, Key=key,
                ConditionExpression=(
                    "#s = :held AND attribute_not_exists(reported_input) "
                    "AND attribute_not_exists(reported_output)"
                ),
                UpdateExpression="SET reason = :reason, recovery_owner = :owner, flagged_at = :now",
                ExpressionAttributeNames={"#s": "state"},
                ExpressionAttributeValues=encode({
                    ":held": "held", ":reason": "provider_evidence_missing",
                    ":owner": "billing-operations", ":now": now.isoformat(),
                }),
            )
        return "review"

    rates = row["price"]
    price = Price(
        version=rates["version"], input_nano=integer(rates["input_nano"]),
        output_nano=integer(rates["output_nano"]),
        max_input_tokens=integer(rates["max_input_tokens"]),
    )
    hold = Hold(row["team"], row["attempt"], row["provider"], row["model"],
                row["month"], integer(row["output_limit"]), price, row["key_id"])
    if hold.key("ATTEMPT#" + hold.attempt) != {"PK": row["PK"], "SK": row["SK"]}:
        raise ValueError("Mismatched attempt identity")
    if hold.amount != row["held_nano"]:
        raise ValueError("Mismatched reservation amount")
    cost = hold.settle(client, table, integer(row["reported_input"]), integer(row["reported_output"]))
    return "settled" if cost is not None else "review"


def run_once(client, table):
    counts = dict(settled=0, review=0, waiting=0, closed=0, failed=0)
    pages = client.get_paginator("scan").paginate(
        TableName=table, ProjectionExpression="PK, SK",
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    client = boto3.client("dynamodb", endpoint_url=os.getenv("DYNAMODB_ENDPOINT"))
    table = os.getenv("DYNAMODB_TABLE", "aperture_data")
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
