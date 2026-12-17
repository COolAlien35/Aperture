"""Classify immutable records and publish metadata-only quarantine entries."""

import asyncio
import hashlib
import json
import os
import time
from typing import Literal

from aiokafka.errors import KafkaTimeoutError
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from gateway.models import UsageEvent

QUARANTINE_RETENTION_MS = 14 * 24 * 60 * 60 * 1000
REPLAY_WINDOW_MS = 6 * 24 * 60 * 60 * 1000
DELIVERY_ATTEMPTS = 3
DELIVERY_TIMEOUT = 5
Reason = Literal[
    "malformed", "invalid_schema", "unsupported_version", "identity_conflict"
]


def quarantine_topic(source_topic: str) -> str:
    topic = os.getenv("KAFKA_DLQ_TOPIC", source_topic + ".dlq")
    if not topic or topic == source_topic:
        raise ValueError("Quarantine requires a distinct Kafka topic")
    return topic


class InvalidUsage(ValueError):
    def __init__(self, reason: Reason):
        self.reason = reason
        super().__init__(reason)


class QuarantineUnavailable(RuntimeError):
    """The broker did not confirm the required quarantine entry."""


def decode_usage(raw: bytes | None) -> UsageEvent:
    if raw is None:
        raise InvalidUsage("malformed")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        raise InvalidUsage("malformed") from None
    if isinstance(payload, dict):
        version = payload.get("schema_version")
        if type(version) is int and version != 1:
            raise InvalidUsage("unsupported_version")
    try:
        return UsageEvent.model_validate(payload)
    except ValidationError:
        raise InvalidUsage("invalid_schema") from None


class QuarantineRecord(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    version: Literal[1] = 1
    source_topic: str = Field(pattern=r"^[a-zA-Z0-9._-]{1,249}$")
    partition: int = Field(ge=0)
    offset: int = Field(ge=0)
    source_timestamp_ms: int | None
    quarantined_at_ms: int = Field(gt=0)
    reason: Reason
    payload_sha256: str | None = Field(pattern=r"^[a-f0-9]{64}$")

    @property
    def key(self) -> bytes:
        return f"{self.source_topic}:{self.partition}:{self.offset}".encode()

    @classmethod
    def from_message(cls, message, reason: Reason):
        timestamp = message.timestamp
        return cls(
            source_topic=message.topic,
            partition=message.partition,
            offset=message.offset,
            source_timestamp_ms=timestamp
            if timestamp is not None and timestamp >= 0
            else None,
            quarantined_at_ms=int(time.time() * 1000),
            reason=reason,
            payload_sha256=(
                hashlib.sha256(message.value).hexdigest()
                if message.value is not None
                else None
            ),
        )


async def quarantine(producer, topic, message, reason: Reason):
    record = QuarantineRecord.from_message(message, reason)
    for attempt in range(DELIVERY_ATTEMPTS):
        try:
            async with asyncio.timeout(DELIVERY_TIMEOUT):
                await producer.send_and_wait(
                    topic, record.model_dump_json().encode(), key=record.key
                )
            return
        except Exception as exc:
            retryable = isinstance(exc, (TimeoutError, KafkaTimeoutError)) or getattr(
                exc, "retriable", False
            )
            if not retryable or attempt == DELIVERY_ATTEMPTS - 1:
                raise QuarantineUnavailable(
                    f"Kafka did not acknowledge quarantine ({type(exc).__name__})"
                ) from None
        await asyncio.sleep(0.1 * 2**attempt)
