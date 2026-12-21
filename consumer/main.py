"""
Aperture — Kafka Consumer Service
Person C, Task 3.

Entry point. Run as a standalone process:
    python -m consumer.main

Set KAFKA_BROKER and DynamoDB connection settings for the target environment.

Lifecycle:
  1. Connect AIOKafkaConsumer to aperture.usage-events (all 3 partitions)
  2. For each message: deserialise → idempotency check → DynamoDB writes
  3. On SIGTERM/SIGINT: commit offsets, stop consumer cleanly
"""

import asyncio
import logging
import os
import signal

from aiokafka import AIOKafkaConsumer, AIOKafkaProducer, ConsumerRebalanceListener
from aiokafka.errors import CommitFailedError
from botocore.exceptions import (
    ClientError,
    ConnectionClosedError,
    EndpointConnectionError,
    ReadTimeoutError,
)

from gateway.telemetry import operation, trace, kafka_parent
from consumer.handler import ProjectionConflict, handle_event
from consumer.kafka import connection_options
from gateway.cloud import dynamo_options
from consumer.quarantine import InvalidUsage, decode_usage, quarantine, quarantine_topic

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%dT%H:%M:%S",
)
logger = logging.getLogger("consumer.main")

# ── Config ────────────────────────────────────────────────────────────────────
# Inside Docker: use INTERNAL listener (kafka:9092)
# Running locally: set KAFKA_BROKER=localhost:9093
KAFKA_BROKER = os.getenv("KAFKA_BROKER", "kafka:9092")
KAFKA_TOPIC = os.getenv("KAFKA_USAGE_TOPIC", "aperture.usage-events")
KAFKA_GROUP_ID = os.getenv("KAFKA_GROUP_ID", "aperture-consumer-group")
PROJECTION_ATTEMPTS = 3
TRANSIENT_CODES = {
    "InternalServerError",
    "ProvisionedThroughputExceeded",
    "ProvisionedThroughputExceededException",
    "RequestLimitExceeded",
    "ThrottlingError",
    "ThrottlingException",
    "TransactionConflict",
    "TransactionConflictException",
    "TransactionInProgressException",
}


class AssignmentChanged(RuntimeError):
    """Restart fetching from committed offsets after a revoked batch."""


class AssignmentFence(ConsumerRebalanceListener):
    def __init__(self):
        self.epoch = 0

    def on_partitions_revoked(self, revoked):
        self.epoch += 1

    def on_partitions_assigned(self, assigned):
        pass


def temporary_projection_failure(exc):
    if isinstance(
        exc, (ConnectionClosedError, EndpointConnectionError, ReadTimeoutError)
    ):
        return True
    if not isinstance(exc, ClientError):
        return False
    code = exc.response["Error"]["Code"]
    if code == "TransactionCanceledException":
        reasons = {
            reason.get("Code")
            for reason in (exc.response.get("CancellationReasons") or ())
        } - {None, "None"}
        return bool(reasons) and reasons <= TRANSIENT_CODES
    return code in TRANSIENT_CODES


async def _project(event):
    for attempt in range(PROJECTION_ATTEMPTS):
        try:
            await handle_event(event)
            return
        except Exception as exc:
            if (
                not temporary_projection_failure(exc)
                or attempt == PROJECTION_ATTEMPTS - 1
            ):
                raise
        await asyncio.sleep(0.1 * 2**attempt)


async def _consume_batch(consumer, shutdown_event, producer, dlq_topic, fence):
    while not shutdown_event.is_set():
        epoch = fence.epoch
        batches = await consumer.getmany(timeout_ms=1000, max_records=100)
        for partition, messages in batches.items():
            for msg in messages:
                if shutdown_event.is_set():
                    return
                if fence.epoch != epoch:
                    raise AssignmentChanged
                try:
                    event = decode_usage(msg.value)
                    with operation(
                        "consumer",
                        "usage.consume",
                        kind=trace.SpanKind.CONSUMER,
                        parent=kafka_parent(getattr(msg, "headers", None)),
                        request_id=event.request_id,
                        event_id=event.event_id,
                    ):
                        with operation("consumer", "dynamodb.project"):
                            await _project(event)
                except (InvalidUsage, ProjectionConflict) as exc:
                    reason = (
                        exc.reason
                        if isinstance(exc, InvalidUsage)
                        else "identity_conflict"
                    )
                    await quarantine(producer, dlq_topic, msg, reason)
                    logger.warning("Kafka record quarantined (%s)", reason)
                if fence.epoch != epoch:
                    raise AssignmentChanged
                async with asyncio.timeout(10):
                    await consumer.commit({partition: msg.offset + 1})


async def consume() -> None:
    """Main consumer lifecycle. Runs until SIGTERM/SIGINT."""
    shutdown_event = asyncio.Event()

    def _signal_handler():
        logger.info("Shutdown signal received — draining consumer...")
        shutdown_event.set()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, _signal_handler)

    dynamo_options()
    kafka = connection_options(KAFKA_BROKER)
    logger.info(
        "Starting consumer | broker=%s topic=%s group=%s",
        KAFKA_BROKER,
        KAFKA_TOPIC,
        KAFKA_GROUP_ID,
    )

    dlq_topic = quarantine_topic(KAFKA_TOPIC)
    async with AIOKafkaProducer(
        **kafka,
        acks="all",
        request_timeout_ms=4000,
    ) as producer:
        while not shutdown_event.is_set():
            fence = AssignmentFence()
            consumer = AIOKafkaConsumer(
                **kafka,
                group_id=KAFKA_GROUP_ID,
                auto_offset_reset="earliest",
                enable_auto_commit=False,
            )
            consumer.subscribe([KAFKA_TOPIC], listener=fence)
            try:
                await consumer.start()
                await _consume_batch(
                    consumer, shutdown_event, producer, dlq_topic, fence
                )
            except (AssignmentChanged, CommitFailedError):
                logger.info(
                    "Kafka assignment changed before commit; rejoining from committed offsets"
                )
            finally:
                await consumer.stop()


def main() -> None:
    asyncio.run(consume())


if __name__ == "__main__":
    main()
