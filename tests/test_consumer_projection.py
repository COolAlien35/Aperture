import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from botocore.exceptions import ClientError
from consumer.handler import project
from consumer.main import _consume_batch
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
    with pytest.raises(ClientError):
        project(client, "table", event.model_copy(update={"model": "different"}))


@pytest.mark.asyncio
async def test_failed_projection_leaves_offset_uncommitted(monkeypatch):
    kafka = AsyncMock()
    kafka.getmany.return_value = {"p": [SimpleNamespace(offset=3, value=usage(None).model_dump())]}
    monkeypatch.setattr("consumer.main.handle_event", AsyncMock(side_effect=RuntimeError("unavailable")))
    with pytest.raises(RuntimeError):
        await _consume_batch(kafka, asyncio.Event())
    kafka.commit.assert_not_awaited()
