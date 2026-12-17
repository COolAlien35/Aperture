"""Quarantine and replay drill for the disposable Kafka/DynamoDB stack."""

import asyncio
import os
from pathlib import Path
import sys
import tempfile
import time

from aiokafka import AIOKafkaConsumer, AIOKafkaProducer, TopicPartition
from aiokafka.admin import AIOKafkaAdminClient
from aiokafka.errors import KafkaTimeoutError

from consumer import main as worker
from consumer.quarantine import InvalidUsage, QuarantineRecord, QUARANTINE_RETENTION_MS, REPLAY_WINDOW_MS
from consumer.replay import record_at, replay
from gateway.models import UsageEvent
from recovery import stop_worker
from scripts.init_dynamodb import TABLE_NAME, get_dynamodb_client
from scripts.init_kafka import create_usage_topic
from scripts.verify_ledger import read_rows

TOPIC = "integration.quarantine.usage"
DLQ = TOPIC + ".dlq"
GROUP = "quarantine-probe"
TEAM = "quarantine-probe"


def event(identity, cost=41):
    return UsageEvent(
        request_id=identity, team_id=TEAM, key_id="fixture", model="mock",
        timestamp="2026-12-17T00:00:00Z", cost_nano=cost, prompt_tokens=10,
        completion_tokens=3,
    ).model_dump_json().encode()


async def start_worker(mode, gate=None):
    env = dict(os.environ, KAFKA_USAGE_TOPIC=TOPIC, KAFKA_GROUP_ID=GROUP, KAFKA_DLQ_TOPIC=DLQ)
    if gate is not None:
        env["APERTURE_FIXTURE_GATE"] = str(gate)
    return await asyncio.create_subprocess_exec(sys.executable, "-m", "quarantine_probe", mode, env=env)


async def offset(admin):
    partition = TopicPartition(TOPIC, 0)
    offsets = await admin.list_consumer_group_offsets(GROUP, partitions=[partition])
    return offsets[partition].offset if partition in offsets else -1


async def wait_offset(admin, expected):
    async with asyncio.timeout(45):
        while await offset(admin) != expected:
            await asyncio.sleep(0.3)


async def drill():
    broker = worker.KAFKA_BROKER
    assert await create_usage_topic(broker, TOPIC, num_partitions=1)
    table = get_dynamodb_client().Table(TABLE_NAME)
    admin = AIOKafkaAdminClient(bootstrap_servers=broker)
    try:
        await admin.start()
        async with (
            AIOKafkaProducer(bootstrap_servers=broker, acks="all") as producer,
            AIOKafkaConsumer(bootstrap_servers=broker, enable_auto_commit=False) as reader,
        ):
            async def publish(value):
                return (await producer.send_and_wait(TOPIC, value, key=TEAM.encode(), partition=0)).offset

            assert await publish(event("ordinary")) == 0
            assert await publish(b'{"private_fixture_prompt":') == 1
            assert await publish(b'{"schema_version":321,"private_fixture_prompt":"discard"}') == 2
            assert await publish(event("cutover")) == 3
            assert await publish(event("ordinary")) == 4
            failed = await start_worker("missing-dlq")
            try:
                assert await asyncio.wait_for(failed.wait(), timeout=55) == 87
                assert await offset(admin) == 1
            finally:
                if failed.returncode is None:
                    failed.kill()
                    await failed.wait()

            assert await create_usage_topic(
                broker, DLQ, num_partitions=1, retention_ms=str(QUARANTINE_RETENTION_MS),
                timestamp_type="LogAppendTime",
            )
            old = await start_worker("limited-schema")
            try:
                await wait_offset(admin, 5)
            finally:
                await stop_worker(old)
            for i, reason in enumerate(("malformed", "unsupported_version", "unsupported_version")):
                result = await record_at(reader, DLQ, 0, i)
                entry = QuarantineRecord.model_validate_json(result.value)
                assert entry.reason == reason and entry.offset == i + 1
                assert result.key == entry.key and b"private_fixture_prompt" not in result.value

            now = int(time.time() * 1000)
            try:
                await replay(reader, producer, TOPIC, 0, 2, now_ms=now + REPLAY_WINDOW_MS)
            except ValueError as exc:
                assert "replay window" in str(exc)
            else:
                raise AssertionError("Expired replay unexpectedly published")
            receipt = await replay(reader, producer, TOPIC, 0, 2, now_ms=now)
            assert receipt.offset == 5
            assert await publish(event("ordinary", cost=42)) == 6

            with tempfile.TemporaryDirectory() as staging:
                gate = Path(staging) / "projection-written"
                paused = await start_worker("rebalance", gate)
                try:
                    assert await publish(event("rebalance")) == 7
                    async with asyncio.timeout(35):
                        while not gate.exists():
                            await asyncio.sleep(0.2)
                    assert await offset(admin) == 7
                    assert await publish(event("ordinary")) == 8
                    peer = await start_worker("normal")
                    try:
                        await wait_offset(admin, 9)
                        assert gate.with_suffix(".revoked").exists()
                    finally:
                        await stop_worker(peer)
                finally:
                    await stop_worker(paused)

            conflict = await record_at(reader, DLQ, 0, 3)
            metadata = QuarantineRecord.model_validate_json(conflict.value)
            assert metadata.reason == "identity_conflict" and metadata.offset == 6
            rows = list(read_rows(table, TEAM))
            assert len([row for row in rows if row["SK"].startswith("USAGE#")]) == 3
            spend, = [row for row in rows if row["SK"] == "SPEND#2026-12"]
            assert spend["total_requests"] == 3
            assert spend["total_spend_usd"] * 10**9 == 123
            print("Quarantine blocked missing acknowledgements; replay and rebalance preserved three charges")
    finally:
        await admin.close()


def run_worker(mode):
    if mode == "limited-schema":
        decode = worker.decode_usage

        def limited(raw):
            decoded = decode(raw)
            if decoded.request_id == "cutover":
                raise InvalidUsage("unsupported_version")
            return decoded

        worker.decode_usage = limited
    if mode == "rebalance":
        handle = worker.handle_event
        gate = Path(os.environ["APERTURE_FIXTURE_GATE"])
        fence = worker.AssignmentFence
        revoked = asyncio.Event()

        class ProbeFence(fence):
            def on_partitions_revoked(self, partitions):
                super().on_partitions_revoked(partitions)
                if partitions and gate.exists():
                    gate.with_suffix(".revoked").touch()
                    revoked.set()

        async def hold_commit(event):
            await handle(event)
            if event.request_id == "rebalance" and not gate.exists():
                gate.touch()
                await asyncio.wait_for(revoked.wait(), timeout=30)

        worker.AssignmentFence = ProbeFence
        worker.handle_event = hold_commit
    try:
        worker.main()
    except (TimeoutError, KafkaTimeoutError):
        if mode == "missing-dlq":
            raise SystemExit(87) from None
        raise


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
        run_worker(sys.argv[1])
