"""Test-only Uvicorn entry point. The production image has no endpoint override."""

import asyncio
import os
from contextvars import ContextVar
from socket import gethostname
from datetime import datetime, timezone

from botocore.exceptions import ClientError, ReadTimeoutError
from fastapi import Request
from starlette.datastructures import Headers, MutableHeaders

from gateway.budget.ledger import Hold
from gateway import main as gateway
from gateway.main import app
from gateway.middleware import budget
from gateway.routing import circuit_breaker, deadline, limits, streaming

streaming.ANTHROPIC_API_URL = "http://mock:8080/v1/messages"
circuit_breaker.OPENAI_API_URL = "http://mock:8080/v1/chat/completions"
reserve = Hold.reserve
mark_dispatch = Hold.mark_dispatch
check_budget = gateway.budget_check_middleware
provider_client = limits.provider_client
throttled_teams = set()
attempt_id: ContextVar[str | None] = ContextVar("fixture_attempt_id", default=None)


async def admit_for_journal(request):
    request = await check_budget(request)
    attempt_id.set(request.state.budget_hold.attempt)
    return request


def client_for_journal(timeout):
    client = provider_client(timeout)

    async def add_attempt_id(request):
        identity = attempt_id.get()
        if identity and request.url.host == "mock":
            request.headers["X-Integration-Attempt-ID"] = identity

    client.event_hooks["request"].append(add_attempt_id)
    return client


gateway.budget_check_middleware = admit_for_journal
limits.provider_client = client_for_journal


def reserve_with_fixture_fault(hold, client, table, key_limit=None):
    # Only the disposable test entry point injects failures. The timeout
    # case commits a real hold before simulating a lost acknowledgement.
    if hold.team == "reservation-conflict":
        raise ClientError(
            {
                "Error": {"Code": "TransactionCanceledException"},
                "CancellationReasons": [{"Code": "TransactionConflict"}],
            },
            "TransactWriteItems",
        )
    if hold.team == "reservation-throttled" and hold.team not in throttled_teams:
        throttled_teams.add(hold.team)
        raise ClientError(
            {"Error": {"Code": "ProvisionedThroughputExceededException"}},
            "TransactWriteItems",
        )
    reserve(hold, client, table, key_limit)
    if hold.team == "reservation-lost-ack":
        raise ReadTimeoutError(endpoint_url="http://dynamo:8000")


Hold.reserve = reserve_with_fixture_fault


def mark_dispatch_with_fixture_fault(hold, client, table):
    mark_dispatch(hold, client, table)
    if hold.team == "dispatch-intent-lost-ack":
        raise ReadTimeoutError(endpoint_url="http://dynamo:8000")


Hold.mark_dispatch = mark_dispatch_with_fixture_fault


class FixtureClock(datetime):
    instant = None

    @classmethod
    def now(cls, tz=None):
        if cls.instant is None:
            return super().now(tz)
        return cls.instant.astimezone(tz)


@app.put("/integration-clock")
async def advance_clock(instant: datetime | None = None):
    FixtureClock.instant = instant.astimezone(timezone.utc) if instant else None
    budget.datetime = FixtureClock


@app.get("/integration-request")
async def integration_request(request: Request):
    return {"scheme": request.url.scheme, "client": request.client.host}


class FixtureTransport:
    def __init__(self, app, stream_faults):
        self.app = app
        self.stream_faults = stream_faults

    async def __call__(self, scope, receive, send):
        stall = (
            self.stream_faults
            and scope["type"] == "http"
            and Headers(scope=scope).get("x-integration-stall-send") == "yes"
        )

        async def instrument(message):
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["X-Integration-Replica"] = gethostname()
            if stall and b'"content":' in message.get("body", b""):
                # A transport that stops accepting downstream bytes on the first text frame.
                await asyncio.Event().wait()
            await send(message)

        token = attempt_id.set(None)
        try:
            await self.app(scope, receive, instrument)
        finally:
            attempt_id.reset(token)


stream_faults = os.getenv("APERTURE_FIXTURE_STREAM_FAULTS") == "1"
if stream_faults:
    deadline.PROVIDER_SECONDS = 6.0
    limits.SEND_SECONDS = 0.5
    circuit_breaker.OPENAI_API_URL = "http://mock:8080/fallback"
app.add_middleware(FixtureTransport, stream_faults=stream_faults)


__all__ = ["app"]
