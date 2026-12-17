"""Run fault drills using the disposable Compose stack and synthetic tenants."""

import asyncio
import json
import os
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import boto3
import httpx
import redis
from aiokafka import AIOKafkaConsumer, AIOKafkaProducer, TopicPartition
from aiokafka.admin import AIOKafkaAdminClient
from botocore.config import Config
from botocore.exceptions import (
    ConnectTimeoutError,
    EndpointConnectionError,
    ReadTimeoutError,
)

from consumer import handler, main as worker
from contention import CHARGE, GATEWAYS, HOLD, MOCK, chat, seed, snapshot
from gateway.budget.ledger import OUTBOX_AGE_PREFIX, OUTBOX_CAPACITY, encode
from gateway.auth.key_management import lookup_id
from gateway.auth.rbac import Role
from gateway.models import UsageEvent
from probe import KAFKA_BROKER, KAFKA_TOPIC, redis_probe_token, wait_commit
from relay import main as relay
from scripts.init_dynamodb import TABLE_NAME, get_dynamodb_client
from scripts.init_kafka import create_usage_topic
from scripts.verify_ledger import audit, read_rows
from scripts.virtual_key import issue, revoke

KAFKA_TEAM = "broker-outage"
DYNAMO_TEAM = "reservation-throttled"
PROJECTION_TEAM = "dynamo-outage-projection"
PROJECTION_TOPIC = "integration.dynamo-outage"
PROJECTION_GROUP = "dynamo-outage-probe"
PROJECTION_PARTITION = TopicPartition(PROJECTION_TOPIC, 0)
FIXTURE_TOKEN = "fixture:dynamo-outage:token"
REVOKED_FIXTURE_TOKEN = "fixture:dynamo-outage:revoked-token"
RELAY_CRASH = 87
DYNAMO_REJECTED = 88


def fixture_scope():
    return get_dynamodb_client().Table(TABLE_NAME), datetime.now(timezone.utc).strftime(
        "%Y-%m"
    )


def outbox_rows(table, team):
    return [row for row in read_rows(table, team) if row["SK"].startswith("OUTBOX#")]


def capacity(table, team, count, aged):
    rows = {row["SK"]: row for row in read_rows(table, team)}
    assert rows.get(OUTBOX_CAPACITY, {}).get("outstanding", 0) == count
    assert sum(key.startswith(OUTBOX_AGE_PREFIX) for key in rows) == aged


async def wait_audit(table, team, month, budget, attempts):
    async with asyncio.timeout(35):
        while True:
            result = audit(
                read_rows(table, team), team, month, budget, expected_attempts=attempts
            )
            if result["passed"]:
                assert result["settled_nano"] == attempts * CHARGE
                capacity(table, team, 0, 0)
                return result
            await asyncio.sleep(0.25)


async def kafka_offline():
    table, month = fixture_scope()
    budget = 4 * HOLD
    tokens = seed(table, month, KAFKA_TEAM, budget, None)
    async with httpx.AsyncClient(timeout=12) as http:
        before = (await http.get(MOCK + "/calls")).json()
        for gateway, token in zip(GATEWAYS, tokens):
            response = await chat(http, gateway, token)
            assert response.status_code == 200, (
                gateway,
                response.status_code,
                response.json().get("detail"),
            )
        for gateway, token in zip(GATEWAYS, tokens):
            blocked = await chat(http, gateway, token)
            assert blocked.status_code == 503, blocked.status_code
            assert blocked.json()["detail"] == "Usage reporting backlog is full"
        assert (await http.get(MOCK + "/calls")).json() == {
            **before,
            "json": before["json"] + 2,
        }
    assert snapshot(table, KAFKA_TEAM, month) == (budget - 2 * CHARGE, 0, 2 * CHARGE)
    rows = list(read_rows(table, KAFKA_TEAM))
    assert sum(row["SK"].startswith("ATTEMPT#") for row in rows) == 2
    assert not any(row["SK"].startswith(("USAGE#", "PROCESSED#")) for row in rows)
    outbox = outbox_rows(table, KAFKA_TEAM)
    assert [row["state"] for row in outbox] == ["pending", "pending"]
    assert all(row["GSI1PK"] in relay.OUTBOX_INDEX_PARTITIONS for row in outbox)
    capacity(table, KAFKA_TEAM, 2, 2)
    print(
        "Kafka stopped: two durably settled pending events, two blocked requests, capacity 2"
    )


async def crash_relay_after_ack():
    table, _ = fixture_scope()
    row = outbox_rows(table, KAFKA_TEAM)[0]
    key = encode({"PK": row["PK"], "SK": row["SK"]})
    relay.LEASE_SECONDS = 4
    async with AIOKafkaProducer(
        bootstrap_servers=KAFKA_BROKER,
        acks="all",
        enable_idempotence=True,
        key_serializer=str.encode,
        value_serializer=lambda value: json.dumps(value).encode(),
    ) as producer:
        send = producer.send_and_wait

        async def exit_after_ack(*args, **kwargs):
            result = await send(*args, **kwargs)
            print(
                f"Relay stopped after Kafka acknowledged partition {result.partition} offset {result.offset}",
                flush=True,
            )
            os._exit(RELAY_CRASH)

        client = boto3.client("dynamodb", endpoint_url=os.environ["DYNAMODB_ENDPOINT"])
        await relay.deliver(
            client, TABLE_NAME, key, SimpleNamespace(send_and_wait=exit_after_ack)
        )
    raise AssertionError("Relay did not publish the pending record")


async def kafka_recovered():
    started = time.monotonic()
    table, month = fixture_scope()
    budget = 4 * HOLD
    result = await wait_audit(table, KAFKA_TEAM, month, budget, 2)
    rows = outbox_rows(table, KAFKA_TEAM)
    assert all("GSI1PK" not in row and "GSI1SK" not in row for row in rows)
    assert sorted(row["deliveries"] for row in rows) == [1, 2]
    expected = {row["event_id"]: int(row["deliveries"]) for row in rows}
    admin = AIOKafkaAdminClient(bootstrap_servers=KAFKA_BROKER)
    try:
        await admin.start()
        counts = Counter()
        payloads = {}
        latest = {}
        async with (
            asyncio.timeout(30),
            AIOKafkaConsumer(
                KAFKA_TOPIC,
                bootstrap_servers=KAFKA_BROKER,
                group_id=None,
                enable_auto_commit=False,
                auto_offset_reset="earliest",
            ) as reader,
        ):
            while counts != expected:
                for records in (await reader.getmany(timeout_ms=500)).values():
                    for record in records:
                        payload = json.loads(record.value)
                        if payload["team_id"] != KAFKA_TEAM:
                            continue
                        event = payload["event_id"]
                        assert event in expected
                        counts[event] += 1
                        assert counts[event] <= expected[event]
                        assert payload == payloads.setdefault(event, payload)
                        latest[record.partition] = record
            for record in latest.values():
                await wait_commit(admin, record)
    finally:
        await admin.close()

    token = redis_probe_token(table, KAFKA_TEAM)
    async with httpx.AsyncClient(timeout=12) as http:
        (await chat(http, GATEWAYS[1], token)).raise_for_status()
    final = await wait_audit(table, KAFKA_TEAM, month, budget, 3)
    print(
        json.dumps(
            {
                "case": "kafka-recovered",
                "replay_ms": round((time.monotonic() - started) * 1000),
                "deliveries": sum(counts.values()),
                "before_new_admission": result,
                "audit": final,
            }
        )
    )


async def dynamo_prepare():
    table, month = fixture_scope()
    (token,) = seed(table, month, DYNAMO_TEAM, HOLD, None, key_count=1)
    revoked = issue(table, DYNAMO_TEAM, Role.DEVELOPER)
    revoke(table, DYNAMO_TEAM, lookup_id(revoked))
    with redis.from_url(os.environ["REDIS_URL"]) as cache:
        cache.set(FIXTURE_TOKEN, token, ex=300)
        cache.set(REVOKED_FIXTURE_TOKEN, revoked, ex=300)
    assert await create_usage_topic(topic_name=PROJECTION_TOPIC, num_partitions=1)


def dynamo_token(key=FIXTURE_TOKEN):
    with redis.from_url(os.environ["REDIS_URL"], decode_responses=True) as cache:
        token = cache.get(key)
    assert token
    return token


async def projection_offset(admin):
    offsets = await admin.list_consumer_group_offsets(
        PROJECTION_GROUP, partitions=[PROJECTION_PARTITION]
    )
    return (
        offsets[PROJECTION_PARTITION].offset if PROJECTION_PARTITION in offsets else -1
    )


def projection_exists(table):
    rows = list(read_rows(table, PROJECTION_TEAM))
    if not rows:
        return False
    assert len(rows) == 3
    assert sum(row["SK"].startswith("PROCESSED#") for row in rows) == 1
    assert sum(row["SK"].startswith("USAGE#") for row in rows) == 1
    (spend,) = [row for row in rows if row["SK"].startswith("SPEND#")]
    assert spend["total_requests"] == 1 and spend["total_tokens"] == 13
    assert spend["total_spend_usd"] == Decimal(CHARGE).scaleb(-9)
    return True


async def projection_worker(mode):
    return await asyncio.create_subprocess_exec(sys.executable, "-m", "outages", mode)


async def dynamo_offline():
    token = dynamo_token()
    async with httpx.AsyncClient(timeout=15) as http:
        before = (await http.get(MOCK + "/calls")).json()
        assert (await http.get(GATEWAYS[0] + "/health/live")).status_code == 200
        assert (await http.get(GATEWAYS[0] + "/health/ready")).status_code == 503
        assert (await chat(http, GATEWAYS[0], token)).status_code == 503
        revoked = await chat(http, GATEWAYS[1], dynamo_token(REVOKED_FIXTURE_TOKEN))
        assert revoked.status_code == 503
        assert (await http.get(MOCK + "/calls")).json() == before
    event = UsageEvent(
        request_id="outage-projection",
        team_id=PROJECTION_TEAM,
        key_id="fixture",
        model="fixture",
        timestamp=datetime.now(timezone.utc).isoformat(),
        prompt_tokens=10,
        completion_tokens=3,
        cost_nano=CHARGE,
    )
    async with AIOKafkaProducer(bootstrap_servers=KAFKA_BROKER, acks="all") as producer:
        record = await producer.send_and_wait(
            PROJECTION_TOPIC, event.model_dump_json().encode(), partition=0
        )
        assert record.offset == 0
    proc = await projection_worker("projection-reject")
    try:
        assert await asyncio.wait_for(proc.wait(), timeout=25) == DYNAMO_REJECTED
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    admin = AIOKafkaAdminClient(bootstrap_servers=KAFKA_BROKER)
    try:
        await admin.start()
        assert await projection_offset(admin) == -1
    finally:
        await admin.close()
    print("DynamoDB paused: ready 503, chat 503, no dispatch and no consumer offset")


async def dynamo_recovered():
    started = time.monotonic()
    table, month = fixture_scope()
    token = dynamo_token()
    # The server can finish the in-flight transaction after a client timeout.
    # Either durable outcome still requires offset replay.
    committed_before_replay = projection_exists(table)
    assert snapshot(table, DYNAMO_TEAM, month) == (HOLD, 0, 0)
    capacity(table, DYNAMO_TEAM, 0, 0)
    async with httpx.AsyncClient(timeout=12) as http:
        async with asyncio.timeout(12):
            while (await http.get(GATEWAYS[0] + "/health/ready")).status_code != 200:
                await asyncio.sleep(0.25)
        before = (await http.get(MOCK + "/calls")).json()
        revoked = await chat(http, GATEWAYS[1], dynamo_token(REVOKED_FIXTURE_TOKEN))
        assert revoked.status_code == 401
        denied = await chat(http, GATEWAYS[0], token)
        assert (
            denied.status_code == 503
            and denied.json()["detail"] == "Budget reservation unconfirmed"
        )
        assert (await http.get(MOCK + "/calls")).json() == before
        assert not any(
            row["SK"].startswith("ATTEMPT#") for row in read_rows(table, DYNAMO_TEAM)
        )
        capacity(table, DYNAMO_TEAM, 0, 0)
        (await chat(http, GATEWAYS[0], token)).raise_for_status()
        assert (await http.get(MOCK + "/calls")).json() == {
            **before,
            "json": before["json"] + 1,
        }
    result = await wait_audit(table, DYNAMO_TEAM, month, HOLD, 1)
    admin = AIOKafkaAdminClient(bootstrap_servers=KAFKA_BROKER)
    proc = None
    try:
        await admin.start()
        assert await projection_offset(admin) == -1
        proc = await projection_worker("projection-resume")
        async with asyncio.timeout(25):
            while await projection_offset(admin) != 1:
                assert proc.returncode is None
                await asyncio.sleep(0.25)
        assert projection_exists(table)
    finally:
        if proc is not None and proc.returncode is None:
            proc.terminate()
            await asyncio.wait_for(proc.wait(), timeout=15)
        await admin.close()
    assert proc is not None and proc.returncode == 0
    print(
        json.dumps(
            {
                "case": "dynamo-recovered",
                "recovery_ms": round((time.monotonic() - started) * 1000),
                "projection_offset": 1,
                "projection_committed_before_replay": committed_before_replay,
                "audit": result,
            }
        )
    )


def run_projection(mode):
    worker.KAFKA_TOPIC = PROJECTION_TOPIC
    worker.KAFKA_GROUP_ID = PROJECTION_GROUP
    client = boto3.client(
        "dynamodb",
        endpoint_url=os.environ["DYNAMODB_ENDPOINT"],
        config=Config(
            connect_timeout=1, read_timeout=2, retries={"total_max_attempts": 1}
        ),
    )
    handler._client = lambda: client
    try:
        worker.main()
    except (ConnectTimeoutError, EndpointConnectionError, ReadTimeoutError):
        if mode == "projection-reject":
            sys.exit(DYNAMO_REJECTED)
        raise


if __name__ == "__main__":
    if (
        not __debug__
        or os.getenv("DYNAMODB_ENDPOINT") != "http://dynamo:8000"
        or KAFKA_BROKER != "kafka:9092"
    ):
        raise SystemExit(
            "Requires the isolated integration stack with assertions enabled"
        )
    mode = sys.argv[1]
    if mode in ("projection-reject", "projection-resume"):
        run_projection(mode)
    else:
        scenarios = {
            "kafka-offline": kafka_offline,
            "relay-crash": crash_relay_after_ack,
            "kafka-recovered": kafka_recovered,
            "dynamo-prepare": dynamo_prepare,
            "dynamo-offline": dynamo_offline,
            "dynamo-recovered": dynamo_recovered,
        }
        asyncio.run(scenarios[mode]())
