"""Explicit, short-lived reuse of deterministic text completions."""

import asyncio
import hashlib
import hmac
import json
import os
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import uuid4

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError

from gateway import semantic

# The digest in each slot prevents reuse on a slot collision.
SLOTS = 128
MAX_BYTES = 65536
TTL = 300
IO_SECONDS = 0.2
ADMIT = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then redis.call('EXPIRE', KEYS[1], 60) end
if count > 60 then return {'limited'} end
local value = redis.call('GET', KEYS[2])
local matches = {'hit'}
if value and string.sub(value, 1, 64) == ARGV[1] and #value <= 65664 then
    table.insert(matches, value)
end
for i = 4, #KEYS do
    value = redis.call('GET', KEYS[i])
    if value and string.sub(value, 1, 64) == ARGV[1] and #value <= 65664 then
        table.insert(matches, value)
    end
end
if #matches > 1 then return matches end
if redis.call('SET', KEYS[3], ARGV[2], 'NX', 'EX', 150) then return {'owner'} end
return {'busy'}
"""
FINISH = """
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
if ARGV[2] ~= '' then redis.call('SET', KEYS[2], ARGV[2], 'EX', ARGV[3]) end
return redis.call('DEL', KEYS[1])
"""


@dataclass
class Entry:
    secret: bytes
    digest: str
    prefix: str
    vector: tuple[str, str] | None = None
    exact: str = ""
    minimum: float = 1.0
    ttl: int = TTL
    value: str = ""

    def signature(self, text):
        return hmac.new(
            self.secret, (self.digest + text).encode(), hashlib.sha256
        ).hexdigest()

    def save(self, response):
        if response.status_code != 200 or len(response.body) > MAX_BYTES:
            return
        try:
            choice = json.loads(response.body)["choices"][0]
            text = choice["message"]["content"]
            if choice["finish_reason"] != "stop":
                return
        except (KeyError, IndexError, TypeError, ValueError):
            return
        if isinstance(text, str) and text:
            if self.vector:
                text = json.dumps([self.exact, self.vector, text], ensure_ascii=False)
            if len(text.encode()) <= MAX_BYTES:
                self.value = self.digest + self.signature(text) + text

    def read(self, value):
        if not isinstance(value, str) or not value.startswith(self.digest):
            return None
        text = value[128:]
        if not text or not hmac.compare_digest(
            value[64:128].encode(), self.signature(text).encode()
        ):
            return None
        if not self.vector:
            return text, "exact", 1.0
        try:
            exact, stored, answer = json.loads(text)
        except (ValueError, TypeError):
            return None
        if (
            not isinstance(exact, str)
            or not isinstance(stored, list)
            or len(stored) != 2
            or stored[0] != self.vector[0]
            or stored[1] not in semantic.FORMS
            or not isinstance(answer, str)
            or not answer
        ):
            return None
        if exact == self.exact:
            return answer, "exact", 1.0
        score = semantic.similarity(self.vector, stored)
        if score >= self.minimum:
            return answer, "semantic", score
        return None


def identify(request, chat, payload):
    secret = os.getenv("APERTURE_CACHE_SECRET", "").encode()
    directives = request.headers.get("cache-control", "").lower()
    mode = request.headers.get("x-aperture-cache")
    if (
        len(secret) < 32
        or mode not in ("exact", "semantic")
        or "no-store" in directives
        or "no-cache" in directives
        or chat.stream
        or chat.temperature != 0
    ):
        return None
    scope = [request.state.team_id, request.state.key_id, request.state.role]
    namespace = hmac.new(secret, json.dumps(scope).encode(), hashlib.sha256).hexdigest()
    validated = chat.model_dump(mode="json", exclude_none=True)
    policy = os.getenv("APERTURE_CACHE_VERSION", "1")
    try:
        ttl = int(os.getenv("APERTURE_CACHE_TTL_SECONDS", str(TTL)))
    except ValueError:
        return None
    if not 1 <= ttl <= TTL:
        return None

    def digest_for(*parts):
        canonical = json.dumps(
            [scope, "anthropic", policy, ttl, *parts],
            sort_keys=True,
            separators=(",", ":"),
        )
        return hmac.new(secret, canonical.encode(), hashlib.sha256).hexdigest()

    digest = digest_for("text-v1", validated, payload)
    if mode == "semantic":
        if (
            len(chat.messages) != 1
            or chat.messages[0].role != "user"
            or chat.stop is not None
        ):
            return None
        vector = semantic.features(chat.messages[0].content)
        minimum = semantic.threshold()
        if vector is None or minimum is None:
            return None
        validated.pop("messages")
        options = {key: value for key, value in payload.items() if key != "messages"}
        group = digest_for(semantic.VERSION, validated, options, vector[0])
        return Entry(
            secret, group, "cache:{" + namespace + "}:", vector, digest, minimum, ttl
        )
    return Entry(secret, digest, "cache:{" + namespace + "}:", ttl=ttl)


async def audited_hit(request, model, text, kind, score):
    state = request.state
    try:
        await asyncio.to_thread(
            request.app.state.dynamo.put_item,
            TableName=os.getenv("DYNAMODB_TABLE", "aperture_data"),
            ConditionExpression="attribute_not_exists(PK)",
            Item={
                "PK": {"S": "TEAM#" + state.team_id},
                "SK": {"S": "CACHE_HIT#" + state.request_id},
                "key_id": {"S": state.key_id},
                "model": {"S": model},
                "kind": {"S": kind},
                "score": {"N": str(score)},
                "cost_nano": {"N": "0"},
                "created_at": {"N": str(int(time.time()))},
            },
        )
    except Exception:
        raise HTTPException(503, "Cache audit unavailable") from None
    return JSONResponse(
        {
            "id": "chatcmpl-" + state.request_id,
            "created": int(time.time()),
            "model": model,
            "object": "chat.completion",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {"role": "assistant", "content": text},
                }
            ],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            "_aperture": {
                "request_id": state.request_id,
                "cache": kind,
                "score": score,
            },
        },
        headers={"X-Aperture-Cache": "hit", "Cache-Control": "no-store"},
    )


@asynccontextmanager
async def lookup(request, chat, payload):
    entry = identify(request, chat, payload)
    store = getattr(request.app.state, "redis", None)
    if entry is None or store is None:
        yield None, None
        return

    slot = entry.prefix + str(int(entry.digest, 16) % SLOTS)
    lock = slot + ":lock"
    candidates = []
    if entry.vector:
        base = slot + ":semantic:"
        slot = base + entry.vector[1]
        lock = base + "owner"
        candidates = [base + form for form in semantic.FORMS if form != entry.vector[1]]
    token = uuid4().hex
    try:
        async with asyncio.timeout(IO_SECONDS):
            result = await store.eval(
                ADMIT,
                3 + len(candidates),
                entry.prefix + "rate",
                slot,
                lock,
                *candidates,
                entry.digest,
                token,
            )
    except (RedisError, TimeoutError, UnicodeError):
        result = ["bypass"]
    if result[0] in ("limited", "busy"):
        raise HTTPException(429, "Cache request limited", headers={"Retry-After": "1"})
    if result[0] == "hit":
        matches = (match for value in result[1:] if (match := entry.read(value)))
        match = max(
            matches, key=lambda item: (item[1] == "exact", item[2]), default=None
        )
        if match:
            yield await audited_hit(request, chat.model, *match), None
            return
        # A corrupt or below-threshold candidate can be replaced by a fenced miss.
        try:
            async with asyncio.timeout(IO_SECONDS):
                owned = await store.set(lock, token, nx=True, ex=150)
        except (RedisError, TimeoutError):
            owned = None
        else:
            if not owned:
                raise HTTPException(
                    429, "Cache request limited", headers={"Retry-After": "1"}
                )
        result = ["owner"] if owned else ["bypass"]
    if result[0] != "owner":
        yield None, None
        return
    try:
        yield None, entry
    finally:
        try:
            async with asyncio.timeout(IO_SECONDS):
                await store.eval(FINISH, 2, lock, slot, token, entry.value, entry.ttl)
        except (RedisError, TimeoutError):
            pass  # The lease expires even if the owner loses Redis.
