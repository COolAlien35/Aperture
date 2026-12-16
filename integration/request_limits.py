"""Verify shared admission and its accounting effects using the hosted mock stack."""

import asyncio
import json
import os
from datetime import datetime, timezone

import httpx

from contention import (
    CHARGE,
    GATEWAYS,
    HOLD,
    MOCK,
    chat,
    seed,
    snapshot,
    wait_for_dispatch,
)
from probe import KAFKA_BROKER, chat_body
from scripts.init_dynamodb import TABLE_NAME, get_dynamodb_client
from scripts.verify_ledger import audit, read_rows

TEAM = "request-limits"
LIMIT = 5000
PATH = "/v1/chat/completions"


def rejected(response, status, code):
    assert response.status_code == status, (response.status_code, code)
    assert response.json()["error"]["code"] == code
    if status == 429:
        assert int(response.headers["Retry-After"]) > 0


async def verify_caps(http, table, month):
    first, second, third = seed(table, month, TEAM, LIMIT, None, key_count=3)
    headers = {"Authorization": f"Bearer {first}"}
    before = (await http.get(MOCK + "/calls")).json()["json"]
    rejected(
        await http.post(GATEWAYS[0] + PATH, headers=headers, content=b"x" * 513),
        413,
        "request_too_large",
    )

    async def chunks():
        yield b"x" * 512
        yield b"x"

    rejected(
        await http.post(GATEWAYS[1] + PATH, headers=headers, content=chunks()),
        413,
        "request_too_large",
    )
    assert snapshot(table, TEAM, month) == (LIMIT, 0, 0)
    assert (await http.get(MOCK + "/calls")).json()["json"] == before

    (await http.put(MOCK + "/response-gate")).raise_for_status()
    active = [
        asyncio.create_task(chat(http, GATEWAYS[0], first)),
        asyncio.create_task(chat(http, GATEWAYS[1], second)),
    ]
    try:
        await wait_for_dispatch(http, before + 2, active)
        rejected(
            await chat(http, GATEWAYS[1], first), 429, "concurrency_limit_exceeded"
        )
        rejected(
            await chat(http, GATEWAYS[0], third), 429, "concurrency_limit_exceeded"
        )
        assert snapshot(table, TEAM, month) == (LIMIT - 2 * HOLD, 2 * HOLD, 0)
        assert (await http.get(MOCK + "/calls")).json()["json"] == before + 2
    finally:
        (await http.delete(MOCK + "/response-gate")).raise_for_status()
        winners = await asyncio.gather(*active)

    for winner in winners:
        winner.raise_for_status()
    assert len({response.headers["x-integration-replica"] for response in winners}) == 2

    (await chat(http, GATEWAYS[1], first)).raise_for_status()
    rejected(await chat(http, GATEWAYS[0], first), 429, "rate_limit_exceeded")
    (await chat(http, GATEWAYS[0], second)).raise_for_status()
    (await chat(http, GATEWAYS[1], third)).raise_for_status()
    rejected(await chat(http, GATEWAYS[0], third), 429, "rate_limit_exceeded")
    assert (await http.get(MOCK + "/calls")).json()["json"] == before + 5
    assert snapshot(table, TEAM, month) == (LIMIT - 5 * CHARGE, 0, 5 * CHARGE)

    async with asyncio.timeout(30):
        while True:
            result = audit(
                read_rows(table, TEAM), TEAM, month, LIMIT, expected_attempts=5
            )
            if result["passed"]:
                break
            await asyncio.sleep(0.5)
    print(
        json.dumps({"case": "request-limits", "provider_calls": 5, "audit": result}),
        flush=True,
    )


async def verify_disconnect(http, table, month):
    team = "request-limits-disconnect"
    token, _ = seed(table, month, team, LIMIT, None)
    (await http.put(MOCK + "/response-gate")).raise_for_status()
    try:
        async with http.stream(
            "POST",
            GATEWAYS[0] + PATH,
            headers={"Authorization": f"Bearer {token}"},
            json={**chat_body(), "stream": True},
        ) as stream:
            stream.raise_for_status()
            lines = stream.aiter_lines()
            first = await anext(lines)
            assert json.loads(first[6:])["choices"][0]["delta"] == {"role": "assistant"}
            rejected(
                await chat(http, GATEWAYS[1], token), 429, "concurrency_limit_exceeded"
            )
        # Keep the provider gated while waiting for the opposite replica to
        # admit the same key. A rejected concurrency attempt never charges rate.
        async with asyncio.timeout(12):
            while True:
                counts = (await http.get(MOCK + "/calls")).json()
                probe = asyncio.create_task(chat(http, GATEWAYS[1], token))
                done, _ = await asyncio.wait({probe}, timeout=0.5)
                if not done:
                    await wait_for_dispatch(http, counts["json"] + 1, [probe])
                    break
                rejected(probe.result(), 429, "concurrency_limit_exceeded")
    finally:
        (await http.delete(MOCK + "/response-gate")).raise_for_status()
    (await probe).raise_for_status()
    print(
        "Disconnected stream released shared capacity before the provider gate opened",
        flush=True,
    )


async def main():
    table = get_dynamodb_client().Table(TABLE_NAME)
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    async with httpx.AsyncClient(timeout=35) as http:
        await verify_caps(http, table, month)
        await verify_disconnect(http, table, month)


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
