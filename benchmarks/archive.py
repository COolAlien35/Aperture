"""Verify evidence files and recompute a benchmark report from a trusted checkout."""

import hashlib
import json
from pathlib import Path
import re
import sys

from benchmarks.accounting import verify
from benchmarks.report import report, require
from benchmarks.scenario_report import summarize

BASE = {
    "runner.log",
    "samples.jsonl",
    "summary.json",
    "smoke.log",
    "negative-control.log",
    "cleanup.log",
}
FAULTS = {"contention.log", "kafka-outage.log"}
SCENARIOS = {
    "comparisons.jsonl",
    "continuity.jsonl",
    "readiness-ms.txt",
    "scenarios.json",
}
PROOF = {
    "readiness-ms.txt",
    "accounting.json",
    "ledger.json.gz",
    "run.txt",
    "configuration.sha256",
}
EARLY = "a129ecf11c8ec7ad4bcd760f2009dd1a1424f51a"
EXPANDED = "e86c53feb659de7db3ebfc8415fca77f2f89805e"
CONFIG = [
    "integration/compose.yml",
    "integration/gateway_app.py",
    "integration/mock_provider.py",
    "benchmarks/workload.py",
    "benchmarks/datasets/glossary-v2.json",
    "requirements.lock",
]


def configuration(*, timed=False, ledger=False, request=False):
    paths = CONFIG + (
        ["benchmarks/timed_gateway.py", "integration/benchmark-compose.yml"]
        if timed
        else []
    )
    if ledger:
        paths.extend(["benchmarks/ledger_gateway.py", "benchmarks/ledger-compose.yml"])
    if request:
        paths.extend(
            ["benchmarks/request_gateway.py", "benchmarks/request-compose.yml"]
        )
    return "".join(
        f"{hashlib.sha256(Path(name).read_bytes()).hexdigest()}  {name}\n"
        for name in paths
    )


def checksums(root, expected):
    require(
        not root.is_symlink()
        and all(p.is_file() and not p.is_symlink() for p in root.iterdir()),
        "unexpected archive entry",
    )
    require(
        {p.name for p in root.iterdir()} == expected | {"SHA256SUMS"},
        "incomplete or extra files",
    )
    actual = {
        f"{hashlib.sha256((root / name).read_bytes()).hexdigest()}  {name}"
        for name in expected
    }
    lines = (root / "SHA256SUMS").read_text().splitlines()
    require(len(lines) == len(expected) and set(lines) == actual, "checksum mismatch")


def one(lines, prefix):
    matches = [line[len(prefix) :] for line in lines if line.startswith(prefix)]
    require(len(matches) == 1, "missing or duplicated evidence")
    return json.loads(matches[0])


def clean(a, n):
    require(
        a["passed"] is True
        and not a["issues"]
        and not a["pending"]
        and a["attempts"] == a["settled_attempts"] == n
        and a["reserved_nano"] == 0
        and a["settled_nano"] == 41 * n,
        "unclean ledger receipt",
    )


def receipts(read, profile):
    require(
        read("cleanup.log").strip()
        == "Project containers, networks and volumes removed",
        "cleanup missing",
    )
    require(
        read("negative-control.log").strip() == "ValueError: ledger mismatch",
        "negative control missing",
    )
    smoke = read("smoke.log").splitlines()
    require(
        "Both original offsets and the replay offset committed" in smoke,
        "missing replay",
    )
    clean(
        one(
            [line for line in smoke if line.startswith("Ledger audit {")],
            "Ledger audit ",
        ),
        2,
    )
    faults = one(smoke, "Ledger audit faults ")
    for issue in (
        "dispatch_mismatch",
        "duplicate_usage",
        "missing_attempt",
        "stale_pending_count",
    ):
        require(faults[issue][issue] > 0, "undetected smoke fault")
    if profile == "smoke":
        return
    contention = [
        json.loads(line)
        for line in read("contention.log").splitlines()
        if line.startswith("{")
    ]
    by_case = {r["case"]: r for r in contention}
    require(len(contention) == len(by_case) == 6, "missing contention trials")
    for kind in ("team", "key"):
        for i in (1, 2):
            r = by_case[f"race-{kind}-cap-{i}"]
            require(
                r["admitted"]
                == r["rejected"]
                == r["provider_calls"]
                == len(set(r["replicas"]))
                == 2
                and r["reserved_before_release"] == 540,
                "admission mismatch",
            )
            clean(r["audit"], 2)
    for name in ("reservation-lost-ack", "dispatch-intent-lost-ack"):
        r = by_case[name]
        a = r["audit"]
        require(
            r["recovery_owner"] == "billing-operations"
            and a["passed"] is False
            and not a["issues"]
            and a["pending"] == {"held": 1}
            and a["reserved_nano"] == 270
            and a["attempts"] == 1
            and a["settled_attempts"] == a["settled_nano"] == 0,
            "unaccounted hold",
        )
    kafka = read("kafka-outage.log").splitlines()
    result = one([line for line in kafka if line.startswith("{")], "")
    require(
        result["case"] == "kafka-recovered"
        and result["deliveries"] == 3
        and result["replay_ms"] > 0,
        "bad recovery",
    )
    clean(result["before_new_admission"], 2)
    clean(result["audit"], 3)


def validate(root, profile, revision, run=None):
    require(
        profile in ("smoke", "matrix") and re.fullmatch("[0-9a-f]{40}", revision),
        "invalid benchmark reference",
    )
    legacy = revision in {EARLY, EXPANDED}
    expected = BASE.copy()
    if profile == "matrix":
        expected |= FAULTS
        if revision != EARLY:
            expected |= SCENARIOS
    if not legacy:
        expected |= PROOF

    def filename(name):
        return name.replace(".log", ".txt") if legacy else name

    checksums(root, {filename(name) for name in expected})

    def read(name):
        return (root / filename(name)).read_text()

    runner = read("runner.log").splitlines()
    require(
        runner[0] == revision and re.fullmatch("sha256:[a-f0-9]{64}", runner[1]),
        "runner mismatch",
    )
    receipts(read, profile)
    if legacy:
        require(
            profile == "matrix"
            and report(read("samples.jsonl").splitlines(), profile)
            == json.loads(read("summary.json")),
            "legacy summary mismatch",
        )
        if revision == EXPANDED:
            require(
                summarize(root) == json.loads(read("scenarios.json")),
                "legacy scenarios mismatch",
            )
        return {"revision": revision, "scope": "reports only"}
    require(
        run
        and read("run.txt").strip() == run
        and re.fullmatch(
            r"https://github.com/COolAlien35/Aperture/actions/runs/[0-9]+/attempts/[0-9]+",
            run,
        ),
        "run mismatch",
    )
    version = json.loads(read("samples.jsonl").splitlines()[0])["version"]
    require(
        read("configuration.sha256")
        == configuration(timed=version >= 2, ledger=version >= 3, request=version >= 4),
        "workload configuration mismatch",
    )
    totals = verify(root, profile, revision)
    require(
        totals == json.loads(read("accounting.json")), "accounting summary mismatch"
    )
    return totals


if __name__ == "__main__":
    print(json.dumps(validate(Path(sys.argv[1]), *sys.argv[2:]), indent=2))
