import asyncio
from itertools import permutations
import runpy
import sys
from types import SimpleNamespace
import pytest
from benchmarks.switch_comparison import INTERVALS, WIDTHS, plan, rate


def test_balanced_switches():
    for width in WIDTHS:
        orders = [
            tuple(m for t, w, m in plan() if t == trial and w == width)
            for trial in range(1, 7)
        ]
        assert orders == list(permutations(INTERVALS))
    samples = [dict(start_ms=10, elapsed_ms=10), dict(start_ms=15, elapsed_ms=15)]
    assert rate(samples) == 100
    samples[1]["start_ms"] = 20
    with pytest.raises(ValueError, match="overlap"):
        rate(samples)


def test_process_setting_is_guarded_and_restored(monkeypatch):
    baseline = sys.getswitchinterval()

    async def upstream(scope, receive, send):
        assert sys.getswitchinterval() == 0.001
        await receive()
        await send(dict(type="http.response.start", status=200, headers=[]))

    monkeypatch.setitem(sys.modules, "request_gateway", SimpleNamespace(app=upstream))
    app = runpy.run_path("benchmarks/switch_gateway.py")["app"]

    async def main():
        gate = asyncio.Event()

        async def request(mode):
            replies = []

            async def send(msg):
                replies.append(msg)

            await app(
                dict(
                    type="http",
                    path="/v1/chat/completions",
                    headers=[(b"x-fixture-switch", mode)],
                ),
                gate.wait,
                send,
            )
            return replies[0]

        a, b = [asyncio.create_task(request(b"1ms")) for _ in range(2)]
        await asyncio.sleep(0)
        assert (await request(b"2ms"))["status"] == 409
        assert (await request(b"invalid"))["status"] == 400
        a.cancel()
        with pytest.raises(asyncio.CancelledError):
            await a
        assert sys.getswitchinterval() == 0.001
        gate.set()
        assert dict((await b)["headers"])[b"x-fixture-switch-us"] == b"1000"
        assert sys.getswitchinterval() == baseline

    try:
        asyncio.run(main())
    finally:
        sys.setswitchinterval(baseline)
