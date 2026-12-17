from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi.responses import JSONResponse
from redis.asyncio import Redis

from gateway.main import app
from gateway.middleware.admission import AdmissionLimits, ChatAdmission


@pytest.mark.asyncio
async def test_exact_cache_is_authorized_audited_and_scoped(socket_path, monkeypatch):
    monkeypatch.setenv("APERTURE_CACHE_SECRET", "x" * 32)
    db = MagicMock()
    monkeypatch.setattr(app.state, "dynamo", db, raising=False)
    team, role = "one", "Admin"

    async def identify(request):
        request.state.team_id = team
        request.state.key_id = "key"
        request.state.role = role
        return request

    async def provider(request, payload, original):
        request.state.settlement_pending = False
        return JSONResponse({"choices": [{"finish_reason": "stop", "message": {"content": "answer"}}]})

    reserve = AsyncMock(side_effect=lambda request: request)
    upstream = AsyncMock(side_effect=provider)
    monkeypatch.setattr("gateway.main.auth_middleware", identify)
    monkeypatch.setattr("gateway.main.budget_check_middleware", reserve)
    monkeypatch.setattr("gateway.main.call_anthropic_non_streaming", upstream)
    monkeypatch.setattr("gateway.main.acquire", AsyncMock(return_value=AsyncMock()))
    body = {"temperature": 0, "model": "gpt-4o", "messages": [{"role": "user", "content": "secret prompt"}]}
    path = "/v1/chat/completions"
    async with Redis(unix_socket_path=socket_path, decode_responses=True) as store, httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://gateway",
        headers={"X-Aperture-Cache": "exact"},
    ) as api:
        monkeypatch.setattr(app.state, "redis", store, raising=False)
        monkeypatch.setattr(app.state, "chat_admission", ChatAdmission(store, AdmissionLimits(key_rate=5)), raising=False)
        first = await api.post(path, json=body)
        assert first.headers["x-aperture-cache"] == "miss"
        second = await api.post(path, json=dict(reversed(list(body.items()))))
        assert second.headers["x-aperture-cache"] == "hit"
        assert second.json()["usage"]["total_tokens"] == 0
        assert second.headers["x-request-id"] != first.headers["x-request-id"]
        assert second.json()["_aperture"]["request_id"] == second.headers["x-request-id"]
        assert reserve.await_count == upstream.await_count == 1
        assert db.put_item.call_count == 1
        assert "secret prompt" not in repr(db.put_item.call_args)
        for _ in range(3):
            assert (await api.post(path, json=body)).headers["x-aperture-cache"] == "hit"
        limited = await api.post(path, json=body)
        assert limited.status_code == 429
        assert limited.json()["error"]["code"] == "rate_limit_exceeded"
        assert upstream.await_count == 1
        assert db.put_item.call_count == 4

        role = "Developer"
        assert (await api.post(path, json=body)).status_code == 403
        role = "Admin"
        team = "two"
        assert (await api.post(path, json=body)).headers["x-aperture-cache"] == "miss"
        assert (await api.post(path, json=dict(body, max_tokens=1))).headers["x-aperture-cache"] == "miss"
        await api.post(path, json=body, headers={"Cache-Control": "no-store"})
        await api.post(path, json=dict(body, temperature=0.5))
        assert upstream.await_count == 5
        db.put_item.side_effect = RuntimeError()
        assert (await api.post(path, json=body)).status_code == 503
        assert upstream.await_count == 5

        # Simulate a cache-only timeout, leaving shared request admission online.
        import asyncio
        from fastapi import HTTPException
        from gateway.cache import ADMIT

        run = store.eval

        async def slow_cache(script, *args):
            if script == ADMIT:
                await asyncio.sleep(1)
            return await run(script, *args)

        team = "three"
        monkeypatch.setattr(store, "eval", slow_cache)
        reserve.side_effect = HTTPException(402, "Team budget exceeded")
        assert (await api.post(path, json=body)).status_code == 402
        assert upstream.await_count == 5
        role = "Developer"
        assert (await api.post(path, json=body)).status_code == 403


@pytest.mark.asyncio
async def test_cache_owner_fencing_and_rate_limit(socket_path):
    from gateway.cache import ADMIT, FINISH

    async with Redis(unix_socket_path=socket_path, decode_responses=True) as store:
        async def claim(token):
            return await store.eval(ADMIT, 3, "rate", "slot", "lock", "d" * 64, token)

        assert await claim("old") == ["owner"]
        assert await claim("duplicate") == ["busy"]
        await store.delete("lock")
        assert await claim("new") == ["owner"]
        assert await store.eval(FINISH, 2, "lock", "slot", "old", "stale", 10) == 0
        assert await store.get("lock") == "new"
        assert await store.get("slot") is None
        await store.set("rate", 60)
        assert await claim("limited") == ["limited"]
