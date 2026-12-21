import pytest
from benchmarks.reservation import split
from benchmarks.transport import METHODS, OPERATIONS


def sample(extra):
    spans = [[op, m, 100] for op in OPERATIONS for m in METHODS]
    spans[3:3] = [["reserve", name, ns] for name, ns in extra]
    return {"transport_ns": spans}


@pytest.mark.parametrize("setup", [0, 12])
def test_connect_is_nested(setup):
    row = sample(
        ([("connect", setup)] if setup else []) + [("request", 20), ("getresponse", 70)]
    )
    assert split(row) == dict(connect=setup, send=20 - setup, headers=70, other=10)
    assert row == sample([])


@pytest.mark.parametrize(
    "extra",
    [
        [],
        [("request", 1)],
        [("getresponse", 3), ("request", 4)],
        [("request", 40), ("getresponse", 61)],
        [("connect", 21), ("request", 20), ("getresponse", 50)],
        [("request", True), ("getresponse", 2)],
    ],
)
def test_reject_invalid_timings(extra):
    with pytest.raises(ValueError):
        split(sample(extra))
