"""Collect and validate transport timings alongside the tenant comparison."""

import asyncio
import json
import sys
from contextlib import asynccontextmanager
from benchmarks.report import ledger_parts, require
from benchmarks.tenant_comparison import run, verify, WIDTHS, MODES
from benchmarks.workload import distribution

OPERATIONS = (
    "check_outbox_age",
    "reserve",
    "mark_dispatch",
    "settle",
    "commit_settlement",
)
METHODS = ("_get_conn", "_make_request")


def parts(sample):
    spans = sample["transport_ns"]
    require(
        [(op, method) for op, method, _ in spans]
        == [(op, m) for op in OPERATIONS for m in METHODS],
        "missing or repeated transport call",
    )
    require(
        all(type(ns) is int and ns > 0 for _, _, ns in spans),
        "invalid transport timing",
    )
    ledger = ledger_parts(sample)
    checkout = http = 0
    for i, key in enumerate(("age", "reservation", "intent", "evidence", "commit")):
        a, b = spans[2 * i][2], spans[2 * i + 1][2]
        require(a + b <= round(ledger[key] * 1e6), "transport exceeds ledger operation")
        checkout += a
        http += b
    total = sum(
        ledger[key] for key in ("age", "reservation", "intent", "evidence", "commit")
    )
    return dict(
        checkout=checkout / 1e6, http=http / 1e6, other=total - (checkout + http) / 1e6
    )


def report(data, revision, *, workers=False):
    require(not workers, "unexpected worker comparison")
    result = verify(data, revision)
    groups = {(width, mode): [] for width in WIDTHS for mode in MODES}
    for burst in data["bursts"]:
        for sample in burst["samples"]:
            row = parts(sample)
            if burst["trial"]:
                groups[burst["width"], burst["mode"]].append(row)
    result["transport"] = {}
    for (width, mode), rows in groups.items():
        total = sum(sum(row.values()) for row in rows)
        result["transport"][f"{width}-{mode}"] = {
            k: dict(
                **distribution([row[k] for row in rows]),
                share=sum(row[k] for row in rows) / total,
            )
            for k in rows[0]
        }
    return result


class Capture:
    def __init__(self, http):
        self.http = http

    @asynccontextmanager
    async def stream(self, *args, **kwargs):
        async with self.http.stream(*args, **kwargs) as response:
            self.response = response
            yield response


async def collect(revision):
    from benchmarks import rehearse

    original = rehearse.complete

    async def complete(http, *args, **kwargs):
        capture = Capture(http)
        row = await original(capture, *args, **kwargs)
        if row["ok"]:
            row["transport_ns"] = json.loads(
                capture.response.headers["x-fixture-transport-ns"]
            )
        return row

    rehearse.complete = complete
    try:
        await run(revision)
    finally:
        rehearse.complete = original


if __name__ == "__main__":
    if sys.argv[1] == "run":
        asyncio.run(collect(sys.argv[2]))
    elif sys.argv[1] == "verify":
        print(json.dumps(report(json.load(sys.stdin), sys.argv[2]), indent=2))
    else:
        raise SystemExit("Expected run or verify")
