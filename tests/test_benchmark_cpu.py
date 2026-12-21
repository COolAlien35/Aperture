import pytest
from benchmarks.reservation_cpu import extract
from benchmarks.transport import METHODS, OPERATIONS


def sample(setup, request, headers):
    spans = [[op, m, 100] for op in OPERATIONS for m in METHODS]
    spans[3:3] = ([["reserve", "connect", 10, setup]] if setup is not None else []) + [
        ["reserve", "request", 30, request],
        ["reserve", "getresponse", 50, headers],
    ]
    return {"transport_ns": spans}


@pytest.mark.parametrize("setup", [None, 4])
def test_exclusive_cpu(setup):
    row = sample(setup, 15, 7)
    assert extract(row) == dict(send=(20, 11) if setup else (30, 15), headers=(50, 7))
    assert all(len(span) == 3 for span in row["transport_ns"])


@pytest.mark.parametrize(
    "args",
    [(None, 0, 7), (4, 3, 7), (1, 25, 7), (None, 15, 51), (None, True, 7), (11, 15, 7)],
)
def test_impossible_cpu(args):
    with pytest.raises(ValueError):
        extract(sample(*args))
