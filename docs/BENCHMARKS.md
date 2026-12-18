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

## Hosted results on 18 December 2026

[Run 50235733855](https://github.com/COolAlien35/Aperture/actions/runs/50235733855)
tested `a129ecf` on a shared four-vCPU runner. The [runner inventory](evidence/p16/a129ecf/runner.txt)
records 16,367,488 kB of memory. The [raw samples](evidence/p16/a129ecf/samples.jsonl)
reproduce the [summary](evidence/p16/a129ecf/summary.json). Verify the archive
with `shasum -a 256 -c SHA256SUMS` inside `docs/evidence/p16/a129ecf`.

The original [P00 smoke](BASELINE.md#functional-baseline) recorded 201.66 ms
JSON and 5,153.83 ms full SSE. The [same smoke](evidence/p16/a129ecf/smoke.txt)
on this revision took 264.98 ms and 5,197.53 ms respectively. Each is one
observation on a different runner. The initial SSE was much slower than the
subsequent warm samples below. These results do not establish a regression
or explain that difference.

| Warm case | Requests | Peak active | Successful RPS min / median / max | Client p50 / p95 / p99 ms |
|---|---:|---:|---:|---:|
| baseline-json | 3 | 1 | 8.98 / 11.43 / 23.71 | 87.33 / 111.21 / 111.21 |
| baseline-sse | 3 | 1 | 16.66 / 16.90 / 25.36 | 59.00 / 59.91 / 59.91 |
| smoke10 | 30 | 10 | 24.87 / 32.12 / 49.81 | 286.01 / 393.27 / 399.37 |
| rate2 | 24 | 1 | 2.00 / 2.00 / 2.00 | 37.91 / 61.03 / 62.95 |
| rate5 | 60 | 1 | 5.00 / 5.00 / 5.00 | 35.62 / 64.30 / 120.81 |
| clients1 | 36 | 1 | 23.63 / 25.54 / 26.41 | 39.31 / 54.69 / 59.10 |
| clients4 | 36 | 4 | 38.75 / 42.70 / 53.78 | 90.24 / 110.89 / 122.55 |
| streams2 | 12 | 2 | 36.43 / 37.57 / 38.46 | 50.44 / 61.83 / 61.83 |
| direct-mock | 120 | 4 | 745.99 / 761.61 / 794.44 | 4.71 / 6.55 / 8.96 |

The 12 two-client streams had TTFT p50 of 34.89 ms and p95 of 48.70 ms.
The 204 measured gateway attempts all succeeded. No drops, rejects, HTTP
errors or unresolved holds appeared in these windows. The 24 audits matched
204 dispatches and 8,364 nano-USD in synthetic charges. The longest observed
drain including audit was 5,140.47 ms. The 120 direct mock calls are separate.
The [negative control](evidence/p16/a129ecf/negative-control.txt) rejected a
one-nano-USD overcharge.

The [contention drill](evidence/p16/a129ecf/contention.txt) admitted eight
and rejected eight across four races. Two separate lost-ack cases deliberately
kept one 270 nano-USD hold each with a recovery owner and no provider call.
Their pending audits are expected. In the [Kafka drill](evidence/p16/a129ecf/kafka-outage.txt)
two requests settled offline, two were blocked, and three deliveries produced
two charges after replay. A new request then settled. Restart through audit
took 22 seconds. [Cleanup](evidence/p16/a129ecf/cleanup.txt) confirmed removal
of project containers, networks and volumes.

The observed peak was 10 active requests. The experiment did not test
2,000 concurrent requests, 2,000 sustained successes per second, one million
arrivals, gateway-only latency, cache savings or cloud scaling.
