"""Offline sensitivity analysis in integer nano-USD per matched P11 workload."""

import argparse
import json
from dataclasses import dataclass, asdict

from scripts.cache_sweep import archived_groups


@dataclass(frozen=True)
class Costs:
    provider: int = 41
    lookup: int = 0
    embedding: int = 0
    audit: int = 0
    capacity: int = 0
    semantic_capacity: int = 0

    def __post_init__(self):
        if any(type(v) is not int or v < 0 for v in asdict(self).values()):
            raise ValueError("Costs must be nonnegative whole nano-USD")


def compare(groups, costs):
    """Charge cache work on misses too. Exclude expenses common to all modes."""
    results = {}
    for mode, trials in groups.items():
        requests = sum(row["requests"] for row in trials)
        calls = sum(row["provider_calls"] for row in trials)
        hits = requests - calls
        semantic = mode not in ("off", "exact")
        components = {
            "provider": calls * costs.provider,
            "lookup": requests * costs.lookup if mode != "off" else 0,
            "embedding": requests * costs.embedding if semantic else 0,
            "audit": hits * costs.audit,
            "capacity": costs.capacity if mode != "off" else 0,
            "semantic_capacity": costs.semantic_capacity if semantic else 0,
        }
        results[mode] = dict(
            requests=requests,
            calls=calls,
            hits=hits,
            costs=components,
            total=sum(components.values()),
        )
    for row in results.values():
        row["saved_vs_off"] = results["off"]["total"] - row["total"]
        row["saved_vs_exact"] = results["exact"]["total"] - row["total"]
        # Minimum whole price at which avoided calls cover all incremental costs.
        extra = row["total"] - row["costs"]["provider"]
        row["break_even_provider"] = (
            (extra + row["hits"] - 1) // row["hits"] if row["hits"] else None
        )
    return results


def table():
    groups = archived_groups()
    gross = compare(groups, Costs())
    light = compare(groups, Costs(lookup=1, embedding=2, audit=1, capacity=216))
    heavy = compare(groups, Costs(lookup=1, embedding=6, audit=1, capacity=432))
    lines = []
    for mode, row in gross.items():
        a, b = light[mode], heavy[mode]
        minimum = b["break_even_provider"]
        lines.append(
            f"| {mode} | {row['hits']} | {row['total']} | {row['saved_vs_off']} | "
            f"{row['saved_vs_exact']} | {a['total']} | {a['saved_vs_off']} | "
            f"{b['total']} | {b['saved_vs_off']} | {minimum if minimum is not None else '—'} |"
        )
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in asdict(Costs()):
        parser.add_argument("--" + key.replace("_", "-"), type=int)
    options = {k: v for k, v in vars(parser.parse_args()).items() if v is not None}
    if not options:
        print(table())
        return
    try:
        costs = Costs(**options)
    except ValueError as exc:
        parser.error(str(exc))
    print(
        json.dumps(
            {
                "unit": "nano-USD",
                "assumptions": asdict(costs),
                "modes": compare(archived_groups(), costs),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
