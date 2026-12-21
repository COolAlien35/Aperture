"""Initialize a verified monthly balance or resize one without resetting usage."""

import argparse
import json
import os
from datetime import datetime, timezone
from decimal import Decimal

import boto3
from gateway.cloud import dynamo_options, staging
import redis
from botocore.exceptions import ClientError

from gateway.budget.ledger import encode
from gateway.budget.policy import (
    BudgetPolicyConflict,
    monthly_amounts,
    resize_write,
    usd_to_nano,
)


def refresh_mirror(client, cache, table, team, month):
    key = encode({"PK": f"TEAM#{team}", "SK": f"BUDGET#{month}"})
    row = client.get_item(TableName=table, Key=key, ConsistentRead=True).get("Item", {})
    limit = sum(monthly_amounts(row).values())
    cache.set(f"budget:limit:{team}", format(Decimal(limit).scaleb(-9), "f"))


def change_budget(
    client,
    table,
    team,
    month,
    limit,
    *,
    expected_limit=None,
    opening_spend=None,
    evidence_ref=None,
    apply=False,
):
    key = encode({"PK": f"TEAM#{team}", "SK": f"BUDGET#{month}"})
    row = client.get_item(TableName=table, Key=key, ConsistentRead=True).get("Item", {})
    if opening_spend is not None:
        if not evidence_ref or not 0 <= opening_spend <= limit:
            raise BudgetPolicyConflict(
                "Initialization requires a verified opening balance"
            )
        if row:
            if (
                row.get("migration_ref") == {"S": evidence_ref}
                and row.get("opening_settled_nano") == {"N": str(opening_spend)}
                and row.get("opening_limit_nano") == {"N": str(limit)}
            ):
                return "already initialized"
            raise BudgetPolicyConflict("Monthly budget already exists")
        if apply:
            client.put_item(
                TableName=table,
                Item={
                    **key,
                    **encode(
                        {
                            "available_nano": limit - opening_spend,
                            "reserved_nano": 0,
                            "settled_nano": opening_spend,
                            "opening_settled_nano": opening_spend,
                            "opening_limit_nano": limit,
                            "migration_ref": evidence_ref,
                        }
                    ),
                },
                ConditionExpression="attribute_not_exists(PK)",
            )
        return "initialized" if apply else "would initialize"

    previous = sum(monthly_amounts(row).values())
    if previous == limit:
        return "already at requested limit"
    if previous != expected_limit:
        raise BudgetPolicyConflict("Current limit differs from expected limit")
    update = resize_write(table, key, row, limit)["Update"]
    if apply:
        client.update_item(**update)
    return "resized" if apply else "would resize"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--team", required=True)
    parser.add_argument("--month", required=True)
    parser.add_argument("--table", required=True)
    parser.add_argument("--region", required=True)
    parser.add_argument("--limit-usd", required=True)
    operation = parser.add_mutually_exclusive_group(required=True)
    operation.add_argument("--expected-limit-usd")
    operation.add_argument("--opening-spend-usd")
    parser.add_argument("--evidence-ref")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        month = datetime.strptime(args.month, "%Y-%m").strftime("%Y-%m")
        if month != args.month:
            raise ValueError("Month must use YYYY-MM")
        limit = usd_to_nano(args.limit_usd)
        expected = (
            usd_to_nano(args.expected_limit_usd)
            if args.expected_limit_usd is not None
            else None
        )
        opening = (
            usd_to_nano(args.opening_spend_usd)
            if args.opening_spend_usd is not None
            else None
        )
        options = dynamo_options()
        if staging() and (args.table != os.environ["DYNAMODB_TABLE"] or args.region != options["region_name"]):
            raise ValueError("Budget target differs from staging")
        options["region_name"] = args.region
        client = boto3.client("dynamodb", **options)
        result = change_budget(
            client,
            args.table,
            args.team,
            month,
            limit,
            expected_limit=expected,
            opening_spend=opening,
            evidence_ref=args.evidence_ref,
            apply=args.apply,
        )
        if args.apply and month == datetime.now(timezone.utc).strftime("%Y-%m"):
            if url := os.environ.get("REDIS_URL"):
                with redis.from_url(url) as cache:
                    refresh_mirror(client, cache, args.table, args.team, month)
        print(json.dumps({"team": args.team, "month": month, "result": result}))
    except (BudgetPolicyConflict, ClientError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
