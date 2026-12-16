"""
Unit tests for SSE streaming passthrough and non-streaming provider calls.

Tests cover:
- Token estimation heuristic (_estimate_tokens_from_text)
- Header construction (_get_anthropic_headers)
- Non-streaming call (success, 4xx/5xx error translation, network exceptions)
- Streaming call:
  - Clean completion (message_start -> content_block_delta -> message_delta -> message_stop)
  - Token tracking in request.state.tokens_streamed_so_far
  - Client disconnect handling (GeneratorExit / partial tokens)
  - Provider errors (initial non-200 status, ConnectError, TimeoutException)
- Safe event publishing (_publish_event_safe)
"""

import json
from unittest.mock import patch, AsyncMock, MagicMock
import pytest
import httpx
from starlette.requests import Request

from gateway.routing.streaming import (
    _estimate_tokens_from_text,
    _get_anthropic_headers,
    call_anthropic_non_streaming,
    call_anthropic_streaming,
    _publish_event_safe,
)
from gateway.routing.circuit_breaker import anthropic_breaker


def _make_dummy_request() -> Request:
    """Create a dummy starlette Request with mock state."""
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/v1/chat/completions",
        "headers": [],
    }
    req = Request(scope)
    req.state.request_id = "test-req-123"
    req.state.key_id = "test-key"
    req.state.team_id = "test-team"
    req.state.role = "developer"
    req.state.provider_permit = AsyncMock()
    return req


class TestTokenEstimation:
    def test_estimate_empty(self):
        assert _estimate_tokens_from_text("") == 0
        assert _estimate_tokens_from_text(None) == 0

    def test_estimate_short(self):
        # Even short text should be >= 1 token
        assert _estimate_tokens_from_text("hi") == 1

    def test_estimate_longer(self):
        text = "Hello world this is a test"
        assert _estimate_tokens_from_text(text) == len(text) // 4


class TestAnthropicHeaders:
    def test_headers_structure(self):
        headers = _get_anthropic_headers()
        assert "x-api-key" in headers
        assert "anthropic-version" in headers
        assert headers["content-type"] == "application/json"


class TestCallAnthropicNonStreaming:
    @pytest.mark.asyncio
    async def test_successful_call(self):
        req = _make_dummy_request()
        mock_resp_data = {
            "id": "msg_123",
            "type": "message",
            "role": "assistant",
            "content": [{"type": "text", "text": "Test reply"}],
            "model": "claude-sonnet-4-6",
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 10, "output_tokens": 5},
        }
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = mock_resp_data

        with patch(
            "httpx.AsyncClient.post", new_callable=AsyncMock
        ) as mock_post, patch(
            "gateway.routing.streaming.publish_usage_event", new_callable=AsyncMock
        ) as mock_pub:
            mock_post.return_value = mock_resp

            res = await call_anthropic_non_streaming(
                req, {"model": "claude-sonnet-4-6", "messages": []}, "gpt-4o"
            )

            assert res.status_code == 200
            data = json.loads(res.body.decode("utf-8"))
            assert data["object"] == "chat.completion"
            assert data["choices"][0]["message"]["content"] == "Test reply"
            assert data["usage"]["prompt_tokens"] == 10
            assert data["usage"]["completion_tokens"] == 5
            assert data["_aperture"]["request_id"] == "test-req-123"
            mock_pub.assert_called_once()
            event = mock_pub.await_args.args[0]
            assert event.usage_source == "provider"
            assert event.actual_cost_usd is None

    @pytest.mark.asyncio
    async def test_provider_error_status(self):
        req = _make_dummy_request()
        mock_resp_data = {
            "type": "error",
            "error": {"type": "rate_limit_error", "message": "Too many requests"},
        }
        mock_resp = MagicMock()
        mock_resp.status_code = 429
        mock_resp.json.return_value = mock_resp_data

        with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
            mock_post.return_value = mock_resp

            res = await call_anthropic_non_streaming(
                req, {"model": "claude-sonnet-4-6", "messages": []}, "gpt-4o"
            )

            assert res.status_code == 429
            data = json.loads(res.body.decode("utf-8"))
            assert "error" in data
            assert data["error"]["type"] == "rate_limit_error"
            assert data["error"]["code"] == "rate_limit_error"

    @pytest.mark.asyncio
    async def test_connect_error(self):
        req = _make_dummy_request()
        with patch(
            "httpx.AsyncClient.post",
            side_effect=httpx.ConnectError("Connection refused"),
        ):
            res = await call_anthropic_non_streaming(
                req, {"model": "claude-sonnet-4-6", "messages": []}, "gpt-4o"
            )
            assert res.status_code == 502
            data = json.loads(res.body.decode("utf-8"))
            assert data["error"]["code"] == "provider_unreachable"

    @pytest.mark.asyncio
    async def test_timeout_error(self):
        req = _make_dummy_request()
        with patch(
            "httpx.AsyncClient.post", side_effect=httpx.TimeoutException("Timed out")
        ):
            res = await call_anthropic_non_streaming(
                req, {"model": "claude-sonnet-4-6", "messages": []}, "gpt-4o"
            )
            assert res.status_code == 504
            data = json.loads(res.body.decode("utf-8"))
            assert data["error"]["code"] == "provider_timeout"


class TestCallAnthropicStreaming:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("reported", [0, 4])
    async def test_clean_streaming_completion(self, reported):
        req = _make_dummy_request()
        anthropic_breaker.reset()

        sse_lines = [
            "event: message_start\n",
            'data: {"type":"message_start","message":{"id":"msg_1","type":"message","role":"assistant","usage":{"input_tokens":12}}}\n',
            "\n",
            "event: content_block_delta\n",
            'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"Hello "}}\n',
            "\n",
            "event: content_block_delta\n",
            'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"World!"}}\n',
            "\n",
            "event: message_delta\n",
            'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":4}}\n',
            "\n",
            "event: message_stop\n",
            'data: {"type":"message_stop"}\n',
            "\n",
        ]

        kafka = AsyncMock()

        async def mock_aiter_lines():
            for line in sse_lines:
                yield line.replace('"output_tokens":4', f'"output_tokens":{reported}')

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.aiter_lines = mock_aiter_lines

        # Create async context manager mock for client.stream
        stream_context = AsyncMock()
        stream_context.__aenter__.return_value = mock_resp
        stream_context.__aexit__.return_value = None

        with patch("httpx.AsyncClient.stream", return_value=stream_context), patch(
            "gateway.events.producer.get_producer", return_value=kafka
        ):
            streaming_resp = await call_anthropic_streaming(
                req, {"model": "claude-sonnet-4-6", "messages": []}, "gpt-4o"
            )

            assert streaming_resp.media_type == "text/event-stream"
            assert streaming_resp.headers["X-Request-ID"] == "test-req-123"

            # Consume the generator
            chunks = []
            async for chunk in streaming_resp.body_iterator:
                chunks.append(chunk)

            # Check chunks yielded
            full_stream = "".join(chunks)
            assert "data: [DONE]" in full_stream
            assert "Hello " in full_stream
            assert "World!" in full_stream
            assert req.state.prompt_tokens == 12
            assert req.state.tokens_streamed_so_far == reported
            event = kafka.send_and_wait.await_args.kwargs["value"]
            assert event["completion_tokens"] == reported
            assert event["usage_source"] == "provider"
            assert event["actual_cost_usd"] is None
            req.state.provider_permit.finish.assert_awaited_once_with(200)

    @pytest.mark.asyncio
    async def test_streaming_provider_500_error(self):
        req = _make_dummy_request()
        anthropic_breaker.reset()

        mock_resp = MagicMock()
        mock_resp.status_code = 500
        mock_resp.aread = AsyncMock(
            return_value=b'{"error":{"type":"api_error","message":"Overloaded"}}'
        )

        stream_context = AsyncMock()
        stream_context.__aenter__.return_value = mock_resp
        stream_context.__aexit__.return_value = None

        with patch("httpx.AsyncClient.stream", return_value=stream_context):
            streaming_resp = await call_anthropic_streaming(
                req, {"model": "claude-sonnet-4-6", "messages": []}, "gpt-4o"
            )

            chunks = []
            async for chunk in streaming_resp.body_iterator:
                chunks.append(chunk)

            full_stream = "".join(chunks)
            assert "_error" in full_stream
            assert "data: [DONE]" in full_stream
            assert req.state.provider_permit.finish.await_args.args[0] >= 500

    @pytest.mark.asyncio
    async def test_streaming_connect_error(self):
        req = _make_dummy_request()
        anthropic_breaker.reset()

        with patch(
            "httpx.AsyncClient.stream", side_effect=httpx.ConnectError("Unreachable")
        ):
            streaming_resp = await call_anthropic_streaming(
                req, {"model": "claude-sonnet-4-6", "messages": []}, "gpt-4o"
            )

            chunks = []
            async for chunk in streaming_resp.body_iterator:
                chunks.append(chunk)

            full_stream = "".join(chunks)
            assert "provider_unreachable" in full_stream
            assert "data: [DONE]" in full_stream
            assert req.state.provider_permit.finish.await_args.args[0] >= 500

    @pytest.mark.asyncio
    async def test_streaming_client_disconnect(self):
        """When client disconnects (GeneratorExit), partial status is published."""
        req = _make_dummy_request()

        async def mock_aiter_lines():
            yield "event: content_block_delta\n"
            yield 'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"Partial text"}}\n'
            # Client disconnects: generator is closed
            raise GeneratorExit()

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.aiter_lines = mock_aiter_lines

        stream_context = AsyncMock()
        stream_context.__aenter__.return_value = mock_resp
        stream_context.__aexit__.return_value = None

        with patch("httpx.AsyncClient.stream", return_value=stream_context), patch(
            "gateway.routing.streaming.publish_usage_event", new_callable=AsyncMock
        ) as mock_pub:
            streaming_resp = await call_anthropic_streaming(
                req, {"model": "claude-sonnet-4-6", "messages": []}, "gpt-4o"
            )

            try:
                async for _ in streaming_resp.body_iterator:
                    pass
            except GeneratorExit:
                pass

            mock_pub.assert_called_once()
            event = mock_pub.call_args[0][0].model_dump()
            assert event["usage_source"] == "estimated"
            assert event["status"] == "partial"
            assert event["completion_tokens"] > 0


class TestSafeEventPublishing:
    @pytest.mark.asyncio
    async def test_publish_event_safe_success(self):
        req = _make_dummy_request()
        with patch(
            "gateway.routing.streaming.publish_usage_event", new_callable=AsyncMock
        ) as mock_pub:
            await _publish_event_safe(
                request=req,
                original_model="gpt-4o",
                prompt_tokens=10,
                completion_tokens=20,
                status="success",
            )
            mock_pub.assert_called_once()
            called_event = mock_pub.call_args[0][0].model_dump()
            assert called_event["request_id"] == "test-req-123"
            assert called_event["key_id"] == "test-key"
            assert called_event["team_id"] == "test-team"
            assert called_event["prompt_tokens"] == 10
            assert called_event["completion_tokens"] == 20
            assert called_event["total_tokens"] == 30
            assert called_event["status"] == "success"

    @pytest.mark.asyncio
    async def test_publish_event_safe_swallows_exception(self):
        req = _make_dummy_request()
        with patch(
            "gateway.routing.streaming.publish_usage_event",
            side_effect=Exception("Kafka unavailable"),
        ):
            # Must not raise
            await _publish_event_safe(
                request=req,
                original_model="gpt-4o",
                prompt_tokens=5,
                completion_tokens=5,
                status="error",
            )


@pytest.mark.asyncio
@pytest.mark.parametrize("end", ["eof", "eof_after_delta", "malformed", "provider_error", "timeout", "read_error"])
async def test_partial_stream_never_replays_or_settles(end):
    import asyncio

    req = _make_dummy_request()

    async def events():
        yield 'data: {"type":"message_start","message":{"usage":{"input_tokens":1}}}'
        yield 'data: {"type":"content_block_delta","delta":{"text":"partial"}}'
        if end == "eof_after_delta":
            yield 'data: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":1}}'
        if end == "malformed":
            yield 'data: {bad'
        elif end == "provider_error":
            yield 'data: {"type":"error","error":{"message":"private"}}'
        elif end == "timeout":
            await asyncio.sleep(1)
        elif end == "read_error":
            raise httpx.ReadError("broken")

    context = AsyncMock()
    context.__aenter__.return_value = MagicMock(status_code=200, aiter_lines=events)
    with patch("httpx.AsyncClient.stream", return_value=context) as open_stream, patch(
        "gateway.routing.deadline.PROVIDER_SECONDS", 0.1
    ), patch("gateway.routing.streaming.settle_usage") as settle, patch(
        "gateway.routing.streaming.publish_usage_event"
    ):
        response = await call_anthropic_streaming(req, {}, "gpt-4o")
        chunks = [chunk async for chunk in response.body_iterator]
    assert "partial" in chunks[1]
    assert "_error" in chunks[-2] and "private" not in chunks[-2]
    assert all('"usage"' not in chunk for chunk in chunks)
    assert chunks.count("data: [DONE]\n\n") == 1
    assert open_stream.call_count == 1
    settle.assert_not_awaited()
    req.state.provider_permit.finish.assert_awaited_once_with(504 if end == "timeout" else 502)


@pytest.mark.asyncio
async def test_connect_timeout_retries_are_bounded():
    from gateway.routing import deadline

    client = AsyncMock()
    client.post.side_effect = httpx.ConnectTimeout("connect")
    with patch("gateway.routing.deadline.random.uniform", return_value=0):
        with pytest.raises(httpx.ConnectTimeout):
            await deadline.post(client, "https://mock.invalid")
    assert client.post.await_count == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [httpx.WriteTimeout, httpx.ReadTimeout, httpx.ReadError])
async def test_uncertain_dispatch_is_never_retried(failure):
    from gateway.routing import deadline

    client = AsyncMock()
    client.post.side_effect = failure("uncertain")
    with pytest.raises(failure):
        await deadline.post(client, "https://mock.invalid")
    client.post.assert_awaited_once()
