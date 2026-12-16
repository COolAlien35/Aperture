"""Bound chat input and reserve shared Redis capacity before cache or billing."""

import asyncio
import hashlib
import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path

from anyio import CancelScope
from redis.exceptions import RedisError
from starlette.requests import ClientDisconnect
from starlette.responses import JSONResponse

logger = logging.getLogger(__name__)
SCRIPT = (
    Path(__file__).resolve().parents[1] / "redis_scripts" / "admission.lua"
).read_text()
REQUEST_SECONDS = 150
LEASE_MS = 180_000
BODY_SECONDS = 10
REDIS_SECONDS = 2


@dataclass(frozen=True)
class AdmissionLimits:
    body_bytes: int = 98304
    tenant_rate: int = 120
    key_rate: int = 60
    tenant_active: int = 12
    key_active: int = 4

    @classmethod
    def from_env(cls):
        defaults = cls()
        values = {
            name: int(os.getenv(f"APERTURE_CHAT_{name.upper()}", str(default)))
            for name, default in vars(defaults).items()
        }
        if any(value < 1 for value in values.values()):
            raise ValueError("Chat admission limits must be positive integers")
        return cls(**values)


class AdmissionDenied(Exception):
    def __init__(self, status, code, message, retry_after=None):
        self.status = status
        self.code = code
        self.message = message
        self.retry_after = retry_after

    def response(self):
        error_type = {429: "rate_limit_error", 503: "server_error", 504: "server_error"}
        headers = {"Retry-After": str(self.retry_after)} if self.retry_after else None
        return JSONResponse(
            status_code=self.status,
            headers=headers,
            content={
                "error": {
                    "type": error_type.get(self.status, "invalid_request_error"),
                    "code": self.code,
                    "message": self.message,
                }
            },
        )


def unavailable():
    return AdmissionDenied(503, "admission_unavailable", "Admission state unavailable")


async def read_chat_body(request, limit):
    length = request.headers.get("content-length")
    try:
        if length is not None and (not length.isascii() or not length.isdecimal()):
            raise ValueError("Invalid Content-Length")
        if length is not None and int(length) > limit:
            raise AdmissionDenied(
                413, "request_too_large", "Chat request exceeds the byte limit"
            )
    except ValueError:
        raise AdmissionDenied(
            400, "invalid_request", "Invalid Content-Length"
        ) from None

    body = bytearray()
    try:
        async with asyncio.timeout(BODY_SECONDS):
            async for chunk in request.stream():
                if len(body) + len(chunk) > limit:
                    raise AdmissionDenied(
                        413, "request_too_large", "Chat request exceeds the byte limit"
                    )
                body.extend(chunk)
    except TimeoutError:
        raise AdmissionDenied(
            408, "body_timeout", "Chat request body timed out"
        ) from None
    except ClientDisconnect:
        raise AdmissionDenied(
            400, "client_disconnected", "Client disconnected while sending the body"
        ) from None
    return json.loads(body)


class ChatAdmission:
    def __init__(self, store, limits):
        self.limits = limits
        self.store = store
        self.script = store.register_script(SCRIPT)

    async def acquire(self, request):
        tenant = hashlib.sha256(request.state.team_id.encode()).hexdigest()
        key = hashlib.sha256(request.state.key_id.encode()).hexdigest()
        prefix = f"admission:{{{tenant}}}:"
        keys = [
            prefix + "rate",
            prefix + "rate:" + key,
            prefix + "active",
            prefix + "active:" + key,
        ]
        request_id = request.state.request_id
        limits = self.limits
        try:
            async with asyncio.timeout(REDIS_SECONDS):
                result, retry_after = await self.script(
                    keys=keys,
                    args=[
                        "acquire",
                        request_id,
                        limits.tenant_rate,
                        limits.key_rate,
                        limits.tenant_active,
                        limits.key_active,
                        LEASE_MS,
                    ],
                )
        except (RedisError, TimeoutError):
            raise unavailable() from None
        if result == 2:
            raise AdmissionDenied(
                429, "rate_limit_exceeded", "Chat request rate exceeded", retry_after
            )
        if result == 3:
            raise AdmissionDenied(
                429,
                "concurrency_limit_exceeded",
                "Too many active chat requests",
                retry_after,
            )
        if result != 1:
            raise unavailable()
        request.state.chat_lease = (self, keys, request_id)

    async def release(self, keys, request_id):
        with CancelScope(shield=True):
            try:
                async with asyncio.timeout(REDIS_SECONDS):
                    await self.script(keys=keys, args=["release", request_id])
            except (RedisError, TimeoutError):
                logger.warning("Chat capacity release deferred to lease expiration")
