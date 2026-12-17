"""Compare matched cache workloads through the isolated gateway and mock provider."""

import asyncio
import json
import os
import sys
from pathlib import Path
from statistics import median, quantiles
from time import perf_counter

import httpx
from redis.asyncio import Redis

from contention import MOCK, seed
from gateway.auth.rbac import Role
from outages import fixture_scope
from probe import KAFKA_BROKER, chat_body
from scripts.verify_ledger import read_rows
from scripts.virtual_key import issue

GATEWAY = "http://cache-gateway:8000"
PATH = "/v1/chat/completions"


async def run_mode(http, store, table, month, pairs, mode, threshold):
    team = "cache-" + mode + "-" + threshold[-2:]
    other = team + "-other"
    seed(table, month, team, 200_000, None, key_count=1)
    seed(table, month, other, 200_000, None, key_count=1)
    before = (await http.get(MOCK + "/calls")).json()["json"]
    space_before = sum(
        [await store.memory_usage(key) or 0 async for key in store.scan_iter("cache:*")]
    )
    timings = []
    kinds = {"exact": 0, "semantic": 0}
    wrong = 0
    for first, second, equivalent, *cross_tenant in pairs:
        token = issue(table, team, Role.ADMIN)
        peer = issue(table, other, Role.ADMIN) if cross_tenant else token
        for index, (text, credential) in enumerate(((first, token), (second, peer))):
            headers = {"Authorization": "Bearer " + credential}
            if mode != "off":
                headers["X-Aperture-Cache"] = mode
            body = {
                **chat_body(),
                "temperature": 0,
                "messages": [{"role": "user", "content": text}],
            }
            started = perf_counter()
            response = await http.post(GATEWAY + PATH, headers=headers, json=body)
            timings.append((perf_counter() - started) * 1000)
            response.raise_for_status()
            if response.headers.get("x-aperture-cache") == "hit":
                kind = response.json()["_aperture"]["cache"]
                kinds[kind] += 1
                wrong += not (index == 1 and equivalent and not cross_tenant)
    actual_calls = (await http.get(MOCK + "/calls")).json()["json"] - before
    attempts = []
    audits = []
    for target in (team, other):
        for row in read_rows(table, target):
            if row["SK"].startswith("ATTEMPT#"):
                attempts.append(row)
            elif row["SK"].startswith("CACHE_HIT#"):
                audits.append(row)
    assert all(row["state"] == "settled" for row in attempts)
    assert len(attempts) == actual_calls == len(timings) - sum(kinds.values())
    assert len(audits) == sum(kinds.values())
    assert all(row["cost_nano"] == 0 for row in audits)
    assert wrong == 0
    space_after = sum(
        [await store.memory_usage(key) or 0 async for key in store.scan_iter("cache:*")]
    )
    result = {
        "mode": mode,
        "threshold": threshold if mode == "semantic" else None,
        "requests": len(timings),
        "provider_calls": actual_calls,
        "exact_hits": kinds["exact"],
        "semantic_hits": kinds["semantic"],
        "false_hits": wrong,
        "settled_nano": sum(int(row["cost_nano"]) for row in attempts),
        "median_ms": round(median(timings), 2),
        "p95_ms": round(quantiles(timings, n=20, method="inclusive")[18], 2),
        "redis_bytes_delta": space_after - space_before,
        "external_embedding_calls": 0,
    }
    print(json.dumps(result, sort_keys=True), flush=True)
    return result


async def main():
    pairs = json.loads(Path("/app/glossary-v2.json").read_text())["evaluation"]
    threshold = sys.argv[1] if len(sys.argv) > 1 else "0.94"
    expected = {"0.90": 10, "0.94": 10, "0.98": 1}
    modes = ("off", "exact", "semantic") if threshold == "0.94" else ("semantic",)
    table, month = fixture_scope()
    async with (
        httpx.AsyncClient(timeout=12) as http,
        Redis.from_url(os.environ["REDIS_URL"], decode_responses=True) as store,
    ):
        for mode in modes:
            result = await run_mode(http, store, table, month, pairs, mode, threshold)
            assert result["requests"] == 72
            assert result["exact_hits"] == (0 if mode == "off" else 6)
            assert result["semantic_hits"] == (
                expected[threshold] if mode == "semantic" else 0
            )
            assert result["settled_nano"] == 41 * result["provider_calls"]


if __name__ == "__main__":
    if (
        not __debug__
        or os.environ.get("DYNAMODB_ENDPOINT") != "http://dynamo:8000"
        or KAFKA_BROKER != "kafka:9092"
    ):
        raise SystemExit("Requires the isolated integration stack")
    asyncio.run(main())
