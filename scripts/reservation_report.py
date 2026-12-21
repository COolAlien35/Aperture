"""Reproduce reservation timing evidence from the matched tenant run."""

from pathlib import Path
from benchmarks.tenant_comparison import WIDTHS, MODES
from benchmarks.reservation import report
from scripts.transport_report import validate_profile

REVISION = "7dc4dc447f549b422a6510d5932961a2a618b4b6"
RUN = "https://github.com/COolAlien35/Aperture/actions/runs/50629789570/attempts/1"
DIRECTORY = REVISION[:7] + "/tenants"
ROOT = Path("docs/evidence/p16") / DIRECTORY


def validate(root=ROOT):
    files = (
        "transport_gateway.py",
        "transport-compose.yml",
        "transport.py",
        "reservation_gateway.py",
        "reservation-compose.yml",
        "reservation.py",
        "tenant_comparison.py",
        "rehearse.py",
    )
    return validate_profile(root, REVISION, RUN, files, report)


def table():
    data = validate()
    lines = [
        "| Concurrent requests | Budgets | n | New connections | Setup p95 | Send p95 | Headers p95 | Other p95 | Headers share | Gateway p95 |",
        "|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for width in WIDTHS:
        for mode in MODES:
            key = f"{width}-{mode}"
            row = data["reservation"][key]
            main = data["measured"][key]
            times = row["totals_ns"]
            cells = [
                width,
                mode,
                main["requests"],
                row["connections"],
                *(row["ms"][k]["p95"] for k in ("connect", "send", "headers", "other")),
                f"{times['headers'] / sum(times.values()):.1%}",
                main["gateway_ms"]["p95"],
            ]
            lines.append("| " + " | ".join(map(str, cells)) + " |")
    return "\n".join(lines)


if __name__ == "__main__":
    print(table())
