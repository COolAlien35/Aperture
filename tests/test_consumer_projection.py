import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from botocore.exceptions import ClientError
from pydantic import ValidationError
from consumer.handler import ProjectionConflict, project
from consumer.main import AssignmentFence, _consume_batch
from gateway.models import UsageEvent


def usage(cost):
    return UsageEvent(request_id="r", key_id="k", team_id="t", model="m",
                      timestamp="2026-12-15T00:00:00Z", actual_cost_usd=cost)


@pytest.mark.parametrize("cost", [None, 0, 0.75])
def test_projection_and_replay(cost):
    client = MagicMock()
    event = usage(cost)
    project(client, "table", event)
    legacy, marker, log, aggregate = client.transact_write_items.call_args.kwargs["TransactItems"]
    assert legacy["ConditionCheck"]["Key"]["PK"] == {"S": "PROCESSED#r"}
    assert (log["Put"]["Item"]["pricing_status"]["S"] == "pending") == (cost is None)
    assert ("total_spend_usd" in aggregate["Update"]["UpdateExpression"]) == (cost is not None)
    client.transact_write_items.side_effect = ClientError(
        {"Error": {"Code": "TransactionCanceledException"}}, "TransactWriteItems")
    client.get_item.return_value = {"Item": marker["Put"]["Item"]}
    project(client, "table", event)
    assert client.get_item.call_args.kwargs["ConsistentRead"]
    with pytest.raises(ProjectionConflict):
        project(client, "table", event.model_copy(update={"model": "different"}))


def test_replays_marker_written_before_versioned_events():
    client = MagicMock()
    client.transact_write_items.side_effect = ClientError(
        {"Error": {"Code": "TransactionCanceledException"}}, "TransactWriteItems",
    )
    client.get_item.return_value = {"Item": {
        # Recorded using the unversioned model and consumer at 4d313e9.
        "digest": {"S": "d039190bbf8e50d40574ac2d36229df4564ddfe2afb2767632c74b44967dd552"}
    }}
    project(client, "table", usage(None))
    assert client.get_item.call_args.kwargs["Key"]["SK"] == {"S": "PROCESSED#r"}


@pytest.mark.asyncio
async def test_failed_projection_leaves_offset_uncommitted(monkeypatch):
    kafka = AsyncMock()
    kafka.getmany.return_value = {"p": [SimpleNamespace(offset=3, value=usage(None).model_dump_json().encode())]}
    monkeypatch.setattr("consumer.main.handle_event", AsyncMock(side_effect=RuntimeError("unavailable")))
    with pytest.raises(RuntimeError):
        await _consume_batch(kafka, asyncio.Event(), AsyncMock(), "topic.dlq", AssignmentFence())
    kafka.commit.assert_not_awaited()


@pytest.mark.parametrize("timestamp, lag", [
    ("2026-12-15T01:00:00+01:00", {"N": "1250"}),
    ("2026-12-15T00:00:00", None),
    ("2099-12-15T00:00:00Z", None),
])
def test_reporting_lag(monkeypatch, timestamp, lag):
    from datetime import datetime
    clock = MagicMock(wraps=datetime)
    clock.now.return_value = datetime.fromisoformat("2026-12-15T00:00:01.250Z")
    monkeypatch.setattr("consumer.handler.datetime", clock)
    db = MagicMock()
    project(db, "table", usage(None).model_copy(update={"timestamp": timestamp}))
    row = db.transact_write_items.call_args.kwargs["TransactItems"][2]["Put"]["Item"]
    assert row.get("reporting_lag_ms") == lag


@pytest.mark.parametrize("invalid", [
    {"schema_version": 2},
    {"schema_version": True},
    {"schema_version": 1.0},
    {"schema_version": None},
    {"attempt_id": None},
    {"attempt_id": "request"},
    {"request_id": ""},
    {"event_id": "other#settled"},
    {"price_version": None},
    {"currency": "EUR"},
    {"cost_nano": None},
    {"prompt_tokens": -1},
    {"total_tokens": 1},
    {"timestamp": "2026-12-15T00:00:00"},
    {"traceparent": "invalid"},
    {"status": "partial"},
])
def test_versioned_settlement_rejects_invalid_contract(invalid):
    event = {
        "schema_version": 1, "request_id": "request", "attempt_id": "a",
        "event_id": "a#settled", "provider": "anthropic", "price_version": "v1",
        "currency": "USD", "team_id": "tenant", "key_id": "key", "model": "sonnet",
        "cost_nano": 0, "reservation_month": "2026-11",
        "timestamp": "2026-12-15T00:00:00Z", "usage_source": "provider",
    }
    assert UsageEvent.model_validate(event).cost_nano == 0
    with pytest.raises(ValidationError):
        UsageEvent.model_validate(event | invalid)
