import asyncio
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from benchmarks.report import overhead
from gateway.routing import deadline


@pytest.mark.parametrize(
    "intervals", [[1, 2], [1, -2, 3], [True, 2, 3], [500000, 600000, 500000]]
)
def test_invalid_intervals(intervals):
    with pytest.raises(ValueError):
        overhead(dict(intervals_ns=intervals, elapsed_ms=1))


def test_overhead_excludes_provider_time():
    assert overhead(dict(intervals_ns=[200000, 4200000, 800000], elapsed_ms=6)) == 1


@pytest.mark.asyncio
async def test_fixture_request_isolation(monkeypatch):
    async def post():
        await asyncio.sleep(0.001)

    async def gateway(scope, receive, send):
        for _ in range(scope["calls"]):
            await asyncio.create_task(deadline.post())
        await send({"type": "http.response.start", "headers": []})

    monkeypatch.setattr(deadline, "post", post)
    monkeypatch.setitem(sys.modules, "gateway_app", SimpleNamespace(app=gateway))
    spec = importlib.util.spec_from_file_location(
        "timing_fixture", Path("benchmarks/timed_gateway.py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    async def run(count):
        headers = {}

        async def collect(message):
            headers.update(message["headers"])

        await module.app(
            dict(type="http", path="/v1/chat/completions", calls=count), None, collect
        )
        assert module.intervals.get() is None
        return headers

    first, second, stream, retry = await asyncio.gather(*(run(i) for i in [1, 1, 0, 2]))
    assert not stream and not retry
    for headers in [first, second]:
        parts = list(map(int, headers[b"x-fixture-intervals-ns"].split(b",")))
        assert len(parts) == 3 and min(parts) > 0
