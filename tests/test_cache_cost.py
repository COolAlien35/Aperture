from pathlib import Path

import pytest

from scripts.cache_cost import Costs, compare, table
from scripts.cache_sweep import archived_groups


def test_published_table_and_settlements():
    groups = archived_groups()
    assert table() in Path("docs/CACHE_COST.md").read_text()
    results = compare(groups, Costs())
    for mode, trials in groups.items():
        assert results[mode]["total"] == sum(r["settled_nano"] for r in trials)
        assert results[mode]["requests"] == 216
    assert results["0.90"] == results["0.94"]
    assert results["0.94"]["saved_vs_exact"] == 1230
    assert results["0.98"]["saved_vs_exact"] == 123


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_semantic_break_even_vs_exact(delta):
    results = compare(archived_groups(), Costs(semantic_capacity=1230 + delta))
    assert results["0.94"]["saved_vs_exact"] == -delta
    assert results["exact"]["total"] == 8118


def test_allocations_and_miss_costs():
    results = compare(
        archived_groups(),
        Costs(lookup=1, embedding=2, audit=3, capacity=4, semantic_capacity=5),
    )
    assert results["off"]["total"] == 8856
    assert results["off"]["break_even_provider"] is None
    assert results["exact"]["total"] == 8118 + 216 + 54 + 4
    assert results["0.94"]["costs"] == dict(
        provider=6888,
        lookup=216,
        embedding=432,
        audit=144,
        capacity=4,
        semantic_capacity=5,
    )


@pytest.mark.parametrize("mode,minimum", [("exact", 37), ("0.94", 42), ("0.98", 94)])
def test_minimum_provider_price_rounds_up(mode, minimum):
    groups = archived_groups()

    def at(price):
        return compare(
            groups, Costs(provider=price, lookup=1, embedding=6, audit=1, capacity=432)
        )[mode]

    assert at(41)["break_even_provider"] == minimum
    assert at(minimum)["saved_vs_off"] >= 0
    assert at(minimum - 1)["saved_vs_off"] < 0


@pytest.mark.parametrize("cost", [True, -1, 0.5, "1"])
def test_invalid_cost(cost):
    with pytest.raises(ValueError):
        Costs(embedding=cost)
