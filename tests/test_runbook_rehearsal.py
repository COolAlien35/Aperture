from types import SimpleNamespace

import pytest

from scripts.rehearse_runbooks import CASES, DRILLS, Results


def record(results, case, **changes):
    fields = dict(nodeid=case, when="call", passed=True, duration=0.001)
    results.pytest_runtest_logreport(SimpleNamespace(**(fields | changes)))


def test_drill_selection_and_timings():
    results = Results()
    with pytest.raises(ValueError):
        results.summary()
    for case in CASES:
        record(results, case + "[a]")
        record(results, case + "[a]", when="setup")
    assert results.summary() == {
        drill: {"passed": len(cases), "call_ms": len(cases)}
        for drill, cases in DRILLS.items()
    }


@pytest.mark.parametrize("phase", ["setup", "call", "teardown"])
def test_one_skipped_or_failed_variant_invalidates_run(phase):
    results = Results()
    for case in CASES:
        record(results, case + "[a]")
    record(results, next(iter(CASES)) + "[b]", when=phase, passed=False)
    with pytest.raises(ValueError, match="Incomplete"):
        results.summary()
