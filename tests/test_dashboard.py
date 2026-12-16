from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from gateway.main import app


@pytest.mark.parametrize("role", ["Admin", "Team Lead", "Developer"])
def test_dashboard_scopes_ledger_and_usage(monkeypatch, role):
    db = MagicMock()
    cache = AsyncMock()
    monkeypatch.setattr(app.state, "dynamo", db, raising=False)
    monkeypatch.setattr(app.state, "redis", cache, raising=False)

    async def identify(request):
        request.state.team_id = "alpha"
        request.state.key_id = "operator"
        request.state.role = role

    monkeypatch.setattr("gateway.routes.dashboard.auth_middleware", identify)
    db.get_item.return_value = {"Item": {"available_nano": {"N": "12345678901234567"}}}
    db.query.return_value = {
        "Items": [{"team_id": {"S": "other"}}, {
            "team_id": {"S": "alpha"}, "request_id": {"S": "r1"}, "model": {"S": "m"},
            "timestamp": {"S": "2026-12-01T00:00:00Z"}, "status": {"S": "success"},
            "reporting_lag_ms": {"N": "0"}, "total_tokens": {"N": "5"}, "actual_cost_usd": {"N": "0.000000041"},
            "key_id": {"S": "private-identifier"},
        }],
        "LastEvaluatedKey": {"PK": {"S": "key"}, "SK": {"S": "usage"}},
    }
    api = TestClient(app)
    url = "/v1/governance/dashboard?month=2026-12&model=m&team_id=other"
    result = api.get(url)
    if role == "Developer":
        assert result.status_code == 403
        db.get_item.assert_not_called()
        db.query.assert_not_called()
        return
    assert result.status_code == 200
    assert result.headers["cache-control"] == "no-store"
    assert db.get_item.call_args.kwargs["Key"]["PK"]["S"] == "TEAM#alpha"
    assert db.query.call_args.kwargs["ExpressionAttributeValues"][":team"]["S"] == "alpha"
    assert len(result.json()["requests"]) == 1
    assert result.json()["requests"][0]["reporting_lag_ms"] == 0
    assert result.json()["requests"][0]["cost"] == "41"
    assert result.json()["budget"]["available"] == "12345678901234567"
    assert "private-identifier" not in result.text
    cache.get.return_value = cache.setex.await_args.args[2]
    cursor = result.json()["next"]
    assert api.get(url + "&cursor=" + cursor).status_code == 200
    assert db.query.call_args.kwargs["ExclusiveStartKey"] == db.query.return_value["LastEvaluatedKey"]
    assert api.get(url.replace("model=m", "model=b") + "&cursor=" + cursor).status_code == 400
    db.query.side_effect = RuntimeError("sensitive")
    failed = api.get(url)
    assert failed.status_code == 503
    assert "sensitive" not in failed.text


def test_dashboard_requires_authentication():
    assert TestClient(app).get("/v1/governance/dashboard").status_code == 401


def test_unknown_browser_origin_is_rejected():
    result = TestClient(app).options("/v1/governance/dashboard", headers={
        "Origin": "https://untrusted.invalid", "Access-Control-Request-Method": "GET",
    })
    assert result.status_code == 400
    assert "access-control-allow-origin" not in result.headers
