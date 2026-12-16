import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from gateway.main import app, RequestMetadata
from gateway.observability import registry, MODEL_MAP


TOKEN = "ops-only" * 5
HEADERS = {"Authorization": "Bearer " + TOKEN}


@pytest.mark.parametrize("path", ["/internal/metrics", "/internal/dependencies"])
def test_operators_only(monkeypatch, path):
    client = TestClient(app)
    monkeypatch.delenv("APERTURE_OPS_TOKEN", raising=False)
    assert client.get(path, headers=HEADERS).status_code == 404
    monkeypatch.setenv("APERTURE_OPS_TOKEN", TOKEN)
    assert client.get(path).status_code == 404
    response = client.get(path, headers=HEADERS)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert TOKEN not in response.text
    if path.endswith("metrics"):
        assert "aperture_active_streams" in response.text
        assert "request_id" not in response.text


def test_readiness(monkeypatch):
    client = TestClient(app)
    redis = AsyncMock()
    db = MagicMock()
    for name, value in dict(redis=redis, dynamo=db, budget_script_sha="sha").items():
        monkeypatch.setattr(app.state, name, value, raising=False)
    monkeypatch.setenv("APERTURE_OPS_TOKEN", TOKEN)
    monkeypatch.setattr("gateway.routing.streaming.ANTHROPIC_API_KEY", "configured")
    monkeypatch.setenv("APERTURE_PRICES", json.dumps({"anthropic": {
        next(iter(MODEL_MAP.values())): dict(version="1", input_nano=1, output_nano=1, max_input_tokens=1)}}))
    redis.script_exists.return_value = [True]
    db.describe_table.return_value = {"Table": {"TableStatus": "ACTIVE"}}
    assert client.get("/health/live").status_code == 200
    db.describe_table.assert_not_called()
    assert client.get("/health/ready").status_code == 200
    redis.script_exists.return_value = [False]
    redis.script_load.return_value = "sha"
    assert client.get("/health/ready").status_code == 200
    redis.script_load.assert_awaited_once()
    redis.ping.side_effect = ConnectionError
    assert client.get("/health/ready").status_code == 503
    db.describe_table.side_effect = RuntimeError("private")
    monkeypatch.delenv("APERTURE_PRICES")
    assert client.get("/health/ready").json() == {"status": "unavailable"}
    assert client.get("/internal/dependencies", headers=HEADERS).json() == {
        "redis": False, "dynamodb": False, "primary_config": False}


@pytest.mark.asyncio
@pytest.mark.parametrize("disconnect", [True, False])
async def test_stream_metrics(disconnect):
    sample = registry.get_sample_value
    count = sample("aperture_first_text_seconds_count")
    outcome = {"outcome": "partial" if disconnect else "success"}
    before = sample("aperture_streams_total", outcome) or 0

    async def stream(scope, receive, send):
        await send(dict(type="http.response.start", status=200,
                        headers=[(b"content-type", b"text/event-stream; charset=utf-8")]))
        assert sample("aperture_active_streams") == 1
        await send(dict(type="http.response.body", body=b"role", more_body=True))
        assert sample("aperture_first_text_seconds_count") == count
        scope["state"]["sending_text"] = True
        for text in (b"first", b"second"):
            await send(dict(type="http.response.body", body=text, more_body=True))
        scope["state"]["stream_status"] = "success"

    async def transport(message):
        if disconnect and message.get("body") == b"first":
            raise ConnectionError

    scope = dict(type="http", method="POST", path="/v1/chat/completions")
    if disconnect:
        with pytest.raises(ConnectionError):
            await RequestMetadata(stream)(scope, None, transport)
    else:
        await RequestMetadata(stream)(scope, None, transport)
    assert sample("aperture_active_streams") == 0
    assert sample("aperture_first_text_seconds_count") == count + int(not disconnect)
    assert sample("aperture_streams_total", outcome) == before + 1


@pytest.mark.asyncio
async def test_cancelled_probe_reuses_inflight_table_check(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from gateway.observability import table_available

    started, release = asyncio.Event(), asyncio.Event()

    async def slow_call(*args, **kwargs):
        started.set()
        await release.wait()
        return {"Table": {"TableStatus": "ACTIVE"}}

    worker = AsyncMock(side_effect=slow_call)
    monkeypatch.setattr(asyncio, "to_thread", worker)
    state = SimpleNamespace(dynamo=MagicMock())
    first = asyncio.create_task(table_available(state))
    await asyncio.wait_for(started.wait(), 1)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    release.set()
    assert await table_available(state)
    worker.assert_awaited_once()
