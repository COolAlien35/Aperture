"""Disposable Kafka/DynamoDB recovery drill. Mounted only in the probe container."""

import asyncio
import os
import sys
from decimal import Decimal

from aiokafka import AIOKafkaProducer, TopicPartition
from aiokafka.admin import AIOKafkaAdminClient
from botocore.exceptions import ClientError

from consumer import main as worker
from gateway.models import UsageEvent
from scripts.init_dynamodb import TABLE_NAME, get_dynamodb_client
from scripts.init_kafka import create_usage_topic
from scripts.verify_ledger import read_rows

TOPIC = "integration.recovery"
GROUP = "recovery-probe"
TEAM = "recovery"
MONTH = "2026-01"
PARTITION = TopicPartition(TOPIC, 0)
REJECTED = 85
INTERRUPTED = 86


def event(priced):
    return (
        UsageEvent(
            request_id="priced" if priced else "unpriced",
            team_id=TEAM,
            key_id="fixture",
            model="fixture",
            timestamp=MONTH + "-01T00:00:00Z",
            prompt_tokens=10,
            completion_tokens=3,
            cost_nano=41 if priced else None,
        )
        .model_dump_json()
        .encode()
    )


async def crash_after_projection(message):
    # This replaces the probe subprocess's handler only. The worker calls commit
    # immediately after this handler would normally return.
    from consumer.handler import handle_event

    assert message.request_id == "priced"
    await handle_event(message)
    os._exit(INTERRUPTED)


async def run_worker(mode):
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "recovery",
        mode,
        env={**os.environ, "KAFKA_USAGE_TOPIC": TOPIC, "KAFKA_GROUP_ID": GROUP},
    )
    return proc


async def expect_exit(mode, code):
    proc = await run_worker(mode)
    try:
        actual = await asyncio.wait_for(proc.wait(), timeout=60)
        if actual != code:
            raise RuntimeError(f"{mode} worker exited {actual}, expected {code}")
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


async def offset(admin):
    offsets = await admin.list_consumer_group_offsets(GROUP, partitions=[PARTITION])
    return offsets[PARTITION].offset if PARTITION in offsets else -1


async def wait_offset(admin, proc, expected):
    for _ in range(120):
        if proc.returncode is not None:
            raise RuntimeError(f"Recovery worker exited {proc.returncode}")
        if await offset(admin) == expected:
            return
        await asyncio.sleep(0.5)
    raise TimeoutError(f"Consumer did not reach offset {expected}")


def check_projection(rows, with_pending):
    usage = [row for row in rows if row["SK"].startswith("USAGE#")]
    markers = [row for row in rows if row["SK"].startswith("PROCESSED#")]
    (spend,) = [row for row in rows if row["SK"] == "SPEND#" + MONTH]
    expected = {"priced"} | ({"unpriced"} if with_pending else set())
    assert len(usage) == len(markers) == len(expected)
    assert {row["request_id"] for row in usage} == expected
    assert {row["SK"] for row in markers} == {"PROCESSED#" + key for key in expected}
    assert spend["total_requests"] == len(expected)
    assert spend["total_tokens"] == len(expected) * 13
    assert spend["total_spend_usd"] == Decimal("0.000000041")
    assert spend.get("pending_requests", 0) == int(with_pending)
    for row in usage:
        if row["request_id"] == "priced":
            assert row["actual_cost_usd"] == Decimal("0.000000041")
        else:
            assert row["pricing_status"] == "pending" and "actual_cost_usd" not in row


async def check_late_pricing(table, producer, admin, proc):
    team = TEAM + "-late-pricing"

    async def publish(attempt, priced):
        payload = UsageEvent(
            schema_version=1,
            request_id="request-" + attempt,
            attempt_id=attempt,
            event_id=attempt + ("#settled" if priced else "#pending"),
            team_id=team,
            key_id="fixture",
            provider="mock",
            model="fixture",
            price_version="synthetic",
            currency="USD",
            reservation_month=MONTH,
            timestamp=MONTH + ("-02T00:00:00Z" if priced else "-01T00:00:00Z"),
            status="success" if priced else "pending",
            usage_source="provider" if priced else "unknown",
            prompt_tokens=10 if priced else 0,
            completion_tokens=3 if priced else 0,
            cost_nano=41 if priced else None,
        ).model_dump_json().encode()
        record = await producer.send_and_wait(TOPIC, payload, key=team.encode(), partition=0)
        await wait_offset(admin, proc, record.offset + 1)

    await publish("pending-first", False)
    await publish("pending-first", False)
    pending = table.get_item(
        Key={"PK": "TEAM#" + team, "SK": "SPEND#" + MONTH}, ConsistentRead=True,
    )["Item"]
    assert pending["total_requests"] == pending["pending_requests"] == 1
    assert "total_spend_usd" not in pending
    for attempt, priced in [
        ("pending-first", True), ("pending-first", True),
        ("priced-first", True), ("priced-first", False), ("priced-first", False),
    ]:
        await publish(attempt, priced)

    rows = list(read_rows(table, team))
    usage = [row for row in rows if row["SK"].startswith("USAGE#")]
    spend, = [row for row in rows if row["SK"] == "SPEND#" + MONTH]
    assert {row["attempt_id"] for row in usage} == {"pending-first", "priced-first"}
    assert len(usage) == 2 and all(row["pricing_status"] == "priced" for row in usage)
    assert spend["total_requests"] == 2 and spend["pending_requests"] == 0
    assert spend["total_tokens"] == 26
    assert spend["total_spend_usd"] == Decimal("0.000000082")
    assert not any(row["SK"].startswith("BUDGET#") for row in rows)
    print("Late pricing reconciled both arrival orders and duplicates to 82 nano-USD")


async def drill():
    assert await create_usage_topic(topic_name=TOPIC, num_partitions=1)
    table = get_dynamodb_client().Table(TABLE_NAME)
    admin = AIOKafkaAdminClient(bootstrap_servers=worker.KAFKA_BROKER)
    try:
        await admin.start()
        async with AIOKafkaProducer(
            bootstrap_servers=worker.KAFKA_BROKER, acks="all"
        ) as producer:

            async def publish(priced):
                record = await producer.send_and_wait(
                    TOPIC, event(priced), key=TEAM.encode(), partition=0
                )
                return record.offset

            # Exercise the production legacy-marker condition against DynamoDB Local.
            guard = {"PK": "PROCESSED#priced", "SK": "MARKER"}
            table.put_item(Item=guard, ConditionExpression="attribute_not_exists(PK)")
            assert await publish(True) == 0
            await expect_exit("reject", REJECTED)
            assert await offset(admin) == -1
            assert not list(read_rows(table, TEAM))
            print("Rejected transaction: no projection and no committed offset")
            table.delete_item(Key=guard)

            await expect_exit("crash", INTERRUPTED)
            assert await offset(admin) == -1
            check_projection(list(read_rows(table, TEAM)), False)
            print("Interrupted after transaction: one charge and no committed offset")

            proc = await run_worker("resume")
            try:
                await wait_offset(admin, proc, 1)
                check_projection(list(read_rows(table, TEAM)), False)
                print("Redelivery committed offset 1 without a duplicate charge")
                assert await publish(False) == 1
                await wait_offset(admin, proc, 2)
                check_projection(list(read_rows(table, TEAM)), True)
                assert await publish(False) == 2
                await wait_offset(admin, proc, 3)
                check_projection(list(read_rows(table, TEAM)), True)
                print(
                    "Unpriced replay committed offset 3: two rows, one pending, 41 nano-USD"
                )
                duplicates = await asyncio.gather(*(
                    publish(priced) for priced in (True, False) * 50
                ))
                await wait_offset(admin, proc, max(duplicates) + 1)
                check_projection(list(read_rows(table, TEAM)), True)
                print("100 historical replays preserved the original markers and totals")
                await check_late_pricing(table, producer, admin, proc)
            finally:
                if proc.returncode is None:
                    proc.terminate()
                await asyncio.wait_for(proc.wait(), timeout=15)
            assert proc.returncode == 0
    finally:
        await admin.close()


if __name__ == "__main__":
    if (
        not __debug__
        or os.getenv("DYNAMODB_ENDPOINT") != "http://dynamo:8000"
        or worker.KAFKA_BROKER != "kafka:9092"
    ):
        raise SystemExit("Requires the disposable integration network")
    if len(sys.argv) == 1:
        asyncio.run(drill())
    else:
        mode = sys.argv[1]
        assert (worker.KAFKA_TOPIC, worker.KAFKA_GROUP_ID) == (TOPIC, GROUP)
        if mode == "crash":
            worker.handle_event = crash_after_projection
        try:
            worker.main()
        except ClientError as exc:
            if (
                mode == "reject"
                and exc.response["Error"]["Code"] == "TransactionCanceledException"
            ):
                sys.exit(REJECTED)
            raise
