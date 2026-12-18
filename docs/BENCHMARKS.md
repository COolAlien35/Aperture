# Isolated mock benchmark

Run **Mock benchmark** in GitHub Actions on a reviewed revision. The
[workflow](../.github/workflows/benchmark.yml) offers two fixed profiles
and accepts no URL, key, account, arbitrary command or load override.
Changes to the harness on Codex branches also exercise the matrix.
Docker runs on an ephemeral Ubuntu runner. Do not point this at staging.

## Workloads and boundaries

Both profiles first run the [P00 probe](BASELINE.md#functional-baseline)
including rejection, replay and persisted usage. This is also a warmup.
The measured [v1 plan](../benchmarks/workload.py) uses the same uncached
gpt-4o fixture, max completion 10, 10 input and 3 output tokens reported
by the mock. One gateway, generator, mock, Redis, Kafka, workers and
DynamoDB Local share a runner. See [Compose](../integration/compose.yml)
for pinned services, task limits and synthetic prices. The provider streams
one content delta without artificial delay. No random inputs are sampled.

| Case | Per repetition | Interpretation |
|---|---|---|
| smoke and matrix | One JSON and one fully consumed SSE request | Sequential warm-stack samples with fresh tenant budgets |
| smoke10 | 10 simultaneous JSON requests | Ten keys in one tenant |
| rate2 and rate5 | 2 or 5 scheduled arrivals per second for 4 seconds | At most 8 active requests. Skip and fail missed slots instead of queueing a burst |
| clients1 and clients4 | 12 JSON requests at concurrency 1 or 4 | Closed loop |
| streams2 | 4 streams at concurrency 2 | Require content, usage and exactly one terminal frame |
| direct-mock | 40 direct fixture requests at concurrency 4 | Generator and mock capacity check outside gateway accounting |

Smoke runs only the first row. Matrix runs every row. Each measured case
runs three times. New tenants isolate budgets between cases. The rate
window includes a complete final interval and any tail completions. Closed
loops measure first scheduled request through final completion. Report
median and range of valid completions per second by repetition. Report
nearest-rank p50, p95 and p99 from pooled raw successful samples per case.
Elapsed time includes network and response consumption. TTFT ends on the
first nonempty content delta. Drain time starts after the load and includes
polling and audit work. These short windows cannot establish sustainable
throughput, gateway-only overhead, AWS latency or replica scaling.

## Failure criteria and evidence

The workflow verifies the internal Docker network. The generator checks
fixture endpoints and credentials, disables proxy inheritance and redirects,
and permits only the fixed gateway completion, mock journal and direct
mock completion URLs. The gateway uses the integration-only provider shim.
Only synthetic virtual keys are generated. Raw samples exclude keys, headers
and prompt bodies.

Reject any missed arrival, malformed or unsuccessful response, direct mock
rate below 5 completions per second, or failed reconciliation. Compare the
mock journal slice for each gateway case to durable attempts, outbox and
usage records. Require exactly 41 nano-USD per request and zero holds after
up to 35 seconds of polling. A separate negative control changes one settled
amount in a copy of the evidence and requires rejection for ledger mismatch.

The matrix then runs the two-gateway [contention probe](../integration/contention.py)
and [Kafka outage drill](../integration/outages.py). These have separate
expected outcomes. Rejections and intentionally unresolved lost-ack fixtures
are excluded from throughput. Require a replay after the relay exits on
broker acknowledgement and verify delivery counts, projection and drain.
Cleanup checks containers, networks and volumes even after failure.

Download the run's benchmark artifact within seven days. Check runner.log
for the exact commit, local image ID, dependency images, CPU and memory.
Recompute summary.json with the standard library from the tested checkout.

```sh
python3 -m benchmarks.report matrix < samples.jsonl
```

Use `smoke` for a smoke artifact. Check smoke.log and cleanup.log separately,
plus contention.log and kafka-outage.log for the matrix. Retain the original
samples, runner metadata and run URL with each reported result.
