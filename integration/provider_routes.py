"""Prove provider admission, independent reservations, and fencing across two gateways."""

import asyncio
from datetime import datetime, timezone
import json
import os

import httpx
from redis.asyncio import Redis

from contention import GATEWAYS, MOCK, chat, seed, snapshot, wait_for_dispatch
from gateway.auth.key_management import generate_virtual_key, lookup_id
from gateway.routing.shared import acquire
from probe import KAFKA_BROKER, chat_body
from scripts.init_dynamodb import TABLE_NAME, get_dynamodb_client
from scripts.verify_ledger import audit, read_rows

TEAM = "provider-routes"
PRIMARY = "breaker:anthropic:claude-sonnet-4-6"
FALLBACK = "breaker:openai:gpt-4o"
CAP = 5000


def body(text):
    return {**chat_body(), "messages": [{"role": "user", "content": text}]}


async def verify(http, redis, table, month):
    primary, peer = seed(table, month, TEAM, CAP, None)
    developer = generate_virtual_key()
    table.put_item(Item={
        "PK": "KEY#" + lookup_id(developer), "SK": "METADATA",
        "team_id": TEAM, "role": "Developer", "status": "active",
    })
    for endpoint in (GATEWAYS[0], GATEWAYS[1], GATEWAYS[0]):
        assert (await chat(http, endpoint, primary, **body("p09-invalid"))).status_code == 400
    assert not await redis.hget(PRIMARY, "failures")
    limited = await chat(http, GATEWAYS[1], peer, **body("p09-limited"))
    assert limited.status_code == 429 and limited.headers["retry-after"] == "45"
    now, micros = await redis.time()
    assert 44000 <= int(await redis.hget(PRIMARY, "until_ms")) - (now * 1000 + micros // 1000) <= 45000
    forbidden = await chat(http, GATEWAYS[1], developer, **body("denied"))
    assert forbidden.status_code == 403
    reserved_before = snapshot(table, TEAM, month)
    assert reserved_before == (CAP - 4 * 270, 4 * 270, 0)

    fallback = await chat(http, GATEWAYS[0], primary, **body("p09-json"))
    fallback.raise_for_status()
    assert fallback.json()["_aperture"]["provider"] == "openai"
    async with http.stream(
        "POST", GATEWAYS[1] + "/v1/chat/completions",
        headers={"Authorization": "Bearer " + peer}, json={**body("p09-stream"), "stream": True},
    ) as stream:
        stream.raise_for_status()
        events = [line[6:] async for line in stream.aiter_lines() if line.startswith("data: ")]
    assert events[-1] == "[DONE]"
    assert json.loads(events[-2])["usage"]["total_tokens"] == 13
    assert snapshot(table, TEAM, month) == (CAP - 4 * 270 - 72, 4 * 270, 72)

    gated = await http.put(MOCK + "/response-gate")
    gated.raise_for_status()
    await redis.hset(PRIMARY, "until_ms", 1)
    probe = asyncio.create_task(chat(http, GATEWAYS[0], primary, **body("p09-probe")))
    try:
        await wait_for_dispatch(http, gated.json()["json"] + 1, [probe])
        other = await chat(http, GATEWAYS[1], peer, **body("p09-while-probing"))
        other.raise_for_status()
        assert other.json()["_aperture"]["provider"] == "openai"
        await redis.hset(PRIMARY, "until_ms", 1)
        replacement = await acquire(redis, "anthropic", "claude-sonnet-4-6")
        assert replacement is not None and replacement.probe
    finally:
        (await http.delete(MOCK + "/response-gate")).raise_for_status()
        response = await probe
    response.raise_for_status()
    assert await redis.hget(PRIMARY, "probe") == replacement.token
    await replacement.finish(200)
    assert not await redis.exists(PRIMARY)

    await redis.hset(PRIMARY, "until_ms", 10**15)
    await redis.hset(FALLBACK, "until_ms", 10**15)
    balance = snapshot(table, TEAM, month)
    for gateway in GATEWAYS:
        assert (await chat(http, gateway, peer, **body("p09-unavailable"))).status_code == 503
    assert snapshot(table, TEAM, month) == balance == (CAP - 4 * 270 - 149, 4 * 270, 149)

    journal_response = await http.get(MOCK + "/attempts")
    journal_response.raise_for_status()
    observed = journal_response.json()
    async with asyncio.timeout(30):
        while True:
            rows = list(read_rows(table, TEAM))
            # The four uncertain upstream outcomes deliberately retain holds.
            attempts = [row for row in rows if row["SK"].startswith("ATTEMPT#")]
            ids = {row["attempt"] for row in attempts}
            journal = [entry for entry in observed if entry["attempt_id"] in ids]
            report = audit(rows, TEAM, month, CAP, expected_attempts=8, dispatch_journal=journal)
            if report["issues"] == {} and report["pending"] == {"held": 4}:
                break
            await asyncio.sleep(0.25)
    assert len(attempts) == 8
    assert len({row["attempt"] for row in attempts}) == 8
    assert sum(row["provider_outcome"] == "unknown" for row in attempts) == 4
    fallback_rows = [row for row in attempts if row["provider"] == "openai"]
    assert len(fallback_rows) == 3
    assert all(row["held_nano"] == 320 and row["price"]["version"] == "fallback-fixture" for row in fallback_rows)
    print("Provider route audit", json.dumps(report, sort_keys=True))


async def main():
    table = get_dynamodb_client().Table(TABLE_NAME)
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    async with (
        httpx.AsyncClient(timeout=15) as http,
        Redis.from_url(os.environ["REDIS_URL"], decode_responses=True) as redis,
    ):
        await redis.delete(PRIMARY, FALLBACK)
        try:
            await verify(http, redis, table, month)
        finally:
            await redis.delete(PRIMARY, FALLBACK)


if __name__ == "__main__":
    if (
        not __debug__ or os.environ.get("DYNAMODB_ENDPOINT") != "http://dynamo:8000"
        or KAFKA_BROKER != "kafka:9092"
    ):
        raise SystemExit("Requires the isolated integration stack")
    asyncio.run(main())
