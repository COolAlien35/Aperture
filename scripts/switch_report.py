"""Reproduce the same-runner CPython switch interval comparison."""

from hashlib import sha256
from pathlib import Path
from statistics import median

from benchmarks.switch_comparison import WIDTHS, INTERVALS, verify
from scripts.tenant_report import validate_archive

REVISION = "53311062102b0803a26f5645dd958a8fd6b39615"
RUN = "https://github.com/COolAlien35/Aperture/actions/runs/50635702045/attempts/1"
DIRECTORY = REVISION[:7] + "/switches"
ROOT = Path("docs/evidence/p16") / DIRECTORY


def validate(root=ROOT):
    files = (
        "switch_gateway.py",
        "switch-compose.yml",
        "switch_comparison.py",
        "transport.py",
        "tenant_comparison.py",
        "rehearse.py",
    )
    config = "".join(
        f"{sha256(path.read_bytes()).hexdigest()}  {path}\n"
        for path in (Path("benchmarks") / name for name in files)
    )
    return validate_archive(root, REVISION, RUN, extra_config=config, verifier=verify)


def table():
    rows = validate()["measured"]
    lines = [
        "| Concurrent requests | Interval | n | Gateway p50 | Gateway p95 | Burst req/s | Median change (ms) | Faster rounds | Rate change | Higher rate rounds |",
        "|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for width in WIDTHS:
        for mode, us in INTERVALS.items():
            row = rows[f"{width}-{mode}"]
            changes = row["median_delta_ms"]
            rates = row["rate_change_pct"]
            cells = [
                width,
                f"{us // 1000} ms",
                row["requests"],
                row["gateway_ms"]["p50"],
                row["gateway_ms"]["p95"],
                row["rps"],
            ]
            if mode == "default":
                cells.extend(["—"] * 4)
            else:
                cells.extend(
                    [
                        f"{median(changes):+.3f}",
                        f"{sum(x < 0 for x in changes)}/{len(changes)}",
                        f"{median(rates):+.1f}%",
                        f"{sum(x > 0 for x in rates)}/{len(rates)}",
                    ]
                )
            lines.append("| " + " | ".join(map(str, cells)) + " |")
    return "\n".join(lines)


if __name__ == "__main__":
    print(table())
