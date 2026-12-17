"""Official SDK tests through the HTTP gateway, durable ledger and shared circuit."""

from datetime import datetime, timezone
import json
from types import SimpleNamespace

import httpx
from openai import AsyncOpenAI, BadRequestError, InternalServerError, PermissionDeniedError, RateLimitError
import pytest
import pytest_asyncio
from redis.asyncio import Redis

from gateway.auth.key_management import generate_virtual_key, lookup_id
from gateway.budget.ledger import encode
from gateway.main import app
from gateway.middleware.admission import AdmissionLimits, ChatAdmission
from gateway.middleware.budget import BUDGET_SCRIPT_SHA
from gateway.routing import circuit_breaker, deadline, limits
from scripts.verify_ledger import read_rows
from tests.test_ledger import ledger


MODEL = "gpt-4o"
ANTHROPIC = "claude-sonnet-4-6"
MESSAGES = [
    {"role": "system", "content": "Behavior"},
    {"role": "developer", "content": "Format"},
    {"role": "user", "content": [{"type": "text", "text": "Fixture"}]},
]


class WireStream(httpx.AsyncByteStream):
    def __init__(self, frames, done):
        self.frames = frames
        self.done = done

    async def __aiter__(self):
        for frame in self.frames:
            data = b"data: " + json.dumps(frame).encode() + b"\n\n"
            yield data[:11]
            yield data[11:]
        if self.done:
            yield b"data: [DONE]\n\n"


def chunk(choices, **fields):
    return dict(id="chatcmpl-fixture", object="chat.completion.chunk", created=1,
                model=MODEL, choices=choices, **fields)


@pytest_asyncio.fixture
async def contract(ledger, socket_path, monkeypatch):
    client, hold = ledger
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    budget = hold.key("BUDGET#" + month)
    table = "ledger"
    client.put_item(TableName=table, Item=encode({**budget, "available_nano": 6000}))
    keys = {}
    for role in ("Admin", "Developer"):
        token = generate_virtual_key()
        keys[role] = token
        client.put_item(TableName=table, Item=encode({
            "PK": "KEY#" + lookup_id(token), "SK": "METADATA", "team_id": hold.team,
            "status": "active", "role": role,
        }))
    monkeypatch.setenv("DYNAMODB_TABLE", table)
    monkeypatch.setenv("APERTURE_PRICES", json.dumps({
        "anthropic": {ANTHROPIC: hold.price.model_dump()},
        "openai": {MODEL: dict(version="fallback", input_nano=3, output_nano=2, max_input_tokens=100)},
    }))
    monkeypatch.setattr(circuit_breaker, "OPENAI_API_KEY", "sdk-contract-test")
    upstream = SimpleNamespace(calls=[], status=200, done=True)

    async def provider(request):
        body = json.loads(request.content)
        route = "anthropic" if request.url.host == "api.anthropic.com" else "openai"
        assert request.url.host in {"api.anthropic.com", "api.openai.com"}
        upstream.calls.append((route, body))
        if upstream.status == 400:
            return httpx.Response(400, json={"error": {"type": "invalid_request_error", "message": "Invalid fixture"}})
        if upstream.status == 429:
            return httpx.Response(
                429, json={"error": {"type": "rate_limit_error", "message": "Throttled"}},
                headers={"Retry-After": "45"},
            )
        if route == "anthropic":
            usage = {"input_tokens": 10, "output_tokens": 3}
            if not body["stream"]:
                return httpx.Response(200, json={
                    "content": [{"type": "text", "text": "fixture"}], "stop_reason": "max_tokens", "usage": usage,
                })
            frames = [
                {"type": "message_start", "message": {"usage": {"input_tokens": 10}}},
                {"type": "content_block_delta", "delta": {"text": "fixture"}},
                {"type": "message_delta", "delta": {"stop_reason": "max_tokens"}, "usage": {"output_tokens": 3}},
                {"type": "message_stop"},
            ]
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=WireStream(frames, False))
        usage = {"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13}
        if not body.get("stream"):
            return httpx.Response(200, json=dict(
                id="chatcmpl-fixture", object="chat.completion", created=1, model=MODEL, usage=usage,
                choices=[{"index": 0, "message": {"role": "assistant", "content": "fixture"}, "finish_reason": "length"}],
            ))
        frames = [
            chunk([{"index": 0, "delta": {"role": "assistant"}, "finish_reason": None}]),
            chunk([{"index": 0, "delta": {"content": "fixture"}, "finish_reason": None}]),
            chunk([{"index": 0, "delta": {}, "finish_reason": "length"}]),
            chunk([], usage=usage),
        ]
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=WireStream(frames, upstream.done))

    monkeypatch.setattr(limits, "provider_client", lambda timeout: httpx.AsyncClient(
        transport=httpx.MockTransport(provider), event_hooks={"response": [limits.limit_response]},
    ))

    async with Redis(unix_socket_path=socket_path, decode_responses=True) as redis:
        for name, value in dict(
            redis=redis, dynamo=client, budget_script_sha=BUDGET_SCRIPT_SHA,
            chat_admission=ChatAdmission(redis, AdmissionLimits()),
        ).items():
            monkeypatch.setattr(app.state, name, value, raising=False)
        await redis.set("budget:limit:" + hold.team, "1")
        http = httpx.AsyncClient(transport=httpx.ASGITransport(app=app))
        async with AsyncOpenAI(api_key=keys["Admin"], base_url="http://aperture.test/v1",
                               max_retries=0, http_client=http) as sdk:
            def attempts():
                import boto3
                records = read_rows(boto3.resource("dynamodb", region_name="us-east-1").Table(table), hold.team)
                return [row for row in records if row["SK"].startswith("ATTEMPT#")]

            yield SimpleNamespace(sdk=sdk, redis=redis, upstream=upstream, attempts=attempts, keys=keys)


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["anthropic", "openai"])
@pytest.mark.parametrize("stream", [False, True])
async def test_sdk_provider_wire_contract(contract, provider, stream):
    if provider == "openai":
        await contract.redis.hset(f"breaker:anthropic:{ANTHROPIC}", "until_ms", 10**15)
    response = await contract.sdk.chat.completions.create(
        model=MODEL, messages=MESSAGES, stream=stream, max_completion_tokens=10,
    )
    if stream:
        async with response:
            frames = [frame async for frame in response]
        choices = [c for frame in frames for c in frame.choices]
        assert choices[0].delta.role == "assistant"
        assert "".join(choice.delta.content or "" for choice in choices) == "fixture"
        assert [c.finish_reason for c in choices if c.finish_reason] == ["length"]
        assert [frame.model for frame in frames] == [MODEL] * len(frames)
        usage, = [frame.usage for frame in frames if frame.usage]
    else:
        assert response.model == MODEL and response._request_id
        assert response.choices[0].message.content == "fixture"
        assert response.choices[0].finish_reason == "length"
        usage = response.usage
    assert (usage.prompt_tokens, usage.completion_tokens, usage.total_tokens) == (10, 3, 13)
    (route, body), = contract.upstream.calls
    assert route == provider
    if route == "anthropic":
        assert body["model"] == ANTHROPIC and body["max_tokens"] == 10
        assert body["system"] == "Behavior\n\nFormat"
        assert body["messages"] == [{"role": "user", "content": "Fixture"}]
    else:
        assert body["model"] == MODEL and body["messages"] == MESSAGES and body["max_completion_tokens"] == 10
        if stream:
            assert body["stream_options"] == {"include_usage": True}
    attempt, = contract.attempts()
    assert attempt["attempt"] != attempt["request_id"]
    assert attempt["provider"] == provider and attempt["model"] == body["model"]
    assert attempt["cost_nano"] == (41 if provider == "anthropic" else 36)


@pytest.mark.asyncio
async def test_sdk_reaches_fallback_only_on_later_authorized_requests(contract):
    sdk = contract.sdk
    policy = dict(model=MODEL, messages=MESSAGES, max_completion_tokens=10)
    with pytest.raises(BadRequestError):
        await sdk.chat.completions.create(**policy, response_format={"type": "json_object"})
    assert not contract.attempts() and not contract.upstream.calls

    contract.upstream.status = 400
    for _ in range(3):
        with pytest.raises(BadRequestError):
            await sdk.chat.completions.create(**policy)
    key = f"breaker:anthropic:{ANTHROPIC}"
    assert not await contract.redis.hget(key, "failures")
    contract.upstream.status = 429
    with pytest.raises(RateLimitError) as throttled:
        await sdk.chat.completions.create(**policy)
    assert throttled.value.response.headers["Retry-After"] == "45"
    clock, _ = await contract.redis.time()
    until = int(await contract.redis.hget(key, "until_ms"))
    assert 44000 <= until - clock * 1000 <= 46000
    assert [route for route, _ in contract.upstream.calls] == ["anthropic"] * 4

    developer = sdk.with_options(api_key=contract.keys["Developer"])
    with pytest.raises(PermissionDeniedError):
        await developer.chat.completions.create(**policy)
    assert len(contract.attempts()) == 4 and len(contract.upstream.calls) == 4
    contract.upstream.status = 200
    contract.upstream.done = False
    async with await sdk.chat.completions.create(**policy, stream=True) as response:
        frames = [frame async for frame in response]
    assert frames[-1].choices[0].finish_reason == "error"
    assert all(frame.usage is None for frame in frames)
    fallback, = [attempt for attempt in contract.attempts() if attempt["provider"] == "openai"]
    assert fallback["held_nano"] == 320 and fallback["provider_outcome"] == "unknown"
    assert fallback["state"] == "held"

    await contract.redis.hset(f"breaker:openai:{MODEL}", "until_ms", 10**15)
    with pytest.raises(InternalServerError):
        await sdk.chat.completions.create(**policy)
    assert len(contract.attempts()) == 5 and len(contract.upstream.calls) == 5


@pytest.mark.asyncio
async def test_connection_retry_backoff_cannot_outlive_dispatch_deadline(monkeypatch):
    from unittest.mock import AsyncMock

    client = SimpleNamespace(post=AsyncMock(side_effect=httpx.ConnectTimeout("fixture")))
    monkeypatch.setattr(deadline, "PROVIDER_SECONDS", 0.02)
    delays = []

    def jitter(low, high):
        delays.append((low, high))
        return high

    monkeypatch.setattr(deadline.random, "uniform", jitter)
    with pytest.raises(TimeoutError):
        await deadline.post(client, "https://provider.fixture")
    client.post.assert_awaited_once()
    assert delays == [(0, 0.1)]
