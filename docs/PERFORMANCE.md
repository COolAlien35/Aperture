# Aperture performance and cost · 19 December 2026

## Provider setup follow-up

**Pooled JSON gateway p95 reached 140.344 ms, still above the 50 ms target.**
The [follow-up run](https://github.com/COolAlien35/Aperture/actions/runs/50501443851/attempts/1)
at [ba018de](evidence/p16/ba018de/) completed all 204 gateway requests. Compared with
the [f4d3cfc baseline](evidence/p16/f4d3cfc/), pooled p95 was 47.7% lower. The four-client
case narrowly missed the target and the ten-request burst remains the slowest case.
Both runs used the same short workloads on separate hosted runners. Runner variability
limits how much of the difference we can attribute to this change.

The gateway now reuses HTTPX's default TLS trust context across requests. Each request
still creates its own client with separate headers, cookies and connections. Custom
SSL_CERT_FILE or SSL_CERT_DIR settings retain per-client trust loading. Restart workers
to pick up changes to the bundled CA store. The fixture uses HTTP, so the benchmark
includes client initialization but does not measure a live TLS handshake.

The local setup-only comparison alternated 100 trials per version after warmup.
Median setup and close time fell from 3.201 to 0.149 ms and p95 from 3.647 to 0.344 ms.
Run `python3 -m benchmarks.provider_setup` with project dependencies to repeat it.

Run `python3 -m scripts.provider_comparison` to verify both matrices and regenerate
the nearest-rank JSON results in milliseconds. Each sample count applies to each run.
The pooled row excludes streams and direct mock traffic.

| Case | n | Gateway p50 before | After | Gateway p95 before | After | Client p95 before | After |
|---|---:|---:|---:|---:|---:|---:|---:|
| baseline-json | 3 | 62.057 | 38.119 | 68.373 | 42.287 | 77.116 | 48.163 |
| smoke10 | 30 | 214.113 | 100.409 | 336.007 | 198.554 | 416.677 | 229.559 |
| rate2 | 24 | 38.297 | 22.223 | 56.101 | 31.425 | 66.632 | 43.046 |
| rate5 | 60 | 38.122 | 20.44 | 56.885 | 30.591 | 65.608 | 40.78 |
| clients1 | 36 | 43.559 | 17.242 | 71.714 | 22.522 | 82.024 | 27.512 |
| clients4 | 36 | 88.448 | 43.909 | 185.549 | 52.641 | 223.248 | 65.733 |
| Pooled | 189 | 51.613 | 23.497 | 268.205 | 140.344 | 364.525 | 163.787 |

The follow-up matrix including drills reconciled 839 settlements, 66 zero-charge hits
and two expected lost-acknowledgement holds totaling 540 nano-USD. The smoke profile
settled all eight attempts. The next measurement should separate admission and
settlement waits during bursts.

## Original hosted baseline

**Both measured performance targets were missed.** Across 189 JSON requests, gateway p95 was **268.205 ms** against a target below 50 ms. Every JSON case exceeded the limit. Even the 2 and 5 RPS cases reached 56–57 ms. The ten-request burst reached 336 ms. These timings alone cannot identify the bottleneck.

Semantic mode avoided **48 of 216 calls (22.22%)**, 17.78 percentage points below the 40% target. Reaching 40% would require 39 more valid hits at this volume. All 48 hits matched labels, including 18 exact hits. Each mode repeated the same 36 synthetic pairs three times with fresh tenants. Repeated observations give limited evidence about production quality. Keep the semantic threshold under review.

## Scope and remaining targets

The [hosted run](https://github.com/COolAlien35/Aperture/actions/runs/50452592432/attempts/1) used separate Ubuntu runners for smoke and matrix. The [matrix runner](evidence/p16/f4d3cfc/matrix/runner.log) reported four CPUs and about 16 GB RAM shared by the generator, gateway, mock, DynamoDB Local, Redis, Kafka and workers.

- Peak concurrency reached 10 of 2,000. The measured gateway workload covered 204 of 1,000,000 arrivals. No drops, 402s, 429s, 5xx responses or other failures occurred in these windows.
- Sustained 2,000 successful RPS and the 5,000 RPS stretch remain untested. Scheduled rates ran for four seconds plus any tail. Closed loops used one or four JSON clients or two streams. Short bursts and direct mock rates cannot establish sustainable capacity.
- At one replica speedup and efficiency equal 1 by definition. Two-replica replacement traffic used the surviving peer. Matched one-, two- and four-replica trials behind a load balancer remain open. Compute speedup as successful RPS divided by single-replica RPS and efficiency as speedup divided by replica count under identical offered load.

## Matrix workloads

Rates show minimum / median / maximum across three repetitions, counting attempts and successes over the same elapsed window. Latencies show nearest-rank p50 / p95 / p99 pooled across individual requests. Small samples make tail estimates sensitive to single observations.

Client time includes response consumption. First token measures time to the first nonempty stream content. JSON gateway time adds ASGI entry through dispatch and provider return through response start per request. This includes middleware and ledger waits. It excludes the outbound call including network and body wait. The pooled mix weights each JSON request equally and excludes 15 streams and 120 direct mock calls.

Gateway arrivals 204, completed successfully 204, peak in flight 10. Pooled JSON overhead (189 requests) was 51.613 / 268.205 / 336.007 ms.

| Case | n | Peak | Attempted RPS | Successful RPS | Client ms | Gateway ms | First token ms |
|---|---:|---:|---|---|---|---|---|
| baseline-json | 3 | 1 | 12.94 / 13.75 / 14.45 | 12.94 / 13.75 / 14.45 | 72.588 / 77.116 / 77.116 | 62.057 / 68.373 / 68.373 | — |
| baseline-sse | 3 | 1 | 8.83 / 13.31 / 14.66 | 8.83 / 13.31 / 14.66 | 75.008 / 113.032 / 113.032 | — | 43.938 / 82.557 / 82.557 |
| smoke10 | 30 | 10 | 23.55 / 23.8 / 36.55 | 23.55 / 23.8 / 36.55 | 307.479 / 416.677 / 421.131 | 214.113 / 336.007 / 343.966 | — |
| rate2 | 24 | 1 | 2.0 / 2.0 / 2.0 | 2.0 / 2.0 / 2.0 | 44.786 / 66.632 / 97.429 | 38.297 / 56.101 / 88.1 | — |
| rate5 | 60 | 1 | 5.0 / 5.0 / 5.0 | 5.0 / 5.0 / 5.0 | 45.373 / 65.608 / 116.492 | 38.122 / 56.885 / 108.672 | — |
| clients1 | 36 | 1 | 15.19 / 17.5 / 25.05 | 15.19 / 17.5 / 25.05 | 52.576 / 82.024 / 85.447 | 43.559 / 71.714 / 76.59 | — |
| clients4 | 36 | 4 | 18.99 / 33.1 / 36.64 | 18.99 / 33.1 / 36.64 | 117.136 / 223.248 / 245.511 | 88.448 / 185.549 / 204.402 | — |
| streams2 | 12 | 2 | 26.54 / 26.7 / 31.49 | 26.54 / 26.7 / 31.49 | 65.454 / 83.679 / 83.679 | — | 48.269 / 66.869 / 66.869 |
| direct-mock | 120 | 4 | 355.52 / 367.71 / 404.41 | 355.52 / 367.71 / 404.41 | 9.309 / 14.006 / 16.534 | — | — |

### Cache comparison

| Mode | Requests | Calls | Exact hits | Semantic hits | Reduction | Client ms | Charged nano-USD | Saved nano-USD |
|---|---:|---:|---:|---:|---:|---|---:|---:|
| off | 216 | 216 | 0 | 0 | 0.0% | 43.549 / 73.58 / 87.534 | 8856 | 0 |
| exact | 216 | 198 | 18 | 0 | 8.33% | 42.294 / 58.098 / 64.31 | 8118 | 738 |
| semantic | 216 | 168 | 18 | 30 | 22.22% | 41.53 / 68.684 / 80.282 | 6888 | 1968 |

### Replacement and relay pause

40 requests took 56.94 / 101.22 / 223.4 ms. The pause left 16 pending. Compose waits for startup and each successive replacement were 6852 / 7198 / 7230 ms. The final audit took 4991.36 ms.

### Whole-profile accounting

| Profile | Attempts | Settled | Free hits | Charged nano-USD | Reserved nano-USD |
|---|---:|---:|---:|---:|---:|
| smoke | 8 | 8 | 0 | 328 | 0 |
| matrix | 847 | 845 | 66 | 34645 | 540 |

Whole profiles include warmup and drills. Free hits are separate from paid attempts. Each settlement costs 41 synthetic nano-USD (10 input tokens × 2 plus 3 output tokens × 7). Two lost acknowledgments left 270 each reserved at reservation and dispatch intent. Reservations are excluded from charges. Cache savings exclude local embedding compute and infrastructure. No external embedding service or AWS deployment was used. Actual operating costs remain unknown. See the [staging plan](STAGING_PLAN.md).

Separate budget races admitted six of 30 requests and returned 24 expected HTTP 402 responses, with at most 540 nano-USD held. The Kafka drill blocked two requests with HTTP 503. Replay delivered two initial events three times in total, followed by one fresh event after recovery. Reconciliation found zero duplicate usage effects. Compose waits and final audit duration measure local orchestration and polling only.

## Reproduction

Run `python3 -m scripts.performance_report` from the repository root with the [f4d3cfc evidence](evidence/p16/f4d3cfc/) and matching [workload configuration](BENCHMARKS.md). The command validates both archives and prints the tables. If configuration changes, use the report commit for reproduction.
