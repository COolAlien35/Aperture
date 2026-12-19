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
