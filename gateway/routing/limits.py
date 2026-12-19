"""Bound provider reads before HTTPX buffers JSON or assembles SSE lines."""

import asyncio
import os
import ssl
from functools import lru_cache

import httpx
from starlette.responses import StreamingResponse

MAX_RESPONSE_BYTES = 8 * 1024 * 1024
MAX_LINE_BYTES = 256 * 1024
SEND_SECONDS = 15.0


class ResponseLimitError(httpx.ProtocolError):
    pass


class LimitedBody(httpx.AsyncByteStream):
    def __init__(self, stream, sse):
        self.stream = stream
        self.sse = sse

    async def __aiter__(self):
        total = line_size = 0
        async for block in self.stream:
            total += len(block)
            if total > MAX_RESPONSE_BYTES:
                raise ResponseLimitError("Response exceeds byte limit")
            if self.sse:
                start = 0
                while start < len(block):
                    end = block.find(b"\n", start)
                    line_size += (len(block) if end < 0 else end) - start
                    if line_size > MAX_LINE_BYTES:
                        raise ResponseLimitError("Stream line exceeds byte limit")
                    if end < 0:
                        break
                    line_size = 0
                    start = end + 1
            yield block

    async def aclose(self):
        await self.stream.aclose()


async def limit_response(response):
    encoding = response.headers.get("content-encoding", "identity").strip().lower()
    if encoding != "identity":
        raise ResponseLimitError("Unexpected provider encoding")
    length = response.headers.get("content-length", "")
    if length.isdecimal() and int(length) > MAX_RESPONSE_BYTES:
        raise ResponseLimitError("Response exceeds byte limit")
    response.stream = LimitedBody(
        response.stream, response.request.extensions.get("sse", False)
    )


@lru_cache(maxsize=1)
def _default_provider_tls() -> ssl.SSLContext:
    # Only share the process's bundled CA trust. Clients and cookies stay local.
    return httpx.create_ssl_context(verify=True, trust_env=False)


def provider_client(timeout):
    # Preserve HTTPX's per-request loading for operator-managed trust stores.
    custom_trust = os.environ.get("SSL_CERT_FILE") or os.environ.get("SSL_CERT_DIR")
    return httpx.AsyncClient(
        timeout=timeout,
        verify=True if custom_trust else _default_provider_tls(),
        follow_redirects=False,
        headers={"Accept-Encoding": "identity"},
        event_hooks={"response": [limit_response]},
    )


class BoundedStream(StreamingResponse):
    async def stream_response(self, send):
        async def timed_send(message):
            try:
                async with asyncio.timeout(SEND_SECONDS):
                    await send(message)
            except TimeoutError as exc:
                raise OSError("Downstream send timed out") from exc

        try:
            await super().stream_response(timed_send)
        finally:
            close = getattr(self.body_iterator, "aclose", None)
            if close is not None:
                await close()
