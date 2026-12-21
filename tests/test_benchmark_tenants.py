import json
from pathlib import Path

import pytest

from benchmarks.tenant_comparison import MODES, WIDTHS, plan, tenants, verify


def test_equal_capacity_and_counterbalanced_order():
    bursts = list(plan())
    assert len(bursts) == 28
    for width in WIDTHS:
        order = [mode for trial, n, mode in bursts if trial and n == width]
        assert order == [*MODES, *reversed(MODES)] * 3
        for mode in MODES:
            allocations = tenants(1, width, mode)
            assert sum(allocations.values()) == width
            assert len(allocations) == (1 if mode == "shared" else width)


@pytest.mark.parametrize(
    "problem", ["revision", "layout", "overlap", "dropped", "timing"]
)
def test_invalid_matched_burst(problem):
    path = Path("docs/evidence/p16/bea1a33/matrix/samples.jsonl")
    source = next(
        json.loads(line)
        for line in path.read_text().splitlines()
        if json.loads(line).get("case") == "clients4"
    )
    samples = sorted(source["samples"], key=lambda s: s["index"])[:4]
    for sample in samples:
        sample["start_ms"] = 0
    row = dict(
        trial=0, width=4, mode="independent", peak=4, dispatches=4, samples=samples
    )
    data = dict(revision="a" * 40, bursts=[row])
    if problem == "revision":
        data["revision"] = "b" * 40
    elif problem == "layout":
        row["mode"] = "shared"
    elif problem == "overlap":
        samples[-1]["start_ms"] = samples[0]["elapsed_ms"]
    elif problem == "dropped":
        row["dispatches"] -= 1
    else:
        samples[0]["request_ns"] = []
    with pytest.raises(
        ValueError,
        match="wrong revision|unmatched burst|did not overlap|incomplete burst|missing request",
    ):
        verify(data, "a" * 40)
