from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Lock
from types import SimpleNamespace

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
            AttributeDefinitions=[
                {"AttributeName": k, "AttributeType": "S"} for k in ("PK", "SK", "GSI1PK", "GSI1SK")
            ],
            GlobalSecondaryIndexes=[{
                "IndexName": "team_id-index",
                "KeySchema": [
                    {"AttributeName": "GSI1PK", "KeyType": "HASH"},
                    {"AttributeName": "GSI1SK", "KeyType": "RANGE"},
                ],
                "Projection": {"ProjectionType": "ALL"},
            }],
        )
        price = Price(version="synthetic", input_nano=2, output_nano=7, max_input_tokens=100)
        hold = Hold("tenant", "r", "mock", "text", "2025-12", 10, price, "key")
        client.put_item(TableName="ledger", Item=encode({
            **hold.key("BUDGET#2025-12"), "available_nano": 270,
        }))
        client.put_item(TableName="ledger", Item=encode({
            "PK": "KEY#key", "SK": "METADATA", "team_id": "tenant", "status": "active", "role": "Admin",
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
    assert balance(client, hold)["reserved_nano"] == 270
    hold.settle(client, "ledger", 10, 3)
    with pytest.raises(ClientError):
        hold.settle(client, "ledger", 10, 3)
    assert balance(client, hold) == {"available_nano": 229, "reserved_nano": 0, "settled_nano": 41}
    with pytest.raises(ClientError):
        replace(hold, output_limit=1).reserve(client, "ledger")
    assert balance(client, hold)["available_nano"] == 229


@pytest.mark.asyncio
async def test_one_request_can_admit_and_reconcile_two_independent_attempts(ledger, monkeypatch):
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from boto3.dynamodb.types import TypeDeserializer

    from consumer.handler import ProjectionConflict, project
    from gateway.budget.ledger import restore_hold
    from gateway.middleware.budget import budget_check_middleware
    from gateway.models import UsageEvent
    from relay.main import deliver
    from scripts.verify_ledger import audit

    client, template = ledger
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    table = "ledger"
    client.put_item(TableName=table, Item=encode({
        **template.key("BUDGET#" + month), "available_nano": 600,
    }))
    monkeypatch.setenv("DYNAMODB_TABLE", table)
    monkeypatch.setenv("APERTURE_PRICES", """{
      "anthropic": {"sonnet": {"version": "a1", "input_nano": 2, "output_nano": 7, "max_input_tokens": 100}},
      "openai": {"gpt-4": {"version": "o1", "input_nano": 3, "output_nano": 2, "max_input_tokens": 100}}
    }""")
    request = SimpleNamespace(
        state=SimpleNamespace(
            team_id=template.team, key_id=template.key_id, role="Admin",
            request_id="client-request", billing_route=("anthropic", "sonnet", 10),
        ),
        app=SimpleNamespace(state=SimpleNamespace(
            redis=AsyncMock(evalsha=AsyncMock(return_value=1)),
            budget_script_sha="sha", dynamo=client,
        )),
    )
    await budget_check_middleware(request)
    first = request.state.budget_hold
    request.state.billing_route = ("openai", "gpt-4", 10)
    await budget_check_middleware(request)
    second = request.state.budget_hold

    deserialize = TypeDeserializer().deserialize

    def read(suffix):
        item = client.get_item(TableName=table, Key=encode(template.key(suffix)))["Item"]
        return {k: deserialize(v) for k, v in item.items()}

    assert len({first.attempt, second.attempt, request.state.request_id}) == 3
    assert read("BUDGET#" + month)["reserved_nano"] == 590
    for hold in (first, second):
        row = read("ATTEMPT#" + hold.attempt)
        assert row["request_id"] == request.state.request_id
        assert row["provider_outcome"] == "unknown"
        assert row["dispatch_intent_at"]
        assert (row["provider"], row["model"], row["price"]["version"]) == (
            hold.provider, hold.model, hold.price.version,
        )
        assert restore_hold(row) == hold
        hold.settle(client, table, 10, 3)
        assert read("ATTEMPT#" + hold.attempt)["provider_outcome"] == "usage_confirmed"
        producer = SimpleNamespace(send_and_wait=AsyncMock())
        await deliver(client, table, encode(hold.key("OUTBOX#" + hold.attempt)), producer)
        producer.send_and_wait.assert_awaited_once()
        event = UsageEvent.model_validate(producer.send_and_wait.await_args.kwargs["value"])
        assert event.schema_version == 1
        assert event.currency == "USD"
        assert event.provider == hold.provider
        assert event.price_version == hold.price.version
        assert event.attempt_id == hold.attempt
        assert event.request_id == request.state.request_id
        project(client, table, event)
        project(client, table, event)
        with pytest.raises(ProjectionConflict):
            project(client, table, event.model_copy(update={"request_id": "other-request"}))

    rows = [
        {k: deserialize(v) for k, v in item.items()}
        for item in client.scan(TableName=table)["Items"]
    ]
    result = audit(rows, template.team, month, 600, expected_attempts=2)
    assert result["passed"], result
    assert result["settled_nano"] == 77


@pytest.fixture
def contention_ledger(ledger, monkeypatch):
    # Moto deep-copies mutable table dictionaries during transactions. Keep
    # each emulator transaction atomic while callers race to submit requests.
    client, _ = ledger
    transact = client.transact_write_items
    lock = Lock()

    def atomic_write(**kwargs):
        with lock:
            return transact(**kwargs)

    monkeypatch.setattr(client, "transact_write_items", atomic_write)
    return ledger


def test_contending_holds(contention_ledger):
    client, hold = contention_ledger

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


@pytest.mark.parametrize("order", ["pending-first", "priced-first", "same-timestamp"])
def test_reporting_prices_attempt_once_in_either_order(ledger, order):
    from decimal import Decimal

    from boto3.dynamodb.types import TypeDeserializer

    from consumer.handler import project
    from gateway.models import UsageEvent

    client, hold = ledger
    initial_budget = balance(client, hold)
    contract = dict(
        schema_version=1, request_id="client", attempt_id="attempt", key_id=hold.key_id,
        team_id=hold.team, provider=hold.provider, model=hold.model,
        price_version=hold.price.version, currency="USD", reservation_month=hold.month,
    )
    pending = UsageEvent(
        **contract, status="pending", event_id="attempt#pending",
        timestamp="2025-12-31T23:59:59Z",
    )
    priced = UsageEvent(
        **contract, event_id="attempt#settled", cost_nano=41, usage_source="provider",
        prompt_tokens=10, completion_tokens=3,
        timestamp=pending.timestamp if order == "same-timestamp" else "2026-01-01T00:00:01Z",
    )
    first, second = (priced, pending) if order == "priced-first" else (pending, priced)

    def read(suffix):
        item = client.get_item(TableName="ledger", Key=encode(hold.key(suffix)))["Item"]
        return {k: TypeDeserializer().deserialize(v) for k, v in item.items()}

    project(client, "ledger", first)
    project(client, "ledger", first)
    spend = read("SPEND#" + hold.month)
    assert spend["total_requests"] == 1
    assert spend.get("pending_requests", 0) == int(first is pending)
    assert spend.get("total_spend_usd", 0) == (
        0 if first is pending else Decimal("0.000000041")
    )

    with pytest.raises((ValueError, ClientError)):
        project(client, "ledger", second.model_copy(update={"model": "different"}))
    project(client, "ledger", second)
    project(client, "ledger", second)
    project(client, "ledger", first)
    for event in (priced, pending):
        with pytest.raises((ValueError, ClientError)):
            project(client, "ledger", event.model_copy(update={"timestamp": "2026-01-01T00:00:02Z"}))

    spend = read("SPEND#" + hold.month)
    assert spend["total_requests"] == 1
    assert spend.get("pending_requests", 0) == 0
    assert spend["total_tokens"] == 13
    assert spend["total_spend_usd"] == Decimal("0.000000041")
    assert balance(client, hold) == initial_budget
    usage = [row for row in client.scan(TableName="ledger")["Items"] if row["SK"]["S"].startswith("USAGE#")]
    assert len(usage) == 1 and usage[0]["pricing_status"] == {"S": "priced"}


def test_role_change_between_auth_and_reservation_blocks_the_hold(ledger):
    client, hold = ledger
    authorized = replace(hold, authorized_role="Admin")
    client.update_item(
        TableName="ledger", Key=encode({"PK": "KEY#key", "SK": "METADATA"}),
        UpdateExpression="SET #role = :role", ExpressionAttributeNames={"#role": "role"},
        ExpressionAttributeValues=encode({":role": "Developer"}),
    )
    with pytest.raises(HTTPException, match="authorization changed"):
        authorized.reserve(client, "ledger")
    assert balance(client, hold) == {"available_nano": 270}
    assert "Item" not in client.get_item(TableName="ledger", Key=encode(hold.key("ATTEMPT#r")))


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
    redis.eval.return_value = "a" * 32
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
    with patch("gateway.main.admit_chat", new_callable=AsyncMock), patch("gateway.main.auth_middleware", identify), patch(
        "httpx.AsyncClient.post", side_effect=provider
    ) as upstream, patch("gateway.routing.streaming.publish_usage_event"):
        payload = {"model": "gpt-4o", "max_completion_tokens": 10,
                   "messages": [{"role": "user", "content": "hello"}]}
        api = TestClient(app)
        result = api.post("/v1/chat/completions", json=payload)
        assert result.status_code == 200
        assert api.post("/v1/chat/completions", json=payload).status_code == 402
        upstream.assert_awaited_once()
    row, = client.query(
        TableName="ledger",
        KeyConditionExpression="PK = :team AND begins_with(SK, :prefix)",
        ExpressionAttributeValues=encode({":team": "TEAM#tenant", ":prefix": "OUTBOX#"}),
    )["Items"]
    assert row["request_id"]["S"] == result.headers["x-request-id"]
    assert row["attempt_id"]["S"] != result.headers["x-request-id"]
    assert row["SK"]["S"] == "OUTBOX#" + row["attempt_id"]["S"]
    assert row["cost_nano"]["N"] == "41"
    assert len(row["traceparent"]["S"]) == 55


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["before_ack", "after_ack"])
async def test_relay_recovers_without_double_counting(ledger, failure, monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock
    from consumer.handler import project
    from gateway.models import UsageEvent
    from relay import main as relay

    client, hold = ledger
    hold.reserve(client, "ledger")
    hold.settle(client, "ledger", 10, 3)
    key = encode(hold.key("OUTBOX#r"))
    producer = AsyncMock()
    stop = asyncio.Event()
    now = 1000
    monkeypatch.setattr(relay, "time", SimpleNamespace(time=lambda: now))

    async def publish(topic, key, value, headers):
        assert key == "tenant"
        if failure == "before_ack" and producer.send_and_wait.await_count == 1:
            raise TimeoutError()
        project(client, "ledger", UsageEvent.model_validate(value))
        if failure == "after_ack" and producer.send_and_wait.await_count == 1:
            client.update_item(TableName="ledger", Key=encode(hold.key("OUTBOX#r")),
                               UpdateExpression="REMOVE lease_token")

    producer.send_and_wait.side_effect = publish
    await relay.drain(client, "ledger", producer, stop)
    assert client.get_item(TableName="ledger", Key=key)["Item"]["state"]["S"] == "pending"
    await relay.drain(client, "ledger", producer, stop)
    assert producer.send_and_wait.await_count == 1
    now += relay.LEASE_SECONDS
    await relay.drain(client, "ledger", producer, stop)
    assert client.get_item(TableName="ledger", Key=key)["Item"]["state"]["S"] == "sent"
    await relay.drain(client, "ledger", producer, stop)
    assert producer.send_and_wait.await_count == 2
    spend = client.get_item(TableName="ledger", Key=encode(hold.key("SPEND#2025-12")))["Item"]
    assert spend["total_requests"]["N"] == "1"
    from decimal import Decimal
    assert Decimal(spend["total_spend_usd"]["N"]) == Decimal("0.000000041")


@pytest.mark.asyncio
async def test_relay_pages_one_index_partition_with_two_workers(ledger, monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock, Mock

    from gateway.budget.ledger import outbox_index_keys
    from relay import main as relay

    client, template = ledger
    table = "ledger"
    budget_key = encode(template.key("BUDGET#" + template.month))
    client.update_item(
        TableName=table, Key=budget_key, UpdateExpression="SET available_nano = :limit",
        ExpressionAttributeValues=encode({":limit": 1200}),
    )
    partition = outbox_index_keys(template.attempt)["GSI1PK"]
    attempts = [str(i) for i in range(25) if outbox_index_keys(str(i))["GSI1PK"] == partition][:4]
    assert len(attempts) == 4
    for identity in attempts:
        hold = replace(template, attempt=identity)
        hold.reserve(client, table)
        hold.settle(client, table, 10, 3)

    # Moto uses shared mutable dictionaries for its in-memory table and
    # index. Serialize calls across worker threads while preserving races
    # between the independent query, claim and sent-mark operations.
    lock = Lock()

    def serialized(operation):
        def call(**kwargs):
            with lock:
                return operation(**kwargs)
        return call

    monkeypatch.setattr(client, "update_item", serialized(client.update_item))
    monkeypatch.setattr(client, "transact_write_items", serialized(client.transact_write_items))
    monkeypatch.setattr(client, "scan", Mock(side_effect=AssertionError("hot-path scan")))
    query = Mock(wraps=serialized(client.query))
    monkeypatch.setattr(client, "query", query)
    monkeypatch.setattr(relay, "PAGE_SIZE", 1)
    producer = SimpleNamespace(send_and_wait=AsyncMock())
    await asyncio.gather(
        relay.drain(client, table, producer, asyncio.Event()),
        relay.drain(client, table, producer, asyncio.Event()),
    )
    assert any("ExclusiveStartKey" in call.kwargs for call in query.call_args_list)
    assert sorted(
        call.kwargs["value"]["event_id"] for call in producer.send_and_wait.await_args_list
    ) == sorted(identity + "#settled" for identity in attempts)
    for identity in attempts:
        row = client.get_item(TableName=table, Key=encode(template.key("OUTBOX#" + identity)))["Item"]
        assert row["state"] == {"S": "sent"}
        assert "GSI1PK" not in row


@pytest.mark.asyncio
async def test_legacy_index_and_retry_limit_preserve_the_same_event(ledger, monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock

    from relay import main as relay

    client, hold = ledger
    table = "ledger"
    hold.reserve(client, table)
    hold.settle(client, table, 10, 3)
    key = encode(hold.key("OUTBOX#" + hold.attempt))
    client.update_item(TableName=table, Key=key, UpdateExpression="REMOVE GSI1PK, GSI1SK")
    stop = asyncio.Event()
    producer = SimpleNamespace(send_and_wait=AsyncMock(side_effect=TimeoutError))
    now = 1000
    monkeypatch.setattr(relay, "time", SimpleNamespace(time=lambda: now))
    monkeypatch.setattr(relay, "MAX_DELIVERIES", 2)

    await relay.drain(client, table, producer, stop)
    producer.send_and_wait.assert_not_awaited()
    assert relay.index_legacy(client, table) == 1
    assert relay.index_legacy(client, table) == 0
    for _ in range(4):
        await relay.drain(client, table, producer, stop)
        now += relay.LEASE_SECONDS
    assert producer.send_and_wait.await_count == 2
    blocked = client.get_item(TableName=table, Key=key)["Item"]
    assert "delivery_blocked_at" in blocked and "GSI1PK" not in blocked
    assert blocked["state"] == {"S": "pending"}
    assert relay.index_legacy(client, table) == 0
    assert client.get_item(
        TableName=table, Key=encode(hold.key("OUTBOX_CAPACITY"))
    )["Item"]["outstanding"] == {"N": "1"}

    relay.resume_blocked(client, table, hold.team, hold.attempt)
    producer.send_and_wait.side_effect = None
    await relay.drain(client, table, producer, stop)
    payloads = [call.kwargs["value"] for call in producer.send_and_wait.await_args_list]
    assert len(payloads) == 3 and all(payload == payloads[0] for payload in payloads)
    sent = client.get_item(TableName=table, Key=key)["Item"]
    assert sent["state"] == {"S": "sent"}
    assert sent["deliveries"] == {"N": "3"}


@pytest.mark.asyncio
async def test_relay_rejects_acknowledgement_after_the_lease_expires(ledger, monkeypatch):
    from unittest.mock import AsyncMock

    from relay import main as relay

    client, hold = ledger
    table = "ledger"
    hold.reserve(client, table)
    hold.settle(client, table, 10, 3)
    key = encode(hold.key("OUTBOX#" + hold.attempt))
    now = 1000
    monkeypatch.setattr(relay, "time", SimpleNamespace(time=lambda: now))

    async def late_ack(topic, **kwargs):
        nonlocal now
        now += relay.LEASE_SECONDS

    producer = SimpleNamespace(send_and_wait=AsyncMock(side_effect=late_ack))
    with pytest.raises(ClientError):
        await relay.deliver(client, table, key, producer)
    assert client.get_item(TableName=table, Key=key)["Item"]["state"] == {"S": "pending"}

    producer.send_and_wait.side_effect = None
    await relay.deliver(client, table, key, producer)
    assert client.get_item(TableName=table, Key=key)["Item"]["state"] == {"S": "sent"}


@pytest.mark.asyncio
async def test_reporting_backpressure_and_release(ledger, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from unittest.mock import AsyncMock
    from gateway.budget import ledger as ledger_module
    from relay.main import deliver

    client, first = ledger
    client.update_item(
        TableName="ledger",
        Key=encode(first.key("BUDGET#2025-12")),
        UpdateExpression="SET available_nano = :amount",
        ExpressionAttributeValues=encode({":amount": 810}),
    )
    monkeypatch.setenv("APERTURE_OUTBOX_MAX_PENDING", "1")
    monkeypatch.setenv("APERTURE_OUTBOX_MAX_AGE_SECONDS", "30")
    second = replace(first, attempt="second")
    first.reserve(client, "ledger")
    with pytest.raises(HTTPException, match="backlog is full"):
        second.reserve(client, "ledger")
    assert balance(client, first)["reserved_nano"] == 270

    class SettlementClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(timezone.utc).astimezone(tz) - timedelta(seconds=40)

    with monkeypatch.context() as scoped:
        scoped.setattr(ledger_module, "datetime", SettlementClock)
        first.settle(client, "ledger", 10, 3)

    monkeypatch.setenv("APERTURE_OUTBOX_MAX_PENDING", "2")
    with pytest.raises(HTTPException, match="backlog is too old"):
        second.reserve(client, "ledger")
    assert not client.get_item(
        TableName="ledger", Key=encode(second.key("ATTEMPT#second"))
    ).get("Item")
    await deliver(client, "ledger", encode(first.key("OUTBOX#r")), AsyncMock())
    counter = client.get_item(
        TableName="ledger", Key=encode(first.key(ledger_module.OUTBOX_CAPACITY))
    )["Item"]
    assert counter["outstanding"] == {"N": "0"}
    second.reserve(client, "ledger")


def test_recovery_after_interrupted_settlement(ledger):
    from unittest.mock import patch
    from reconciliation.main import run_once

    client, hold = ledger
    hold.reserve(client, "ledger")
    with patch.object(client, "transact_write_items", side_effect=TimeoutError):
        with pytest.raises(TimeoutError):
            hold.settle(client, "ledger", 10, 3)
    with pytest.raises(ClientError):
        hold.settle(client, "ledger", 0, 0)
    assert run_once(client, "ledger")["settled"] == 1
    assert run_once(client, "ledger")["settled"] == 0
    assert balance(client, hold) == {"available_nano": 229, "reserved_nano": 0, "settled_nano": 41}
    outbox = client.get_item(TableName="ledger", Key=encode(hold.key("OUTBOX#r")))["Item"]
    assert outbox["cost_nano"]["N"] == "41"


def test_unconfirmed_hold_is_flagged_and_can_receive_late_usage(ledger):
    from reconciliation.main import run_once

    client, hold = ledger
    hold.reserve(client, "ledger")
    key = encode(hold.key("ATTEMPT#r"))
    assert run_once(client, "ledger")["waiting"] == 1
    client.update_item(TableName="ledger", Key=key, UpdateExpression="SET created_at = :old",
                       ExpressionAttributeValues=encode({":old": "2020-01-01T00:00:00+00:00"}))
    assert run_once(client, "ledger")["review"] == 1
    assert run_once(client, "ledger")["review"] == 1
    item = client.get_item(TableName="ledger", Key=key)["Item"]
    assert item["reason"]["S"] == "provider_evidence_missing"
    assert balance(client, hold)["reserved_nano"] == 270
    hold.settle(client, "ledger", 10, 0)
    assert balance(client, hold)["settled_nano"] == 20


def test_lost_ack_after_commit_is_not_charged_again(ledger):
    from datetime import datetime, timezone
    from unittest.mock import patch
    from reconciliation.main import recover

    client, hold = ledger
    hold.reserve(client, "ledger")
    commit = client.transact_write_items

    def lose_ack(**kwargs):
        commit(**kwargs)
        raise TimeoutError()

    with patch.object(client, "transact_write_items", side_effect=lose_ack):
        with pytest.raises(TimeoutError):
            hold.settle(client, "ledger", 10, 3)
    key = encode(hold.key("ATTEMPT#r"))
    assert recover(client, "ledger", key, datetime.now(timezone.utc)) == "closed"
    assert balance(client, hold) == {"available_nano": 229, "reserved_nano": 0, "settled_nano": 41}


@pytest.mark.parametrize("decision,inputs,cost", [("confirmed_no_charge", 0, 0), ("verified_usage", 5, 10)])
def test_admin_resolution_is_scoped_and_atomic(ledger, monkeypatch, decision, inputs, cost):
    from fastapi.testclient import TestClient
    from gateway.main import app
    from reconciliation.main import run_once
    from relay.main import payload
    from boto3.dynamodb.types import TypeDeserializer

    client, hold = ledger
    hold.reserve(client, "ledger")
    actor = hold.key_id if decision == "verified_usage" else "operator-id"
    client.put_item(TableName="ledger", Item=encode({
        "PK": "KEY#" + actor, "SK": "METADATA", "team_id": "tenant",
        "status": "active", "role": "Admin", **({"committed_2025-12": 270} if actor == hold.key_id else {}),
    }))
    monkeypatch.setattr(app.state, "dynamo", client, raising=False)
    monkeypatch.setenv("DYNAMODB_TABLE", "ledger")
    api = TestClient(app)
    url = "/v1/governance/holds/r/resolve"
    body = dict(decision=decision, input_tokens=inputs, output_tokens=0, evidence_ref="CASE-12")

    async def identify(request):
        request.state.team_id = team
        request.state.role = role
        request.state.key_id = actor
        return request

    monkeypatch.setattr("gateway.routes.governance.require_auth", identify)
    team = "tenant"
    for role in ("Developer", "Team Lead"):
        assert api.post(url, json=body).status_code == 403
    role = "Admin"
    team = "other"
    assert api.post(url, json=body).status_code == 404
    team = "tenant"
    assert api.post(url, json=body).status_code == 409
    key = encode(hold.key("ATTEMPT#r"))
    client.update_item(TableName="ledger", Key=key, UpdateExpression="SET created_at = :old",
                       ExpressionAttributeValues=encode({":old": "2020-01-01T00:00:00+00:00"}))
    assert run_once(client, "ledger")["review"] == 1
    assert api.post(url, json=dict(body, input_tokens=101)).status_code == 422
    result = api.post(url, json=body)
    assert result.status_code == 200, result.text
    assert result.json()["cost_nano"] == cost
    assert api.post(url, json=body).status_code == 409
    assert balance(client, hold) == {"reserved_nano": 0, "settled_nano": cost, "available_nano": 270-cost}
    audit = client.get_item(TableName="ledger", Key=encode(hold.key("RESOLUTION#r")))["Item"]
    assert audit["actor_key_id"]["S"] == actor
    assert audit["evidence_ref"]["S"] == "CASE-12"
    outbox = client.get_item(TableName="ledger", Key=encode(hold.key("OUTBOX#r")))["Item"]
    assert payload({k: TypeDeserializer().deserialize(v) for k, v in outbox.items()})["usage_source"] == "admin"


def test_admin_cannot_overwrite_late_provider_evidence(ledger):
    client, hold = ledger
    hold.reserve(client, "ledger")
    client.update_item(
        TableName="ledger", Key=encode(hold.key("ATTEMPT#r")),
        UpdateExpression="SET flagged_at = :now, reason = :reason, reported_input = :i, reported_output = :o",
        ExpressionAttributeValues=encode({":now": "2026-01-01", ":reason": "provider_evidence_missing",
                                          ":i": 2, ":o": 1}),
    )
    with pytest.raises(ClientError):
        hold.commit_settlement(client, "ledger", 0, 0, {"decision": "confirmed_no_charge"})
    assert balance(client, hold)["reserved_nano"] == 270
    assert "Item" not in client.get_item(TableName="ledger", Key=encode(hold.key("RESOLUTION#r")))


@pytest.mark.asyncio
async def test_independent_ledger_audit(ledger):
    import asyncio
    from unittest.mock import AsyncMock
    from consumer.handler import project
    from gateway.models import UsageEvent
    from relay.main import drain
    from scripts.verify_ledger import audit, read_rows

    client, hold = ledger
    table = boto3.resource("dynamodb", region_name="us-east-1").Table("ledger")

    def check(limit=270):
        return audit(read_rows(table, hold.team), hold.team, hold.month, limit)

    hold.reserve(client, "ledger")
    assert check()["pending"] == {"held": 1}
    hold.settle(client, "ledger", 10, 3)
    assert check()["pending"] == {"delivery": 1}

    async def deliver(topic, key, value, headers):
        project(client, "ledger", UsageEvent.model_validate(value))

    producer = AsyncMock()
    producer.send_and_wait.side_effect = deliver
    await drain(client, "ledger", producer, asyncio.Event())
    assert check()["passed"]
    missing = audit(read_rows(table, hold.team), hold.team, hold.month, 270, expected_attempts=2)
    assert missing["issues"] == {"attempt_count": 1}
    assert check(40)["issues"]["limit_exceeded"] == 1
    rows = list(read_rows(table, hold.team))
    dispatch = [{
        "attempt_id": "r", "provider": "mock", "model": "text",
        "input_tokens": 10, "output_tokens": 3, "cost_nano": 41,
    }]
    assert audit(rows, hold.team, hold.month, 270, dispatch_journal=dispatch)["passed"]
    no_attempt = [row for row in rows if row["SK"] != "ATTEMPT#r"]
    assert audit(no_attempt, hold.team, hold.month, 270, dispatch_journal=dispatch)["issues"]["missing_attempt"] == 1
    conflicting = [dict(dispatch[0], cost_nano=42)]
    assert audit(rows, hold.team, hold.month, 270, dispatch_journal=conflicting)["issues"]["dispatch_mismatch"] == 1
    stale = [dict(row, pending_requests=1) if row["SK"] == "SPEND#" + hold.month else row for row in rows]
    assert audit(stale, hold.team, hold.month, 270)["issues"] == {"stale_pending_count": 1}
    usage = next(row for row in rows if row["SK"].startswith("USAGE#"))
    table.put_item(Item=dict(usage, SK=usage["SK"] + "-duplicate"))
    assert check()["issues"]["duplicate_usage"] == 1
    table.delete_item(Key=hold.key("OUTBOX#r"))
    table.delete_item(Key=hold.key("PROCESSED#r"))
    table.update_item(Key=hold.key("BUDGET#2025-12"), UpdateExpression="SET settled_nano = :wrong",
                      ExpressionAttributeValues={":wrong": 999})
    result = check()
    assert result["issues"]["missing_outbox"] == 1
    assert result["issues"]["missing_marker"] == 1
    assert result["issues"]["settled_balance"] == 1
    assert not result["passed"]


def test_key_contention_and_month_rollover(contention_ledger):
    client, hold = contention_ledger
    key = encode({"PK": "KEY#key", "SK": "METADATA"})
    client.update_item(TableName="ledger", Key=key, UpdateExpression="SET monthly_limit_nano = :limit",
                       ExpressionAttributeValues=encode({":limit": 270}))
    for month in ("2025-12", "2026-01"):
        client.put_item(TableName="ledger", Item=encode({
            **hold.key("BUDGET#" + month), "available_nano": 10000,
        }))

    def attempt(number):
        candidate = replace(hold, attempt=str(number))
        try:
            candidate.reserve(client, "ledger", 270)
            return candidate
        except HTTPException as exc:
            assert exc.status_code == 402
            return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        winners = [result for result in pool.map(attempt, range(8)) if result]
    assert len(winners) == 1
    replace(hold, attempt="new", month="2026-01").reserve(client, "ledger", 270)
    winners[0].settle(client, "ledger", 10, 3)
    row = client.get_item(TableName="ledger", Key=key)["Item"]
    assert row["committed_2025-12"]["N"] == "41"
    assert row["committed_2026-01"]["N"] == "270"


def test_pipeline_snapshot_counts_only_open_records_across_pages(ledger):
    from datetime import datetime, timedelta, timezone
    from scripts.pipeline_metrics import ledger_snapshot

    client, hold = ledger
    now = datetime(2026, 1, 15, tzinfo=timezone.utc)
    with boto3.Session(region_name="us-east-1").resource("dynamodb").Table("ledger").batch_writer() as batch:
        for i in range(105):
            batch.put_item(Item={**hold.key(f"OUTBOX#{i}"), "state": "pending",
                                 "created_at": (now - timedelta(seconds=i)).isoformat()})
    for suffix, state in [("OUTBOX#sent", "sent"), ("ATTEMPT#done", "settled"),
                          ("ATTEMPT#open", "held")]:
        client.put_item(TableName="ledger", Item=encode({
            **hold.key(suffix), "created_at": (now - timedelta(seconds=300)).isoformat(),
            "state": state, "reason": "provider_evidence_missing",
        }))
    hold.reserve(client, "ledger")
    for team, month, amount in [("TEAM#a", "2026-01", 1250000000), ("TEAM#b", "2026-01", 2),
                                ("TEAM#a", "2025-11", 100), ("KEY#x", "2026-01", 900)]:
        client.put_item(TableName="ledger", Item=encode({
            "PK": team, "SK": "BUDGET#" + month, "settled_nano": amount,
        }))
    assert ledger_snapshot(client, "ledger", now) == dict(
        monthly_settled_usd=1.250000002, outbox_pending=105, outbox_oldest_seconds=104, holds=2,
        holds_oldest_seconds=300, holds_overdue=1, holds_missing_evidence=1)
    assert balance(client, hold)["reserved_nano"] == 270


@pytest.mark.asyncio
async def test_recovered_trace_reaches_offset_commit(ledger, monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, patch
    from uuid import uuid4

    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    import json
    from consumer.main import AssignmentFence, _consume_batch
    from gateway import telemetry
    from reconciliation.main import run_once
    from relay.main import drain

    sink = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(sink))
    monkeypatch.setattr(telemetry, "tracer", provider.get_tracer)
    client, hold = ledger
    identity = str(uuid4())
    with telemetry.operation("gateway", "chat", kind=telemetry.trace.SpanKind.SERVER,
                             request_id=identity):
        hold = replace(hold, attempt=identity, traceparent=telemetry.traceparent())
        hold.reserve(client, "ledger")
        with patch.object(client, "transact_write_items", side_effect=TimeoutError):
            with pytest.raises(TimeoutError):
                hold.settle(client, "ledger", 10, 3)
    assert run_once(client, "ledger")["settled"] == 1
    producer = AsyncMock()
    stop = asyncio.Event()
    await drain(client, "ledger", producer, stop)
    data = producer.send_and_wait.await_args.kwargs
    assert "traceparent" not in data["value"]
    message = SimpleNamespace(offset=4, headers=data["headers"], value=json.dumps(data["value"]).encode())
    consumer = AsyncMock()
    consumer.getmany.return_value = {"partition": [message]}
    consumer.commit.side_effect = lambda offsets: stop.set()
    monkeypatch.setattr("consumer.handler._client", lambda: client)
    monkeypatch.setenv("DYNAMODB_TABLE", "ledger")
    await asyncio.wait_for(_consume_batch(consumer, stop, AsyncMock(), "topic.dlq", AssignmentFence()), timeout=3)
    consumer.commit.assert_awaited_once_with({"partition": 5})
    spans = {s.name: s for s in sink.get_finished_spans()}
    assert len({s.context.trace_id for s in spans.values()}) == 1
    assert spans["usage.publish"].parent.span_id == spans["chat"].context.span_id
    assert spans["usage.consume"].parent.span_id == spans["usage.publish"].context.span_id
    assert spans["dynamodb.project"].parent.span_id == spans["usage.consume"].context.span_id
    assert spans["usage.consume"].attributes["aperture.event_id"] == identity + "#settled"


def test_over_bound_evidence_freezes_new_admission_and_survives_recovery(ledger):
    from reconciliation.main import run_once

    client, hold = ledger
    hold.reserve(client, "ledger")
    hold.mark_dispatch(client, "ledger")
    with pytest.raises(ClientError):
        hold.mark_dispatch(client, "ledger")
    assert hold.settle(client, "ledger", 101, 10) is None
    assert run_once(client, "ledger")["review"] == 1
    item = client.get_item(TableName="ledger", Key=encode(hold.key("ATTEMPT#r")))["Item"]
    assert item["over_bound_input"] == {"N": "101"}
    assert item["reason"] == {"S": "provider_usage_over_bound"}
    assert balance(client, hold) == {"available_nano": 0, "reserved_nano": 270}
    budget_key = encode(hold.key("BUDGET#2025-12"))
    client.update_item(
        TableName="ledger", Key=budget_key, UpdateExpression="SET available_nano = :available",
        ExpressionAttributeValues=encode({":available": 270}),
    )
    with pytest.raises(HTTPException) as error:
        replace(hold, attempt="second").reserve(client, "ledger")
    assert error.value.status_code == 402


@pytest.mark.asyncio
async def test_approval_preserves_replayed_commitments(ledger):
    from datetime import datetime, timezone
    from unittest.mock import AsyncMock

    from gateway.budget.governance import approve_budget_request, create_budget_request

    client, original = ledger
    hold = replace(original, month=datetime.now(timezone.utc).strftime("%Y-%m"))
    budget_key = encode(hold.key("BUDGET#" + hold.month))
    client.put_item(TableName="ledger", Item={**budget_key, **encode({"available_nano": 270})})
    hold.reserve(client, "ledger")
    request = await create_budget_request(client, "ledger", hold.team, "key", 0.000000270, 0.000000600, "more")
    cache = AsyncMock()
    cache.set.side_effect = TimeoutError("Mirror unavailable")
    args = client, cache, "ledger", hold.team, "REQUEST#" + request.created_at, "admin"
    assert (await approve_budget_request(*args)).status == "approved"
    assert (await approve_budget_request(*args)).status == "approved"
    row = client.get_item(TableName="ledger", Key=budget_key)["Item"]
    assert row["available_nano"] == {"N": "330"}
    assert row["reserved_nano"] == {"N": "270"}


def test_budget_import_retry_and_stale_reduction(ledger, monkeypatch):
    from unittest.mock import MagicMock

    from gateway.budget.policy import BudgetPolicyConflict, resize_write
    from scripts.budget_policy import change_budget, refresh_mirror

    client, original = ledger
    hold = replace(original, month="2026-01")
    key = encode(hold.key("BUDGET#" + hold.month))
    args = client, "ledger", hold.team, hold.month, 600
    import_args = {"opening_spend": 41, "evidence_ref": "verified-legacy-42"}
    assert change_budget(*args, **import_args) == "would initialize"
    assert not client.get_item(TableName="ledger", Key=key).get("Item")
    put = client.put_item
    with monkeypatch.context() as scoped:
        def lose_acknowledgement(**kwargs):
            put(**kwargs)
            raise TimeoutError("Migration committed before the caller disconnected")

        scoped.setattr(client, "put_item", lose_acknowledgement)
        with pytest.raises(TimeoutError):
            change_budget(*args, **import_args, apply=True)
    original_row = client.get_item(TableName="ledger", Key=key)["Item"]
    stale_write = resize_write("ledger", key, original_row, 270)["Update"]
    hold.reserve(client, "ledger")
    assert change_budget(*args, **import_args, apply=True) == "already initialized"
    with pytest.raises(ClientError, match="ConditionalCheckFailed"):
        client.update_item(**stale_write)
    with pytest.raises(BudgetPolicyConflict, match="below committed"):
        change_budget(*args[:-1], 270, expected_limit=600, apply=True)
    hold.settle(client, "ledger", 10, 3)
    assert change_budget(*args[:-1], 500, expected_limit=600, apply=True) == "resized"
    assert change_budget(*args, expected_limit=500, apply=True) == "resized"
    cache = MagicMock()
    refresh_mirror(client, cache, "ledger", hold.team, hold.month)
    cache.set.assert_called_once_with("budget:limit:tenant", "0.000000600")
    row = client.get_item(TableName="ledger", Key=key)["Item"]
    assert row["available_nano"] == {"N": "518"}
    assert row["settled_nano"] == {"N": "82"}
    assert row["reserved_nano"] == {"N": "0"}


def test_randomized_reservations_match_integer_reference(ledger):
    from random import Random

    client, first = ledger
    budget_key = encode(first.key("BUDGET#" + first.month))
    limit = 1800
    client.update_item(
        TableName="ledger", Key=budget_key, UpdateExpression="SET available_nano = :limit",
        ExpressionAttributeValues=encode({":limit": limit}),
    )
    rand = Random(149110)
    available, reserved, settled = limit, 0, 0
    outstanding = []
    for index in range(32):
        if outstanding and rand.choice((True, False)):
            hold = outstanding.pop()
            inputs, outputs = rand.randrange(101), rand.randrange(11)
            charge = 2 * inputs + 7 * outputs
            hold.settle(client, "ledger", inputs, outputs)
            available += 270 - charge
            reserved -= 270
            settled += charge
        else:
            hold = replace(first, attempt=f"random-{index}")
            if available < 270:
                with pytest.raises(HTTPException) as error:
                    hold.reserve(client, "ledger")
                assert error.value.status_code == 402
            else:
                hold.reserve(client, "ledger")
                available -= 270
                reserved += 270
                outstanding.append(hold)
        row = balance(client, first)
        assert (row.get("available_nano", 0), row.get("reserved_nano", 0), row.get("settled_nano", 0)) == (
            available, reserved, settled,
        )


def test_inspection_checks_outbox_and_redis_without_mutating(ledger):
    from unittest.mock import Mock

    from reconciliation.main import inspect_month

    client, hold = ledger
    cache = Mock()
    cache.get.return_value = b"0.000000270"
    hold.reserve(client, "ledger")
    hold.settle(client, "ledger", 10, 3)
    assert inspect_month(client, cache, "ledger", hold.team, hold.month) == {
        "missing_outbox": 0, "redis_limit_drift": False,
    }
    client.delete_item(TableName="ledger", Key=encode(hold.key("OUTBOX#r")))
    cache.get.return_value = b"0.000000229"
    assert inspect_month(client, cache, "ledger", hold.team, hold.month) == {
        "missing_outbox": 1, "redis_limit_drift": True,
    }
    cache.set.assert_not_called()


@pytest.mark.parametrize("value", ["NaN", "-1", "1e29", "1e-10", "invalid", "1.0000000001"])
def test_budget_policy_rejects_inexact_or_unsupported_currency(value):
    from gateway.budget.policy import usd_to_nano

    with pytest.raises(ValueError, match="Invalid requested limit"):
        usd_to_nano(value)


@pytest.mark.parametrize("value,expected", [("0", 0), ("0.000000001", 1), ("2.5", 2500000000)])
def test_budget_policy_converts_exact_nanodollars(value, expected):
    from gateway.budget.policy import usd_to_nano

    assert usd_to_nano(value) == expected


@pytest.mark.asyncio
async def test_stale_approval_does_not_overwrite_competing_reservation(ledger, monkeypatch):
    from datetime import datetime, timezone
    from unittest.mock import AsyncMock

    from gateway.budget.governance import approve_budget_request, create_budget_request
    from gateway.budget.policy import BudgetPolicyConflict

    client, original = ledger
    hold = replace(original, month=datetime.now(timezone.utc).strftime("%Y-%m"))
    key = encode(hold.key("BUDGET#" + hold.month))
    client.put_item(TableName="ledger", Item={**key, **encode({"available_nano": 270})})
    request = await create_budget_request(client, "ledger", hold.team, "key", 0.000000270, 0.000000600, "more")
    request_key = encode(hold.key("REQUEST#" + request.created_at))
    transaction = client.transact_write_items
    with monkeypatch.context() as scoped:
        def race(**kwargs):
            scoped.setattr(client, "transact_write_items", transaction)
            hold.reserve(client, "ledger")
            return transaction(**kwargs)

        scoped.setattr(client, "transact_write_items", race)
        cache = AsyncMock()
        args = client, cache, "ledger", hold.team, "REQUEST#" + request.created_at, "admin", "approved"
        with pytest.raises(BudgetPolicyConflict, match="changed during approval"):
            await approve_budget_request(*args)
        cache.set.assert_not_awaited()
        assert client.get_item(TableName="ledger", Key=request_key)["Item"]["status"] == {"S": "pending"}
    assert (await approve_budget_request(*args)).status == "approved"
    row = client.get_item(TableName="ledger", Key=key)["Item"]
    assert row["available_nano"] == {"N": "330"}
    assert row["reserved_nano"] == {"N": "270"}
    next_request = await create_budget_request(client, "ledger", hold.team, "key", 0.000000270, 0.000000500, "stale")
    with pytest.raises(BudgetPolicyConflict, match="no longer increases"):
        await approve_budget_request(client, cache, "ledger", hold.team, "REQUEST#" + next_request.created_at, "admin")


@pytest.mark.parametrize(
    "row,message",
    [
        ({}, "initialized"),
        ({"available_nano": {"N": "1.5"}}, "invalid amounts"),
    ],
)
def test_budget_policy_rejects_missing_or_corrupt_ledger(row, message):
    from gateway.budget.policy import BudgetPolicyConflict, monthly_amounts

    with pytest.raises(BudgetPolicyConflict, match=message):
        monthly_amounts(row)


def test_authoritative_zero_releases_hold_but_unknown_usage_does_not(ledger):
    client, hold = ledger
    hold.reserve(client, "ledger")
    assert hold.settle(client, "ledger", 0, None) is None
    assert balance(client, hold)["reserved_nano"] == 270
    assert hold.settle(client, "ledger", 0, 0) == 0
    assert balance(client, hold) == {
        "available_nano": 270, "reserved_nano": 0, "settled_nano": 0,
    }
    outbox = client.get_item(TableName="ledger", Key=encode(hold.key("OUTBOX#r")))["Item"]
    assert outbox["cost_nano"] == {"N": "0"}


@pytest.mark.asyncio
@pytest.mark.parametrize("late_write", [False, True])
async def test_isolated_backup_restore_and_replay(ledger, late_write):
    import asyncio
    from unittest.mock import AsyncMock
    from consumer.handler import project
    from gateway.models import UsageEvent
    from relay.main import drain
    from scripts.restore_checks import verify_table, verify_drain, recovery_window
    from scripts.verify_ledger import read_rows

    client, hold = ledger
    resource = boto3.resource("dynamodb", region_name="us-east-1")
    source = resource.Table("ledger")
    target = resource.Table("ledger-rehearsal")
    source.update_item(
        Key=hold.key("BUDGET#" + hold.month),
        UpdateExpression="SET available_nano = :limit",
        ExpressionAttributeValues={":limit": 810},
    )
    journal = []
    events = []

    def settle(identity):
        item = replace(hold, attempt=identity, request_id="request-" + identity)
        item.reserve(client, source.name)
        item.mark_dispatch(client, source.name)
        item.settle(client, source.name, 10, 3)
        journal.append(
            dict(
                attempt_id=identity,
                provider="mock",
                model="text",
                input_tokens=10,
                output_tokens=3,
                cost_nano=41,
            )
        )

    async def flush(table):
        async def deliver(topic, key, value, headers):
            event = UsageEvent.model_validate(value)
            events.append(event)
            project(client, table.name, event)

        producer = AsyncMock()
        producer.send_and_wait.side_effect = deliver
        await drain(client, table.name, producer, asyncio.Event())

    settle("first")
    await flush(source)
    settle("pending")
    snapshot = source.scan(ConsistentRead=True)["Items"]
    backup = client.create_backup(TableName=source.name, BackupName="offline-drill")[
        "BackupDetails"
    ]["BackupArn"]
    if late_write:
        settle("late")
    before = source.scan(ConsistentRead=True)["Items"]
    client.restore_table_from_backup(TargetTableName=target.name, BackupArn=backup)
    description = client.describe_table(TableName=target.name)["Table"]
    arn = source.table_arn.rsplit("/", 1)[0] + "/" + target.name
    verify_table(description, source.table_arn, backup, arn)
    assert target.scan(ConsistentRead=True)["Items"] == snapshot
    recovered = [
        row["attempt"]
        for row in read_rows(target, hold.team)
        if row["SK"].startswith("ATTEMPT#") and row["state"] == "settled"
    ]
    writes = [(entry["attempt_id"], i * 100) for i, entry in enumerate(journal, 1)]
    fault = writes[-1][1] + 50
    window = recovery_window(
        writes,
        recovered,
        fault_ms=fault,
        ready_ms=fault + 200,
        audited_ms=fault + 250,
        rto_ms=200,
        rpo_ms=100,
    )
    assert window["frontier"] == "pending"
    assert window["missing"] == (["late"] if late_write else [])
    assert window["point_gap_ms"] == (150 if late_write else 50)
    assert window["within_rpo"] is not late_write

    def check(dispatches):
        return verify_drain(target, hold.team, hold.month, 810, dispatches)

    with pytest.raises(ValueError, match="ledger mismatch"):
        check(journal[:2])
    await flush(target)
    assert [event.attempt_id for event in events] == ["first", "pending"]
    for event in events:
        project(client, target.name, event)
    await flush(target)
    assert len(events) == 2
    assert check(journal[:2])["settled_nano"] == 82
    if late_write:
        with pytest.raises(ValueError, match="ledger mismatch"):
            check(journal)
    else:
        assert check(journal)["passed"]
    target.update_item(
        Key={"PK": "KEY#" + hold.key_id, "SK": "METADATA"},
        UpdateExpression="SET #used = :wrong",
        ExpressionAttributeNames={"#used": "committed_" + hold.month},
        ExpressionAttributeValues={":wrong": 83},
    )
    with pytest.raises(ValueError, match="key balance mismatch"):
        check(journal[:2])
    assert source.scan(ConsistentRead=True)["Items"] == before


@pytest.mark.asyncio
async def test_restore_budget_and_bounded_replay(ledger, socket_path, monkeypatch):
    import asyncio
    import json
    from decimal import Decimal
    from unittest.mock import AsyncMock
    from aiokafka import TopicPartition
    from fastapi import HTTPException
    from redis.asyncio import Redis
    from consumer import main as consumer
    from consumer.handler import project
    from gateway.middleware import budget
    from relay.main import drain
    from scripts.restore_checks import verify_drain
    from scripts.restore_replay import replay_plan
    from scripts.verify_ledger import read_rows

    client, hold = ledger
    resource = boto3.resource("dynamodb", region_name="us-east-1")
    source = resource.Table("ledger")
    target = resource.Table("ledger-replay")
    month = hold.month
    source.update_item(
        Key=hold.key("BUDGET#" + month),
        UpdateExpression="SET available_nano = :limit",
        ExpressionAttributeValues={":limit": 360},
    )
    records = []
    dispatches = []

    async def publish(topic, key, value, headers):
        records.append(
            SimpleNamespace(
                topic=topic,
                key=key.encode(),
                value=json.dumps(value).encode(),
                partition=1,
                offset=40 + len(records),
            )
        )

    producer = AsyncMock()
    producer.send_and_wait.side_effect = publish

    async def settle(identity):
        item = replace(hold, attempt=identity, request_id="req-" + identity)
        item.reserve(client, source.name)
        item.mark_dispatch(client, source.name)
        item.settle(client, source.name, 10, 3)
        dispatches.append(
            dict(
                attempt_id=identity,
                provider="mock",
                model="text",
                input_tokens=10,
                output_tokens=3,
                cost_nano=41,
            )
        )
        await drain(client, source.name, producer, asyncio.Event())

    await settle("projected")
    project(client, source.name, consumer.decode_usage(records[0].value))
    await settle("unprojected")
    topic = records[0].topic
    checkpoint = {0: (8, 8), 1: (40, 42)}
    arn = client.create_backup(TableName=source.name, BackupName="offline-offsets")[
        "BackupDetails"
    ]["BackupArn"]
    await settle("after-backup")
    client.restore_table_from_backup(TargetTableName=target.name, BackupArn=arn)
    assert [m.offset for m in records] == [40, 41, 42]

    async with Redis(unix_socket_path=socket_path) as cache:
        cache_key = f"budget:recovered:{hold.team}:{month}"
        args = (
            3,
            f"usage:{hold.team}:{month}",
            f"budget:limit:{hold.team}",
            cache_key,
            "CHECK",
            str(hold.dollars),
        )
        sha = await cache.script_load(budget.BUDGET_SCRIPT)
        assert await cache.evalsha(sha, *args) == -2
        assert await budget.recover_budget(cache, client, target.name, hold, cache_key)
        assert Decimal((await cache.get(cache_key)).decode()) == Decimal("0.000000278")
        assert 0 < await cache.ttl(cache_key) <= budget.RECOVERED_BUDGET_SECONDS
        assert await cache.evalsha(sha, *args) == 1
        # Source has only 237 nano-USD left. It must not be used for the restore.
        assert not await budget.recover_budget(
            cache, client, source.name, hold, "source-control"
        )
        assert await cache.evalsha(sha, *args) == 1
        with pytest.raises(HTTPException) as exc:
            await budget.recover_budget(
                cache,
                client,
                target.name,
                replace(hold, month="2025-11"),
                "other-month",
            )
        assert exc.value.status_code == 503 and not await cache.exists("other-month")

    rows = list(read_rows(target, hold.team))
    outboxes = [r for r in rows if r["SK"].startswith("OUTBOX#")]
    retained = {0: (5, 9), 1: (39, 43)}

    def plan(messages, windows=checkpoint):
        return replay_plan(topic, windows, retained, messages, outboxes)

    with pytest.raises(ValueError, match="ledger mismatch"):
        verify_drain(target, hold.team, month, 360, dispatches[:2])
    with pytest.raises(ValueError, match="unexpected replay"):
        plan(records)
    with pytest.raises(ValueError, match="missing settlement"):
        plan([], {0: (8, 8), 1: (43, 43)})
    with pytest.raises(ValueError, match="incomplete replay"):
        plan(records[:1])
    with pytest.raises(ValueError, match="differs"):
        plan(
            [
                records[0],
                SimpleNamespace(**(vars(records[1]) | {"value": records[2].value})),
            ]
        )
    for bounds in [(38, 42), (40, 44), (42, 40), (True, 42)]:
        with pytest.raises(ValueError, match="unsafe offset"):
            plan([], {0: (8, 8), 1: bounds})
    with pytest.raises(ValueError, match="partition inventory"):
        plan(records[:2], {1: (40, 42)})
    for change in (dict(offset=42), dict(partition=0), dict(topic="other")):
        with pytest.raises(ValueError, match="unexpected replay"):
            plan([records[0], SimpleNamespace(**(vars(records[1]) | change))])
    altered = json.loads(records[1].value)
    altered["model"] = "different"
    for change in (dict(key=b"other"), dict(value=json.dumps(altered).encode())):
        with pytest.raises(ValueError, match="differs"):
            plan([records[0], SimpleNamespace(**(vars(records[1]) | change))])
    duplicate = SimpleNamespace(**(vars(records[1]) | dict(offset=42)))
    assert plan([*records[:2], duplicate], {0: (8, 8), 1: (40, 43)})["duplicates"] == 1
    result = plan(records[:2])
    assert result["settlements"] == 2
    partition = TopicPartition(topic, 1)
    start, stop = result["windows"][1]
    batch = [m for m in records if start <= m.offset < stop]
    commits = []

    async def handle(event):
        project(client, target.name, event)

    monkeypatch.setattr(consumer, "handle_event", handle)

    async def run_batch():
        shutdown = asyncio.Event()
        reader = AsyncMock()
        reader.getmany.return_value = {partition: batch}

        async def commit(offsets):
            position = offsets[partition]
            identity = "projected" if position == 41 else "unprojected"
            assert "Item" in target.get_item(
                Key=hold.key("PROCESSED#" + identity), ConsistentRead=True
            )
            commits.append(position)
            if position == stop:
                shutdown.set()

        reader.commit.side_effect = commit
        await asyncio.wait_for(
            consumer._consume_batch(
                reader, shutdown, AsyncMock(), "unused", consumer.AssignmentFence()
            ),
            5,
        )

    await run_batch()
    await run_batch()
    assert commits == [41, 42, 41, 42]
    assert (
        verify_drain(target, hold.team, month, 360, dispatches[:2])["settled_nano"]
        == 82
    )
    assert len(records) == 3
