"""Reproduce the hosted ledger transport breakdown."""

import json
from math import isclose
from hashlib import sha256
from pathlib import Path
from benchmarks.tenant_comparison import WIDTHS, MODES
from benchmarks.transport import report
from scripts.tenant_report import validate_archive

REVISION = "16e8c534ada93a036804cd708a96579eb611ebaf"
RUN = "https://github.com/COolAlien35/Aperture/actions/runs/50626328006/attempts/1"
DIRECTORY = REVISION[:7] + "/tenants"
ROOT = Path("docs/evidence/p16") / DIRECTORY


def validate(root=ROOT):
    files = (
        "transport_gateway.py",
        "transport-compose.yml",
        "transport.py",
        "tenant_comparison.py",
        "rehearse.py",
    )
    return validate_profile(root, REVISION, RUN, files, report)


def validate_profile(root, revision, run, files, verifier):
    config = "".join(
        f"{sha256(path.read_bytes()).hexdigest()}  {path}\n"
        for path in (Path("benchmarks") / name for name in files)
    )

    def reproduce(data, revision, *, workers=False):
        result = verifier(data, revision, workers=workers)
        saved = json.loads((root / "summary.json").read_bytes())
        # Python 3.12 changed float summation. Allow rounding noise only in ratios.
        for key, metrics in result["transport"].items():
            for metric, values in metrics.items():
                share = saved["transport"][key][metric]["share"]
                if type(share) is float and isclose(
                    values["share"], share, rel_tol=1e-14
                ):
                    values["share"] = share
        return result

    return validate_archive(
        root, revision, run, extra_config=config, verifier=reproduce
    )


def table():
    data = validate()
    lines = [
        "| Concurrent requests | Budgets | n | Gateway p95 | Ledger p95 | Checkout p95 | HTTP p95 | Other p95 | Checkout share | HTTP share |",
        "|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for width in WIDTHS:
        for mode in MODES:
            key = f"{width}-{mode}"
            row = data["measured"][key]
            spans = data["transport"][key]
            cells = [
                width,
                mode,
                row["requests"],
                row["gateway_ms"]["p95"],
                row["ledger_ms"]["p95"],
                *(spans[k]["p95"] for k in ("checkout", "http", "other")),
                *(f"{spans[k]['share']:.2%}" for k in ("checkout", "http")),
            ]
            lines.append("| " + " | ".join(map(str, cells)) + " |")
    lines.extend(
        [
            "",
            "| Concurrent requests | Budgets | Outbox query | Reservation | Dispatch intent | Evidence | Commit |",
            "|---:|---|---:|---:|---:|---:|---:|",
        ]
    )
    bursts = json.loads((ROOT / "bursts.json").read_bytes())["bursts"]
    for width in WIDTHS:
        for mode in MODES:
            exchanges = [
                s["transport_ns"][1::2]
                for b in bursts
                if b["trial"] and b["width"] == width and b["mode"] == mode
                for s in b["samples"]
            ]
            totals = [
                sum(x[2] for x in group) for group in zip(*exchanges, strict=True)
            ]
            lines.append(
                f"| {width} | {mode} | "
                + " | ".join(f"{x / sum(totals):.1%}" for x in totals)
                + " |"
            )
    return "\n".join(lines)


if __name__ == "__main__":
    print(table())
