"""Export only accounting fields from the quiescent, disposable fixture stack."""

import json
import os
import re
import sys

from benchmarks.report import require


def scan(table):
    options = {"ConsistentRead": True}
    while True:
        page = table.scan(**options)
        yield from page["Items"]
        if not page.get("LastEvaluatedKey"):
            return
        options["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def integer(value):
    require(int(value) == value, "fractional accounting unit")
    return int(value)


def project(rows, journal):
    # Run-local surrogate keys preserve joins without exporting identifiers.
    ids = {}

    def alias(value):
        require(isinstance(value, str) and value, "missing identity")
        return ids.setdefault(value, len(ids) + 1)

    def price(row):
        return [integer(row[k]) for k in ("input_tokens", "output_tokens", "cost_nano")]

    def route(row):
        return alias(row["provider"]), alias(row["model"])

    result = {
        key: []
        for key in (
            "attempts",
            "dispatches",
            "outbox",
            "usage",
            "markers",
            "budgets",
            "spend",
            "capacity",
            "hits",
            "keys",
        )
    }
    for entry in journal:
        identity = entry["attempt_id"]
        result["dispatches"].append(
            [
                alias(identity) if identity is not None else None,
                *route(entry),
                *price(entry),
            ]
        )
    for row in rows:
        pk, sk = row["PK"], row["SK"]
        kind, _, suffix = sk.partition("#")
        if pk.startswith("KEY#"):
            key = alias(pk[4:])
            team = row["team_id"]
            if sk == "METADATA":
                for name, value in row.items():
                    if name.startswith("committed_"):
                        result["keys"].append([key, team, name[10:], integer(value)])
            elif kind == "USAGE":
                identity = row["attempt_id"]
                require(
                    row["event_id"] == identity + "#settled"
                    and row["key_id"] == pk[4:]
                    and row["pricing_status"] == "priced",
                    "usage linkage",
                )
                result["usage"].append(
                    [
                        alias(identity),
                        team,
                        row["reservation_month"],
                        key,
                        alias(row["request_id"]),
                        integer(row["prompt_tokens"]),
                        integer(row["completion_tokens"]),
                        integer(row["actual_cost_usd"].scaleb(9)),
                    ]
                )
            else:
                raise ValueError("unexpected fixture key record")
            continue
        require(pk.startswith("TEAM#"), "unexpected fixture partition")
        team = pk[5:]
        if kind == "ATTEMPT":
            require(
                row["attempt"] == suffix
                and row["team"] == team
                and row["state"] in ("settled", "held"),
                "attempt linkage",
            )
            held = row["state"] == "held"
            require(
                not held or row["recovery_owner"] == "billing-operations",
                "unowned hold",
            )
            result["attempts"].append(
                [
                    alias(suffix),
                    team,
                    row["month"],
                    alias(row["key_id"]),
                    alias(row["request_id"]),
                    integer(row["held_nano"]),
                    held,
                    "dispatch_intent_at" in row,
                    *route(row),
                    *([] if held else price(row)),
                ]
            )
        elif kind == "OUTBOX":
            require(
                row["event_id"] == suffix + "#settled"
                and row["attempt_id"] == suffix
                and row["team_id"] == team,
                "event linkage",
            )
            require(
                row["state"] == "sent"
                and not {"GSI1PK", "GSI1SK", "lease_token", "delivery_blocked_at"}
                & row.keys(),
                "undrained outbox",
            )
            result["outbox"].append(
                [
                    alias(suffix),
                    team,
                    row["month"],
                    alias(row["key_id"]),
                    alias(row["request_id"]),
                    *route(row),
                    *price(row),
                    integer(row["deliveries"]),
                ]
            )
        elif kind == "PROCESSED":
            result["markers"].append([alias(suffix), team])
        elif kind == "BUDGET":
            result["budgets"].append(
                [
                    team,
                    suffix,
                    *(
                        integer(row.get(k + "_nano", 0))
                        for k in ("available", "reserved", "settled")
                    ),
                ]
            )
        elif kind == "SPEND":
            result["spend"].append(
                [
                    team,
                    suffix,
                    integer(row["total_requests"]),
                    integer(row["total_tokens"]),
                    integer(row["total_spend_usd"].scaleb(9)),
                    integer(row.get("pending_requests", 0)),
                ]
            )
        elif kind == "OUTBOX_CAPACITY":
            result["capacity"].append([team, integer(row["outstanding"])])
        elif kind == "CACHE_HIT":
            require(row["kind"] in ("semantic", "exact"), "unknown hit kind")
            result["hits"].append(
                [alias(suffix), team, row["kind"], integer(row["cost_nano"])]
            )
        else:
            raise ValueError("unexpected fixture record or remaining delivery index")
    return result


def main():
    import httpx
    from benchmarks.rehearse import isolated, JOURNAL
    from scripts.init_dynamodb import TABLE_NAME, get_dynamodb_client

    isolated(os.environ)
    revision = sys.argv[1]
    require(re.fullmatch("[a-f0-9]{40}", revision), "missing source revision")
    table = get_dynamodb_client().Table(TABLE_NAME)
    with httpx.Client(trust_env=False, follow_redirects=False, timeout=15) as http:
        entries = http.get(JOURNAL).raise_for_status().json()
    data = project(scan(table), entries)
    print(json.dumps(dict(version=1, revision=revision, **data), separators=(",", ":")))


if __name__ == "__main__":
    main()
