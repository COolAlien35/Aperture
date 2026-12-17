"""
Shared Pydantic models — used by Person A, B, and C.

IMPORTANT: The `usage` field names (prompt_tokens / completion_tokens)
are a shared contract. Do NOT rename without team agreement.
"""

from __future__ import annotations

from datetime import datetime
from pydantic import BaseModel, Field, ConfigDict, model_validator
from typing import Annotated, Any, Literal

from gateway.config import MAX_OUTPUT_TOKENS

# ──────────────────────────────────────────────
# Request models (OpenAI-compatible public API)
# ──────────────────────────────────────────────


NonEmptyText = Annotated[str, Field(min_length=1)]
OutputLimit = Annotated[int, Field(gt=0, le=MAX_OUTPUT_TOKENS)]


class TextBlock(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    type: Literal["text"]
    text: NonEmptyText


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    role: Literal["system", "developer", "user", "assistant"]
    content: NonEmptyText | Annotated[list[TextBlock], Field(min_length=1)]


class ChatCompletionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    model: NonEmptyText
    messages: list[ChatMessage] = Field(min_length=1)
    max_tokens: OutputLimit | None = None
    max_completion_tokens: OutputLimit | None = None
    temperature: float | None = Field(default=None, ge=0, le=1)
    top_p: float | None = Field(default=None, ge=0, le=1)
    stream: bool = False
    stop: (
        NonEmptyText
        | Annotated[list[NonEmptyText], Field(min_length=1, max_length=4)]
        | None
    ) = None
    n: int = Field(default=1, ge=1, le=1)

    @model_validator(mode="after")
    def check_options(self):
        if self.max_tokens is not None and self.max_completion_tokens is not None:
            raise ValueError("Specify one output-token limit")
        if not any(message.role == "user" for message in self.messages):
            raise ValueError("A user message is required")
        return self


# ──────────────────────────────────────────────
# Response models (OpenAI-compatible public API)
# ──────────────────────────────────────────────


class Usage(BaseModel):
    """
    Normalized usage — Anthropic's input_tokens/output_tokens are mapped
    to OpenAI's prompt_tokens/completion_tokens by the translator.

    SHARED CONTRACT: B's reconciliation and C's Kafka events both
    read these field names. Do NOT change without team agreement.
    """

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


class ChoiceMessage(BaseModel):
    role: str = "assistant"
    content: str = ""


class Choice(BaseModel):
    index: int = 0
    message: ChoiceMessage
    finish_reason: str | None = None  # "stop" | "length" | None


class ChatCompletionResponse(BaseModel):
    id: str = ""
    object: str = "chat.completion"
    created: int = 0
    model: str = ""
    choices: list[Choice] = []
    usage: Usage = Field(default_factory=Usage)


# ──────────────────────────────────────────────
# Streaming chunk models
# ──────────────────────────────────────────────


class DeltaContent(BaseModel):
    role: str | None = None
    content: str | None = None


class StreamChoice(BaseModel):
    index: int = 0
    delta: DeltaContent
    finish_reason: str | None = None


class ChatCompletionChunk(BaseModel):
    id: str = ""
    object: str = "chat.completion.chunk"
    created: int = 0
    model: str = ""
    choices: list[StreamChoice] = []


# ──────────────────────────────────────────────
# Error model (consistent shape for all providers)
# ──────────────────────────────────────────────


class GatewayError(BaseModel):
    """OpenAI-shaped error response. Used for both provider errors
    and gateway-generated errors (budget exceeded, auth failure, etc.)."""

    error: dict = Field(
        default_factory=lambda: {
            "message": "",
            "type": "gateway_error",
            "code": None,
        }
    )


# ──────────────────────────────────────────────
# Usage event model (Person C: Kafka streaming & DynamoDB logging)
# ──────────────────────────────────────────────


VERSIONED_USAGE_FIELDS = {
    "schema_version",
    "attempt_id",
    "provider",
    "price_version",
    "currency",
    "traceparent",
}


class UsageEvent(BaseModel):
    """
    Kafka usage event schema — Person C contract.
    Published by gateway/events/producer.py after request reconciliation.
    Consumed by consumer service for DynamoDB writes and spend aggregation.

    Per PRD and Design Decisions #7 and #8:
      - request_id generated at request start in main.py
      - Token counts normalized to OpenAI format (prompt_tokens / completion_tokens)
      - Reporting identity uses the attempt ID, falling back to request ID
        for older events.
    """

    request_id: str
    key_id: str
    team_id: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    actual_cost_usd: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    usage_source: Literal["provider", "estimated", "unknown", "admin"] = "unknown"
    status: str = "success"  # "success" | "error" | "partial"
    timestamp: str  # ISO 8601 UTC
    error_message: str | None = None
    event_id: str | None = None
    schema_version: int | None = Field(default=None, strict=True, ge=1, le=1)
    attempt_id: NonEmptyText | None = None
    provider: NonEmptyText | None = None
    price_version: NonEmptyText | None = None
    currency: Literal["USD"] | None = None
    traceparent: str | None = Field(
        default=None, pattern=r"^00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}$"
    )
    reservation_month: str | None = Field(
        default=None, pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$"
    )
    cost_nano: int | None = Field(default=None, strict=True, ge=0)

    @model_validator(mode="after")
    def check_settlement_version(self):
        if self.schema_version is None:
            if any(
                getattr(self, field) is not None for field in VERSIONED_USAGE_FIELDS
            ):
                raise ValueError("Explicit settlement fields require schema_version")
            return self
        pending = self.status == "pending"
        if (
            not self.attempt_id
            or self.attempt_id == self.request_id
            or not all((self.request_id, self.team_id, self.key_id, self.model))
            or self.event_id
            != self.attempt_id + ("#pending" if pending else "#settled")
            or not self.provider
            or not self.price_version
            or not self.currency
            or not self.reservation_month
            or min(self.prompt_tokens, self.completion_tokens) < 0
            or self.total_tokens != self.prompt_tokens + self.completion_tokens
            or datetime.fromisoformat(self.timestamp).utcoffset() is None
        ):
            raise ValueError("Invalid version 1 usage event")
        if pending:
            if (
                self.cost_nano is not None
                or self.actual_cost_usd is not None
                or self.total_tokens
                or self.usage_source != "unknown"
            ):
                raise ValueError(
                    "Pending usage cannot claim authoritative tokens or cost"
                )
        elif (
            self.cost_nano is None
            or self.status != "success"
            or self.usage_source not in ("provider", "admin")
        ):
            raise ValueError("A settlement requires authoritative usage and cost")
        return self

    def model_post_init(self, __context: Any) -> None:
        if self.total_tokens == 0 and (self.prompt_tokens or self.completion_tokens):
            self.total_tokens = self.prompt_tokens + self.completion_tokens

    def to_dynamodb_usage_item(self) -> dict[str, Any]:
        """Convert usage event to DynamoDB single-table item for KEY#<key_id> / USAGE#<timestamp>."""
        from decimal import Decimal

        item: dict[str, Any] = {
            "PK": f"KEY#{self.key_id}",
            "SK": f"USAGE#{self.timestamp}",
            "request_id": self.request_id,
            "key_id": self.key_id,
            "team_id": self.team_id,
            "model": self.model,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "status": self.status,
            "usage_source": self.usage_source,
            "timestamp": self.timestamp,
            "GSI1PK": self.team_id,
            "GSI1SK": f"USAGE#{self.timestamp}",
        }
        for field in ("estimated_cost_usd", "actual_cost_usd"):
            value = getattr(self, field)
            if value is not None:
                item[field] = Decimal(str(value))
        if self.cost_nano is not None:
            item["actual_cost_usd"] = Decimal(self.cost_nano).scaleb(-9)
        if self.reservation_month:
            item["reservation_month"] = self.reservation_month
        if self.event_id:
            item["event_id"] = self.event_id
        if self.attempt_id is not None:
            item["attempt_id"] = self.attempt_id
        if self.error_message:
            item["error_message"] = self.error_message
        return item
