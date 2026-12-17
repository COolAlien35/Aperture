"""Read-only audit of a quiescent tenant ledger and its reporting projection."""
import argparse
import json
import os
import re
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

import boto3


def compare_dispatches(attempts, journal, issues):
    dispatched = {}
    for entry in journal:
        if not isinstance(entry, dict):
            issues["invalid_dispatch_record"] += 1
            continue
        identity = entry.get("attempt_id")
        if not isinstance(identity, str) or not identity:
            issues["invalid_dispatch_identity"] += 1
            continue
        if identity in dispatched:
            issues["duplicate_dispatch"] += 1
            continue
        dispatched[identity] = entry

    for identity, entry in dispatched.items():
        attempt = attempts.get(identity)
        if attempt is None:
            issues["missing_attempt"] += 1
        elif any(attempt.get(field) != entry.get(field) for field in (
            "provider", "model", "input_tokens", "output_tokens", "cost_nano",
        )):
            issues["dispatch_mismatch"] += 1
    for identity in attempts.keys() - dispatched.keys():
        issues["missing_dispatch"] += 1


def audit(rows, team, month, limit, expected_attempts=None, dispatch_journal=None):
    records = {}
    usage = defaultdict(list)
    issues = Counter()
    tenant = "TEAM#" + team
    for row in rows:
        sk = row["SK"]
        if row["PK"] == tenant:
            records[sk] = row
        if sk.startswith("USAGE#") and row.get("team_id") == team:
            usage[row.get("attempt_id", row.get("request_id"))].append(row)

    attempts = {}
    for sk, row in records.items():
        if sk.startswith("ATTEMPT#") and row.get("month") == month:
            attempts[sk.removeprefix("ATTEMPT#")] = row
        if sk.startswith("OUTBOX#") and row.get("month") == month:
            if "ATTEMPT#" + sk.removeprefix("OUTBOX#") not in records:
                issues["orphan_outbox"] += 1

    if expected_attempts is not None and len(attempts) != expected_attempts:
        issues["attempt_count"] += 1
    if dispatch_journal is not None:
        compare_dispatches(attempts, dispatch_journal, issues)
    reserved = settled = tokens = charges = 0
    pending = Counter()
    for identity, row in attempts.items():
        outbox = records.get("OUTBOX#" + identity)
        logs = usage.get(identity, [])
        marker = records.get("PROCESSED#" + identity)
        if row.get("team") != team or row.get("attempt") != identity:
            issues["attempt_identity"] += 1
        price = row["price"]
        bound = price["input_nano"] * price["max_input_tokens"] + price["output_nano"] * row["output_limit"]
        if bound != row["held_nano"] or bound <= 0:
            issues["reservation_amount"] += 1
        if row["state"] == "held":
            reserved += bound
            pending["held"] += 1
            if outbox or logs or marker:
                issues["premature_reporting"] += 1
            continue
        if row["state"] != "settled":
            issues["unknown_state"] += 1
            continue

        inputs, outputs = row["input_tokens"], row["output_tokens"]
        cost = inputs * price["input_nano"] + outputs * price["output_nano"]
        if not (0 <= inputs <= price["max_input_tokens"] and 0 <= outputs <= row["output_limit"]):
            issues["token_bounds"] += 1
        if cost != row["cost_nano"] or cost > bound:
            issues["settlement_amount"] += 1
        settled += cost
        charges += 1
        tokens += inputs + outputs
        if not outbox:
            issues["missing_outbox"] += 1
        else:
            expected = dict(team_id=team, month=month, attempt_id=identity,
                            event_id=identity + "#settled", cost_nano=cost,
                            input_tokens=inputs, output_tokens=outputs, key_id=row["key_id"])
            if row.get("request_id"):
                expected["request_id"] = row["request_id"]
            if any(outbox.get(k) != v for k, v in expected.items()):
                issues["outbox_mismatch"] += 1
            if outbox.get("state") == "pending":
                pending["delivery"] += 1
                if outbox.get("delivery_blocked_at") is not None:
                    pending["delivery_blocked"] += 1
            elif outbox.get("state") != "sent":
                issues["outbox_state"] += 1
            if outbox.get("usage_source") == "admin":
                resolution = records.get("RESOLUTION#" + identity, {})
                if resolution.get("cost_nano") != cost or not resolution.get("actor_key_id"):
                    issues["admin_audit"] += 1
        if not marker:
            issues["missing_marker"] += 1
        if not logs:
            issues["missing_usage"] += 1
        if len(logs) > 1:
            issues["duplicate_usage"] += 1
        for log in logs:
            if (log.get("actual_cost_usd") != Decimal(cost).scaleb(-9)
                    or log.get("event_id") != identity + "#settled"
                    or log.get("request_id") != (row.get("request_id") or identity)
                    or log.get("PK") != "KEY#" + row["key_id"]
                    or log.get("prompt_tokens") != inputs or log.get("completion_tokens") != outputs):
                issues["usage_mismatch"] += 1

    for identity, logs in usage.items():
        for log in logs:
            if log.get("reservation_month", log.get("timestamp", "")[:7]) == month and identity not in attempts:
                issues["orphan_usage"] += 1

    budget = records.get("BUDGET#" + month)
    opening_settled = 0 if budget is None else budget.get("opening_settled_nano", 0)
    if budget is None:
        issues["missing_budget"] += 1
    else:
        if budget.get("reserved_nano", 0) != reserved:
            issues["reserved_balance"] += 1
        if budget.get("settled_nano", 0) != settled + opening_settled:
            issues["settled_balance"] += 1
        if budget.get("available_nano") != limit - reserved - settled - opening_settled:
            issues["available_balance"] += 1
    if reserved + settled + opening_settled > limit:
        issues["limit_exceeded"] += 1
    spend = records.get("SPEND#" + month, {})
    if (spend.get("total_requests", 0) != charges or spend.get("total_tokens", 0) != tokens
            or spend.get("total_spend_usd", 0) != Decimal(settled).scaleb(-9)):
        issues["reporting_totals"] += 1
    if spend.get("pending_requests", 0) != 0:
        issues["stale_pending_count"] += 1
    return dict(month=month, attempts=len(attempts), settled_attempts=charges,
                reserved_nano=int(reserved), settled_nano=int(settled + opening_settled),
                opening_settled_nano=int(opening_settled), limit_nano=limit,
                pending=dict(pending), issues=dict(issues), passed=not issues and not pending)


def read_rows(table, team):
    from boto3.dynamodb.conditions import Attr

    options = {
        "ConsistentRead": True,
        "FilterExpression": Attr("PK").eq("TEAM#" + team) | (
            Attr("team_id").eq(team) & Attr("SK").begins_with("USAGE#")
        ),
    }
    while True:
        page = table.scan(**options)
        yield from page["Items"]
        if not page.get("LastEvaluatedKey"):
            return
        options["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--team", required=True)
    parser.add_argument("--month", required=True)
    parser.add_argument("--limit-nano", type=int, required=True)
    parser.add_argument("--expected-attempts", type=int)
    parser.add_argument("--dispatch-journal", type=Path, help="Independent mock provider JSON journal")
    args = parser.parse_args()
    if args.expected_attempts is not None and args.expected_attempts < 0:
        parser.error("Expected a nonnegative attempt count")
    if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", args.month) or args.limit_nano < 0:
        parser.error("Expected YYYY-MM and a nonnegative integer limit")
    # Archived rollback workers import read_rows without the current gateway.
    from gateway.cloud import dynamo_options

    db = boto3.resource("dynamodb", **dynamo_options())
    table = db.Table(os.getenv("DYNAMODB_TABLE", "aperture_data"))
    try:
        journal = json.loads(args.dispatch_journal.read_text()) if args.dispatch_journal else None
        if args.dispatch_journal and not isinstance(journal, list):
            raise ValueError("The dispatch journal must be a JSON array")
        result = audit(read_rows(table, args.team), args.team, args.month,
                       args.limit_nano, args.expected_attempts, journal)
    except (OSError, KeyError, TypeError, ValueError, ArithmeticError):
        result = {"passed": False, "issues": {"invalid_record": 1}}
    print(json.dumps(result, sort_keys=True))
    return int(not result["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
