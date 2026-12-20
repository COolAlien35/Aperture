"""Measure urllib3 inside ledger operations only in the isolated HTTP fixture."""

import json
from contextvars import ContextVar
from functools import wraps
from time import perf_counter_ns
from starlette.datastructures import MutableHeaders
from urllib3.connectionpool import HTTPConnectionPool
from request_gateway import app as upstream
from gateway.budget.ledger import Hold

events = ContextVar("transport_events", default=None)
operation = ContextVar("ledger_operation", default=None)


def label(fn, name):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        token = operation.set(name)
        try:
            return fn(*args, **kwargs)
        finally:
            operation.reset(token)

    return wrapped


def measure(fn):
    @wraps(fn)
    def wrapped(pool, *args, **kwargs):
        spans = events.get()
        name = operation.get()
        if spans is None or name is None or pool.host != "dynamo":
            return fn(pool, *args, **kwargs)
        start = perf_counter_ns()
        try:
            return fn(pool, *args, **kwargs)
        finally:
            spans.append([name, fn.__name__, perf_counter_ns() - start])

    return wrapped


for method in (
    "check_outbox_age",
    "reserve",
    "mark_dispatch",
    "settle",
    "commit_settlement",
):
    setattr(Hold, method, label(getattr(Hold, method), method))
for method in ("_get_conn", "_make_request"):
    setattr(HTTPConnectionPool, method, measure(getattr(HTTPConnectionPool, method)))


async def app(scope, receive, send):
    if scope["type"] != "http" or scope["path"] != "/v1/chat/completions":
        return await upstream(scope, receive, send)
    spans = []
    token = events.set(spans)

    async def emit(message):
        if message["type"] == "http.response.start":
            MutableHeaders(scope=message)["X-Fixture-Transport-Ns"] = json.dumps(
                spans, separators=(",", ":")
            )
        await send(message)

    try:
        await upstream(scope, receive, emit)
    finally:
        events.reset(token)
