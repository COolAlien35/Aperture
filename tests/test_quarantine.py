import asyncio
import hashlib
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiokafka.errors import KafkaTimeoutError, UnknownTopicOrPartitionError
from botocore.exceptions import ClientError

from consumer import main, quarantine, replay
from consumer.handler import ProjectionConflict
from gateway.models import UsageEvent

TOPIC = "test.usage"
NOW = 1800000000000


def usage_bytes():
    return UsageEvent(
        request_id="logical", key_id="key", team_id="tenant", model="mock",
        timestamp="2026-01-01T00:00:00Z", cost_nano=41,
    ).model_dump_json().encode()


def record(value, offset=8, topic=TOPIC, key=b"tenant"):
    return SimpleNamespace(
        topic=topic, offset=offset, partition=0, timestamp=NOW - 100, value=value, key=key,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(("raw", "reason"), [
    (b'{"confidential-prompt":', "malformed"),
    (b'\xff', "malformed"),
    (None, "malformed"),
    (b'{"schema_version":42,"confidential-prompt":"text"}', "unsupported_version"),
    (b'{"key_id":"confidential-key"}', "invalid_schema"),
])
async def test_commit_follows_sanitized_quarantine_ack(monkeypatch, raw, reason):
    stop = asyncio.Event()
    consumer = AsyncMock()
    producer = AsyncMock()
    project = AsyncMock()
    monkeypatch.setattr(main, "handle_event", project)
    consumer.getmany.return_value = {"p": [record(raw), record(usage_bytes(), 9)]}

    async def acknowledge(topic, value, key):
        assert topic == TOPIC + ".dlq" and key == b"test.usage:0:8"
        consumer.commit.assert_not_called()
        envelope = quarantine.QuarantineRecord.model_validate_json(value)
        assert envelope.reason == reason
        assert envelope.payload_sha256 == (hashlib.sha256(raw).hexdigest() if raw is not None else None)
        assert b"confidential" not in value and envelope.source_topic == TOPIC

    producer.send_and_wait.side_effect = acknowledge

    async def commit(offsets):
        if offsets["p"] == 10:
            stop.set()

    consumer.commit.side_effect = commit
    await main._consume_batch(consumer, stop, producer, TOPIC + ".dlq", main.AssignmentFence())
    assert [call.args[0] for call in consumer.commit.await_args_list] == [{"p": 9}, {"p": 10}]
    project.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [TimeoutError, KafkaTimeoutError, UnknownTopicOrPartitionError])
async def test_unacknowledged_quarantine_and_revocation_cannot_skip_records(monkeypatch, failure):
    consumer = AsyncMock()
    producer = AsyncMock()
    fence = main.AssignmentFence()
    stop = asyncio.Event()
    project = AsyncMock()
    monkeypatch.setattr(main, "handle_event", project)
    consumer.getmany.return_value = {"p": [record(b"!"), record(usage_bytes(), 9)]}
    producer.send_and_wait.side_effect = failure
    with pytest.raises(quarantine.QuarantineUnavailable):
        await main._consume_batch(consumer, stop, producer, TOPIC + ".dlq", fence)
    assert producer.send_and_wait.await_count == quarantine.DELIVERY_ATTEMPTS
    consumer.commit.assert_not_awaited()
    project.assert_not_awaited()

    async def acknowledge(*args, **kwargs):
        fence.on_partitions_revoked({"p"})

    producer.send_and_wait.side_effect = acknowledge
    with pytest.raises(main.AssignmentChanged):
        await main._consume_batch(consumer, stop, producer, TOPIC + ".dlq", fence)
    consumer.commit.assert_not_awaited()
    project.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("temporary", [False, True])
async def test_conflict_can_quarantine_but_temporary_projection_stays_pending(monkeypatch, temporary):
    stop = asyncio.Event()
    consumer = AsyncMock()
    producer = AsyncMock()
    failure = (
        ClientError({"Error": {"Code": "ThrottlingException"}}, "TransactWriteItems")
        if temporary else ProjectionConflict("private-user-supplied-text")
    )
    project = AsyncMock(side_effect=failure)
    monkeypatch.setattr(main, "handle_event", project)
    consumer.getmany.return_value = {"p": [record(usage_bytes())]}
    consumer.commit.side_effect = lambda _: stop.set()
    if temporary:
        with pytest.raises(ClientError):
            await main._consume_batch(consumer, stop, producer, TOPIC + ".dlq", main.AssignmentFence())
        assert project.await_count == main.PROJECTION_ATTEMPTS
        producer.send_and_wait.assert_not_awaited()
        consumer.commit.assert_not_awaited()
    else:
        await main._consume_batch(consumer, stop, producer, TOPIC + ".dlq", main.AssignmentFence())
        envelope = json.loads(producer.send_and_wait.await_args.args[1])
        assert envelope["reason"] == "identity_conflict"
        assert "private-user-supplied-text" not in str(envelope)
        consumer.commit.assert_awaited_once_with({"p": 9})


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["ok", "expired", "digest_mismatch", "conflict"])
async def test_operator_replay_uses_verified_original_bytes(monkeypatch, case):
    original = record(usage_bytes())
    envelope = quarantine.QuarantineRecord.from_message(
        original, "identity_conflict" if case == "conflict" else "unsupported_version"
    )
    if case == "digest_mismatch":
        envelope.payload_sha256 = "0" * 64
    row = record(envelope.model_dump_json().encode(), 20, TOPIC + ".dlq", envelope.key)
    read = AsyncMock(side_effect=[row, original])
    monkeypatch.setattr(replay, "record_at", read)
    producer = AsyncMock()
    if case == "ok":
        await replay.replay(object(), producer, TOPIC, 0, 20, now_ms=NOW)
        producer.send_and_wait.assert_awaited_once_with(TOPIC, original.value, key=original.key, partition=0)
    else:
        now = NOW + quarantine.REPLAY_WINDOW_MS if case == "expired" else NOW
        with pytest.raises(ValueError):
            await replay.replay(object(), producer, TOPIC, 0, 20, now_ms=now)
        producer.send_and_wait.assert_not_awaited()
