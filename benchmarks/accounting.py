"""Independent accounting reconciliation for disposable mock workloads."""

from collections import Counter
import gzip
import json
from pathlib import Path
import sys

from benchmarks.report import report, require
from benchmarks.scenario_report import summarize
from benchmarks.workload import DIRECT_CASE

HOLDS = {"reservation-lost-ack", "dispatch-intent-lost-ack"}
CHARGE = 10 * 2 + 3 * 7
BOUND = 100 * 2 + 10 * 7


def index(rows):
    result = {key: values for key, *values in rows}
    require(len(rows) == len(result), "duplicate record")
    return result


def reconcile(data, expected, cache_hits, direct):
    budgets = index(data["budgets"])
    require(set(budgets) == set(expected), "missing or unexpected tenants")
    charges = Counter()
    holds = Counter()
    key_totals = Counter()
    requests = set()
    calls = index([row for row in data["dispatches"] if row[0] is not None])
    controls = [row for row in data["dispatches"] if row[0] is None]
    require(
        len(controls) == direct and all(r[-3:] == [10, 3, CHARGE] for r in controls),
        "direct call mismatch",
    )
    usage = index(data["usage"])
    events = index(data["outbox"])
    markers = index(data["markers"])
    attempts = index(data["attempts"])
    deliveries = []
    for identity, record in attempts.items():
        team, month, key, request, bound, held, intent, provider, model, *price = record
        require(
            request not in requests
            and identity != request
            and bound == BOUND
            and month == budgets[team][0],
            "attempt mismatch",
        )
        requests.add(request)
        key_totals[key, team, month] += BOUND if held else CHARGE
        if held:
            require(
                team in HOLDS
                and not price
                and intent == (team == "dispatch-intent-lost-ack"),
                "unexpected hold",
            )
            holds[team] += 1
            continue
        require(
            intent and price == [10, 3, CHARGE], "unexpected price or dispatch state"
        )
        require(
            calls.pop(identity, None) == [provider, model, *price], "provider mismatch"
        )
        require(
            usage.pop(identity, None) == [team, month, key, request, *price],
            "usage mismatch",
        )
        require(markers.pop(identity, None) == [team], "missing projection marker")
        event = events.pop(identity, None)
        require(
            event
            and event[:-1] == [team, month, key, request, provider, model, *price]
            and event[-1] >= 1,
            "outbox mismatch",
        )
        if team == "broker-outage":
            deliveries.append(event[-1])
        charges[team] += 1
    require(
        not any((calls, usage, events, markers)),
        "orphan dispatch, usage, event or marker",
    )
    require(
        sorted(deliveries) == ([1, 1, 2] if "broker-outage" in expected else []),
        "replay mismatch",
    )
    keys = index(data["keys"])
    require(
        len(keys) == len(key_totals)
        and all(
            keys.get(k) == [team, month, value]
            for (k, team, month), value in key_totals.items()
        ),
        "key balance mismatch",
    )
    capacity = index(data["capacity"])
    spend = index(data["spend"])
    require(
        set(capacity) == set(charges) | set(holds) and set(spend) == set(charges),
        "unexpected capacity or reporting rows",
    )
    for team, (count, limit) in expected.items():
        require(
            charges[team] == count and holds[team] == int(team in HOLDS),
            "wrong attempt count",
        )
        month, available, reserved, settled = budgets[team]
        require(
            available >= 0
            and available + settled + reserved == limit
            and settled == count * CHARGE
            and reserved == holds[team] * BOUND,
            "budget mismatch",
        )
        require(capacity.get(team, [0]) == [holds[team]], "undrained capacity")
        if count:
            require(
                spend[team] == [month, count, 13 * count, settled, 0], "spend mismatch"
            )
    hits = Counter()
    for request, team, kind, cost in data["hits"]:
        require(cost == 0 and request not in requests, "duplicate or charged cache hit")
        requests.add(request)
        hits[team, kind] += 1
    require(hits == cache_hits, "cache audit mismatch")
    total = sum(charges.values())
    return dict(
        tenants=len(expected),
        attempts=len(attempts),
        settled=total,
        settled_nano=total * CHARGE,
        expected_holds=dict(sorted(holds.items())),
        reserved_nano=sum(holds.values()) * BOUND,
        direct_mock_calls=direct,
        zero_charge_hits=sum(hits.values()),
        broker_deliveries=sorted(deliveries),
    )


def verify(root, profile, revision):
    require(
        (root / "runner.log").read_text().splitlines()[0] == revision,
        "runner revision mismatch",
    )
    samples = (root / "samples.jsonl").read_text().splitlines()
    require(
        report(samples, profile) == json.loads((root / "summary.json").read_text()),
        "summary mismatch",
    )
    expected = {"integration": (2, 311)}
    hits = Counter()
    for line in samples[1:]:
        row = json.loads(line)
        if row["case"] != DIRECT_CASE[0]:
            n = row["scheduled"]
            expected[f"bench-v1-{row['case']}-{row['repeat']}"] = (n, BOUND * n)
    direct = 0
    if profile == "matrix":
        direct = 3 * DIRECT_CASE[1]
        stats = summarize(root)
        require(
            stats == json.loads((root / "scenarios.json").read_text()),
            "scenario mismatch",
        )
        expected["p16-continuity"] = (stats["B9+B10"]["requests"], 100000)
        expected["broker-outage"] = (3, 1080)
        for repeat in (1, 2):
            expected[f"race-team-cap-{repeat}"] = (2, 540)
            expected[f"race-key-cap-{repeat}"] = (2, 1080)
        for team in (
            *HOLDS,
            "invalid-limit-negative",
            "invalid-limit-zero",
            "oversized-request",
            "reservation-conflict",
        ):
            expected[team] = (0, BOUND)
        for line in (root / "comparisons.jsonl").read_text().splitlines():
            row = json.loads(line)
            for team, a in row["tenants"].items():
                expected[team] = (a["attempts"], a["limit_nano"])
            if row["case"] == "B8":
                team = f"p16-cache-{row['repeat']}-{row['mode']}"
                for kind in ("semantic", "exact"):
                    hits[team, kind] = row[kind + "_hits"]
    with gzip.open(root / "ledger.json.gz", "rt") as f:
        data = json.load(f)
    require(data["version"] == 1 and data["revision"] == revision, "wrong snapshot")
    return dict(
        profile=profile, revision=revision, **reconcile(data, expected, hits, direct)
    )


if __name__ == "__main__":
    print(json.dumps(verify(Path(sys.argv[1]), *sys.argv[2:]), indent=2))
