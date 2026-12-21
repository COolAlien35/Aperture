"""Read-only pipeline snapshot for a Prometheus textfile collector."""
import argparse
import asyncio
import logging
import os
import time
from datetime import datetime, timezone

import boto3
from gateway.cloud import dynamo_options
from aiokafka import AIOKafkaConsumer, TopicPartition
from botocore.config import Config
from prometheus_client import CollectorRegistry, Gauge, write_to_textfile

from consumer.kafka import connection_options
from consumer.quarantine import quarantine_topic
from gateway.budget.ledger import encode


def ledger_snapshot(client, table, now):
    settled = 0
    values = dict(outbox_pending=0, outbox_oldest_seconds=0, holds=0,
                  holds_oldest_seconds=0, holds_overdue=0, holds_missing_evidence=0)
    pages = client.get_paginator("scan").paginate(
        TableName=table, ProjectionExpression="SK, created_at, reason, settled_nano",
        FilterExpression=(
            "(SK = :budget AND begins_with(PK, :team)) OR "
            "(begins_with(SK, :outbox) AND #s = :pending) OR "
            "(begins_with(SK, :attempt) AND #s = :held)"
        ),
        ExpressionAttributeNames={"#s": "state"},
        ExpressionAttributeValues=encode({":budget": now.strftime("BUDGET#%Y-%m"), ":team": "TEAM#",
                                          ":outbox": "OUTBOX#", ":pending": "pending",
                                          ":attempt": "ATTEMPT#", ":held": "held"}),
        PaginationConfig={"PageSize": 100},
    )
    for page in pages:
        for row in page["Items"]:
            if row["SK"]["S"].startswith("BUDGET#"):
                settled += int(row.get("settled_nano", {"N": "0"})["N"])
                continue
            created = datetime.fromisoformat(row["created_at"]["S"])
            age = max(0, (now - created).total_seconds())
            if row["SK"]["S"].startswith("OUTBOX#"):
                values["outbox_pending"] += 1
                oldest = "outbox_oldest_seconds"
            else:
                values["holds"] += 1
                values["holds_overdue"] += int(age >= 300)
                values["holds_missing_evidence"] += int(
                    row.get("reason", {}).get("S") == "provider_evidence_missing")
                oldest = "holds_oldest_seconds"
            values[oldest] = max(values[oldest], age)
    values["monthly_settled_usd"] = settled / 1_000_000_000
    return values


def read_ledger():
    config = Config(connect_timeout=3, read_timeout=5, retries={"total_max_attempts": 2})
    with boto3.client("dynamodb", **dynamo_options(), config=config) as db:
        return ledger_snapshot(db, os.getenv("DYNAMODB_TABLE", "aperture_data"),
                               datetime.now(timezone.utc))


async def kafka_snapshot(reader, topic):
    # Unsubscribed reader. No assignment, fetching of records or offset commits.
    # aiokafka 0.15 topics() reads a separate metadata cache. Refresh the
    # reader's own cluster so offset lookups also have partition leaders.
    if not await reader._client.force_metadata_update():
        raise RuntimeError("Kafka metadata unavailable")
    partitions = [TopicPartition(topic, n) for n in reader.partitions_for_topic(topic) or ()]
    if not partitions:
        raise ValueError("Missing partitions")
    committed = {p: await reader.committed(p) for p in partitions}
    starts = await reader.beginning_offsets(partitions)
    ends = await reader.end_offsets(partitions)
    lag = []
    invalid = 0
    for p in partitions:
        offset = committed[p]
        if offset is None or not starts[p] <= offset <= ends[p]:
            invalid += int(offset is not None)
            offset = starts[p]  # Same earliest reset policy as consumer.main
        lag.append(ends[p] - offset)
    return dict(consumer_lag_offsets=sum(lag), consumer_max_partition_lag_offsets=max(lag),
                consumer_invalid_offsets=invalid)


async def read_kafka():
    source = os.getenv("KAFKA_USAGE_TOPIC", "aperture.usage-events")
    reader = AIOKafkaConsumer(
        **connection_options(os.getenv("KAFKA_BROKER", "kafka:9092")),
        group_id=os.getenv("KAFKA_GROUP_ID", "aperture-consumer-group"),
        enable_auto_commit=False,
    )
    try:
        async with asyncio.timeout(15):
            await reader.start()
            values = await kafka_snapshot(reader, source)
            return values | await quarantine_snapshot(reader, quarantine_topic(source))
    finally:
        await reader.stop()


async def quarantine_snapshot(reader, topic):
    partitions = [TopicPartition(topic, n) for n in reader.partitions_for_topic(topic) or ()]
    if not partitions:
        raise ValueError("Missing quarantine partitions")
    starts = await reader.beginning_offsets(partitions)
    ends = await reader.end_offsets(partitions)
    nonempty = [partition for partition in partitions if starts[partition] < ends[partition]]
    oldest = None
    if nonempty:
        reader.assign(nonempty)
        for partition in nonempty:
            reader.seek(partition, starts[partition])
        for partition in nonempty:
            message = await reader.getone(partition)
            if message.timestamp is None or message.timestamp < 0:
                raise ValueError("Quarantine record lacks a broker timestamp")
            oldest = message.timestamp if oldest is None else min(oldest, message.timestamp)
    return {
        "quarantine_retained_offsets": sum(ends[p] - starts[p] for p in nonempty),
        "quarantine_oldest_seconds": max(0, time.time() - oldest / 1000) if oldest is not None else 0,
    }


async def export(path):
    registry = CollectorRegistry()
    started = time.time()
    results = await asyncio.gather(asyncio.to_thread(read_ledger), read_kafka(), return_exceptions=True)
    success = True
    for source, result in zip(("ledger", "kafka"), results):
        ok = isinstance(result, dict)
        Gauge(f"aperture_{source}_snapshot_ok", "Source collection succeeded", registry=registry).set(ok)
        if not ok:
            logging.warning("%s collection failed (%s)", source, type(result).__name__)
            success = False
            continue
        for name, value in result.items():
            Gauge("aperture_" + name, name.replace("_", " "), registry=registry).set(value)
    Gauge("aperture_pipeline_snapshot_timestamp_seconds", "Collection start time",
          registry=registry).set(started)
    write_to_textfile(path, registry)
    return success


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", help="Path to the collector .prom file")
    raise SystemExit(0 if asyncio.run(export(parser.parse_args().output)) else 1)
