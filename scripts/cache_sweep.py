"""Check the hosted P11 glossary sweep and reproduce the latency table."""

import hashlib
import json
import math
from pathlib import Path
from statistics import median, quantiles

from benchmarks.workload import distribution
from gateway.semantic import features, similarity

CORPUS = Path("benchmarks/datasets/glossary-v2.json")
RAW = Path("docs/evidence/p11/cache-probe.jsonl")
THRESHOLDS = ("0.94", "0.90", "0.98")


def schedule():
    for trial in range(3):
        for mode in ("off", "exact"):
            yield trial, 0, mode, None
        for slot in range(3):
            yield trial, slot, "semantic", THRESHOLDS[(trial + slot) % 3]


def expected(pairs, mode, threshold):
    outcomes = []
    for seed, query, equivalent, *other_tenant in pairs:
        kind = "miss"
        if equivalent and not other_tenant and mode != "off":
            if seed == query:
                kind = "exact"
            elif mode == "semantic" and similarity(
                features(seed), features(query)
            ) >= float(threshold):
                kind = "semantic"
        outcomes.extend(["miss", kind])
    return outcomes


def validated_groups(rows):
    corpus = CORPUS.read_bytes()
    if (
        hashlib.sha256(corpus).hexdigest()
        != "2de895b7c13cb72ae7d24c2c84fa26a5b9486b9fe4079ba07162f055fe676206"
    ):
        raise ValueError("Unexpected evaluation corpus")
    pairs = json.loads(corpus)["evaluation"]
    groups = {name: [] for name in ("off", "exact", "0.90", "0.94", "0.98")}
    for row, (trial, slot, mode, threshold) in zip(rows, schedule(), strict=True):
        outcomes = expected(pairs, mode, threshold)
        calls = outcomes.count("miss")
        checks = dict(
            trial=trial,
            slot=slot,
            mode=mode,
            threshold=threshold,
            requests=len(outcomes),
            outcomes=outcomes,
            exact_hits=outcomes.count("exact"),
            semantic_hits=outcomes.count("semantic"),
            provider_calls=calls,
            settled_nano=41 * calls,
            false_hits=0,
            external_embedding_calls=0,
        )
        if any(
            type(row.get(k)) is not type(v) or row[k] != v for k, v in checks.items()
        ):
            raise ValueError("Unexpected workload or cache outcome")
        samples = row["samples_ms"]
        if len(samples) != len(outcomes) or not all(
            type(v) in (float, int) and math.isfinite(v) and v > 0 for v in samples
        ):
            raise ValueError("Invalid timings")
        # The probe rounds individual samples to 0.001 ms and summaries to 0.01 ms.
        for name, value in (
            ("median_ms", median(samples)),
            ("p95_ms", quantiles(samples, n=20, method="inclusive")[18]),
        ):
            if not math.isclose(value, row[name], rel_tol=0, abs_tol=0.006):
                raise ValueError("Inconsistent trial timing")
        groups[threshold or mode].append(row)
    return groups


def render(groups):
    output = []
    for name, trials in groups.items():
        samples = [v for row in trials for v in row["samples_ms"]]
        calls = sum(row["provider_calls"] for row in trials)
        stats = distribution(samples)
        tails = [distribution(row["samples_ms"])["p95"] for row in trials]
        output.append(
            f"| {name} | {len(samples)} | {calls} | {100 * (1 - calls / len(samples)):.2f}% | "
            f"{stats['p50']} | {stats['p95']} | {stats['p99']} | {min(tails)}–{max(tails)} | {calls * 41} |"
        )
    return "\n".join(output)


def summarize(rows):
    return render(validated_groups(rows))


def archived_groups():
    raw = RAW.read_bytes()
    if (
        hashlib.sha256(raw).hexdigest()
        != "8c9e14f104f853bf0869559efe5aa5415da95ccf23cbf0017ee441e6ed5cd863"
    ):
        raise ValueError("Changed P11 sweep artifact")
    return validated_groups(json.loads(line) for line in raw.splitlines())


def archived_report():
    return render(archived_groups())


if __name__ == "__main__":
    print(archived_report())
