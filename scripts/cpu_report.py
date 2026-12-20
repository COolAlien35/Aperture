"""Reproduce reservation CPU evidence from the matched tenant run."""

from pathlib import Path
from benchmarks.tenant_comparison import WIDTHS, MODES
from benchmarks.reservation_cpu import report
from scripts.transport_report import validate_profile

REVISION = "ec662c8f69056bd2fc79e54d0cf42885fb9597ea"
RUN = "https://github.com/COolAlien35/Aperture/actions/runs/50632799798/attempts/1"
DIRECTORY = REVISION[:7] + "/tenants"
ROOT = Path("docs/evidence/p16") / DIRECTORY


def validate(root=ROOT):
    files = (
        "transport_gateway.py",
        "transport-compose.yml",
        "transport.py",
        "cpu_gateway.py",
        "cpu-compose.yml",
        "reservation.py",
        "reservation_cpu.py",
        "tenant_comparison.py",
        "rehearse.py",
    )
    return validate_profile(root, REVISION, RUN, files, report)


def table():
    data = validate()
    lines = [
        "| Concurrent requests | Budgets | Phase | n | Wall p95 | CPU p95 | Off CPU p95 | CPU share | Gateway p95 |",
        "|---:|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for width in WIDTHS:
        for mode in MODES:
            key = f"{width}-{mode}"
            main = data["measured"][key]
            for phase in ("send", "headers"):
                row = data["cpu"][key][phase]
                cells = [
                    width,
                    mode,
                    phase,
                    main["requests"],
                    data["reservation"][key]["ms"][phase]["p95"],
                    row["cpu_ms"]["p95"],
                    row["off_cpu_ms"]["p95"],
                    f"{row['cpu_ns'] / row['wall_ns']:.1%}",
                    main["gateway_ms"]["p95"],
                ]
                lines.append("| " + " | ".join(map(str, cells)) + " |")
    return "\n".join(lines)


if __name__ == "__main__":
    print(table())
