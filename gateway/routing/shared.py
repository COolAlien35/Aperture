"""Admission and fenced outcomes for the shared provider circuit."""

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from math import ceil
from pathlib import Path
from uuid import uuid4
from typing import Protocol

from fastapi import HTTPException
from redis.exceptions import RedisError

SCRIPT = (Path(__file__).parents[1] / "redis_scripts" / "breaker.lua").read_text()
TIMINGS_MS = (30_000, 30_000, 150_000)  # failure window, cooldown, probe lease
logger = logging.getLogger(__name__)
MAX_RETRY_AFTER = 300


def retry_after(value: str | None, status: int) -> int:
    if status not in (429, 503) or not isinstance(value, str) or len(value) > 64:
        return 0
    value = value.strip()
    if value.isascii() and value.isdecimal():
        return min(int(value), MAX_RETRY_AFTER)
    try:
        date = parsedate_to_datetime(value)
    except (TypeError, ValueError, OverflowError):
        return 0
    if date.tzinfo is None:
        return 0
    return max(
        0,
        min(MAX_RETRY_AFTER, ceil((date - datetime.now(timezone.utc)).total_seconds())),
    )


def retry_headers(response, status):
    seconds = retry_after(response.headers.get("Retry-After"), status)
    return {"Retry-After": str(seconds)} if seconds else None


class ScriptStore(Protocol):
    async def eval(self, script: str, keys: int, *args: str | int) -> object: ...


@dataclass
class Permit:
    redis: ScriptStore
    key: str
    token: str
    probe: bool

    async def finish(self, status: int, *, retry_seconds: int = 0) -> None:
        if status == 200:
            action = "success"
        elif status >= 500 or status in (408, 429):
            action = "failure"
        else:
            action = "release"
        if not self.probe and action != "failure":
            return
        try:
            await self.redis.eval(
                SCRIPT,
                1,
                self.key,
                action,
                self.token,
                *TIMINGS_MS,
                retry_seconds * 1000,
            )
        except RedisError:
            logger.warning("Could not record circuit outcome")


async def acquire(
    redis: ScriptStore | None, provider: str, model: str
) -> Permit | None:
    if redis is None:
        raise HTTPException(503, "Routing state unavailable")
    key = f"breaker:{provider}:{model}"
    token = uuid4().hex
    try:
        result = await redis.eval(SCRIPT, 1, key, "acquire", token, *TIMINGS_MS)
    except RedisError:
        raise HTTPException(503, "Routing state unavailable") from None
    if result == "blocked":
        return None
    if result == "probe":
        return Permit(redis, key, token, True)
    if not isinstance(result, str) or len(result) != 32:
        raise HTTPException(503, "Routing state unavailable")
    return Permit(redis, key, result, False)
