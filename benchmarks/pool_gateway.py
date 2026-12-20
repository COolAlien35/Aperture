"""Dedicated pools for the mock request timing overlay only."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar, copy_context
from functools import partial

import request_gateway

pools = {
    name: ThreadPoolExecutor(max_workers=size)
    for name, size in (("default", None), ("2", 2), ("12", 12))
}
selected = ContextVar("selected", default=None)


class FixtureAsyncio:
    def __getattr__(self, name):
        return getattr(asyncio, name)

    async def to_thread(self, fn, /, *args, **kwargs):
        pool = selected.get()
        if pool is None:
            return await asyncio.to_thread(fn, *args, **kwargs)
        return await asyncio.get_running_loop().run_in_executor(
            pool, copy_context().run, partial(fn, *args, **kwargs)
        )


request_gateway.asyncio = FixtureAsyncio()


async def app(scope, receive, send):
    if scope["type"] == "lifespan":
        try:
            return await request_gateway.app(scope, receive, send)
        finally:
            for pool in pools.values():
                pool.shutdown()
    if scope["type"] != "http" or scope["path"] != "/v1/chat/completions":
        return await request_gateway.app(scope, receive, send)
    name = dict(scope["headers"]).get(b"x-fixture-pool", b"").decode("ascii", "replace")
    if name not in pools:
        return await request_gateway.app(scope, receive, send)
    pool = pools[name]
    token = selected.set(pool)

    async def emit(message):
        if message["type"] == "http.response.start":
            message["headers"] = [
                *message.get("headers", []),
                (b"x-fixture-pool", name.encode()),
                (b"x-fixture-workers", str(pool._max_workers).encode()),
            ]
        await send(message)

    try:
        await request_gateway.app(scope, receive, emit)
    finally:
        selected.reset(token)
