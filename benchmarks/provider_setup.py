"""Compare local HTTPX setup with fresh and reused default trust, without requests."""

import asyncio
import os
from time import perf_counter_ns

import httpx

from benchmarks.workload import distribution
from gateway.routing.limits import limit_response, provider_client


async def measure():
    if os.getenv("SSL_CERT_FILE") or os.getenv("SSL_CERT_DIR"):
        raise SystemExit("Default trust store required for this comparison")
    samples = {"fresh": [], "reused": []}
    for trial in range(101):
        for name in ("fresh", "reused") if trial % 2 == 0 else ("reused", "fresh"):
            start = perf_counter_ns()
            client = (
                provider_client(10)
                if name == "reused"
                else httpx.AsyncClient(
                    timeout=10,
                    follow_redirects=False,
                    headers={"Accept-Encoding": "identity"},
                    event_hooks={"response": [limit_response]},
                )
            )
            async with client:
                pass
            if trial:
                samples[name].append((perf_counter_ns() - start) / 1_000_000)
    for name, values in samples.items():
        print(name, len(values), "ms", distribution(values))


if __name__ == "__main__":
    asyncio.run(measure())
