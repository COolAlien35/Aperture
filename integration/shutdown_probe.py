"""Send real SIGTERM to the image entry point with one finishing and one stalled SSE."""

import asyncio
import os
import signal
import sys
import time

import httpx
from redis.asyncio import Redis

from contention import CHARGE, HOLD, MOCK, seed
from outages import fixture_scope
from probe import KAFKA_BROKER, chat_body
from scripts.verify_ledger import audit, read_rows
from stream_lifecycle import check_pending, frames, gate, state, text, wait_closed

BASE = "http://127.0.0.1:8000"
CHAT = BASE + "/v1/chat/completions"


def stream(client, token, case):
    return client.stream(
        "POST",
        CHAT,
        headers={"Authorization": "Bearer " + token},
        json={
            **chat_body(),
            "stream": True,
            "messages": [{"role": "user", "content": "p03-" + case}],
        },
    )


async def ready(client, expected):
    async with asyncio.timeout(15 if expected == 200 else 2):
        while True:
            try:
                response = await client.get(BASE + "/health/ready")
                if response.status_code == expected:
                    if expected == 503:
                        assert response.json() == {"status": "draining"}
                    return
            except httpx.ConnectError:
                if expected == 503:
                    raise
            await asyncio.sleep(0.05)


async def exercise(process, client, store):
    await ready(client, 200)
    table, month = fixture_scope()
    clean, stalled = "shutdown-complete", "shutdown-uncertain"
    first, _ = seed(table, month, clean, HOLD, None)
    second, _ = seed(table, month, stalled, HOLD, None)
    before = await state(client)
    async with (
        gate(client),
        stream(client, first, "after") as good,
        stream(client, second, "idle") as stuck,
    ):
        outputs = []
        for response in (good, stuck):
            response.raise_for_status()
            iterator = frames(response)
            await anext(iterator)
            assert text(await anext(iterator)) == "fixture"
            outputs.append(iterator)
        started = time.monotonic()
        process.terminate()
        await ready(client, 503)
        assert (await client.get(BASE + "/health/live")).status_code == 200
        rejected = await client.post(
            CHAT, json=chat_body(), headers={"Authorization": "Bearer " + first}
        )
        assert rejected.status_code == 503 and rejected.json() == {"status": "draining"}
        (await client.delete(MOCK + "/response-gate")).raise_for_status()
        assert [frame async for frame in outputs[0]][-1] == "[DONE]"
        try:
            async for frame in outputs[1]:
                assert frame != "[DONE]"
        except httpx.RemoteProtocolError:
            pass  # A cancelled response can end without a chunk terminator.
        logs, _ = await asyncio.wait_for(process.communicate(), timeout=8)
        duration = time.monotonic() - started
        assert 14 <= duration < 25 and process.returncode in (0, -signal.SIGTERM)
        assert (
            b"Gateway dependency pools closed" in logs
            and b"Application shutdown complete" in logs
        )
        check_pending(table, stalled, month, stuck.headers["x-request-id"])
    for team in (clean, stalled):
        await wait_closed(client, store, team, unfinished=before["unfinished"] + 1)
    async with asyncio.timeout(25):
        while True:
            result = audit(
                read_rows(table, clean), clean, month, HOLD, expected_attempts=1
            )
            if result["passed"]:
                break
            await asyncio.sleep(0.25)
    assert result["settled_nano"] == CHARGE
    print(
        f"SIGTERM exit in {duration:.2f}s, ready/chat 503, live 200, one settlement, one recoverable hold, pools closed"
    )


async def main():
    if (
        not __debug__
        or os.environ.get("DYNAMODB_ENDPOINT") != "http://dynamo:8000"
        or KAFKA_BROKER != "kafka:9092"
    ):
        raise SystemExit("Requires isolated integration stack")
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        "import gateway_app; from gateway.server import run; run()",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        async with (
            httpx.AsyncClient(timeout=28) as client,
            Redis.from_url(os.environ["REDIS_URL"]) as store,
        ):
            await exercise(process, client, store)
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


if __name__ == "__main__":
    asyncio.run(main())
