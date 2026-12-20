"""Verify nested reservation timings without counting connection setup twice."""

import asyncio
import json
import sys
from copy import deepcopy
from benchmarks.report import require
from benchmarks.transport import collect, report as transport_report
from benchmarks.workload import distribution


def split(sample):
    # The transport overlay records on return. Lazy connect finishes inside request.
    spans = sample["transport_ns"]
    nested = spans[3:-7]
    require(
        [s[:2] for s in nested]
        in (
            [["reserve", "request"], ["reserve", "getresponse"]],
            [
                ["reserve", "connect"],
                ["reserve", "request"],
                ["reserve", "getresponse"],
            ],
        ),
        "invalid reservation sequence",
    )
    require(
        all(len(s) == 3 and type(s[2]) is int and s[2] > 0 for s in nested),
        "invalid reservation duration",
    )
    del spans[3:-7]
    require(spans[3][:2] == ["reserve", "_make_request"], "missing reservation HTTP")
    total = spans[3][2]
    connect = nested[0][2] if len(nested) == 3 else 0
    request, headers = nested[-2][2], nested[-1][2]
    require(
        type(total) is int and connect < request and request + headers <= total,
        "reservation timing outside HTTP",
    )
    return dict(
        connect=connect,
        send=request - connect,
        headers=headers,
        other=total - request - headers,
    )


def report(data, revision, *, workers=False):
    base = deepcopy(data)
    groups = {}
    for burst in base["bursts"]:
        for sample in burst["samples"]:
            row = split(sample)
            if burst["trial"]:
                groups.setdefault(f"{burst['width']}-{burst['mode']}", []).append(row)
    result = transport_report(base, revision, workers=workers)
    result["reservation"] = {}
    for key, rows in groups.items():
        result["reservation"][key] = dict(
            connections=sum(row["connect"] > 0 for row in rows),
            totals_ns={k: sum(row[k] for row in rows) for k in rows[0]},
            ms={k: distribution([row[k] / 1e6 for row in rows]) for k in rows[0]},
        )
    return result


if __name__ == "__main__":
    if sys.argv[1] == "run":
        asyncio.run(collect(sys.argv[2]))
    elif sys.argv[1] == "verify":
        print(json.dumps(report(json.load(sys.stdin), sys.argv[2]), indent=2))
    else:
        raise SystemExit("Expected run or verify")
