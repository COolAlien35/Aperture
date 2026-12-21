"""Verify the matched tenant evidence and reproduce its comparison tables."""

import json
from pathlib import Path
from statistics import median

from benchmarks.archive import checksums, configuration
from benchmarks.report import require, overhead, request_parts
from benchmarks.tenant_comparison import MODES, WIDTHS, verify

REVISION = "250fdfa3faee64f100744a05dd792aa138c1cfbe"
RUN = "https://github.com/COolAlien35/Aperture/actions/runs/50600590767/attempts/1"
DIRECTORY = REVISION[:7] + "/tenants"
ROOT = Path("docs/evidence/p16") / DIRECTORY


def validate(root=ROOT):
    return validate_archive(root, REVISION, RUN)


def validate_archive(
    root, revision, run, *, workers=False, extra_config="", verifier=verify
):
    checksums(
        root,
        {
            "bursts.json",
            "summary.json",
            "runner.log",
            "configuration.sha256",
            "cleanup.log",
            "run.txt",
        },
    )
    require(
        (root / "run.txt").read_text().strip() == run
        and (root / "runner.log").read_text().splitlines()[0] == revision,
        "burst run mismatch",
    )
    require(
        (root / "configuration.sha256").read_text()
        == configuration(timed=True, ledger=True, request=True) + extra_config,
        "burst workload mismatch",
    )
    require(
        (root / "cleanup.log").read_text().strip()
        == "Project containers, networks and volumes removed",
        "missing cleanup evidence",
    )
    result = verifier(
        json.loads((root / "bursts.json").read_bytes()), revision, workers=workers
    )
    require(
        result == json.loads((root / "summary.json").read_bytes()),
        "burst summary mismatch",
    )
    return result


def table():
    rows = validate()["measured"]
    lines = [
        "| Concurrent requests | Budgets | n | Gateway p50 | Gateway p95 | Ledger p50 | Ledger p95 | Client p95 |",
        "|---:|---|---:|---:|---:|---:|---:|---:|",
    ]
    for width in WIDTHS:
        for mode in MODES:
            row = rows[f"{width}-{mode}"]
            cells = [
                width,
                mode,
                row["requests"],
                row["gateway_ms"]["p50"],
                row["gateway_ms"]["p95"],
                row["ledger_ms"]["p50"],
                row["ledger_ms"]["p95"],
                row["client_ms"]["p95"],
            ]
            lines.append("| " + " | ".join(map(str, cells)) + " |")
    lines.extend(
        [
            "",
            "| Concurrent requests | Paired differences in trial order (ms) | Median difference (ms) | Shared slower |",
            "|---:|---|---:|---:|",
        ]
    )
    for width in WIDTHS:
        deltas = rows[f"{width}-shared-minus-independent-ms"]
        lines.append(
            f"| {width} | {', '.join(map(str, deltas))} | {median(deltas):.3f} | {sum(v > 0 for v in deltas)}/{len(deltas)} |"
        )
    lines.extend(
        [
            "",
            "### Share of cumulative gateway time",
            "",
            "| Concurrent requests | Budgets | Auth read | Redis | Worker handoffs | Ledger | Residual |",
            "|---:|---|---:|---:|---:|---:|---:|",
        ]
    )
    bursts = json.loads((ROOT / "bursts.json").read_bytes())["bursts"]
    for width in WIDTHS:
        for mode in MODES:
            samples = [
                s
                for b in bursts
                if b["trial"] and b["width"] == width and b["mode"] == mode
                for s in b["samples"]
            ]
            total = sum(overhead(s) for s in samples)
            parts = [request_parts(s) for s in samples]
            categories = (
                ("auth",),
                ("redis_admission", "redis_breaker", "redis_budget"),
                ("submit", "resume"),
                ("ledger",),
                ("residual",),
            )
            shares = [
                sum(p[k] for p in parts for k in category) / total
                for category in categories
            ]
            lines.append(
                f"| {width} | {mode} | " + " | ".join(f"{s:.1%}" for s in shares) + " |"
            )
    return "\n".join(lines)


if __name__ == "__main__":
    print(table())
