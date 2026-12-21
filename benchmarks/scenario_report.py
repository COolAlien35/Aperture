"""Validate the isolated scenario evidence without credentials or dependencies."""

import json
import math
from pathlib import Path
import sys

from benchmarks.report import require
from benchmarks.workload import distribution


def audit_totals(row, expected, tenants):
    records = row["tenants"]
    require(set(records) == set(tenants), "tenant set mismatch")
    for tenant, limit in tenants.items():
        a = records[tenant]
        require(
            a["passed"] is True
            and not a["pending"]
            and not a["issues"]
            and a["attempts"] == a["settled_attempts"]
            and a["reserved_nano"] == a["opening_settled_nano"] == 0
            and a["settled_nano"] == 41 * a["attempts"]
            and a["limit_nano"] == limit,
            "accounting mismatch",
        )
    require(
        sum(a["attempts"] for a in records.values()) == expected, "dispatch mismatch"
    )


def cache_results(rows):
    summary = {}
    for mode in ("off", "exact", "semantic"):
        samples = []
        calls = hits = semantic = 0
        for repeat in range(1, 4):
            row = rows[(repeat, mode)]
            team = f"p16-cache-{repeat}-{mode}"
            n = row["requests"]
            count = row["provider_calls"]
            require(
                n == len(row["samples_ms"]) == 72
                and all(math.isfinite(ms) and ms > 0 for ms in row["samples_ms"]),
                "cache sample count",
            )
            require(
                0 < count <= n
                and row["false_hits"] == row["external_embedding_calls"] == 0
                and row["exact_hits"] >= 0
                and row["semantic_hits"] >= 0
                and n == count + row["exact_hits"] + row["semantic_hits"]
                and row["settled_nano"] == 41 * count,
                "invalid cache evidence",
            )
            require(mode != "off" or count == n, "unexpected cache hit")
            require(
                mode == "semantic" or not row["semantic_hits"],
                "unexpected semantic hit",
            )
            audit_totals(row, count, {team: 200000, team + "-other": 200000})
            calls += count
            hits += row["exact_hits"]
            semantic += row["semantic_hits"]
            samples.extend(row["samples_ms"])
        summary[mode] = dict(
            requests=len(samples),
            calls=calls,
            exact_hits=hits,
            semantic_hits=semantic,
            reduction_pct=round(100 * (1 - calls / len(samples)), 2),
            settled_nano=41 * calls,
            latency_ms=distribution(samples),
        )
    for repeat in range(1, 4):
        require(
            rows[repeat, "off"]["provider_calls"]
            > rows[repeat, "exact"]["provider_calls"]
            > rows[repeat, "semantic"]["provider_calls"],
            "cache ordering",
        )
    return summary


def check_race(samples, held, dispatches):
    require(
        len(samples) == 10
        and sorted(s["status"] for s in samples) == [200] * 2 + [402] * 8,
        "race outcome",
    )
    require(len({s["replica"] for s in samples}) == 2, "both replicas required")
    for target in (0, 1):
        replicas = [s["replica"] for s in samples if s["target"] == target]
        require(len(replicas) == 5 and len(set(replicas)) == 1, "unbalanced race")
    require(held == (0, 540, 0) and dispatches == 2, "admission exceeded cap")


def verify_continuity(samples):
    for stage in ("before", "middle", "after", "offline", "restored"):
        if stage in samples:
            require(
                [s["target"] for s in samples[stage]] == [0, 1], "missing replica probe"
            )
    require(
        len({s["replica"] for name in ("before", "after") for s in samples[name]}) == 4,
        "missing distinct replacements",
    )
    for target in range(2):
        old = samples["before"][target]["replica"]
        new = samples["after"][target]["replica"]
        require(new != old, "gateway was not replaced")
        require(
            samples["middle"][target]["replica"] == (new if target == 0 else old),
            "unexpected replacement order",
        )
        during = samples[f"replace-{1 - target}"]
        require(
            during
            and all(
                s["target"] == target and s["replica"] == (new if target == 0 else old)
                for s in during
            ),
            "survivor changed",
        )
    require(
        all(s["status"] == 200 for group in samples.values() for s in group),
        "lost request",
    )


def summarize(root):
    comparisons = [
        json.loads(line)
        for line in (root / "comparisons.jsonl").read_text().splitlines()
    ]
    races = {r["repeat"]: r for r in comparisons if r["case"] == "B6"}
    cache = {(r["repeat"], r["mode"]): r for r in comparisons if r["case"] == "B8"}
    require(
        len(comparisons) == 12 and set(races) == {1, 2, 3} and len(cache) == 9,
        "missing or repeated comparison",
    )
    for i, row in races.items():
        check_race(row["samples"], (0, row["held_nano"], 0), row["dispatches"])
        audit_totals(row, 2, {f"p16-race-{i}": 540})
    events = [
        json.loads(line)
        for line in (root / "continuity.jsonl").read_text().splitlines()
    ]
    require(
        [e["signal"] for e in events[:-1]]
        == ["replace-0", "replace-1", "pause-relay", "resume-relay"],
        "missing transition",
    )
    row = events[-1]
    samples = row["samples"]
    require(
        row["case"] == "B9+B10"
        and set(samples)
        == {
            "before",
            "middle",
            "after",
            "replace-0",
            "replace-1",
            "pause-relay",
            "offline",
            "resume-relay",
            "restored",
        }
        and all(samples.values()),
        "incomplete rollout",
    )
    verify_continuity(samples)
    for stage in ("pause-relay", "offline", "resume-relay", "restored"):
        require(
            all(
                s["replica"] == samples["after"][s["target"]]["replica"]
                for s in samples[stage]
            ),
            "replica changed during outage",
        )
    timings = [s["elapsed_ms"] for group in samples.values() for s in group]
    require(all(math.isfinite(t) and t > 0 for t in timings), "invalid request timing")
    require(
        2 <= row["pending_during_pause"] <= len(timings) == row["dispatches"],
        "outage evidence mismatch",
    )
    audit_totals(row, len(timings), {"p16-continuity": 100000})
    readiness = [
        line.split() for line in (root / "readiness-ms.txt").read_text().splitlines()
    ]
    require(
        [k for k, _ in readiness] == ["initial", "replace-0", "replace-1"]
        and all(int(ms) > 0 for _, ms in readiness),
        "missing readiness timing",
    )
    statuses = [
        sample["status"] for race in races.values() for sample in race["samples"]
    ]
    return {
        "B6": {
            "admitted": statuses.count(200),
            "rejected": statuses.count(402),
            "peak_held_nano": max(r["held_nano"] for r in races.values()),
        },
        "B8": cache_results(cache),
        "B9+B10": {
            "requests": len(timings),
            "pending_during_pause": row["pending_during_pause"],
            "latency_ms": distribution(timings),
            "audit_ms": row["audit_ms"],
            "compose_wait_ms": {k: int(ms) for k, ms in readiness},
        },
    }


if __name__ == "__main__":
    print(json.dumps(summarize(Path(sys.argv[1])), indent=2, allow_nan=False))
