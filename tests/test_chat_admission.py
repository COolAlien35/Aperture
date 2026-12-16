import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from redis.asyncio import Redis
from redis.exceptions import ConnectionError
from starlette.requests import Request

from gateway.main import RequestMetadata, app
from gateway.middleware import admission
from gateway.middleware.admission import (
    AdmissionDenied,
    AdmissionLimits,
    ChatAdmission,
    read_chat_body,
)


def request(id_, team="team", key="key"):
    return SimpleNamespace(
        state=SimpleNamespace(request_id=id_, team_id=team, key_id=key)
    )


async def release(req):
    manager, keys, request_id = req.state.chat_lease
    await manager.release(keys, request_id)


@pytest.mark.asyncio
async def test_rate_capacity_and_key_scope_are_atomic(socket_path):
    limits = AdmissionLimits(key_rate=2, tenant_rate=3)
    async with (
        Redis(unix_socket_path=socket_path) as left,
        Redis(unix_socket_path=socket_path) as right,
    ):
        workers = [ChatAdmission(store, limits) for store in (left, right)]
        same_key = [request(str(i)) for i in range(6)]
        results = await asyncio.gather(
            *(workers[i % 2].acquire(req) for i, req in enumerate(same_key)),
            return_exceptions=True,
        )
        assert results.count(None) == 2
        for req, error in zip(same_key, results):
            if error is None:
                await release(req)
            else:
                assert (error.status, error.code) == (429, "rate_limit_exceeded")
                assert 0 < error.retry_after <= 60
        other_key = request("other", key="other")
        await workers[1].acquire(other_key)
        with pytest.raises(AdmissionDenied, match="rate exceeded"):
            await workers[0].acquire(request("tenant-blocked", key="third"))
        await workers[0].acquire(request("other-tenant", team="isolated"))


@pytest.mark.asyncio
async def test_cancelled_stream_releases_shared_lease(socket_path):
    async with Redis(unix_socket_path=socket_path) as store:
        manager = ChatAdmission(store, AdmissionLimits(tenant_active=1, key_active=1))
        started = asyncio.Event()
        gateway = RequestMetadata(lambda scope, receive, send: stream(scope))

        async def stream(scope):
            req = SimpleNamespace(
                state=SimpleNamespace(**scope["state"], team_id="team", key_id="key")
            )
            await manager.acquire(req)
            scope["state"]["chat_lease"] = req.state.chat_lease
            started.set()
            await asyncio.Event().wait()

        scope = dict(type="http", method="POST", path="/v1/chat/completions")
        running = asyncio.create_task(gateway(scope, None, None))
        await asyncio.wait_for(started.wait(), 2)
        rejected = request("different-key", key="other")
        with pytest.raises(AdmissionDenied) as error:
            await manager.acquire(rejected)
        assert error.value.code == "concurrency_limit_exceeded"
        running.cancel()
        with pytest.raises(asyncio.CancelledError):
            await running
        await manager.acquire(rejected)
        await release(rejected)


@pytest.mark.asyncio
async def test_expired_lease_and_late_release(socket_path, monkeypatch):
    monkeypatch.setattr(admission, "LEASE_MS", 30)
    async with Redis(unix_socket_path=socket_path) as store:
        manager = ChatAdmission(store, AdmissionLimits(key_active=1))
        await manager.acquire(old := request("old"))
        await asyncio.sleep(0.06)
        monkeypatch.setattr(admission, "LEASE_MS", 180_000)
        await manager.acquire(new := request("new"))
        await release(old)
        with pytest.raises(AdmissionDenied) as error:
            await manager.acquire(request("third"))
        assert error.value.code == "concurrency_limit_exceeded"
        await release(new)


@pytest.mark.asyncio
async def test_redis_failure_is_fail_closed():
    store = SimpleNamespace(
        register_script=lambda _: AsyncMock(side_effect=ConnectionError())
    )
    with pytest.raises(AdmissionDenied) as error:
        await ChatAdmission(store, AdmissionLimits()).acquire(request("fail"))
    assert error.value.status == 503


@pytest.mark.asyncio
async def test_body_limit_with_chunked_and_exact_length(monkeypatch):
    async def identify(req):
        req.state.role = "Admin"
        return req

    body = json.dumps(
        {"model": "gpt-4o", "messages": [{"role": "user", "content": "test"}]}
    ).encode()
    monkeypatch.setattr("gateway.main.auth_middleware", identify)
    mocked_admit = AsyncMock(side_effect=admission.unavailable())
    reserve = AsyncMock()
    monkeypatch.setattr("gateway.main.admit_chat", mocked_admit)
    monkeypatch.setattr("gateway.main.budget_check_middleware", reserve)
    monkeypatch.setattr(
        app.state, "chat_limits", AdmissionLimits(body_bytes=len(body)), raising=False
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://gateway"
    ) as api:
        path = "/v1/chat/completions"
        response = await api.post(path, content=body + b" ")
        assert response.status_code == 413

        async def chunks():
            yield body
            yield b" "

        response = await api.post(path, content=chunks())
        assert response.status_code == 413
        assert response.json()["error"]["code"] == "request_too_large"
        mocked_admit.assert_not_awaited()
        response = await api.post(path, content=body)
        assert response.status_code == 503
        mocked_admit.assert_awaited_once()
        reserve.assert_not_awaited()


@pytest.mark.asyncio
async def test_body_deadline_and_disconnection(monkeypatch):
    monkeypatch.setattr(admission, "BODY_SECONDS", 0.01)

    async def stall():
        await asyncio.Event().wait()

    async def disconnect():
        return {"type": "http.disconnect"}

    for receive, expected in [(stall, 408), (disconnect, 400)]:
        req = Request({"type": "http", "headers": []}, receive)
        with pytest.raises(AdmissionDenied) as error:
            await read_chat_body(req, 1024)
        assert error.value.status == expected


@pytest.mark.asyncio
async def test_script_reloads_without_resetting_rate_state(socket_path):
    async with Redis(unix_socket_path=socket_path) as store:
        manager = ChatAdmission(store, AdmissionLimits(key_rate=1))
        await manager.acquire(prior := request("prior"))
        await release(prior)
        await store.script_flush()
        with pytest.raises(AdmissionDenied) as error:
            await manager.acquire(request("blocked"))
        assert error.value.code == "rate_limit_exceeded"
        _, keys, _ = prior.state.chat_lease
        for key in keys[:2]:
            await store.zadd(key, {"prior": 0})
        await manager.acquire(request("new"))


@pytest.mark.asyncio
async def test_chat_deadline_releases_lease_before_response(socket_path, monkeypatch):
    monkeypatch.setattr("gateway.main.REQUEST_SECONDS", 0.05)
    async with Redis(unix_socket_path=socket_path) as store:
        manager = ChatAdmission(store, AdmissionLimits(tenant_active=1))
        send = AsyncMock()

        async def stalled(scope, receive, send):
            current = request(scope["state"]["request_id"])
            await manager.acquire(current)
            scope["state"]["chat_lease"] = current.state.chat_lease
            await asyncio.Event().wait()

        await RequestMetadata(stalled)(
            dict(type="http", method="POST", path="/v1/chat/completions"),
            None,
            send,
        )
        response = [item.args[0] for item in send.await_args_list]
        assert response[0]["status"] == 504
        assert json.loads(response[1]["body"])["error"]["code"] == "chat_timeout"
        await manager.acquire(request("next"))
