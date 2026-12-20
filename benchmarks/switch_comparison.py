"""Balanced scheduling trials on one gateway with unchanged executor settings."""

import asyncio
import json
import math
import os
import re
import sys
from datetime import datetime, timezone
from itertools import permutations
from statistics import median

from benchmarks.accounting import BOUND, CHARGE, reconcile
from benchmarks.report import overhead, request_parts, require
from benchmarks.tenant_comparison import WIDTHS, drain
from benchmarks.transport import Capture
from benchmarks.workload import distribution

INTERVALS = {"default": 5000, "1ms": 1000, "2ms": 2000}


def plan():
    for trial, order in enumerate((tuple(INTERVALS), *permutations(INTERVALS))):
        for width in WIDTHS:
            for mode in order:
                yield trial, width, mode


def team(trial, width, mode):
    return f"switch-test-{trial}-{width}-{mode}"


def rate(samples):
    start = min(s["start_ms"] for s in samples)
    require(
        max(s["start_ms"] for s in samples)
        < min(s["start_ms"] + s["elapsed_ms"] for s in samples),
        "requests did not overlap",
    )
    end = max(s["start_ms"] + s["elapsed_ms"] for s in samples)
    return len(samples) * 1000 / (end - start)


def verify(data, revision, *, workers=False):
    require(
        not workers
        and re.fullmatch("[a-f0-9]{40}", revision)
        and data["revision"] == revision,
        "wrong revision",
    )
    expected = {}
    groups = {(w, m): [] for w in WIDTHS for m in INTERVALS}
    for row, spec in zip(data["bursts"], plan(), strict=True):
        trial, width, mode = spec
        require((row["trial"], row["width"], row["mode"]) == spec, "unmatched burst")
        expected[team(*spec)] = (width, BOUND * width)
        samples = row["samples"]
        require(
            len(samples) == row["peak"] == row["dispatches"] == width
            and sorted(s["index"] for s in samples) == list(range(width)),
            "incomplete burst",
        )
        for s in samples:
            require(
                type(s["switch_us"]) is int and s["switch_us"] == INTERVALS[mode],
                "wrong switch interval",
            )
            require(
                s["status"] == 200
                and s["ok"] is True
                and math.isfinite(s["elapsed_ms"])
                and s["elapsed_ms"] > 0
                and math.isfinite(s["start_ms"])
                and s["start_ms"] >= 0,
                "invalid completion",
            )
            request_parts(s)
            overhead(s)
        throughput = rate(samples)
        if trial:
            groups[width, mode].append((samples, throughput))
    ledger = data["ledger"]
    totals = reconcile(ledger, expected, {}, 0)
    require(
        len(ledger["keys"]) == totals["attempts"]
        and all(k[-1] == CHARGE for k in ledger["keys"]),
        "key reuse",
    )
    measured = {}
    for (width, mode), bursts in groups.items():
        samples = [s for burst, _ in bursts for s in burst]
        deltas = []
        gains = []
        for (burst, rps), (control, ref) in zip(
            bursts, groups[width, "default"], strict=True
        ):
            deltas.append(
                round(median(map(overhead, burst)) - median(map(overhead, control)), 3)
            )
            gains.append(round(100 * (rps / ref - 1), 3))
        measured[f"{width}-{mode}"] = dict(
            requests=len(samples),
            gateway_ms=distribution(list(map(overhead, samples))),
            rps=round(median(r for _, r in bursts), 3),
            median_delta_ms=deltas,
            rate_change_pct=gains,
        )
    return dict(accounting=totals, measured=measured)


async def run(revision):
    prefix = "switch-test-"
    import httpx
    from contention import seed
    from benchmarks.rehearse import isolated, allow_fixture, complete, load, JOURNAL
    from benchmarks.snapshot import project, scan
    from scripts.init_dynamodb import get_dynamodb_client, TABLE_NAME

    isolated(os.environ)
    table = get_dynamodb_client().Table(TABLE_NAME)
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    bursts = []
    async with httpx.AsyncClient(
        timeout=15,
        trust_env=False,
        follow_redirects=False,
        event_hooks={"request": [allow_fixture]},
    ) as http:

        async def journal():
            return (await http.get(JOURNAL)).raise_for_status().json()

        offset = len(await journal())
        previous = offset

        async def request(token):
            capture = Capture(http)
            result = await complete(capture, token, False)
            if result["ok"]:
                result["switch_us"] = int(
                    capture.response.headers["x-fixture-switch-us"]
                )
            return result

        for trial, width, mode in plan():
            http.headers["x-fixture-switch"] = mode
            teams = {team(trial, width, mode): width}
            keys = [
                token
                for team, n in teams.items()
                for token in seed(table, month, team, BOUND * n, None, key_count=n)
            ]
            result = await load(
                width,
                width,
                0,
                lambda i: request(keys[i]),
            )
            require(result["successes"] == width, "burst failed")
            entries = await journal()
            bursts.append(
                dict(
                    trial=trial,
                    width=width,
                    mode=mode,
                    peak=result["peak"],
                    samples=result["samples"],
                    dispatches=len(entries) - previous,
                )
            )
            previous = len(entries)
            await drain(table, month, teams)
        entries = (await journal())[offset:]

    rows = (
        row
        for row in scan(table)
        if row["PK"].startswith("TEAM#" + prefix)
        or row.get("team_id", "").startswith(prefix)
    )
    data = dict(revision=revision, bursts=bursts, ledger=project(rows, entries))
    verify(data, revision)
    print(json.dumps(data, allow_nan=False))


if __name__ == "__main__":
    if sys.argv[1] == "run":
        asyncio.run(run(sys.argv[2]))
    elif sys.argv[1] == "verify":
        print(json.dumps(verify(json.load(sys.stdin), sys.argv[2]), indent=2))
    else:
        raise SystemExit("Expected run or verify")
