"""Relay OpenAI text SSE and settle only after the provider's terminal frame."""

import asyncio
import json
import logging
from uuid import uuid4

import httpx

from gateway.budget.ledger import settle_usage
from gateway.routing import circuit_breaker, deadline, limits
from gateway.routing.shared import retry_after
from gateway.routing.streaming import stream_error, stream_response

logger = logging.getLogger(__name__)
TERMINAL_REASONS = {"stop", "length", "content_filter"}


async def data_frames(response, expires):
    lines: list[str] = []
    size = 0
    async for line in deadline.lines(response, expires):
        if not line:
            if lines:
                yield "\n".join(lines)
                lines.clear()
                size = 0
        elif line.startswith("data:"):
            value = line[5:].removeprefix(" ")
            size += len(value.encode()) + 1
            if size > limits.MAX_LINE_BYTES:
                raise limits.ResponseLimitError("Provider SSE frame exceeds limit")
            lines.append(value)


def normalize_chunk(frame, model):
    chunk = json.loads(frame)
    if (
        not isinstance(chunk, dict)
        or chunk.get("object") != "chat.completion.chunk"
        or not isinstance(chunk.get("id"), str)
        or type(chunk.get("created")) is not int
    ):
        raise httpx.RemoteProtocolError("Invalid OpenAI streaming chunk")
    choices = chunk.get("choices")
    if not isinstance(choices, list) or len(choices) > 1:
        raise httpx.RemoteProtocolError("Invalid OpenAI streaming choices")
    return {
        "id": chunk["id"],
        "object": chunk["object"],
        "created": chunk["created"],
        "model": model,
        "choices": choices,
    }, chunk.get("usage")


async def events(request, payload):
    model = payload["model"]
    response_id = "chatcmpl-" + uuid4().hex
    outcome = 502
    retry_seconds = 0
    stream_status = "error"
    finish = None
    usage_frame = None
    counts: tuple[int | None, int | None] = (None, None)
    timeout = httpx.Timeout(connect=10.0, read=120.0, write=10.0, pool=10.0)
    try:
        async with limits.provider_client(timeout) as client:
            async with deadline.open_stream(
                client,
                circuit_breaker.OPENAI_API_URL,
                provider="openai",
                headers={"Authorization": "Bearer " + circuit_breaker.OPENAI_API_KEY},
                json={
                    **payload,
                    "stream": True,
                    "stream_options": {"include_usage": True},
                },
                extensions={"sse": True},
            ) as (response, expires):
                if response.status_code != 200:
                    outcome = response.status_code
                    retry_seconds = retry_after(
                        response.headers.get("Retry-After"), outcome
                    )
                    raise httpx.RemoteProtocolError("OpenAI rejected stream")
                async for frame in data_frames(response, expires):
                    if frame == "[DONE]":
                        if finish is None:
                            raise httpx.RemoteProtocolError(
                                "OpenAI stream omitted finish reason"
                            )
                        outcome = 200
                        stream_status = "success"
                        yield f"data: {json.dumps(finish)}\n\n"
                        if usage_frame is not None:
                            yield f"data: {json.dumps(usage_frame)}\n\n"
                        yield "data: [DONE]\n\n"
                        return
                    chunk, usage = normalize_chunk(frame, model)
                    response_id = chunk["id"]
                    if not chunk["choices"]:
                        if (
                            finish is None
                            or usage_frame is not None
                            or not isinstance(usage, dict)
                        ):
                            raise httpx.RemoteProtocolError(
                                "Invalid OpenAI streaming usage"
                            )
                        inputs, outputs = (
                            usage.get("prompt_tokens"),
                            usage.get("completion_tokens"),
                        )
                        if (
                            type(inputs) is not int
                            or inputs < 0
                            or type(outputs) is not int
                            or outputs < 0
                        ):
                            raise httpx.RemoteProtocolError(
                                "Invalid OpenAI usage counts"
                            )
                        counts = (inputs, outputs)
                        usage_frame = {
                            **chunk,
                            "usage": {
                                "prompt_tokens": inputs,
                                "completion_tokens": outputs,
                                "total_tokens": inputs + outputs,
                            },
                        }
                        continue
                    choice = chunk["choices"][0]
                    if (
                        finish is not None
                        or not isinstance(choice, dict)
                        or choice.get("index") != 0
                        or not isinstance(choice.get("delta"), dict)
                    ):
                        raise httpx.RemoteProtocolError(
                            "Invalid OpenAI streaming choice"
                        )
                    reason = choice.get("finish_reason")
                    delta = choice["delta"]
                    if (
                        set(delta) - {"role", "content", "refusal"}
                        or delta.get("role") not in (None, "assistant")
                        or any(
                            delta.get(field) is not None
                            and not isinstance(delta[field], str)
                            for field in ("content", "refusal")
                        )
                    ):
                        raise httpx.RemoteProtocolError(
                            "Unsupported OpenAI streaming delta"
                        )
                    if reason is None:
                        yield f"data: {json.dumps(chunk)}\n\n"
                    elif reason in TERMINAL_REASONS:
                        finish = chunk
                    else:
                        raise httpx.RemoteProtocolError(
                            "Unsupported OpenAI finish reason"
                        )
                raise httpx.RemoteProtocolError("OpenAI stream omitted terminal frame")
    except (GeneratorExit, asyncio.CancelledError):
        if outcome != 200:
            stream_status = "partial"
            outcome = 0
        raise
    except (TimeoutError, httpx.HTTPError, ValueError, TypeError) as exc:
        code = "stream_interrupted"
        if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
            outcome = 504
            code = "provider_timeout"
        elif isinstance(exc, limits.ResponseLimitError):
            code = "provider_response_limit"
        elif isinstance(exc, httpx.ConnectError):
            code = "provider_unreachable"
        logger.warning("OpenAI stream failed (%s)", code)
        yield stream_error(response_id, model, code)
        yield "data: [DONE]\n\n"
    finally:
        request.state.stream_status = stream_status
        if retry_seconds:
            await request.state.provider_permit.finish(
                outcome, retry_seconds=retry_seconds
            )
        else:
            await request.state.provider_permit.finish(outcome)
        if outcome == 200:
            await settle_usage(request, *counts)


async def call_openai_streaming(request, payload):
    return stream_response(request, events(request, payload))
