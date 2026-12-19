"""Print verified P16 Markdown tables from the repository root."""

import json
from pathlib import Path

from benchmarks.archive import validate
from benchmarks.report import overhead, report
from benchmarks.workload import DIRECT_CASE, distribution

REVISION = "f4d3cfc615ea64c9a15055da2e61dfedc728eb37"
RUN = "https://github.com/COolAlien35/Aperture/actions/runs/50452592432/attempts/1"
ROOT = Path("docs/evidence/p16") / REVISION[:7]


def triple(values):
    return " / ".join(map(str, values)) or "—"


def tables(root):
    matrix = root / "matrix"
    lines = (matrix / "samples.jsonl").read_text().splitlines()
    summary = report(lines, "matrix")
    gateway = [json.loads(line) for line in lines[1:]]
    gateway = [r for r in gateway if r["case"] != DIRECT_CASE[0]]
    timings = [overhead(s) for r in gateway if not r["stream"] for s in r["samples"]]
    out = [
        f"Gateway arrivals {sum(r['scheduled'] for r in gateway)}, "
        f"completed successfully {sum(r['successes'] for r in gateway)}, "
        f"peak in flight {max(r['peak'] for r in gateway)}. "
        f"Pooled JSON overhead ({len(timings)} requests) was "
        f"{triple(distribution(timings).values())} ms.",
        "",
        "| Case | n | Peak | Attempted RPS | Successful RPS | Client ms | Gateway ms | First token ms |",
        "|---|---:|---:|---|---|---|---|---|",
    ]
    for name, row in summary.items():
        # report() rejects drops, errors and incomplete trials, so rates coincide.
        rates = triple(row["rps_min_median_max"])
        metrics = [
            triple(row.get(k, {}).values())
            for k in ("latency_ms", "gateway_ms", "ttft_ms")
        ]
        out.append(
            f"| {name} | {row['n']} | {row['peak']} | {rates} | {rates} | "
            + " | ".join(metrics)
            + " |"
        )

    scenarios = json.loads((matrix / "scenarios.json").read_text())
    modes = scenarios["B8"]
    out.extend(
        [
            "",
            "### Cache comparison",
            "",
            "| Mode | Requests | Calls | Exact hits | Semantic hits | Reduction | Client ms | Charged nano-USD | Saved nano-USD |",
            "|---|---:|---:|---:|---:|---:|---|---:|---:|",
        ]
    )
    for mode, row in modes.items():
        saved = modes["off"]["settled_nano"] - row["settled_nano"]
        out.append(
            f"| {mode} | {row['requests']} | {row['calls']} | {row['exact_hits']} | "
            f"{row['semantic_hits']} | {row['reduction_pct']}% | {triple(row['latency_ms'].values())} | "
            f"{row['settled_nano']} | {saved} |"
        )

    recovery = scenarios["B9+B10"]
    out.extend(
        [
            "",
            "### Replacement and relay pause",
            "",
            f"{recovery['requests']} requests took {triple(recovery['latency_ms'].values())} ms. "
            f"The pause left {recovery['pending_during_pause']} pending. "
            f"Compose waits for startup and each successive replacement were "
            f"{triple(recovery['compose_wait_ms'].values())} ms. "
            f"The final audit took {recovery['audit_ms']} ms.",
            "",
            "### Whole-profile accounting",
            "",
            "| Profile | Attempts | Settled | Free hits | Charged nano-USD | Reserved nano-USD |",
            "|---|---:|---:|---:|---:|---:|",
        ]
    )
    for profile in ("smoke", "matrix"):
        row = json.loads((root / profile / "accounting.json").read_text())
        out.append(
            f"| {profile} | {row['attempts']} | {row['settled']} | {row['zero_charge_hits']} | "
            f"{row['settled_nano']} | {row['reserved_nano']} |"
        )
    return "\n".join(out)


if __name__ == "__main__":
    for name in ("smoke", "matrix"):
        validate(ROOT / name, name, REVISION, RUN)
    print(tables(ROOT))
