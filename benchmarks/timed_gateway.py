"""Benchmark-only ASGI wrapper, mounted over the isolated fixture gateway."""

from contextvars import ContextVar
from time import perf_counter_ns

from starlette.datastructures import MutableHeaders

from gateway_app import app as gateway
from gateway.routing import deadline

intervals: ContextVar[list | None] = ContextVar("json_intervals", default=None)
post = deadline.post


async def timed_post(*args, **kwargs):
    spans = intervals.get()
    start = perf_counter_ns()
    try:
        return await post(*args, **kwargs)
    finally:
        if spans is not None:
            spans.append((start, perf_counter_ns()))


deadline.post = timed_post


async def app(scope, receive, send):
    if scope["type"] != "http" or scope["path"] != "/v1/chat/completions":
        return await gateway(scope, receive, send)

    # Child tasks inherit the list reference, but concurrent requests never share it.
    spans = []
    token = intervals.set(spans)
    started = perf_counter_ns()

    async def measure(message):
        if message["type"] == "http.response.start" and len(spans) == 1:
            finished = perf_counter_ns()
            before, after = spans[0]
            parts = (before - started, after - before, finished - after)
            MutableHeaders(scope=message)["X-Fixture-Intervals-Ns"] = ",".join(
                map(str, parts)
            )
        await send(message)

    try:
        await gateway(scope, receive, measure)
    finally:
        intervals.reset(token)
