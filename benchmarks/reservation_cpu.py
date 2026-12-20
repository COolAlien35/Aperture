"""Separate on-thread CPU from elapsed reservation time in the hosted fixture."""

import asyncio
from copy import deepcopy
import json
import sys
from benchmarks.report import require
from benchmarks.reservation import split, report as reservation_report
from benchmarks.transport import collect
from benchmarks.workload import distribution


def extract(sample):
    # Remove only CPU fields on the working copy for the original verifier.
    nested = sample["transport_ns"][3:-7]
    require(
        len(nested) in (2, 3)
        and all(
            len(s) == 4 and type(s[3]) is int and type(s[2]) is int and 0 < s[3] <= s[2]
            for s in nested
        ),
        "invalid thread CPU timing",
    )
    durations = [s.pop() for s in nested]
    wall = split({"transport_ns": sample["transport_ns"].copy()})
    setup = durations[0] if len(durations) == 3 else 0
    cpu = {"send": durations[-2] - setup, "headers": durations[-1]}
    require(0 < cpu["send"] <= wall["send"], "invalid exclusive send CPU")
    return {phase: (wall[phase], used) for phase, used in cpu.items()}


def report(data, revision, *, workers=False):
    base = deepcopy(data)
    groups = {}
    for burst in base["bursts"]:
        for sample in burst["samples"]:
            row = extract(sample)
            if burst["trial"]:
                groups.setdefault(f"{burst['width']}-{burst['mode']}", []).append(row)
    result = reservation_report(base, revision, workers=workers)
    result["cpu"] = {}
    for key, rows in groups.items():
        phases = {}
        for phase in ("send", "headers"):
            pairs = [row[phase] for row in rows]
            phases[phase] = dict(
                wall_ns=sum(w for w, c in pairs),
                cpu_ns=sum(c for w, c in pairs),
                cpu_ms=distribution([c / 1e6 for w, c in pairs]),
                off_cpu_ms=distribution([(w - c) / 1e6 for w, c in pairs]),
            )
        result["cpu"][key] = phases
    return result


if __name__ == "__main__":
    if sys.argv[1] == "run":
        asyncio.run(collect(sys.argv[2]))
    elif sys.argv[1] == "verify":
        print(json.dumps(report(json.load(sys.stdin), sys.argv[2]), indent=2))
    else:
        raise SystemExit("Expected run or verify")
