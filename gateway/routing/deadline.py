"""One monotonic deadline per provider dispatch, including connection retries."""

import asyncio
import random
import time
from contextlib import AsyncExitStack, asynccontextmanager

import httpx

from gateway.telemetry import operation as observe, trace
from gateway.metrics import calls, latency, retries

PROVIDER_SECONDS = 120.0


async def _connect(operation, deadline, provider, mode):
    started = time.monotonic()
    outcome = "error"
    try:
        with observe(
            "gateway", provider + "." + mode, kind=trace.SpanKind.CLIENT
        ) as record:
            response = await _retry(operation, deadline, provider, mode)
            status = response.status_code
            outcome = "429" if status == 429 else f"{status // 100}xx"
            record["status"] = status
            if status >= 400:
                record["outcome"] = "error"
            return response
    except (httpx.TimeoutException, TimeoutError):
        outcome = "timeout"
        raise
    except asyncio.CancelledError:
        outcome = "cancelled"
        raise
    finally:
        latency.labels(provider, mode).observe(time.monotonic() - started)
        calls.labels(provider, mode, outcome).inc()


async def _retry(operation, deadline, provider, mode):
    async with asyncio.timeout_at(deadline):
        for attempt in range(3):
            if attempt:
                retries.labels(provider, mode).inc()
            try:
                return await operation()
            except httpx.ConnectTimeout:
                # No HTTP request bytes have been sent. Never retry read/write failures.
                if attempt == 2:
                    raise
                await asyncio.sleep(random.uniform(0, 0.1 * 2**attempt))


async def post(client, url, *, provider="anthropic", **kwargs):
    deadline = asyncio.get_running_loop().time() + PROVIDER_SECONDS
    return await _connect(
        lambda: client.post(url, **kwargs), deadline, provider, "json"
    )


@asynccontextmanager
async def open_stream(client, url, *, provider="anthropic", **kwargs):
    deadline = asyncio.get_running_loop().time() + PROVIDER_SECONDS
    async with AsyncExitStack() as stack:

        def enter():
            return stack.enter_async_context(client.stream("POST", url, **kwargs))

        response = await _connect(enter, deadline, provider, "stream")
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
