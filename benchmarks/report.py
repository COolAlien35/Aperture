"""Recompute a complete rehearsal from JSONL. Standard library only."""

import json
import math
import sys
from statistics import median

from benchmarks.workload import BASELINE, SWEEPS, DIRECT_CASE, distribution


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def overhead(sample):
    before, provider, after = sample["intervals_ns"]
    require(
        all(type(x) is int and x > 0 for x in (before, provider, after)),
        "invalid critical path",
    )
    require(
        before + provider + after <= (sample["elapsed_ms"] + 0.001) * 1_000_000,
        "critical path exceeds request",
    )
    return (before + after) / 1_000_000


def ledger_parts(sample):
    spans = sample.get("ledger_ns", [])
    require(
        [name for name, _ in spans]
        == [
            "check_outbox_age",
            "reserve",
            "mark_dispatch",
            "commit_settlement",
            "settle",
        ],
        "missing or repeated ledger operation",
    )
    require(all(type(ns) is int and ns > 0 for _, ns in spans), "invalid ledger timing")
    age, reserve, intent, commit, settle = [ns for _, ns in spans]
    before, _, after = sample["intervals_ns"]
    require(
        age < reserve and reserve + intent <= before and commit < settle <= after,
        "ledger timing outside critical path",
    )
    return {
        "age": age / 1e6,
        "reservation": (reserve - age) / 1e6,
        "intent": intent / 1e6,
        "evidence": (settle - commit) / 1e6,
        "commit": commit / 1e6,
        "admission": (reserve + intent) / 1e6,
        "settlement": settle / 1e6,
        "other": (before + after - reserve - intent - settle) / 1e6,
    }


def request_parts(sample):
    """Partition the same critical path as overhead(), counting nested calls once."""
    ledger_parts(sample)
    events = sample.get("request_ns")
    labels = [
        "auth",
        "admission",
        "breaker",
        "preflight",
        "reserve",
        "intent",
        "settle",
    ]
    require(
        isinstance(events, list) and len(events) == len(labels),
        "missing request timings",
    )
    for label, event in zip(labels, events):
        require(
            isinstance(event, list)
            and len(event)
            == (2 if label in ("admission", "breaker", "preflight") else 4)
            and event[0] == label
            and all(type(ns) is int and ns > 0 for ns in event[1:]),
            "invalid request timing",
        )
    auth, admission, breaker, preflight, reserve, intent, settle = events
    workers = (auth, reserve, intent, settle)
    _, hold_ns, intent_ns, _, settle_ns = [ns for _, ns in sample["ledger_ns"]]
    require(
        reserve[2] >= hold_ns and intent[2] >= intent_ns and settle[2] >= settle_ns,
        "ledger call exceeds worker time",
    )
    before, _, after = sample["intervals_ns"]
    require(
        sum(sum(event[1:]) for event in events[:-1]) <= before
        and sum(settle[1:]) <= after,
        "request timings outside critical path",
    )
    parts = dict(
        auth=auth[2],
        redis_admission=admission[1],
        redis_breaker=breaker[1],
        redis_budget=preflight[1],
        submit=sum(e[1] for e in workers),
        resume=sum(e[3] for e in workers),
        ledger=hold_ns + intent_ns + settle_ns,
    )
    parts["residual"] = before + after - sum(parts.values())
    return {key: ns / 1e6 for key, ns in parts.items()}


def report(lines, profile):
    header, *rows = [json.loads(line) for line in lines]
    require(
        profile in {"smoke", "matrix"}
        and header["profile"] == profile
        and header["version"] in (1, 2, 3, 4),
        "profile mismatch",
    )
    plan = BASELINE if profile == "smoke" else BASELINE + SWEEPS + (DIRECT_CASE,)
    expected = {(name, i) for name, *_ in plan for i in range(1, 4)}
    require(
        len(rows) == len(expected)
        and {(r["case"], r["repeat"]) for r in rows} == expected,
        "incomplete repetitions",
    )
    summary = {}
    for name, count, cap, rate, stream in plan:
        group = [r for r in rows if r["case"] == name]
        for row in group:
            samples = row["samples"]
            require(
                row["scheduled"] == count
                and row["cap"] == cap
                and row["target_rps"] == rate
                and 0 < row["peak"] <= cap
                and math.isfinite(row["seconds"])
                and row["seconds"] > 0
                and (not rate or row["seconds"] >= count / rate),
                "invalid window",
            )
            require(
                len(samples) == count
                and sorted(s["index"] for s in samples) == list(range(count))
                and not row["dropped"]
                and not row["errors"]
                and row["successes"] == count,
                "incomplete requests",
            )
            for sample in samples:
                ms = sample["elapsed_ms"]
                ttft = sample["ttft_ms"]
                require(
                    sample["ok"] is True
                    and sample["status"] == 200
                    and math.isfinite(ms)
                    and ms > 0
                    and 0 <= sample["start_ms"] <= row["seconds"] * 1000 - ms + 0.02,
                    "invalid completion",
                )
                require(0 < ttft <= ms if stream else ttft is None, "invalid TTFT")
            if name == DIRECT_CASE[0]:
                require(
                    count / row["seconds"] >= 5,
                    "insufficient generator or mock capacity",
                )
                continue
            a = row["audit"]
            require(
                row["dispatches"] == count == a["attempts"] == a["settled_attempts"]
                and a["passed"] is True
                and not a["pending"]
                and not a["issues"]
                and a["reserved_nano"] == a["opening_settled_nano"] == 0
                and a["settled_nano"] == 41 * count
                and a["limit_nano"] == 270 * count,
                "ledger mismatch",
            )
        raw = [s for row in group for s in row["samples"]]
        rps = [count / r["seconds"] for r in group]
        summary[name] = dict(
            n=len(raw),
            peak=max(r["peak"] for r in group),
            rps_min_median_max=[round(x, 2) for x in (min(rps), median(rps), max(rps))],
            latency_ms=distribution([s["elapsed_ms"] for s in raw]),
            ttft_ms=distribution([s["ttft_ms"] for s in raw]) if stream else {},
            max_lag_ms=max(s["lag_ms"] for s in raw) if rate else None,
        )
        if header["version"] >= 2 and not stream and name != DIRECT_CASE[0]:
            summary[name]["gateway_ms"] = distribution([overhead(s) for s in raw])
            if header["version"] >= 3:
                parts = [ledger_parts(s) for s in raw]
                summary[name]["ledger_ms"] = {
                    key: distribution([part[key] for part in parts]) for key in parts[0]
                }
            if header["version"] >= 4:
                timings = [request_parts(s) for s in raw]
                summary[name]["request_ms"] = {
                    key: distribution([part[key] for part in timings])
                    for key in timings[0]
                }
    return summary


if __name__ == "__main__":
    print(json.dumps(report(sys.stdin, sys.argv[1]), allow_nan=False, indent=2))
