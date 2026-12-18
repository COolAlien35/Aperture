"""Bounded B6/B8/B9/B10 scenarios. Only the disposable Compose probe runs this."""

import asyncio
import json
import os
import sys
import time
from pathlib import Path

import httpx

from benchmarks.rehearse import MOCK, JOURNAL, emit, isolated
from benchmarks.report import require
from scripts.verify_ledger import read_rows, audit

HOSTS = ("http://gateway:8000", "http://gateway-peer:8000")
CHAT = "/v1/chat/completions"
GATE = MOCK + "/response-gate"
CONTROL = Path("/control")
CHARGE = 41


async def fixture_only(request):
    allowed = {
        ("POST", origin + CHAT) for origin in (*HOSTS, "http://cache-gateway:8000")
    } | {("GET", JOURNAL), ("GET", MOCK + "/calls"), ("PUT", GATE), ("DELETE", GATE)}
    require((request.method, str(request.url)) in allowed, "non-fixture request")


async def journal(http):
    return (await http.get(JOURNAL)).raise_for_status().json()


async def reconcile(table, month, teams, budget, entries):
    """Match the full dispatch slice, including any unmatched or duplicate call."""
    from outages import capacity

    start = time.perf_counter()
    while True:
        remaining = list(entries)
        audits = {}
        for team in teams:
            rows = list(read_rows(table, team))
            ids = {r["attempt"] for r in rows if r["SK"].startswith("ATTEMPT#")}
            dispatches = [item for item in remaining if item["attempt_id"] in ids]
            remaining = [item for item in remaining if item["attempt_id"] not in ids]
            audits[team] = audit(rows, team, month, budget, len(dispatches), dispatches)
        if not remaining and all(a["passed"] for a in audits.values()):
            for team in teams:
                capacity(table, team, 0, 0)
            require(
                sum(a["settled_nano"] for a in audits.values())
                == len(entries) * CHARGE,
                "unexpected charge",
            )
            return {
                "tenants": audits,
                "audit_ms": round((time.perf_counter() - start) * 1000, 2),
            }
        if time.perf_counter() - start > 40:
            emit(audits=audits, unmatched=len(remaining))
            raise RuntimeError("projection failed to drain")
        await asyncio.sleep(0.3)


async def send(http, key, index, start):
    from contention import chat

    began = time.perf_counter()
    reply = await chat(http, HOSTS[index], key)
    if reply.status_code == 200:
        require(
            reply.json()["usage"]["total_tokens"] == 13
            and reply.json()["choices"][0]["message"]["content"] == "fixture",
            "malformed success",
        )
    else:
        require(
            reply.status_code == 402
            and reply.json()["detail"] == "Monthly budget unavailable or exhausted",
            "unexpected rejection",
        )
    return dict(
        target=index,
        replica=reply.headers["x-integration-replica"],
        status=reply.status_code,
        start_ms=round((began - start) * 1000, 2),
        elapsed_ms=round((time.perf_counter() - began) * 1000, 2),
    )


def check_race(samples, held, dispatches):
    require(
        len(samples) == 10
        and sorted(s["status"] for s in samples) == [200] * 2 + [402] * 8,
        "race outcome",
    )
    require(len({s["replica"] for s in samples}) == 2, "both replicas required")
    require(held == (0, 540, 0) and dispatches == 2, "admission exceeded cap")


async def race(http, table, month, repeat):
    from contention import seed, snapshot

    team = f"p16-race-{repeat}"
    keys = seed(table, month, team, 540, None, key_count=10)
    offset = len(await journal(http))
    (await http.put(GATE)).raise_for_status()
    barrier = asyncio.Barrier(10)
    start = time.perf_counter()

    async def contender(i):
        await barrier.wait()
        return await send(http, keys[i], i % 2, start)

    tasks = [asyncio.create_task(contender(i)) for i in range(10)]
    try:
        async with asyncio.timeout(12):
            while (
                sum(task.done() for task in tasks) < 8
                or len(await journal(http)) < offset + 2
            ):
                await asyncio.sleep(0.03)
        held = snapshot(table, team, month)
    finally:
        (await http.delete(GATE)).raise_for_status()
        samples = await asyncio.gather(*tasks)
    entries = (await journal(http))[offset:]
    check_race(samples, held, len(entries))
    result = await reconcile(table, month, [team], 540, entries)
    emit(
        case="B6",
        repeat=repeat,
        samples=samples,
        held_nano=held[1],
        dispatches=len(entries),
        **result,
    )


async def cache(http, table, month):
    from cache_probe import run_mode
    from redis.asyncio import Redis

    pairs = json.loads(Path("/app/glossary-v2.json").read_text())["evaluation"]
    async with Redis.from_url(os.environ["REDIS_URL"], decode_responses=True) as store:
        for repeat in range(1, 4):
            calls = []
            for mode in ("off", "exact", "semantic"):
                team = f"p16-cache-{repeat}-{mode}"
                offset = len(await journal(http))
                result = await run_mode(
                    http, store, table, month, pairs, mode, benchmark_team=team
                )
                entries = (await journal(http))[offset:]
                require(
                    len(entries) == result["provider_calls"]
                    and result["requests"] == 2 * len(pairs),
                    "cache calls",
                )
                checks = await reconcile(
                    table, month, [team, team + "-other"], 200000, entries
                )
                emit(case="B8", repeat=repeat, **result, **checks)
                calls.append(len(entries))
            require(calls[0] > calls[1] > calls[2], "cache ordering")


def verify_continuity(samples):
    for target in range(2):
        old = samples["before"][target]["replica"]
        new = samples["after"][target]["replica"]
        require(new != old, "gateway was not replaced")
        require(
            samples["middle"][target]["replica"] == (new if target == 0 else old),
            "unexpected replacement order",
        )
        during = samples[f"replace-{1 - target}"]
        require(
            during
            and all(s["replica"] == (new if target == 0 else old) for s in during),
            "survivor changed",
        )
    require(
        all(s["status"] == 200 for group in samples.values() for s in group),
        "lost request",
    )


async def continuity(http, table, month):
    from contention import seed
    from outages import outbox_rows

    team = "p16-continuity"
    budget = 100000
    keys = seed(table, month, team, budget, None, key_count=4)
    offset = len(await journal(http))
    start = time.perf_counter()
    samples = {}

    async def pair(stage):
        samples[stage] = await asyncio.gather(
            *(send(http, keys[i], i, start) for i in range(2))
        )

    async def during(stage, targets):
        emit(signal=stage)
        rows = samples[stage] = []
        async with asyncio.timeout(50):
            while not (CONTROL / stage).exists():
                rows.extend(
                    await asyncio.gather(
                        *(
                            send(http, keys[(i + len(rows)) % 4], i, start)
                            for i in targets
                        )
                    )
                )
                await asyncio.sleep(0.75)
        require(rows, "empty traffic window")

    await asyncio.sleep(3)
    await pair("before")
    await during("replace-0", [1])
    await pair("middle")
    await during("replace-1", [0])
    await pair("after")
    verify_continuity(samples)
    await during("pause-relay", [0, 1])
    await pair("offline")
    pending = sum(row["state"] == "pending" for row in outbox_rows(table, team))
    require(pending >= 2, "outage did not accumulate events")
    await during("resume-relay", [0, 1])
    await pair("restored")
    entries = (await journal(http))[offset:]
    require(
        len(entries) == sum(map(len, samples.values()))
        and all(s["status"] == 200 for rows in samples.values() for s in rows),
        "outage traffic mismatch",
    )
    checks = await reconcile(table, month, [team], budget, entries)
    emit(
        case="B9+B10",
        samples=samples,
        dispatches=len(entries),
        pending_during_pause=pending,
        **checks,
    )


async def main():
    isolated(os.environ)
    from outages import fixture_scope

    table, month = fixture_scope()
    async with httpx.AsyncClient(
        timeout=20,
        trust_env=False,
        limits=httpx.Limits(max_keepalive_connections=0),
        follow_redirects=False,
        event_hooks={"request": [fixture_only]},
    ) as http:
        if sys.argv[1] == "continuity":
            await continuity(http, table, month)
        elif sys.argv[1] == "comparisons":
            for repeat in range(1, 4):
                await race(http, table, month, repeat)
            await cache(http, table, month)
        else:
            raise ValueError("unknown scenario")


if __name__ == "__main__":
    asyncio.run(main())
