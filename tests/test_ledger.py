from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import boto3
import pytest
from botocore.exceptions import ClientError
from fastapi import HTTPException
from moto import mock_aws

from gateway.budget.ledger import Hold, Price, encode


@pytest.fixture
def ledger():
    with mock_aws():
        client = boto3.client("dynamodb", region_name="us-east-1")
        client.create_table(
            TableName="ledger", BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"},
                       {"AttributeName": "SK", "KeyType": "RANGE"}],
            AttributeDefinitions=[{"AttributeName": k, "AttributeType": "S"} for k in ("PK", "SK")],
        )
        price = Price(version="synthetic", input_nano=2, output_nano=7, max_input_tokens=100)
        hold = Hold("tenant", "r", "mock", "text", "2025-12", 10, price, "key")
        client.put_item(TableName="ledger", Item=encode({
            **hold.key("BUDGET#2025-12"), "available_nano": 270,
        }))
        yield client, hold


def balance(client, hold):
    item = client.get_item(TableName="ledger", Key=encode(hold.key("BUDGET#2025-12")),
                           ConsistentRead=True)["Item"]
    return {k: int(v["N"]) for k, v in item.items() if k.endswith("_nano")}


def test_exact_hold_and_retry_safe_settlement(ledger):
    client, hold = ledger
    hold.reserve(client, "ledger")
    assert balance(client, hold) == {"available_nano": 0, "reserved_nano": 270}
    assert hold.settle(client, "ledger", None, 0) is None
    assert hold.settle(client, "ledger", 101, 0) is None
    assert balance(client, hold)["reserved_nano"] == 270
    hold.settle(client, "ledger", 10, 3)
    with pytest.raises(ClientError):
        hold.settle(client, "ledger", 10, 3)
    assert balance(client, hold) == {"available_nano": 229, "reserved_nano": 0, "settled_nano": 41}
    with pytest.raises(ClientError):
        replace(hold, output_limit=1).reserve(client, "ledger")
    assert balance(client, hold)["available_nano"] == 229


def test_contending_holds(ledger):
    client, hold = ledger

    def attempt(number):
        try:
            replace(hold, attempt=str(number)).reserve(client, "ledger")
            return True
        except HTTPException as exc:
            assert exc.status_code == 402
            return False

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(pool.map(attempt, range(8))) == 1
    assert balance(client, hold)["reserved_nano"] == 270


def test_outbox_conflict_rolls_back_settlement(ledger):
    client, hold = ledger
    hold.reserve(client, "ledger")
    client.put_item(TableName="ledger", Item=encode(hold.key("OUTBOX#r")))
    with pytest.raises(ClientError):
        hold.settle(client, "ledger", 10, 3)
    assert balance(client, hold) == {"available_nano": 0, "reserved_nano": 270}


def test_gateway_reserves_before_dispatch_and_settles(ledger, monkeypatch):
    from unittest.mock import AsyncMock, patch
    from fastapi.testclient import TestClient
    from gateway.main import app
    from gateway.routing.circuit_breaker import anthropic_breaker
    from datetime import datetime, timezone

    client, hold = ledger
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    key = encode(hold.key("BUDGET#" + month))
    client.put_item(TableName="ledger", Item={**key, "available_nano": {"N": "270"}})
    monkeypatch.setenv("DYNAMODB_TABLE", "ledger")
    monkeypatch.setenv("APERTURE_PRICES", '{"anthropic":{"claude-sonnet-4-6":' + hold.price.model_dump_json() + '}}')
    redis = AsyncMock()
    redis.evalsha.return_value = 1
    monkeypatch.setattr(app.state, "redis", redis, raising=False)
    monkeypatch.setattr(app.state, "budget_script_sha", "sha", raising=False)
    monkeypatch.setattr(app.state, "dynamo", client, raising=False)

    async def identify(request):
        request.state.team_id = "tenant"
        request.state.key_id = "key"
        request.state.role = "Admin"
        return request

    async def provider(*args, **kwargs):
        import httpx
        budget = client.get_item(TableName="ledger", Key=key)["Item"]
        assert budget["reserved_nano"]["N"] == "270"
        return httpx.Response(200, json={"content": [{"type": "text", "text": "hi"}],
                                         "usage": {"input_tokens": 10, "output_tokens": 3}})

    anthropic_breaker.reset()
    with patch("gateway.main.auth_middleware", identify), patch(
        "httpx.AsyncClient.post", side_effect=provider
    ) as upstream, patch("gateway.routing.streaming.publish_usage_event"):
        payload = {"model": "gpt-4o", "max_completion_tokens": 10,
                   "messages": [{"role": "user", "content": "hello"}]}
        api = TestClient(app)
        result = api.post("/v1/chat/completions", json=payload)
        assert result.status_code == 200
        assert api.post("/v1/chat/completions", json=payload).status_code == 402
        upstream.assert_awaited_once()
    outbox_key = encode(hold.key("OUTBOX#" + result.headers["x-request-id"]))
    assert client.get_item(TableName="ledger", Key=outbox_key)["Item"]["cost_nano"]["N"] == "41"


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["before_ack", "after_ack"])
async def test_relay_recovers_without_double_counting(ledger, failure):
    import asyncio
    from unittest.mock import AsyncMock
    from consumer.handler import project
    from gateway.models import UsageEvent
    from relay.main import drain

    client, hold = ledger
    hold.reserve(client, "ledger")
    hold.settle(client, "ledger", 10, 3)
    key = encode(hold.key("OUTBOX#r"))
    producer = AsyncMock()
    stop = asyncio.Event()

    async def publish(topic, key, value):
        assert key == "tenant"
        if failure == "before_ack" and producer.send_and_wait.await_count == 1:
            raise TimeoutError()
        project(client, "ledger", UsageEvent.model_validate(value))
        if failure == "after_ack" and producer.send_and_wait.await_count == 1:
            client.update_item(TableName="ledger", Key=encode(hold.key("OUTBOX#r")),
                               UpdateExpression="REMOVE lease_token")

    producer.send_and_wait.side_effect = publish
    await drain(client, "ledger", producer, stop)
    assert client.get_item(TableName="ledger", Key=key)["Item"]["state"]["S"] == "pending"
    await drain(client, "ledger", producer, stop)
    assert producer.send_and_wait.await_count == 1
    client.update_item(TableName="ledger", Key=key, UpdateExpression="REMOVE lease_until")
    await drain(client, "ledger", producer, stop)
    assert client.get_item(TableName="ledger", Key=key)["Item"]["state"]["S"] == "sent"
    await drain(client, "ledger", producer, stop)
    assert producer.send_and_wait.await_count == 2
    spend = client.get_item(TableName="ledger", Key=encode(hold.key("SPEND#2025-12")))["Item"]
    assert spend["total_requests"]["N"] == "1"
    from decimal import Decimal
    assert Decimal(spend["total_spend_usd"]["N"]) == Decimal("0.000000041")
