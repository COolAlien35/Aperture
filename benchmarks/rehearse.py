"""Version 1 local-stack rehearsal. No endpoint, credential or load overrides."""

import asyncio
import json
import os
import sys
import time
from collections import Counter
from datetime import datetime, timezone

import httpx

from benchmarks.workload import BASELINE, SWEEPS, DIRECT_CASE, distribution
from scripts.verify_ledger import audit, read_rows

GATEWAY = "http://gateway:8000/v1/chat/completions"
MOCK = "http://mock:8080"
JOURNAL = MOCK + "/attempts"
DIRECT = MOCK + "/v1/messages"


def isolated(env):
    expected = {
        "DYNAMODB_ENDPOINT": "http://dynamo:8000",
        "REDIS_URL": "redis://redis:6379",
        "KAFKA_BROKER": "kafka:9092",
        "AWS_ACCESS_KEY_ID": "local",
        "AWS_SECRET_ACCESS_KEY": "local",
        "AWS_EC2_METADATA_DISABLED": "true",
    }
    if (
        not __debug__
        or env.get("APERTURE_ENV", "local") != "local"
        or any(env.get(k) != v for k, v in expected.items())
        or any(
            env.get(k)
            for k in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "AWS_SESSION_TOKEN")
        )
        or any(k.startswith("AWS_ENDPOINT_URL") for k in env)
    ):
        raise RuntimeError("requires the isolated mock stack")


async def allow_fixture(request):
    if (request.method, str(request.url)) not in {
        ("POST", GATEWAY),
        ("GET", JOURNAL),
        ("POST", DIRECT),
    }:
        raise RuntimeError("non-fixture request blocked")


def emit(**data):
    print(json.dumps(data, allow_nan=False), flush=True)


async def complete(http, token, stream, *, pool=None):
    from probe import chat_body

    body = chat_body()
    if stream:
        body["stream"] = True
    start = time.perf_counter()
    row = {"status": 0, "ok": False, "ttft_ms": None}
    try:
        async with (
            asyncio.timeout(20),
            http.stream(
                "POST",
                GATEWAY,
                headers={
                    "Authorization": "Bearer " + token,
                    **({"x-fixture-pool": pool} if pool else {}),
                },
                json=body,
            ) as response,
        ):
            row["status"] = response.status_code
            if response.status_code != 200:
                await response.aread()
            elif not stream:
                await response.aread()
                if pool:
                    row["pool"] = response.headers["x-fixture-pool"]
                    row["workers"] = int(response.headers["x-fixture-workers"])
                row["intervals_ns"] = [
                    int(x)
                    for x in response.headers["x-fixture-intervals-ns"].split(",")
                ]
                row["ledger_ns"] = [
                    [name, int(value)]
                    for field in response.headers["x-fixture-ledger-ns"].split(",")
                    for name, value in [field.split("=")]
                ]
                row["request_ns"] = json.loads(response.headers["x-fixture-request-ns"])
                data = response.json()
                row["ok"] = (
                    data["choices"][0]["message"]["content"] == "fixture"
                    and data["usage"]["total_tokens"] == 13
                )
            else:
                text = ""
                done = False
                usage = None
                async for line in response.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    if done:
                        raise ValueError("event after terminal frame")
                    if line == "data: [DONE]":
                        done = True
                        continue
                    event = json.loads(line[6:])
                    piece = event["choices"][0]["delta"].get("content") or ""
                    if piece and not text:
                        row["ttft_ms"] = round((time.perf_counter() - start) * 1000, 3)
                    text += piece
                    usage = event.get("usage")
                row["ok"] = bool(
                    response.headers.get("content-type", "").startswith(
                        "text/event-stream"
                    )
                    and done
                    and text == "fixture"
                    and usage
                    and usage["total_tokens"] == 13
                )
    except (
        httpx.HTTPError,
        TimeoutError,
        KeyError,
        ValueError,
        TypeError,
        IndexError,
    ) as exc:
        row["error"] = type(exc).__name__
    row["elapsed_ms"] = round((time.perf_counter() - start) * 1000, 3)
    return row


async def load(count, concurrency, rate, request):
    start = time.perf_counter()
    cpu = time.process_time()
    samples = []
    active = peak = 0
    slots = asyncio.Semaphore(concurrency)

    async def one(index, due):
        nonlocal active, peak
        async with slots:
            began = time.perf_counter()
            active += 1
            peak = max(peak, active)
            try:
                sample = await request(index)
                samples.append(
                    dict(
                        sample,
                        index=index,
                        start_ms=round((began - start) * 1000, 3),
                        lag_ms=round((began - due) * 1000, 3) if rate else None,
                    )
                )
            finally:
                active -= 1

    async with asyncio.TaskGroup() as group:
        for index in range(count):
            due = start + index / rate if rate else start
            if rate:
                await asyncio.sleep(max(0, due - time.perf_counter()))
                if active >= concurrency or time.perf_counter() - due >= 1 / rate:
                    continue
            group.create_task(one(index, due))
        if rate:
            await asyncio.sleep(max(0, start + count / rate - time.perf_counter()))
    elapsed = time.perf_counter() - start
    success = [s for s in samples if s["ok"]]
    return dict(
        samples=samples,
        scheduled=count,
        cap=concurrency,
        target_rps=rate,
        dropped=count - len(samples),
        peak=peak,
        successes=len(success),
        errors=len(samples) - len(success),
        statuses=dict(Counter(s["status"] for s in samples)),
        seconds=round(elapsed, 5),
        generator_cpu_seconds=round(time.process_time() - cpu, 5),
        attempted_rps=round(len(samples) / elapsed, 3),
        success_rps=round(len(success) / elapsed, 3),
        latency_ms=distribution([s["elapsed_ms"] for s in success]),
        ttft_ms=distribution(
            [s["ttft_ms"] for s in success if s["ttft_ms"] is not None]
        ),
    )


def enforce(result, ledger):
    count = result["scheduled"]
    if (
        result["dropped"]
        or result["errors"]
        or result["successes"] != count
        or not ledger["passed"]
        or ledger["settled_attempts"] != count
        or ledger["reserved_nano"]
        or ledger["settled_nano"] != count * 41
    ):
        raise RuntimeError("benchmark or accounting invariant failed")


async def run_case(http, table, case, repeat):
    from contention import seed

    name, count, cap, rate, stream = case
    team = f"bench-v1-{name}-{repeat}"
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    budget = 270 * count
    keys = seed(table, month, team, budget, None, key_count=cap)
    before = len((await http.get(JOURNAL)).raise_for_status().json())
    result = await load(
        count, cap, rate, lambda i: complete(http, keys[i % cap], stream)
    )
    drain = time.perf_counter()
    journal = (await http.get(JOURNAL)).raise_for_status().json()[before:]
    while True:
        ledger = audit(read_rows(table, team), team, month, budget, count, journal)
        if (
            ledger["passed"]
            or time.perf_counter() - drain > 35
            or result["errors"]
            or result["dropped"]
        ):
            break
        await asyncio.sleep(0.25)
    emit(
        case=name,
        repeat=repeat,
        stream=stream,
        dispatches=len(journal),
        drain_ms=round((time.perf_counter() - drain) * 1000, 3),
        audit=ledger,
        **result,
    )
    enforce(result, ledger)


async def direct_sample(http):
    start = time.perf_counter()
    response = await http.post(
        DIRECT,
        json={
            "model": "claude-sonnet-4-6",
            "max_tokens": 10,
            "messages": [{"role": "user", "content": "integration fixture"}],
        },
    )
    data = response.raise_for_status().json()
    return dict(
        status=response.status_code,
        ok=data["content"][0]["text"] == "fixture",
        elapsed_ms=round((time.perf_counter() - start) * 1000, 3),
        ttft_ms=None,
    )


async def main(profile):
    isolated(os.environ)
    if profile not in ("smoke", "matrix"):
        raise ValueError("unknown profile")
    from scripts.init_dynamodb import TABLE_NAME, get_dynamodb_client

    table = get_dynamodb_client().Table(TABLE_NAME)
    emit(
        version=4,
        profile=profile,
        utc=datetime.now(timezone.utc).isoformat(),
        python=sys.version.split()[0],
        httpx=httpx.__version__,
    )
    async with httpx.AsyncClient(
        timeout=15,
        trust_env=False,
        follow_redirects=False,
        event_hooks={"request": [allow_fixture]},
    ) as http:
        for repeat in range(1, 4):
            for case in BASELINE:
                await run_case(http, table, case, repeat)
        if profile == "matrix":
            for repeat in range(1, 4):
                for case in SWEEPS:
                    await run_case(http, table, case, repeat)
            # Direct probes bypass the gateway and must follow all journal snapshots.
            for repeat in range(1, 4):
                direct = await load(*DIRECT_CASE[1:4], lambda _: direct_sample(http))
                emit(case="direct-mock", repeat=repeat, **direct)
                if direct["errors"] or direct["success_rps"] < 5:
                    raise RuntimeError("insufficient direct mock throughput")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
