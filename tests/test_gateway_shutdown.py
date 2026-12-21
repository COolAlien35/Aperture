import asyncio
import signal
from unittest.mock import AsyncMock, Mock

import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient

from gateway import main
from gateway.server import GatewayServer


def test_termination_rejects_admission_and_readiness_before_dependency_access(
    monkeypatch,
):
    monkeypatch.setattr(main.app.state, "draining", False, raising=False)
    server = GatewayServer(uvicorn.Config(main.app))
    client = TestClient(main.app)
    server.handle_exit(signal.SIGTERM, None)
    assert server.should_exit
    for method, path in (
        ("GET", "/health/ready"),
        ("POST", "/v1/chat/completions"),
        ("PATCH", "/v1/keys/example"),
    ):
        response = client.request(method, path)
        assert response.status_code == 503
        assert response.json() == {"status": "draining"}
        assert response.headers["cache-control"] == "no-store"
    assert client.get("/health/live").status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [False, True])
async def test_lifespan_closes_both_pools_after_request_cleanup(monkeypatch, failure):
    app = FastAPI()
    redis = Mock(aclose=AsyncMock())
    dynamo = Mock()
    monkeypatch.setattr(main.redis, "from_url", lambda *a, **kw: redis)
    monkeypatch.setattr(main.boto3, "client", lambda *a, **kw: dynamo)
    if failure:
        redis.aclose.side_effect = RuntimeError("pool failed")

    async def cleanup():
        await asyncio.sleep(0)
        redis.aclose.assert_not_awaited()
        dynamo.close.assert_not_called()

    try:
        async with main.lifespan(app):
            task = asyncio.create_task(cleanup())
            app.state.active_requests.add(task)
    except RuntimeError as exc:
        assert failure and str(exc) == "pool failed"
    else:
        assert not failure
    assert task.done()
    task.result()
    redis.aclose.assert_awaited_once()
    dynamo.close.assert_called_once()
