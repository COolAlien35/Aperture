import json
from pathlib import Path

import pytest

from scripts.cache_sweep import RAW, archived_report, summarize


def test_published_sweep_matches_raw_results():
    assert archived_report() in Path("docs/CACHE_EVALUATION.md").read_text()


@pytest.mark.parametrize(
    "change",
    [
        "missing",
        "duplicate",
        "order",
        "label",
        "sample",
        "calls",
        "cost",
        "tail",
        "threshold",
    ],
)
def test_sweep_rejects_inconsistent_trials(change):
    rows = [json.loads(line) for line in RAW.read_text().splitlines()]
    row = rows[2]
    if change == "missing":
        rows.pop()
    elif change == "duplicate":
        rows.append(row)
    elif change == "order":
        rows[2], rows[3] = rows[3], rows[2]
    elif change == "label":
        outcomes = row["outcomes"]
        hit = outcomes.index("semantic")
        outcomes[0], outcomes[hit] = outcomes[hit], outcomes[0]
    elif change == "sample":
        row["samples_ms"][0] = float("nan")
    elif change == "calls":
        row["provider_calls"] += 1
    elif change == "cost":
        row["settled_nano"] -= 41
    elif change == "tail":
        row["p95_ms"] += 1
    elif change == "threshold":
        row["threshold"] = "0.90"
    with pytest.raises(ValueError):
        summarize(rows)
