import asyncio
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from gateway.routing import limits


class Body(httpx.AsyncByteStream):
    def __init__(self, blocks):
        self.blocks = blocks
        self.reads = 0
        self.closed = False

    async def __aiter__(self):
        for block in self.blocks:
            self.reads += 1
            yield block

    async def aclose(self):
        self.closed = True


@pytest.mark.asyncio
async def test_provider_transport_does_not_follow_redirects(monkeypatch):
    seen = []

    def respond(request):
        seen.append(request.url.host)
        return httpx.Response(307, headers={"location": "https://other-provider.invalid/next"})

    client_class = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: client_class(
        transport=httpx.MockTransport(respond), **kwargs))
    async with limits.provider_client(1) as client:
        response = await client.post("https://provider.invalid/chat")
    assert response.status_code == 307
    assert seen == ["provider.invalid"]


@pytest.mark.asyncio
@pytest.mark.parametrize("headers,reads", [
    ({"Content-Length": "11"}, 0), ({"Content-Encoding": "gzip"}, 0), ({}, 2),
])
async def test_json_rejected_before_full_buffer(monkeypatch, headers, reads):
    monkeypatch.setattr(limits, "MAX_RESPONSE_BYTES", 10)
    body = Body([b"a" * 6, b"b" * 5, b"unused"])

    def respond(request):
        assert request.headers["accept-encoding"] == "identity"
        return httpx.Response(200, headers=headers, stream=body)

    client_class = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: client_class(
        transport=httpx.MockTransport(respond), **kwargs))
    async with limits.provider_client(1) as client:
        with pytest.raises(limits.ResponseLimitError):
            await client.post("https://mock.invalid")
    assert body.closed
    assert body.reads == reads


@pytest.mark.asyncio
async def test_split_stream_lines_bound_before_newline(monkeypatch):
    monkeypatch.setattr(limits, "MAX_LINE_BYTES", 4)
    body = Body([b"1234\na", b"bcd", b"e", b"unused"])
    iterator = aiter(limits.LimitedBody(body, True))
    assert await anext(iterator) == b"1234\na"
    assert await anext(iterator) == b"bcd"
    with pytest.raises(limits.ResponseLimitError):
        await anext(iterator)
    assert body.reads == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("disconnect", [True, False])
async def test_stalled_send_closes_iterator_without_read_ahead(monkeypatch, disconnect):
    monkeypatch.setattr(limits, "SEND_SECONDS", 0.05)
    history = []

    async def upstream():
        try:
            history.append("first")
            yield "first"
            history.append("second")
            yield "second"
        finally:
            history.append("closed")

    async def send(message):
        if message["type"] == "http.response.body":
            if disconnect:
                raise OSError("disconnected")
            await asyncio.Event().wait()

    with pytest.raises(OSError):
        await limits.BoundedStream(upstream()).stream_response(send)
    assert history == ["first", "closed"]


@pytest.mark.asyncio
async def test_gateway_stalled_client_closes_provider(monkeypatch):
    import json
    from gateway.main import app
    from starlette.requests import ClientDisconnect

    async def identify(request):
        request.state.role = "Admin"
        return request

    async def admit(request):
        return request

    monkeypatch.setattr(limits, "SEND_SECONDS", 0.05)
    body = Body([
        b'data: {"type":"message_start","message":{"usage":{"input_tokens":3}}}\n\n',
        b'data: {"type":"content_block_delta","delta":{"text":"unread"}}\n\n',
    ])
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(200, stream=body)

    client_class = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: client_class(
        transport=httpx.MockTransport(respond), **kwargs))
    scope = dict(type="http", method="POST", path="/v1/chat/completions",
                 asgi={"version": "3.0", "spec_version": "2.4"}, headers=[], query_string=b"")
    payload = {"model": "gpt-4o", "messages": [{"role": "user", "content": "test"}], "stream": True}
    receive = AsyncMock(return_value={"type": "http.request", "body": json.dumps(payload).encode()})

    async def send(message):
        if message["type"] == "http.response.body":
            await asyncio.Event().wait()

    with patch("gateway.main.admit_chat", new_callable=AsyncMock), patch("gateway.main.auth_middleware", identify), patch(
        "gateway.main.budget_check_middleware", admit
    ), patch("gateway.main.acquire", return_value=AsyncMock()), patch(
        "gateway.routing.streaming.publish_usage_event"
    ), patch("gateway.routing.streaming.settle_usage") as settle:
        with pytest.raises(ClientDisconnect):
            await asyncio.wait_for(app(scope, receive, send), timeout=2)
    assert len(calls) == 1
    assert body.closed and body.reads == 1
    settle.assert_not_awaited()


@pytest.mark.asyncio
async def test_oversized_stream_terminates_once_without_replay(monkeypatch):
    from starlette.requests import Request
    from gateway.routing.streaming import call_anthropic_streaming

    monkeypatch.setattr(limits, "MAX_LINE_BYTES", 64)
    body = Body([b"data: " + b"x" * 55, b"xxxx", b"unread"])
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(200, stream=body)

    client_class = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: client_class(
        transport=httpx.MockTransport(respond), **kwargs))
    request = Request({"type": "http"})
    with patch("gateway.routing.streaming.publish_usage_event"), patch(
        "gateway.routing.streaming.settle_usage"
    ) as settle:
        response = await call_anthropic_streaming(request, {}, "gpt-4o")
        chunks = [chunk async for chunk in response.body_iterator]
    assert "provider_response_limit" in chunks[0]
    assert chunks[1:] == ["data: [DONE]\n\n"]
    assert body.closed and body.reads == 2
    assert len(calls) == 1
    settle.assert_not_awaited()
