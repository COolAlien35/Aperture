"""Replay one verified quarantine entry with the original Kafka record identity."""

import argparse
import asyncio
import hashlib
import os
import time

from aiokafka import AIOKafkaConsumer, AIOKafkaProducer, TopicPartition

from consumer.kafka import connection_options
from consumer.quarantine import (
    QuarantineRecord,
    REPLAY_WINDOW_MS,
    decode_usage,
    quarantine_topic,
)


async def record_at(reader, topic, partition, offset):
    target = TopicPartition(topic, partition)
    reader.assign([target])
    if partition not in (reader.partitions_for_topic(topic) or ()):
        await reader._client.force_metadata_update()
    if partition not in (reader.partitions_for_topic(topic) or ()):
        raise ValueError("Kafka partition is unavailable")
    earliest = (await reader.beginning_offsets([target]))[target]
    end = (await reader.end_offsets([target]))[target]
    if not earliest <= offset < end:
        raise ValueError("Kafka record is outside retention")
    reader.seek(target, offset)
    record = await reader.getone(target)
    if record.offset != offset:
        raise ValueError("Kafka record is no longer available")
    return record


async def replay(reader, producer, source_topic, partition, offset, *, now_ms):
    quarantined = await record_at(
        reader, quarantine_topic(source_topic), partition, offset
    )
    metadata = QuarantineRecord.model_validate_json(quarantined.value)
    timestamp = metadata.source_timestamp_ms
    if metadata.source_topic != source_topic or quarantined.key != metadata.key:
        raise ValueError("Quarantine source identity does not match")
    if metadata.reason == "identity_conflict":
        raise ValueError("An immutable identity conflict requires reconciliation")
    if timestamp is None or not 0 <= now_ms - timestamp < REPLAY_WINDOW_MS:
        raise ValueError("Source record has exceeded the replay window")
    original = await record_at(
        reader, source_topic, metadata.partition, metadata.offset
    )
    if (
        original.value is None
        or original.timestamp != timestamp
        or hashlib.sha256(original.value).hexdigest() != metadata.payload_sha256
    ):
        raise ValueError("Original Kafka record does not match its quarantine digest")
    decode_usage(original.value)
    return await producer.send_and_wait(
        source_topic,
        original.value,
        key=original.key,
        partition=metadata.partition,
    )


async def run(partition, offset):
    options = connection_options(os.getenv("KAFKA_BROKER", "localhost:9093"))
    source_topic = os.getenv("KAFKA_USAGE_TOPIC", "aperture.usage-events")
    async with asyncio.timeout(20):
        async with (
            AIOKafkaConsumer(enable_auto_commit=False, **options) as reader,
            AIOKafkaProducer(
                acks="all", request_timeout_ms=4000, **options
            ) as producer,
        ):
            return await replay(
                reader,
                producer,
                source_topic,
                partition,
                offset,
                now_ms=int(time.time() * 1000),
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("partition", type=int, help="Quarantine topic partition")
    parser.add_argument("offset", type=int, help="Quarantine topic offset")
    args = parser.parse_args()
    if min(args.partition, args.offset) < 0:
        parser.error("Partition and offset must be nonnegative")
    try:
        receipt = asyncio.run(run(args.partition, args.offset))
    except Exception as exc:
        # Kafka and validation errors can quote input record contents or configuration.
        parser.exit(
            1, f"Replay failed ({type(exc).__name__}); see the quarantine runbook.\n"
        )
    print(
        f"Replay acknowledged at partition {receipt.partition} offset {receipt.offset}"
    )


if __name__ == "__main__":
    main()
