"""Audit live SSE fault, cancellation and NGINX forwarding cases."""

import asyncio
import hashlib
import json
import os
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import httpx
from redis.asyncio import Redis

from contention import CHARGE, HOLD, MOCK, seed
from probe import KAFKA_BROKER, chat_body
from scripts.init_dynamodb import TABLE_NAME, get_dynamodb_client
from scripts.verify_ledger import audit, read_rows

GATEWAY = "http://stream-gateway:8000"
PROXY = "http://stream-proxy:8080"


@asynccontextmanager
async def gate(http):
    (await http.put(MOCK + "/response-gate")).raise_for_status()
    try:
        yield
    finally:
        (await http.delete(MOCK + "/response-gate")).raise_for_status()


async def state(http):
    response = await http.get(MOCK + "/stream-state")
    response.raise_for_status()
    return response.json()


def chat_stream(http, token, case, *, proxy=False, stall=False):
    headers = {"Authorization": f"Bearer {token}"}
    if stall:
        headers["X-Integration-Stall-Send"] = "yes"
    body = chat_body()
    body.update(stream=True, messages=[{"role": "user", "content": f"p03-{case}"}])
    base = PROXY if proxy else GATEWAY
    return http.stream(
        "POST", base + "/v1/chat/completions", json=body, headers=headers
    )


async def frames(response):
    async for line in response.aiter_lines():
        if line.startswith("data: "):
            yield line[6:]


def text(frame):
    return json.loads(frame)["choices"][0]["delta"].get("content")


async def wait_closed(http, store, team, *, unfinished):
    hashed = hashlib.sha256(team.encode()).hexdigest()
    async with asyncio.timeout(4):
        while True:
            upstream = await state(http)
            active = await store.zcard(f"admission:{{{hashed}}}:active")
            if not upstream["active"] and not active:
                assert upstream["unfinished"] == unfinished, upstream
                return
            await asyncio.sleep(0.05)


def check_pending(table, team, month, request_id):
    rows = list(read_rows(table, team))
    result = audit(rows, team, month, HOLD, expected_attempts=1)
    assert result["issues"] == {} and result["pending"] == {"held": 1}, result
    assert (result["reserved_nano"], result["settled_nano"]) == (HOLD, 0), result
    hold, = [
        row for row in rows
        if row["SK"].startswith("ATTEMPT#") and row.get("request_id") == request_id
    ]
    assert hold["attempt"] != request_id
    assert hold["dispatch_intent_at"] and hold["recovery_owner"]
    assert "reported_output" not in hold
    return result


async def clean_proxy(http, store, table, month):
    team = "stream-proxy"
    token, _ = seed(table, month, team, HOLD, None)
    before = await state(http)
    started = time.monotonic()
    async with gate(http), chat_stream(http, token, "split", proxy=True) as response:
        response.raise_for_status()
        request_id = response.headers["x-request-id"]
        iterator = frames(response)
        assert (
            json.loads(await anext(iterator))["choices"][0]["delta"]["role"]
            == "assistant"
        )
        assert text(await anext(iterator)) == "fixture"
        ttft = time.monotonic() - started
        # NGINX has buffering enabled by default. The text must arrive before
        # the test allows upstream completion to prove incremental delivery.
        assert (await state(http))["active"] == 1
        check_pending(table, team, month, request_id)
        await asyncio.sleep(0.1)
        (await http.delete(MOCK + "/response-gate")).raise_for_status()
        final = [frame async for frame in iterator]
    duration = time.monotonic() - started
    assert len(final) == 2 and final[-1] == "[DONE]"
    terminal = json.loads(final[0])
    assert terminal["choices"][0]["finish_reason"] == "stop"
    assert terminal["usage"]["total_tokens"] == 13
    await wait_closed(http, store, team, unfinished=before["unfinished"])
    async with asyncio.timeout(25):
        while True:
            result = audit(
                read_rows(table, team), team, month, HOLD, expected_attempts=1
            )
            if result["passed"]:
                break
            await asyncio.sleep(0.25)
    assert result["settled_nano"] == CHARGE
    print(
        json.dumps(
            {
                "case": team,
                "ttft_ms": round(ttft * 1000),
                "duration_ms": round(duration * 1000),
                "audit": result,
            }
        ),
        flush=True,
    )


async def disconnect_or_stall(http, store, table, month, case):
    team = f"stream-{case}"
    token, _ = seed(table, month, team, HOLD, None)
    before = await state(http)
    async with gate(http):
        url_is_proxy = case != "stall"
        async with chat_stream(
            http, token, case, proxy=url_is_proxy, stall=case == "stall"
        ) as response:
            response.raise_for_status()
            request_id = response.headers["x-request-id"]
            if case == "before":
                async with asyncio.timeout(3):
                    while not (await state(http))["active"]:
                        await asyncio.sleep(0.05)
            else:
                iterator = frames(response)
                assert (
                    json.loads(await anext(iterator))["choices"][0]["delta"]["role"]
                    == "assistant"
                )
                if case == "stall":
                    with_timeout = []
                    try:
                        async with asyncio.timeout(3):
                            with_timeout = [frame async for frame in iterator]
                    except httpx.RemoteProtocolError:
                        pass
                    assert not with_timeout, with_timeout
                else:
                    assert text(await anext(iterator)) == "fixture"
        await wait_closed(http, store, team, unfinished=before["unfinished"] + 1)
    print(
        json.dumps(
            {"case": team, "audit": check_pending(table, team, month, request_id)}
        ),
        flush=True,
    )


async def upstream_failure(http, store, table, month, case, expected):
    team = f"stream-{case}"
    token, _ = seed(table, month, team, HOLD, None)
    before = await state(http)
    async with chat_stream(http, token, case, proxy=True) as response:
        response.raise_for_status()
        request_id = response.headers["x-request-id"]
        received = [frame async for frame in frames(response)]
    assert received.count("[DONE]") == 1 and received[-1] == "[DONE]"
    chunks = [json.loads(frame) for frame in received[:-1]]
    assert any(
        chunk["choices"][0]["delta"].get("content") == "fixture" for chunk in chunks
    )
    assert [
        chunk["choices"][0]["finish_reason"]
        for chunk in chunks
        if chunk["choices"][0]["finish_reason"] is not None
    ] == ["error"]
    assert chunks[-1]["_error"]["code"] == expected
    assert all("usage" not in chunk for chunk in chunks)
    await wait_closed(http, store, team, unfinished=before["unfinished"] + 1)
    print(
        json.dumps(
            {
                "case": team,
                "error": expected,
                "audit": check_pending(table, team, month, request_id),
            }
        ),
        flush=True,
    )


async def main():
    table = get_dynamodb_client().Table(TABLE_NAME)
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    async with (
        httpx.AsyncClient(timeout=12) as http,
        Redis.from_url(os.environ["REDIS_URL"]) as store,
    ):
        before = (await http.get(MOCK + "/calls")).json()
        await clean_proxy(http, store, table, month)
        for case in ("before", "after", "stall"):
            await disconnect_or_stall(http, store, table, month, case)
        for case, error in (
            ("malformed", "stream_interrupted"),
            ("eof", "stream_interrupted"),
            ("idle", "provider_timeout"),
        ):
            await upstream_failure(http, store, table, month, case, error)
        after = (await http.get(MOCK + "/calls")).json()
        assert after == {"stream": before["stream"] + 7, "json": before["json"]}
        assert (await state(http))["fallback_calls"] == 0


if __name__ == "__main__":
    if (
        not __debug__
        or os.environ.get("DYNAMODB_ENDPOINT") != "http://dynamo:8000"
        or KAFKA_BROKER != "kafka:9092"
    ):
        raise SystemExit(
            "Requires the isolated integration stack with assertions enabled"
        )
    asyncio.run(main())
