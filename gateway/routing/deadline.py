"""One monotonic deadline per provider dispatch, including connection retries."""
import asyncio
import random
from contextlib import AsyncExitStack, asynccontextmanager

import httpx

PROVIDER_SECONDS = 120.0


async def _connect(operation, deadline):
    async with asyncio.timeout_at(deadline):
        for attempt in range(3):
            try:
                return await operation()
            except httpx.ConnectTimeout:
                # No HTTP request bytes have been sent. Never retry read/write failures.
                if attempt == 2:
                    raise
                await asyncio.sleep(random.uniform(0, 0.1 * 2**attempt))


async def post(client, url, **kwargs):
    deadline = asyncio.get_running_loop().time() + PROVIDER_SECONDS
    return await _connect(lambda: client.post(url, **kwargs), deadline)


@asynccontextmanager
async def open_stream(client, url, **kwargs):
    deadline = asyncio.get_running_loop().time() + PROVIDER_SECONDS
    async with AsyncExitStack() as stack:
        def enter():
            return stack.enter_async_context(client.stream("POST", url, **kwargs))

        response = await _connect(enter, deadline)
        yield response, deadline


async def lines(response, deadline):
    iterator = aiter(response.aiter_lines())
    while True:
        if asyncio.get_running_loop().time() >= deadline:
            raise TimeoutError
        try:
            async with asyncio.timeout_at(deadline):
                line = await anext(iterator)
        except StopAsyncIteration:
            return
        yield line
