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


def test_tenant_comparison_reproduces_tables_and_accounts_for_warmups():
    from scripts.tenant_report import table, validate

    result = validate()
    assert result["accounting"]["settled"] == 196
    assert result["accounting"]["reserved_nano"] == 0
    assert (
        sum(
            row["requests"]
            for row in result["measured"].values()
            if isinstance(row, dict)
        )
        == 168
    )
    assert table() in Path("docs/PERFORMANCE.md").read_text()


def test_tenant_comparison_rejects_changed_provider_charge():
    import json
    import pytest
    from benchmarks.tenant_comparison import verify
    from scripts.tenant_report import ROOT, REVISION

    data = json.loads((ROOT / "bursts.json").read_bytes())
    data["ledger"]["dispatches"][0][-1] += 1
    with pytest.raises(ValueError, match="provider mismatch"):
        verify(data, REVISION)


def test_worker_archive():
    from scripts.worker_report import validate, table

    result = validate()
    assert result["accounting"]["settled"] == 294
    assert result["accounting"]["reserved_nano"] == 0
    assert (
        sum(r["requests"] for r in result["measured"].values() if isinstance(r, dict))
        == 252
    )
    assert table() in Path("docs/PERFORMANCE.md").read_text()


def test_worker_archive_rejects_pool_drift():
    import json
    import pytest
    from benchmarks.tenant_comparison import verify
    from scripts.worker_report import ROOT, REVISION

    data = json.loads((ROOT / "bursts.json").read_bytes())
    data["bursts"][-1]["samples"][0]["workers"] = 99
    with pytest.raises(ValueError, match="wrong pool"):
        verify(data, REVISION, workers=True)


def test_transport_archive():
    from scripts.transport_report import validate, table
    import pytest

    data = validate()
    assert data["accounting"]["settled"] == 196
    assert data["accounting"]["reserved_nano"] == 0
    for spans in data["transport"].values():
        assert sum(row["share"] for row in spans.values()) == pytest.approx(1)
    assert table() in Path("docs/PERFORMANCE.md").read_text()


def test_reservation_evidence():
    import json
    import pytest
    from benchmarks.reservation import report
    from scripts.reservation_report import validate, table, ROOT, REVISION

    result = validate()
    assert result["accounting"]["settled"] == 196
    assert result["accounting"]["reserved_nano"] == 0
    assert len(result["reservation"]) == 4
    assert table() in Path("docs/PERFORMANCE.md").read_text()
    data = json.loads((ROOT / "bursts.json").read_bytes())
    spans = data["bursts"][0]["samples"][0]["transport_ns"]
    next(s for s in spans if s[1] == "getresponse")[2] = 10**15
    with pytest.raises(ValueError, match="outside HTTP"):
        report(data, REVISION)


def test_reservation_cpu_archive():
    import json
    import pytest
    from scripts.cpu_report import ROOT, REVISION, table, validate
    from benchmarks.reservation_cpu import report

    data = validate()
    assert data["accounting"]["settled"] == 196
    assert data["accounting"]["reserved_nano"] == 0
    assert len(data["cpu"]) == 4
    for key, phases in data["cpu"].items():
        for phase in ("send", "headers"):
            row = phases[phase]
            assert row["wall_ns"] == data["reservation"][key]["totals_ns"][phase]
            assert 0 < row["cpu_ns"] <= row["wall_ns"]
    assert table() in Path("docs/PERFORMANCE.md").read_text()
    raw = json.loads((ROOT / "bursts.json").read_bytes())
    spans = raw["bursts"][0]["samples"][0]["transport_ns"]
    next(span for span in spans if span[1] == "getresponse").pop()
    with pytest.raises(ValueError, match="thread CPU"):
        report(raw, REVISION)


def test_switch_evidence():
    import json
    import pytest
    from scripts.switch_report import ROOT, REVISION, table, validate
    from benchmarks.switch_comparison import verify

    data = validate()
    assert data["accounting"]["settled"] == 294
    assert data["accounting"]["reserved_nano"] == 0
    assert sum(row["requests"] for row in data["measured"].values()) == 252
    assert table() in Path("docs/PERFORMANCE.md").read_text()
    raw = json.loads((ROOT / "bursts.json").read_bytes())
    raw["bursts"][0]["samples"][0]["switch_us"] = 1000
    with pytest.raises(ValueError, match="wrong switch interval"):
        verify(raw, REVISION)
