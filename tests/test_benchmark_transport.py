import pytest
from benchmarks.transport import parts, OPERATIONS, METHODS


@pytest.mark.parametrize("fault", ["missing", "negative", "outside", "order", None])
def test_nested_transport(fault):
    spans = [[op, m, 10] for op in OPERATIONS for m in METHODS]
    sample = dict(
        transport_ns=spans,
        ledger_ns=list(
            zip(
                (
                    "check_outbox_age",
                    "reserve",
                    "mark_dispatch",
                    "commit_settlement",
                    "settle",
                ),
                (100, 200, 100, 100, 200),
            )
        ),
        intervals_ns=[400, 10, 300],
    )
    if fault == "missing":
        spans.pop()
    elif fault == "negative":
        spans[0][2] = -1
    elif fault == "outside":
        spans[2][2] = 91
    elif fault == "order":
        spans.reverse()
    else:
        assert parts(sample) == pytest.approx(
            dict(checkout=0.00005, http=0.00005, other=0.0004)
        )
        return
    with pytest.raises(ValueError):
        parts(sample)


def test_fixture_wrappers_preserve_ledger_labels(monkeypatch):
    import runpy
    import sys
    from types import SimpleNamespace
    from urllib3.connectionpool import HTTPConnectionPool

    def injected_fault_wrapper():
        return overlay["operation"].get()

    hold = SimpleNamespace(**{name: injected_fault_wrapper for name in OPERATIONS})
    monkeypatch.setitem(sys.modules, "request_gateway", SimpleNamespace(app=None))
    monkeypatch.setitem(
        sys.modules, "gateway.budget.ledger", SimpleNamespace(Hold=hold)
    )
    for method in METHODS:
        monkeypatch.setattr(
            HTTPConnectionPool, method, getattr(HTTPConnectionPool, method)
        )
    overlay = runpy.run_path("benchmarks/transport_gateway.py")
    for name in OPERATIONS:
        assert getattr(hold, name)() == name
        assert overlay["operation"].get() is None
