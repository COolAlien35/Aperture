"""Reproduce the P16 authentication, Redis and scheduler comparison."""

from math import ceil

from benchmarks.report import overhead, request_parts
from benchmarks.workload import distribution
from scripts.ledger_profile import groups

REQUEST = (
    "bea1a33c5cde092ddb6a1b87fced7ce3a9e15d2f",
    "https://github.com/COolAlien35/Aperture/actions/runs/50598301943/attempts/1",
)


def components(sample):
    parts = request_parts(sample)
    redis = sum(
        parts[key] for key in ("redis_admission", "redis_breaker", "redis_budget")
    )
    return (
        parts["auth"],
        redis,
        parts["submit"],
        parts["resume"],
        parts["ledger"],
        parts["residual"],
    )


def table():
    cases = groups(*REQUEST)
    pooled = cases["Pooled"]
    slowest = sorted(pooled, key=overhead, reverse=True)[: ceil(len(pooled) / 10)]
    lines = [
        "| Case | n | Auth read | Redis | Submit | Resume | Ledger | Residual | Gateway |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, samples in cases.items():
        columns = zip(*(components(s) for s in samples), strict=True)
        values = [distribution(column)["p95"] for column in columns]
        values.append(distribution([overhead(s) for s in samples])["p95"])
        lines.append("| " + " | ".join(map(str, (name, len(samples), *values))) + " |")

    lines.extend(
        [
            "",
            "### Share of total gateway time",
            "",
            "| Population | n | Auth read | Redis | Submit | Resume | Ledger | Residual |",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for name, samples in (("Pooled", pooled), ("Slowest 10%", slowest)):
        total = sum(overhead(s) for s in samples)
        shares = [
            f"{100 * sum(column) / total:.1f}%"
            for column in zip(*(components(s) for s in samples), strict=True)
        ]
        lines.append(f"| {name} | {len(samples)} | " + " | ".join(shares) + " |")
    lines.extend(
        [
            "",
            "### Requests at or above 50 ms",
            "",
            "| Case | Total | Gateway | Ledger alone | In slowest 10% of all JSON requests |",
            "|---|---:|---:|---:|---:|",
        ]
    )
    tail_ids = {id(s) for s in slowest}
    for name, samples in cases.items():
        missed = sum(overhead(s) >= 50 for s in samples)
        ledger = sum(request_parts(s)["ledger"] >= 50 for s in samples)
        tail_count = sum(id(s) in tail_ids for s in samples)
        lines.append(
            f"| {name} | {len(samples)} | {missed} | {ledger} | {tail_count} |"
        )
    return "\n".join(lines)


if __name__ == "__main__":
    print(table())
