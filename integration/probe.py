"""Run only in the disposable integration stack, with no real provider credentials."""

import asyncio
import json
import os
import sys
import time
from datetime import datetime, timezone

import httpx
import redis
from aiokafka import AIOKafkaConsumer, AIOKafkaProducer, TopicPartition
from aiokafka.admin import AIOKafkaAdminClient
from botocore.exceptions import EndpointConnectionError

from consumer.main import KAFKA_BROKER, KAFKA_GROUP_ID, KAFKA_TOPIC
from gateway.auth.key_management import generate_virtual_key, lookup_id
from scripts.init_dynamodb import TABLE_NAME, create_table, get_dynamodb_client
from scripts.init_kafka import create_usage_topic
from scripts.verify_ledger import audit, read_rows

TEAM = "integration"
LIMIT = 311  # Two 41 nano-USD charges. Third reservation of 270 must fail.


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
    if not asyncio.run(create_usage_topic()):
        raise RuntimeError("Kafka topic initialization failed")


def chat_body():
    return {
        "model": "gpt-4o",
        "max_completion_tokens": 10,
        "messages": [{"role": "user", "content": "integration fixture"}],
    }


def redis_outage():
    table = get_dynamodb_client().Table(TABLE_NAME)
    token = generate_virtual_key()
    team = "redis-outage"
    key = {"PK": "KEY#" + lookup_id(token), "SK": "METADATA"}
    table.put_item(Item={**key, "team_id": team, "role": "Admin", "status": "active"})
    with httpx.Client(base_url="http://gateway:8000", timeout=20) as http:
        assert http.get("/health/live").status_code == 200
        assert http.get("/health/ready").status_code == 503
        response = http.post(
            "/v1/chat/completions",
            json=chat_body(),
            headers={"Authorization": "Bearer " + token},
        )
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "admission_unavailable"
    assert httpx.get("http://mock:8080/calls").json() == {"json": 0, "stream": 0}
    assert not list(read_rows(table, team))
    print(
        "Redis unavailable: live 200, ready 503, chat 503, no holds or provider calls"
    )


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
        assert {json.loads(r.value)["request_id"] for r in records} == request_ids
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
        for _ in range(30):
            result = audit(
                read_rows(table, TEAM), TEAM, month, LIMIT, expected_attempts=2
            )
            dashboard = http.get("/v1/governance/dashboard", params={"month": month})
            dashboard.raise_for_status()
            rows = dashboard.json()["requests"]
            if result["passed"] and len(rows) == 2:
                break
            await asyncio.sleep(0.5)
        print("Ledger audit", json.dumps(result, sort_keys=True))
        assert result["passed"] and result["settled_nano"] == 82
        assert dashboard.json()["budget"] == {
            "available": "229",
            "settled": "82",
            "reserved": "0",
        }
        assert len(rows) == 2 and {r["id"] for r in rows} == request_ids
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
    elif sys.argv[1:] == ["verify"]:
        asyncio.run(verify())
    else:
        raise SystemExit("Expected init, redis-outage or verify")
