"""Run only in the disposable integration stack, with no real provider credentials."""

import asyncio
import json
import os
import sys
import time
from datetime import datetime, timezone
from decimal import Decimal

import httpx
import redis
from aiokafka import AIOKafkaConsumer, AIOKafkaProducer, TopicPartition
from aiokafka.admin import AIOKafkaAdminClient
from botocore.exceptions import EndpointConnectionError

from consumer.main import KAFKA_BROKER, KAFKA_GROUP_ID, KAFKA_TOPIC
from gateway.auth.key_management import generate_virtual_key, lookup_id
from scripts.init_dynamodb import TABLE_NAME, create_table, get_dynamodb_client
from scripts.init_kafka import provision_reporting_topics
from scripts.verify_ledger import audit, read_rows

TEAM = "integration"
LIMIT = 311  # Two 41 nano-USD charges. Third reservation of 270 must fail.
REDIS_RECOVERY_TEAM = "redis-recovery"
REDIS_RECOVERY_LIMIT = 352  # One charge before the restart, two after it.


def initialize():
    db = get_dynamodb_client()
    for _ in range(30):
        try:
            db.meta.client.list_tables()
            break
        except EndpointConnectionError:
            time.sleep(1)
    else:
        raise RuntimeError("DynamoDB Local did not start")
    create_table(db)
    if not asyncio.run(provision_reporting_topics()):
        raise RuntimeError("Kafka topic initialization failed")


def chat_body():
    return {
        "model": "gpt-4o",
        "max_completion_tokens": 10,
        "messages": [{"role": "user", "content": "integration fixture"}],
    }


def redis_probe_token(table, team):
    token = generate_virtual_key()
    key = {"PK": "KEY#" + lookup_id(token), "SK": "METADATA"}
    table.put_item(Item={**key, "team_id": team, "role": "Admin", "status": "active"})
    return token


def redis_outage():
    table = get_dynamodb_client().Table(TABLE_NAME)
    team = "redis-outage"
    token = redis_probe_token(table, team)
    with httpx.Client(timeout=20) as http:
        calls = http.get("http://mock:8080/calls").json()
        for hostname in ("gateway", "gateway-peer"):
            url = f"http://{hostname}:8000"
            assert http.get(url + "/health/live").status_code == 200
            assert http.get(url + "/health/ready").status_code == 503
            response = http.post(
                url + "/v1/chat/completions",
                json=chat_body(),
                headers={"Authorization": "Bearer " + token},
            )
            assert response.status_code == 503
            assert response.json()["error"]["code"] == "admission_unavailable"
        assert http.get("http://mock:8080/calls").json() == calls
    assert not list(read_rows(table, team))
    print(
        "Redis unavailable: live 200, ready 503, chat 503, no holds or provider calls"
    )


def prepare_redis_recovery():
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    table = get_dynamodb_client().Table(TABLE_NAME)
    table.put_item(
        Item={
            "PK": "TEAM#" + REDIS_RECOVERY_TEAM,
            "SK": "BUDGET#" + month,
            "available_nano": REDIS_RECOVERY_LIMIT,
        }
    )
    token = redis_probe_token(table, REDIS_RECOVERY_TEAM)
    response = httpx.post(
        "http://gateway:8000/v1/chat/completions",
        json=chat_body(),
        headers={"Authorization": "Bearer " + token},
        timeout=10,
    )
    response.raise_for_status()


def redis_recovery():
    started = time.monotonic()
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    team = REDIS_RECOVERY_TEAM
    table = get_dynamodb_client().Table(TABLE_NAME)
    token = redis_probe_token(table, team)
    gateway = "http://gateway:8000"
    peer = "http://gateway-peer:8000"
    mock = "http://mock:8080/calls"
    recovered_key = f"budget:recovered:{team}:{month}"
    with (
        httpx.Client(timeout=5, headers={"Authorization": "Bearer " + token}) as http,
        redis.from_url(os.environ["REDIS_URL"]) as cache,
    ):
        for host in (gateway, peer):
            for _ in range(20):
                if http.get(host + "/health/ready").status_code == 200:
                    break
                time.sleep(0.25)
            else:
                raise AssertionError(f"{host} stayed unready after Redis restart")
        ready_ms = round((time.monotonic() - started) * 1000)
        before = http.get(mock).json()
        assert not cache.exists("budget:limit:" + team, recovered_key)
        path = "/v1/chat/completions"
        first = http.post(gateway + path, json=chat_body())
        first.raise_for_status()
        assert Decimal(cache.get(recovered_key).decode()) == Decimal("0.000000311")

        # Exercise the request reload path directly, with no readiness poll.
        cache.script_flush()
        cache.set(recovered_key, "0")
        second = http.post(peer + path, json=chat_body())
        second.raise_for_status()
        assert cache.ttl(recovered_key) > 0

        # A permissive snapshot cannot admit beyond the durable remaining amount.
        cache.set(recovered_key, "1")
        assert http.post(gateway + path, json=chat_body()).status_code == 402
        assert http.get(mock).json() == {
            "json": before["json"] + 2,
            "stream": before["stream"],
        }

    for _ in range(40):
        result = audit(
            read_rows(table, team),
            team,
            month,
            REDIS_RECOVERY_LIMIT,
            expected_attempts=3,
        )
        if result["passed"]:
            break
        time.sleep(0.25)
    assert result["passed"] and result["settled_nano"] == 123, result
    print(json.dumps({"case": "redis-recovery", "ready_ms": ready_ms, "audit": result}))


def exercise_gateway(http):
    body = chat_body()
    path = "/v1/chat/completions"
    # Measure client wall time against the isolated, uncached mock stack.
    started = time.perf_counter()
    regular = http.post(path, json=body)
    json_ms = (time.perf_counter() - started) * 1000
    regular.raise_for_status()
    assert regular.json()["choices"][0]["message"]["content"] == "fixture"
    assert regular.json()["usage"]["total_tokens"] == 13
    started = time.perf_counter()
    with http.stream("POST", path, json={**body, "stream": True}) as stream:
        stream.raise_for_status()
        assert stream.headers["content-type"].startswith("text/event-stream")
        frames = [line[6:] for line in stream.iter_lines() if line.startswith("data: ")]
        stream_ms = (time.perf_counter() - started) * 1000
        assert frames[-1] == "[DONE]" and frames.count("[DONE]") == 1
        chunks = [json.loads(frame) for frame in frames[:-1]]
        assert (
            "".join(c["choices"][0]["delta"].get("content", "") for c in chunks)
            == "fixture"
        )
        assert chunks[-1]["usage"]["total_tokens"] == 13
    assert http.post(path, json=body).status_code == 402
    assert httpx.get("http://mock:8080/calls").json() == {"json": 1, "stream": 1}
    print(
        "Uncached mock baseline",
        json.dumps({"json_ms": round(json_ms, 2), "stream_ms": round(stream_ms, 2)}),
    )
    return {regular.headers["x-request-id"], stream.headers["x-request-id"]}


async def wait_commit(admin, record):
    partition = TopicPartition(KAFKA_TOPIC, record.partition)
    for _ in range(60):
        offsets = await admin.list_consumer_group_offsets(
            KAFKA_GROUP_ID, partitions=[partition]
        )
        if partition in offsets and offsets[partition].offset > record.offset:
            return
        await asyncio.sleep(0.5)
    raise TimeoutError("Reporting consumer did not commit the expected offset")


async def replay(request_ids):
    admin = AIOKafkaAdminClient(bootstrap_servers=KAFKA_BROKER)
    try:
        await admin.start()
        async with AIOKafkaConsumer(
            KAFKA_TOPIC,
            bootstrap_servers=KAFKA_BROKER,
            group_id=None,
            enable_auto_commit=False,
            auto_offset_reset="earliest",
        ) as reader:
            records = [await reader.getone() for _ in range(2)]
        events = [json.loads(record.value) for record in records]
        assert {event["request_id"] for event in events} == request_ids
        attempt_ids = {event["attempt_id"] for event in events}
        assert len(attempt_ids) == 2 and attempt_ids.isdisjoint(request_ids)
        assert all(event["event_id"] == event["attempt_id"] + "#settled" for event in events)
        assert all(
            event["schema_version"] == 1
            and event["currency"] == "USD"
            and event["provider"] == "anthropic"
            and event["price_version"]
            and event["traceparent"]
            for event in events
        )
        for record in records:
            assert record.key == TEAM.encode()
            assert dict(record.headers).get("traceparent")
            await wait_commit(admin, record)
        async with AIOKafkaProducer(
            bootstrap_servers=KAFKA_BROKER, acks="all"
        ) as producer:
            original = records[0]
            duplicate = await producer.send_and_wait(
                KAFKA_TOPIC,
                key=original.key,
                value=original.value,
                partition=original.partition,
                headers=original.headers,
            )
        await wait_commit(admin, duplicate)
        print("Both original offsets and the replay offset committed")
    finally:
        await admin.close()


def verify_audit_discrepancies(rows, month, journal):
    usage = next(row for row in rows if row["SK"].startswith("USAGE#"))
    fault_cases = {
        "missing_attempt": (
            [row for row in rows if row["SK"] != "ATTEMPT#" + journal[0]["attempt_id"]],
            journal,
        ),
        "duplicate_usage": (rows + [dict(usage, SK=usage["SK"] + "-duplicate")], journal),
        "dispatch_mismatch": (rows, [dict(journal[0], cost_nano=42), *journal[1:]]),
        "stale_pending_count": ([
            dict(row, pending_requests=1) if row["SK"] == "SPEND#" + month else row
            for row in rows
        ], journal),
    }
    evidence = {}
    for discrepancy, (altered_rows, altered_journal) in fault_cases.items():
        result = audit(altered_rows, TEAM, month, LIMIT, 2, altered_journal)
        assert not result["passed"] and result["issues"][discrepancy] == 1, result
        evidence[discrepancy] = result["issues"]
    print("Ledger audit faults", json.dumps(evidence, sort_keys=True))


async def verify():
    table = get_dynamodb_client().Table(TABLE_NAME)
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    token = generate_virtual_key()
    key = {"PK": "KEY#" + lookup_id(token), "SK": "METADATA"}
    table.put_item(Item={**key, "team_id": TEAM, "role": "Admin", "status": "active"})
    table.put_item(
        Item={"PK": "TEAM#" + TEAM, "SK": "BUDGET#" + month, "available_nano": LIMIT}
    )
    redis.from_url(os.environ["REDIS_URL"]).set("budget:limit:" + TEAM, "1")
    with httpx.Client(
        base_url="http://gateway:8000",
        timeout=15,
        headers={"Authorization": "Bearer " + token},
    ) as http:
        request_ids = exercise_gateway(http)
        assert len(request_ids) == 2
        print("JSON and SSE succeeded. Budget rejection made no provider call.")
        await asyncio.wait_for(replay(request_ids), timeout=90)
        dispatch = httpx.get("http://mock:8080/attempts")
        dispatch.raise_for_status()
        journal = dispatch.json()
        assert len(journal) == 2 and all(entry["cost_nano"] == 41 for entry in journal)
        for _ in range(30):
            ledger_rows = list(read_rows(table, TEAM))
            result = audit(
                ledger_rows, TEAM, month, LIMIT, expected_attempts=2,
                dispatch_journal=journal,
            )
            dashboard = http.get("/v1/governance/dashboard", params={"month": month})
            dashboard.raise_for_status()
            rows = dashboard.json()["requests"]
            if result["passed"] and len(rows) == 2:
                break
            await asyncio.sleep(0.5)
        print("Ledger audit", json.dumps(result, sort_keys=True))
        assert result["passed"] and result["settled_nano"] == 82
        verify_audit_discrepancies(ledger_rows, month, journal)
        assert dashboard.json()["budget"] == {
            "available": "229",
            "settled": "82",
            "reserved": "0",
        }
        assert len(rows) == 2 and {r["id"] for r in rows} == request_ids
        assert len({r["attempt_id"] for r in rows}) == 2
        assert all(r["cost"] == "41" and r["tokens"] == 13 for r in rows)
        item = table.get_item(Key=key, ConsistentRead=True)["Item"]
        assert item["committed_" + month] == 82
        print("Dashboard, key balance and independent audit agree after replay")


if __name__ == "__main__":
    if (
        not __debug__
        or os.environ.get("DYNAMODB_ENDPOINT") != "http://dynamo:8000"
        or KAFKA_BROKER != "kafka:9092"
    ):
        raise SystemExit(
            "Requires the isolated integration stack with assertions enabled"
        )
    if sys.argv[1:] == ["init"]:
        initialize()
    elif sys.argv[1:] == ["redis-outage"]:
        redis_outage()
    elif sys.argv[1:] == ["redis-prepare"]:
        prepare_redis_recovery()
    elif sys.argv[1:] == ["redis-recovery"]:
        redis_recovery()
    elif sys.argv[1:] == ["verify"]:
        asyncio.run(verify())
    else:
        raise SystemExit(
            "Expected init, redis-prepare, redis-outage, redis-recovery or verify"
        )
