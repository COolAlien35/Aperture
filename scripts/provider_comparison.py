"""Compare matched P16 JSON critical paths using verified benchmark archives."""

import json
from pathlib import Path

from benchmarks.archive import validate
from benchmarks.report import overhead, report
from benchmarks.workload import DIRECT_CASE, distribution
from scripts.performance_report import REVISION, RUN

SETUP = "ba018de546e704d9fe34bebcc6ac127b766b02a3"
SETUP_RUN = (
    "https://github.com/COolAlien35/Aperture/actions/runs/50501443851/attempts/1"
)


def metrics(revision, run):
    root = Path("docs/evidence/p16") / revision[:7] / "matrix"
    validate(root, "matrix", revision, run)
    lines = (root / "samples.jsonl").read_text().splitlines()
    summary = report(lines, "matrix")
    cases = {name: [] for name, row in summary.items() if "gateway_ms" in row}
    for line in lines[1:]:
        row = json.loads(line)
        if row["case"] != DIRECT_CASE[0] and not row["stream"]:
            cases[row["case"]].extend(row["samples"])
    cases["Pooled"] = [sample for samples in cases.values() for sample in samples]
    return {
        case: (
            len(samples),
            distribution([overhead(s) for s in samples]),
            distribution([s["elapsed_ms"] for s in samples]),
        )
        for case, samples in cases.items()
    }


def comparison():
    old = metrics(REVISION, RUN)
    new = metrics(SETUP, SETUP_RUN)
    if old.keys() != new.keys() or any(old[k][0] != new[k][0] for k in old):
        raise ValueError("Different workload populations")
    lines = []
    for case, (n, gateway, client) in new.items():
        _, base, original_client = old[case]
        lines.append(
            f"| {case} | {n} | {base['p50']} | {gateway['p50']} | {base['p95']} | "
            f"{gateway['p95']} | {original_client['p95']} | {client['p95']} |"
        )
    return "\n".join(lines)


if __name__ == "__main__":
    print(comparison())
