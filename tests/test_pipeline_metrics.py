from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from aiokafka import TopicPartition

from gateway.metrics import registry
from gateway.routing import deadline
from scripts import pipeline_metrics as pipeline


@pytest.mark.asyncio
async def test_retry_then_throttle(monkeypatch):
    client = AsyncMock()
    client.post.side_effect = [httpx.ConnectTimeout("private"), httpx.Response(429)]
    monkeypatch.setattr(deadline.random, "uniform", lambda *args: 0)
    labels = {"provider": "openai", "mode": "json"}

    def counts():
        return [registry.get_sample_value("aperture_provider_" + name, dimensions) or 0
                for name, dimensions in [("calls_total", dict(labels, outcome="429")),
                                         ("retries_total", labels), ("response_seconds_count", labels)]]

    before = counts()
    result = await deadline.post(client, "https://mock.invalid", provider="openai")
    assert result.status_code == 429
    assert counts() == [v + 1 for v in before]
    client.post.assert_awaited_with("https://mock.invalid")


@pytest.mark.asyncio
async def test_stream_timeout():
    labels = dict(provider="anthropic", mode="stream", outcome="timeout")

    def count():
        return registry.get_sample_value("aperture_provider_calls_total", labels) or 0

    client = MagicMock()
    client.stream.return_value.__aenter__.side_effect = httpx.ReadTimeout("private")
    before = count()
    with pytest.raises(httpx.ReadTimeout):
        async with deadline.open_stream(client, "https://mock.invalid"):
            pytest.fail("unexpected response")
    assert count() == before + 1
    client.stream.assert_called_once()


@pytest.mark.asyncio
async def test_group_lag_uses_retained_offsets_and_never_commits():
    reader = MagicMock()
    reader._client.force_metadata_update = AsyncMock(return_value=True)
    reader.partitions_for_topic.return_value = {0, 1, 2, 3}
    parts = [TopicPartition("topic", i) for i in range(4)]
    reader.committed = AsyncMock(side_effect=lambda p: [18, None, 1, 30][p.partition])
    reader.beginning_offsets = AsyncMock(return_value=dict.fromkeys(parts, 10))
    reader.end_offsets = AsyncMock(return_value=dict.fromkeys(parts, 20))
    assert await pipeline.kafka_snapshot(reader, "topic") == {
        "consumer_lag_offsets": 32, "consumer_max_partition_lag_offsets": 10,
        "consumer_invalid_offsets": 2}
    reader.commit.assert_not_called()
    reader.subscribe.assert_not_called()
    reader.partitions_for_topic.return_value = None
    with pytest.raises(ValueError):
        await pipeline.kafka_snapshot(reader, "missing")


@pytest.mark.asyncio
async def test_partial_export_replaces_stale_data(monkeypatch, tmp_path, caplog):
    output = str(tmp_path / "pipeline.prom")
    monkeypatch.setattr(pipeline, "read_ledger", lambda: {"holds": 5})
    kafka = AsyncMock(return_value={"consumer_lag_offsets": 2})
    monkeypatch.setattr(pipeline, "read_kafka", kafka)
    assert await pipeline.export(output)
    assert "aperture_consumer_lag_offsets 2.0" in (tmp_path / "pipeline.prom").read_text()
    kafka.side_effect = RuntimeError("private")
    assert not await pipeline.export(output)
    data = (tmp_path / "pipeline.prom").read_text()
    assert "aperture_consumer_lag_offsets" not in data
    assert "aperture_kafka_snapshot_ok 0.0" in data
    assert "aperture_holds 5.0" in data
    assert "private" not in data + caplog.text


@pytest.mark.asyncio
async def test_quarantine_snapshot_uses_oldest_retained_record_in_each_partition(monkeypatch):
    from types import SimpleNamespace

    reader = MagicMock()
    reader.partitions_for_topic.return_value = {0, 1, 2}
    first, second, empty = [TopicPartition("topic.dlq", n) for n in range(3)]
    reader.beginning_offsets = AsyncMock(return_value={first: 10, second: 2, empty: 9})
    reader.end_offsets = AsyncMock(return_value={first: 11, second: 5, empty: 9})
    reader.getone = AsyncMock(
        side_effect=lambda partition: SimpleNamespace(timestamp=4000 if partition == first else 1000)
    )
    monkeypatch.setattr(pipeline.time, "time", lambda: 10)
    assert await pipeline.quarantine_snapshot(reader, "topic.dlq") == {
        "quarantine_retained_offsets": 4, "quarantine_oldest_seconds": 9,
    }
    assert set(reader.assign.call_args.args[0]) == {first, second}
    reader.commit.assert_not_called()


@pytest.mark.asyncio
async def test_failed_metadata_refresh_closes_reader(monkeypatch):
    reader = MagicMock(start=AsyncMock(), stop=AsyncMock())
    reader._client.force_metadata_update = AsyncMock(return_value=False)
    factory = MagicMock(return_value=reader)
    monkeypatch.setattr(pipeline, "AIOKafkaConsumer", factory)
    with pytest.raises(RuntimeError):
        await pipeline.read_kafka()
    assert factory.call_args.args == ()
    assert factory.call_args.kwargs["enable_auto_commit"] is False
    reader.stop.assert_awaited_once()
    reader.committed.assert_not_called()
