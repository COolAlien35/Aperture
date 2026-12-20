import asyncio
import sys
from types import SimpleNamespace
from itertools import permutations
from collections import Counter
import runpy

from benchmarks.tenant_comparison import plan, POOLS, WIDTHS, tenants


def test_balanced_pools():
    schedule = list(plan(True))
    assert sum(width for _, width, _ in schedule) == 294
    for width in WIDTHS:
        rounds = [
            tuple(m for t, w, m in schedule if t == trial and w == width)
            for trial in range(1, 7)
        ]
        assert Counter(rounds) == Counter(permutations(POOLS))
    assert len({team for spec in schedule for team in tenants(*spec)}) == 42


def test_pool_context(monkeypatch):
    async def upstream(scope, receive, send):
        active = module["selected"]
        assert await fixture.asyncio.to_thread(active.get) is active.get()
        if active.get():
            assert active.get() is module["pools"][scope["name"]]
        await send({"type": "http.response.start"})

    fixture = SimpleNamespace(app=upstream)
    monkeypatch.setitem(sys.modules, "request_gateway", fixture)
    module = runpy.run_path("benchmarks/pool_gateway.py")

    async def request(name):
        async def send(message):
            headers = dict(message.get("headers", []))
            if name in POOLS:
                assert headers[b"x-fixture-pool"] == name.encode()
                assert (
                    int(headers[b"x-fixture-workers"])
                    == module["pools"][name]._max_workers
                )
            else:
                assert not headers

        await module["app"](
            dict(
                type="http",
                path="/v1/chat/completions",
                headers=[(b"x-fixture-pool", name.encode())],
                name=name,
            ),
            None,
            send,
        )
        assert module["selected"].get() is None

    async def main():
        await asyncio.gather(*(request(name) for name in (*POOLS, "999")))

    try:
        asyncio.run(main())
    finally:
        for pool in module["pools"].values():
            pool.shutdown()
