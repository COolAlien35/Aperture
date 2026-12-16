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
import json
import logging
import os
import signal

from aiokafka import AIOKafkaConsumer

from gateway.telemetry import operation, trace, kafka_parent
from gateway.models import UsageEvent
from consumer.handler import handle_event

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


async def _consume_batch(consumer, shutdown_event):
    while not shutdown_event.is_set():
        batches = await consumer.getmany(timeout_ms=1000, max_records=100)
        for partition, messages in batches.items():
            for msg in messages:
                if shutdown_event.is_set():
                    return
                event = UsageEvent.model_validate(msg.value)
                with operation(
                    "consumer",
                    "usage.consume",
                    kind=trace.SpanKind.CONSUMER,
                    parent=kafka_parent(getattr(msg, "headers", None)),
                    request_id=event.request_id,
                    event_id=event.event_id,
                ):
                    with operation("consumer", "dynamodb.project"):
                        await handle_event(event)
                    await consumer.commit({partition: msg.offset + 1})


async def consume() -> None:
    """Main consumer lifecycle. Runs until SIGTERM/SIGINT."""
    consumer = AIOKafkaConsumer(
        KAFKA_TOPIC,
        bootstrap_servers=KAFKA_BROKER,
        group_id=KAFKA_GROUP_ID,
        # Start from earliest unprocessed offset for the group
        auto_offset_reset="earliest",
        # Manual commit so we only ack after successful DynamoDB writes
        enable_auto_commit=False,
        value_deserializer=lambda b: json.loads(b.decode("utf-8")),
        # How long to wait for new messages before the loop iterates
        consumer_timeout_ms=1000,
    )

    shutdown_event = asyncio.Event()

    def _signal_handler():
        logger.info("Shutdown signal received — draining consumer...")
        shutdown_event.set()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, _signal_handler)

    logger.info(
        "Starting consumer | broker=%s topic=%s group=%s",
        KAFKA_BROKER,
        KAFKA_TOPIC,
        KAFKA_GROUP_ID,
    )

    try:
        await consumer.start()
        logger.info("Consumer connected. Waiting for events...")
        await _consume_batch(consumer, shutdown_event)
    finally:
        await consumer.stop()
        logger.info("Consumer stopped cleanly.")


def main() -> None:
    asyncio.run(consume())


if __name__ == "__main__":
    main()
