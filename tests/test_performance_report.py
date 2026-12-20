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
