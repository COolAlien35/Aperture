"""Render hosted JSON request ledger timing profiles from verified archives."""

import json
from pathlib import Path

from benchmarks.archive import validate
from benchmarks.report import ledger_parts, overhead
from benchmarks.workload import DIRECT_CASE, distribution

PROFILES = (
    (
        "45489a60f417671dabb5df84eb0635265dacb80d",
        "https://github.com/COolAlien35/Aperture/actions/runs/50595149505/attempts/1",
    ),
    (
        "3b3aaf7cf8f49e5eeb21e02d47152c9a9b103e6e",
        "https://github.com/COolAlien35/Aperture/actions/runs/50595772808/attempts/1",
    ),
)


def groups(revision, run):
    root = Path("docs/evidence/p16") / revision[:7] / "matrix"
    validate(root, "matrix", revision, run)
    cases = {}
    for line in (root / "samples.jsonl").read_text().splitlines()[1:]:
        row = json.loads(line)
        if row["case"] != DIRECT_CASE[0] and not row["stream"]:
            cases.setdefault(row["case"], []).extend(row["samples"])
    cases["Pooled"] = [sample for group in cases.values() for sample in group]
    return cases


def table():
    original, change = [groups(*profile) for profile in PROFILES]
    if {k: len(v) for k, v in original.items()} != {
        k: len(v) for k, v in change.items()
    }:
        raise ValueError("Different populations")
    lines = []
    for name in original:
        for (revision, _), data in zip(PROFILES, (original, change), strict=True):
            samples = data[name]
            parts = [ledger_parts(sample) for sample in samples]
            overall = distribution([overhead(sample) for sample in samples])
            values = [
                distribution([row[key] for row in parts])["p95"]
                for key in ("admission", "settlement", "other")
            ]
            lines.append(
                "| "
                + " | ".join(
                    map(
                        str,
                        (
                            name,
                            revision[:7],
                            len(samples),
                            *values,
                            overall["p50"],
                            overall["p95"],
                            distribution([s["elapsed_ms"] for s in samples])["p95"],
                        ),
                    )
                )
                + " |"
            )
    lines.extend(
        [
            "",
            "### Share of cumulative JSON gateway time",
            "",
            "| Revision | Age check | Reservation | Intent | Usage evidence | Commit | Other |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for (revision, _), data in zip(PROFILES, (original, change), strict=True):
        samples = data["Pooled"]
        total = sum(overhead(s) for s in samples)
        parts = [ledger_parts(s) for s in samples]
        shares = [
            f"{100 * sum(row[key] for row in parts) / total:.1f}%"
            for key in ("age", "reservation", "intent", "evidence", "commit", "other")
        ]
        lines.append("| " + " | ".join([revision[:7], *shares]) + " |")
    return "\n".join(lines)


if __name__ == "__main__":
    print(table())
