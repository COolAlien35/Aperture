"""Fixture-only timing around the blocking workers and awaited Redis commands."""

import asyncio
import json
import hashlib
from contextvars import ContextVar
from time import perf_counter_ns

from redis.asyncio import Redis
from starlette.datastructures import MutableHeaders

from ledger_gateway import app as ledger_app
from gateway.auth import key_management
from gateway.budget import ledger
from gateway.middleware import admission, budget
from gateway.routing import shared

events: ContextVar[list | None] = ContextVar("request_events", default=None)
execute = Redis.execute_command
COMMANDS = {
    (
        "EVALSHA",
        hashlib.sha1(admission.SCRIPT.encode(), usedforsecurity=False).hexdigest(),
    ): "admission",
    ("EVAL", shared.SCRIPT): "breaker",
    ("EVALSHA", budget.BUDGET_SCRIPT_SHA): "preflight",
}


class WorkerTimer:
    """Replace only the three fixture modules' asyncio references."""

    def __init__(self, label):
        self.label = label

    def __getattr__(self, name):
        return getattr(asyncio, name)

    async def to_thread(self, fn, /, *args, **kwargs):
        spans = events.get()
        if spans is None:
            return await asyncio.to_thread(fn, *args, **kwargs)
        label = self.label
        if label == "budget":
            method = getattr(fn, "__func__", None)
            if method is ledger.Hold.reserve:
                label = "reserve"
            elif method is ledger.Hold.mark_dispatch:
                label = "intent"

        def run():
            started = perf_counter_ns()
            value = fn(*args, **kwargs)
            return value, started, perf_counter_ns()

        submitted = perf_counter_ns()
        result, started, finished = await asyncio.to_thread(run)
        resumed = perf_counter_ns()
        spans.append(
            [label, started - submitted, finished - started, resumed - finished]
        )
        return result


async def timed_command(self, *args, **kwargs):
    spans = events.get()
    if spans is None:
        return await execute(self, *args, **kwargs)
    start = perf_counter_ns()
    try:
        return await execute(self, *args, **kwargs)
    finally:
        elapsed = perf_counter_ns() - start
        label = (
            COMMANDS.get(args[:2], "other")
            if all(isinstance(v, str) for v in args[:2])
            else "other"
        )
        spans.append([label, elapsed])


key_management.asyncio = WorkerTimer("auth")
budget.asyncio = WorkerTimer("budget")
ledger.asyncio = WorkerTimer("settle")
Redis.execute_command = timed_command


async def app(scope, receive, send):
    if scope["type"] != "http" or scope["path"] != "/v1/chat/completions":
        return await ledger_app(scope, receive, send)

    spans = []
    token = events.set(spans)

    async def emit(message):
        if message["type"] == "http.response.start":
            headers = MutableHeaders(scope=message)
            if "x-fixture-ledger-ns" in headers:
                headers["X-Fixture-Request-Ns"] = json.dumps(
                    spans, separators=(",", ":")
                )
        await send(message)

    try:
        await ledger_app(scope, receive, emit)
    finally:
        events.reset(token)
