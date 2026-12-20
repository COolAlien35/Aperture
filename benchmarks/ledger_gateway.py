"""Hosted fixture only. Track blocking ledger calls inside each JSON request."""

from contextvars import ContextVar
from functools import wraps
from time import perf_counter_ns

from starlette.datastructures import MutableHeaders

from timed_gateway import app as timed_app
from gateway.budget.ledger import Hold

# asyncio.to_thread copies the context and shares this request's list.
calls: ContextVar[list | None] = ContextVar("ledger_calls", default=None)


def measure(method, name):
    @wraps(method)
    def record(*args, **kwargs):
        spans = calls.get()
        if spans is None:
            return method(*args, **kwargs)
        start = perf_counter_ns()
        try:
            return method(*args, **kwargs)
        finally:
            spans.append((name, perf_counter_ns() - start))

    return record


for method in (
    "check_outbox_age",
    "reserve",
    "mark_dispatch",
    "commit_settlement",
    "settle",
):
    setattr(Hold, method, measure(getattr(Hold, method), method))


async def app(scope, receive, send):
    if scope["type"] != "http" or scope["path"] != "/v1/chat/completions":
        return await timed_app(scope, receive, send)

    spans = []
    token = calls.set(spans)

    async def emit(message):
        if message["type"] == "http.response.start" and len(spans) == 5:
            headers = MutableHeaders(scope=message)
            if "x-fixture-intervals-ns" in headers:
                headers["X-Fixture-Ledger-Ns"] = ",".join(
                    f"{name}={ns}" for name, ns in spans
                )
        await send(message)

    try:
        await timed_app(scope, receive, emit)
    finally:
        calls.reset(token)
