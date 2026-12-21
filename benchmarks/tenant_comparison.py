"""Matched shared and independent budget bursts on the isolated mock stack."""

import asyncio
import json
from itertools import permutations
import math
import os
import re
import sys
from datetime import datetime, timezone
from statistics import median

from benchmarks.accounting import BOUND, CHARGE, reconcile
from benchmarks.report import overhead, request_parts, require
from benchmarks.workload import distribution

WIDTHS = (4, 10)
MODES = ("shared", "independent")


POOLS = ("default", "2", "12")


def plan(workers=False):
    if workers:
        for trial, order in enumerate((POOLS, *permutations(POOLS))):
            for width in WIDTHS:
                for mode in order:
                    yield trial, width, mode
        return
    # Round zero warms both layouts. Reverse order on alternate measured rounds.
    for trial in range(7):
        for width in WIDTHS:
            for mode in MODES if trial % 2 else MODES[::-1]:
                yield trial, width, mode


def tenants(trial, width, mode):
    if mode in POOLS:
        return {f"worker-test-{trial}-{width}-{mode}": width}
    prefix = f"tenant-test-{trial}-{width}-{mode}"
    if mode == "shared":
        return {prefix: width}
    return {f"{prefix}-{i}": 1 for i in range(width)}


def verify(data, revision, *, workers=False):
    modes = POOLS if workers else MODES
    sizes = {"2": 2, "12": 12}
    require(
        re.fullmatch("[a-f0-9]{40}", revision) and data["revision"] == revision,
        "wrong revision",
    )
    expected = {}
    groups = {(width, mode): [] for width in WIDTHS for mode in modes}
    for row, spec in zip(data["bursts"], plan(workers), strict=True):
        trial, width, mode = spec
        require((row["trial"], row["width"], row["mode"]) == spec, "unmatched burst")
        expected.update({team: (n, BOUND * n) for team, n in tenants(*spec).items()})
        samples = row["samples"]
        require(
            len(samples) == row["peak"] == row["dispatches"] == width
            and sorted(s["index"] for s in samples) == list(range(width)),
            "incomplete burst",
        )
        for sample in samples:
            require(
                sample["status"] == 200
                and sample["ok"] is True
                and math.isfinite(sample["elapsed_ms"])
                and sample["elapsed_ms"] > 0
                and math.isfinite(sample["start_ms"])
                and sample["start_ms"] >= 0,
                "invalid completion",
            )
            if workers:
                size = sample["workers"]
                require(
                    sample["pool"] == mode
                    and type(size) is int
                    and 1 <= size <= 32
                    and size == sizes.setdefault(mode, size),
                    "wrong pool",
                )
            overhead(sample)
            request_parts(sample)
        require(
            max(s["start_ms"] for s in samples)
            < min(s["start_ms"] + s["elapsed_ms"] for s in samples),
            "requests did not overlap",
        )
        if trial:
            groups[width, mode].append(samples)
    ledger = data["ledger"]
    totals = reconcile(ledger, expected, {}, 0)
    require(
        len(ledger["keys"]) == totals["attempts"]
        and all(key[-1] == CHARGE for key in ledger["keys"]),
        "key reuse",
    )
    report = {}
    for width in WIDTHS:
        medians = {}
        for mode in modes:
            bursts = groups[width, mode]
            samples = [s for burst in bursts for s in burst]
            medians[mode] = [median(overhead(s) for s in burst) for burst in bursts]
            report[f"{width}-{mode}"] = dict(
                requests=len(samples),
                gateway_ms=distribution([overhead(s) for s in samples]),
                ledger_ms=distribution([request_parts(s)["ledger"] for s in samples]),
                client_ms=distribution([s["elapsed_ms"] for s in samples]),
            )
            if workers:
                parts = [request_parts(s) for s in samples]
                report[f"{width}-{mode}"].update(
                    workers=sizes[mode],
                    handoff_ms=distribution([p["submit"] + p["resume"] for p in parts]),
                )
        if workers:
            for mode in POOLS[1:]:
                report[f"{width}-{mode}-minus-default-ms"] = [
                    round(a - b, 3)
                    for a, b in zip(medians[mode], medians["default"], strict=True)
                ]
            continue
        deltas = [
            round(a - b, 3)
            for a, b in zip(medians["shared"], medians["independent"], strict=True)
        ]
        report[f"{width}-shared-minus-independent-ms"] = deltas
    return dict(accounting=totals, measured=report)


async def drain(table, month, teams):
    # Wait outside measured requests. Stop polling each tenant once fully projected.
    remaining = teams.copy()
    async with asyncio.timeout(40):
        while remaining:
            for team, count in list(remaining.items()):

                def read(sk):
                    return table.get_item(
                        Key={"PK": "TEAM#" + team, "SK": sk}, ConsistentRead=True
                    ).get("Item", {})

                if (
                    read("SPEND#" + month).get("total_requests") == count
                    and read("OUTBOX_CAPACITY").get("outstanding") == 0
                ):
                    del remaining[team]
            if remaining:
                await asyncio.sleep(0.25)


async def run(revision, *, workers=False):
    prefix = "worker-test-" if workers else "tenant-test-"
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
        for trial, width, mode in plan(workers):
            teams = tenants(trial, width, mode)
            keys = [
                token
                for team, n in teams.items()
                for token in seed(table, month, team, BOUND * n, None, key_count=n)
            ]
            result = await load(
                width,
                width,
                0,
                lambda i: complete(
                    http, keys[i], False, pool=mode if workers else None
                ),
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
    verify(data, revision, workers=workers)
    print(json.dumps(data, allow_nan=False))


if __name__ == "__main__":
    workers = sys.argv[3:] == ["workers"]
    if sys.argv[1] == "run":
        asyncio.run(run(sys.argv[2], workers=workers))
    elif sys.argv[1] == "verify":
        print(
            json.dumps(
                verify(json.load(sys.stdin), sys.argv[2], workers=workers), indent=2
            )
        )
    else:
        raise SystemExit("Expected run or verify")
