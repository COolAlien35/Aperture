"""Verify and summarize the isolated worker comparison."""

from hashlib import sha256
from pathlib import Path
from statistics import median

from benchmarks.tenant_comparison import WIDTHS, POOLS
from scripts.tenant_report import validate_archive

REVISION = "63d054456d82981badd9ed16167ef2cc1788a07f"
RUN = "https://github.com/COolAlien35/Aperture/actions/runs/50603427556/attempts/1"
DIRECTORY = REVISION[:7] + "/workers"
ROOT = Path("docs/evidence/p16") / DIRECTORY


def validate(root=ROOT):
    files = (
        "pool_gateway.py",
        "pool-compose.yml",
        "tenant_comparison.py",
        "rehearse.py",
    )
    config = "".join(
        f"{sha256(path.read_bytes()).hexdigest()}  {path}\n"
        for path in (Path("benchmarks") / name for name in files)
    )
    return validate_archive(root, REVISION, RUN, workers=True, extra_config=config)


def table():
    rows = validate()["measured"]
    lines = [
        "| Concurrent requests | Pool limit | n | Gateway p50 | Gateway p95 | Handoff p95 | Ledger p95 | Client p95 | Median change | Faster rounds |",
        "|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for width in WIDTHS:
        for mode in POOLS:
            row = rows[f"{width}-{mode}"]
            changes = rows.get(f"{width}-{mode}-minus-default-ms")
            cells = [
                width,
                mode if changes else f"default ({row['workers']})",
                row["requests"],
                row["gateway_ms"]["p50"],
                *(
                    row[k + "_ms"]["p95"]
                    for k in ("gateway", "handoff", "ledger", "client")
                ),
                f"{median(changes):+.3f}" if changes else "—",
                f"{sum(x < 0 for x in changes)}/{len(changes)}" if changes else "—",
            ]
            lines.append("| " + " | ".join(map(str, cells)) + " |")
    return "\n".join(lines)


if __name__ == "__main__":
    print(table())
