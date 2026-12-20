from pathlib import Path

from scripts.performance_report import ROOT, tables


def test_published_tables_match_archived_measurements():
    result = tables(ROOT)
    assert result in Path("docs/PERFORMANCE.md").read_text()
    assert "Gateway arrivals 204, completed successfully 204" in result
    assert "Pooled JSON overhead (189 requests)" in result
    for case in ("direct-mock", "baseline-sse", "streams2"):
        line = next(
            line for line in result.splitlines() if line.startswith(f"| {case} |")
        )
        assert line.split("|")[7].strip() == "—"


def test_provider_follow_up_matches_both_verified_matrices():
    from scripts.provider_comparison import comparison

    result = comparison()
    assert result in Path("docs/PERFORMANCE.md").read_text()
    assert "| Pooled | 189 |" in result
    assert "direct-mock" not in result and "streams2" not in result


def test_ledger_comparison_matches_archives():
    from scripts.ledger_profile import table

    result = table()
    assert result in Path("docs/PERFORMANCE.md").read_text()
    assert result.count("| Pooled |") == 2
    assert "direct-mock" not in result and "baseline-sse" not in result


def test_request_profile_reconciles_every_archived_json_request():
    import math
    from benchmarks.report import overhead
    from scripts.request_profile import REQUEST, components, groups, table

    samples = groups(*REQUEST)["Pooled"]
    assert len(samples) == 189
    assert all(math.isclose(sum(components(s)), overhead(s)) for s in samples)
    assert table() in Path("docs/PERFORMANCE.md").read_text()
