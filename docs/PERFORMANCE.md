# Aperture performance and cost · 20 December 2026

## Python thread switch intervals

**Keep the default 5 ms interval.** With four concurrent requests, 1 ms
lowered gateway p95 from 50.531 to 48.901 ms and increased burst throughput
in five of six rounds. With ten requests, 1 ms improved p95 by just 0.960 ms
and reduced throughput in five of six rounds. The 2 ms setting lost throughput
in all six ten-request rounds. Only the four-request 1 ms group met the
gateway p95 target of less than 50 ms.

The [hosted comparison](https://github.com/COolAlien35/Aperture/actions/runs/50635702045/attempts/1) used one gateway and the same executor for
all intervals. Each burst used a fresh shared budget and distinct keys.
All 294 requests across 42 tenants settled for 12,054 synthetic nano-USD
with no outstanding holds. We excluded 42 warm-ups and measured six rounds
at each width, covering all interval orderings. Run
`python3 -m scripts.switch_report` to verify the [archive](evidence/p16/5331106/switches/)
and reproduce the table.

Gateway times are pooled nearest-rank milliseconds excluding provider time.
Burst req/s is the median of six rates, each calculated from first client
start through last completion including provider time. Median change and
rate change are medians of paired differences in gateway medians and paired
percentage changes in throughput relative to 5 ms. Round counts use the same
pairs. Rates exclude the drain between bursts and cannot establish sustained
capacity. The configured interval does not measure actual thread switches.

| Concurrent requests | Interval | n | Gateway p50 | Gateway p95 | Burst req/s | Median change (ms) | Faster rounds | Rate change | Higher rate rounds |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 4 | 5 ms | 24 | 38.966 | 50.531 | 68.44 | — | — | — | — |
| 4 | 1 ms | 24 | 36.807 | 48.901 | 73.442 | -4.512 | 4/6 | +9.4% | 5/6 |
| 4 | 2 ms | 24 | 37.745 | 50.23 | 69.942 | -1.749 | 4/6 | +3.5% | 4/6 |
| 10 | 5 ms | 60 | 75.929 | 83.617 | 82.867 | — | — | — | — |
| 10 | 1 ms | 60 | 74.719 | 82.657 | 80.988 | -2.088 | 5/6 | -2.8% | 1/6 |
| 10 | 2 ms | 60 | 79.694 | 106.132 | 77.503 | +3.628 | 1/6 | -6.8% | 0/6 |

This single-runner comparison does not justify changing process-wide
scheduling. The higher-concurrency latency target remains open.

## Reservation CPU timing

**The reservation worker spent most of each HTTP phase off CPU.**
Thread CPU accounted for 6.0–12.2% of cumulative send time and 3.6–5.6%
of time waiting for and parsing response headers. Thread CPU p95 stayed
below 0.41 ms in both phases across all groups. Gateway p95 exceeded 50 ms
in every group. The four-request groups met the target in the previous run,
so those earlier results did not repeat.

The [hosted run](https://github.com/COolAlien35/Aperture/actions/runs/50632799798/attempts/1) settled all 196 requests across 112 tenants for
8,036 synthetic nano-USD with no holds left. We excluded 28 warm-ups from
timing results. Each group covers six measured bursts. Run
`python3 -m scripts.cpu_report` to verify the [archive](evidence/p16/ec662c8/tenants/)
and reproduce the table.

Times are nearest-rank milliseconds. Off CPU is elapsed time minus worker
thread CPU for each observation. CPU share divides total thread CPU by
total elapsed time for the phase. Gateway p95 excludes provider time and
is repeated for both phases of each group.

| Concurrent requests | Budgets | Phase | n | Wall p95 | CPU p95 | Off CPU p95 | CPU share | Gateway p95 |
|---:|---|---|---:|---:|---:|---:|---:|---:|
| 4 | shared | send | 24 | 5.244 | 0.247 | 4.997 | 12.2% | 89.029 |
| 4 | shared | headers | 24 | 16.444 | 0.369 | 16.14 | 3.6% | 89.029 |
| 4 | independent | send | 24 | 5.373 | 0.404 | 5.146 | 11.3% | 77.521 |
| 4 | independent | headers | 24 | 9.753 | 0.326 | 9.473 | 5.6% | 77.521 |
| 10 | shared | send | 60 | 6.367 | 0.286 | 6.103 | 6.8% | 154.604 |
| 10 | shared | headers | 60 | 10.574 | 0.323 | 10.277 | 4.7% | 154.604 |
| 10 | independent | send | 60 | 8.407 | 0.27 | 8.117 | 6.0% | 119.049 |
| 10 | independent | headers | 60 | 14.499 | 0.362 | 14.196 | 4.9% | 119.049 |

This fixture cannot separate socket blocking, interpreter contention and
OS scheduling delays. Other processes, including DynamoDB Local, can use
CPU while the worker waits. Keep production settings unchanged. The [switch interval comparison](#python-thread-switch-intervals) tests scheduling under matched load.

## Reservation HTTP timing

**All 168 measured reservations reused a connection.** Waiting for and
parsing response headers accounted for 55.5–70.7% of reservation HTTP time.
At ten concurrent requests with a shared budget, send p95 reached 11.607 ms,
slightly above header p95. Keep connection settings unchanged.

Both four-request groups met the gateway p95 target of less than 50 ms in
this run. Both ten-request groups missed it. The earlier transport run missed
at both widths. These separate runs cannot establish a performance improvement
or a consistent penalty for shared budgets.

The [hosted run](https://github.com/COolAlien35/Aperture/actions/runs/50629789570/attempts/1) used six measured rounds per group and excluded 28
warm-ups from timing results. All 196 requests across 112 tenants settled
for 8,036 synthetic nano-USD with no outstanding holds. Run
`python3 -m scripts.reservation_report` to verify the [archive](evidence/p16/7dc4dc4/tenants/)
and reproduce the table.

Times are nearest-rank milliseconds. Setup covers new connections made
during reservation only. Send covers request preparation and transmission
inside the HTTP connection, excluding setup. Headers includes waiting for
the response and parsing its headers. Other covers the remaining HTTP call.
Headers share uses cumulative reservation HTTP time. Gateway p95 covers
the whole request excluding provider time. Percentiles do not add.

| Concurrent requests | Budgets | n | New connections | Setup p95 | Send p95 | Headers p95 | Other p95 | Headers share | Gateway p95 |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 4 | shared | 24 | 0 | 0.0 | 3.644 | 7.395 | 0.015 | 70.7% | 40.189 |
| 4 | independent | 24 | 0 | 0.0 | 3.751 | 5.588 | 0.017 | 67.0% | 42.78 |
| 10 | shared | 60 | 0 | 0.0 | 11.607 | 11.446 | 0.02 | 55.5% | 175.572 |
| 10 | independent | 60 | 0 | 0.0 | 8.295 | 9.073 | 0.015 | 62.0% | 74.928 |

These client wall times include scheduling delays. They cannot isolate
DynamoDB Local processing or predict managed DynamoDB performance.
The [worker CPU profile](#reservation-cpu-timing) measures these intervals.

## Ledger transport timing

**Keep the existing connection pool settings.** Checkout accounted for
0.59–1.95% of ledger time across the four groups. At ten concurrent requests,
checkout p95 was below 0.2 ms for both layouts. HTTP execution accounted for
80–86% of ledger time. Reservation had the largest share of HTTP time in
every group. All gateway p95 values exceeded the 50 ms target.

The [hosted run](https://github.com/COolAlien35/Aperture/actions/runs/50626328006/attempts/1) settled 196 requests across 112 tenants for 8,036
synthetic nano-USD with no outstanding holds. Six measured rounds per layout
and width contributed 168 requests. The other 28 warmed the fixture.
Run `python3 -m scripts.transport_report` to verify the [archive](evidence/p16/16e8c53/tenants/)
and reproduce both tables.

The first table shows nearest-rank milliseconds after summing each request's
five operations. Percentiles cannot be added. Shares use cumulative ledger
time. Checkout includes pool lookup and connection selection. HTTP includes
connection establishment when needed, sending the request and waiting for
response headers. Other time includes SDK processing and response body reads.
The second table divides cumulative HTTP time by operation.

| Concurrent requests | Budgets | n | Gateway p95 | Ledger p95 | Checkout p95 | HTTP p95 | Other p95 | Checkout share | HTTP share |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 4 | shared | 24 | 79.697 | 58.925 | 3.817 | 48.587 | 11.372 | 1.95% | 80.25% |
| 4 | independent | 24 | 87.634 | 64.998 | 1.633 | 48.777 | 12.571 | 1.31% | 81.04% |
| 10 | shared | 60 | 170.213 | 109.453 | 0.176 | 98.378 | 7.403 | 0.60% | 86.07% |
| 10 | independent | 60 | 127.699 | 68.611 | 0.155 | 61.594 | 8.441 | 0.59% | 86.12% |

| Concurrent requests | Budgets | Outbox query | Reservation | Dispatch intent | Evidence | Commit |
|---:|---|---:|---:|---:|---:|---:|
| 4 | shared | 18.2% | 27.7% | 16.7% | 14.5% | 23.0% |
| 4 | independent | 14.7% | 29.7% | 18.2% | 14.5% | 22.8% |
| 10 | shared | 19.1% | 29.8% | 15.6% | 15.1% | 20.5% |
| 10 | independent | 19.9% | 27.2% | 16.5% | 15.0% | 21.4% |

This single-runner DynamoDB Local test cannot isolate database execution
from network and scheduling time. The [reservation profile](#reservation-http-timing) breaks down that HTTP call.

## Dedicated worker pools

**Keep the existing worker settings.** At ten concurrent requests, twelve
workers lowered gateway p95 from 145.674 to 128.354 ms but improved the
median in only three of six rounds. At four requests, p95 rose to 167.894 ms.
Only 24 observations per setting inform that smaller workload, so its p95
is the second slowest sample. Two workers lost all six ten-request rounds
and pushed handoff p95 to 150.773 ms. Every configuration missed the
gateway p95 target of less than 50 ms.

The [hosted comparison](https://github.com/COolAlien35/Aperture/actions/runs/50603427556/attempts/1) used one gateway and three dedicated pools
on a single runner. The default-sized pool allowed eight threads. These
limits apply only to instrumented worker calls. Production shares its default
executor with other work. Each burst used fresh keys under one shared budget.
All 294 requests across 42 tenants settled for 12,054 synthetic nano-USD
with no outstanding holds. We excluded 42 warm-ups from latency calculations.

Run `python3 -m scripts.worker_report` to verify the [archive](evidence/p16/63d0544/workers/)
and regenerate the table. Times are milliseconds. Handoff sums submission
and resumption per request before taking p95. Median change is the median
of six paired differences in burst medians relative to the default at that
width. Faster rounds count negative differences. Each ordering ran once.

| Concurrent requests | Pool limit | n | Gateway p50 | Gateway p95 | Handoff p95 | Ledger p95 | Client p95 | Median change | Faster rounds |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 4 | default (8) | 24 | 55.037 | 70.152 | 12.392 | 48.439 | 97.019 | — | — |
| 4 | 2 | 24 | 57.415 | 72.329 | 31.929 | 32.129 | 98.737 | +1.671 | 2/6 |
| 4 | 12 | 24 | 56.173 | 167.894 | 89.084 | 58.421 | 195.619 | +2.671 | 2/6 |
| 10 | default (8) | 60 | 115.421 | 145.674 | 47.643 | 72.421 | 248.677 | — | — |
| 10 | 2 | 60 | 160.566 | 214.076 | 150.773 | 55.18 | 297.052 | +55.867 | 0/6 |
| 10 | 12 | 60 | 109.408 | 128.354 | 42.59 | 63.173 | 198.75 | -0.712 | 3/6 |

The [transport profile](#ledger-transport-timing) examines connection checkout separately.

## Shared and independent tenant budgets

**Shared budgets showed no consistent latency penalty.** With four concurrent
requests, the shared layout had a higher gateway p95, but a slower median in
only two of six paired trials. With ten requests, shared budgets had a lower
p95 and a slower median in three of six pairs. Both ten-request layouts missed
the gateway p95 target of less than 50 ms. Keep the existing tenant accounting
boundaries.

The [hosted run](https://github.com/COolAlien35/Aperture/actions/runs/50600590767/attempts/1)
used one gateway on the same runner for both layouts. Each request used a
different key. A shared burst used one tenant with the entire budget.
Independent bursts used one tenant per request with an equal share of that
budget. This changes both Redis and DynamoDB key placement. It cannot
isolate DynamoDB alone or establish how managed DynamoDB scales.

We excluded one warmup pair at each width from latency results. Six more
pairs per width alternated which layout ran first. Each burst used fresh
tenants and waited for reporting to drain before the next trial. All 168
measured requests and 28 warmups settled for 8,036 synthetic nano-USD
across 112 tenants. No holds remained. These counts are separate from the
original matrix snapshot.

Run `python3 -m scripts.tenant_report` to verify the [archived samples and ledger](evidence/p16/250fdfa/tenants/)
and reproduce the tables. The first table uses pooled nearest-rank milliseconds.
The paired differences subtract each independent burst's median gateway time
from its shared counterpart. Positive values indicate slower shared requests.

| Concurrent requests | Budgets | n | Gateway p50 | Gateway p95 | Ledger p50 | Ledger p95 | Client p95 |
|---:|---|---:|---:|---:|---:|---:|---:|
| 4 | shared | 24 | 38.546 | 58.733 | 23.25 | 39.633 | 79.309 |
| 4 | independent | 24 | 38.585 | 44.761 | 23.519 | 28.703 | 59.449 |
| 10 | shared | 60 | 78.731 | 94.434 | 30.17 | 52.7 | 170.577 |
| 10 | independent | 60 | 81.086 | 101.36 | 33.418 | 54.426 | 155.28 |

| Concurrent requests | Paired differences in trial order (ms) | Median difference (ms) | Shared slower |
|---:|---|---:|---:|
| 4 | -7.557, -3.694, -1.825, -0.58, 12.49, 20.775 | -1.202 | 2/6 |
| 10 | -4.745, -15.682, -23.59, 5.852, 1.218, 6.044 | -1.764 | 3/6 |

### Share of cumulative gateway time

| Concurrent requests | Budgets | Auth read | Redis | Worker handoffs | Ledger | Residual |
|---:|---|---:|---:|---:|---:|---:|
| 4 | shared | 10.8% | 7.6% | 14.9% | 60.7% | 6.0% |
| 4 | independent | 9.5% | 8.5% | 14.5% | 60.2% | 7.3% |
| 10 | shared | 5.4% | 17.3% | 31.3% | 40.6% | 5.4% |
| 10 | independent | 5.6% | 14.6% | 30.9% | 43.7% | 5.1% |

Worker submission and event-loop resumption together accounted for about
31% of gateway time at ten concurrent requests in both layouts. The ledger
remained the largest component. The [worker comparison](#dedicated-worker-pools) varies
concurrency while holding the shared layout fixed. The six pairs per width are exploratory.

## Request time breakdown

**Ledger calls accounted for 67.1% of pooled gateway time.** The [hosted matrix](https://github.com/COolAlien35/Aperture/actions/runs/50598301943/attempts/1)
at [bea1a33](evidence/p16/bea1a33/) measured 148.629 ms p95 across 189 JSON requests.
All 19 slowest requests came from ten-request bursts. Ledger calls alone reached
50 ms on 21 requests, yielding a ledger-only p95 of 98.080 ms. Holding those
durations fixed, eliminating every other gateway cost would still miss the
target. The matched comparison above examines tenant placement at fixed concurrency.

This run added fixture instrumentation only. It completed all 204 measured
gateway requests. Including fault drills, the matrix reconciled 839 settlements,
66 zero-charge hits and two expected lost-acknowledgement holds. The smoke
profile reconciled all eight attempts. Timing differences across separately
scheduled hosted runners cannot establish a regression or speedup.

### JSON p95 by component, milliseconds

Auth read measures the blocking DynamoDB key lookup. Redis sums admission,
breaker and budget commands per request before ranking. Submit includes
executor queueing and worker startup. Resume measures the return to the event
loop. Both sum across four worker calls. Ledger includes reservation,
dispatch intent and settlement. Residual covers the remaining gateway work,
including parsing, telemetry and timing wrappers. Provider wait and work
after response start are excluded. Percentiles in a row can come from
different requests, so they do not add up to gateway p95.

The second table divides cumulative component time by total gateway time
for each population. The slowest group rounds 10% of the pooled count up
and ranks by gateway duration. This is elapsed time including waits.
Reproduce all three tables with `python3 -m scripts.request_profile`.

| Case | n | Auth read | Redis | Submit | Resume | Ledger | Residual | Gateway |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| baseline-json | 3 | 3.353 | 1.031 | 0.779 | 3.784 | 38.411 | 3.105 | 48.992 |
| smoke10 | 30 | 33.803 | 23.71 | 16.248 | 25.199 | 117.276 | 8.911 | 177.147 |
| rate2 | 24 | 3.237 | 1.016 | 0.534 | 0.368 | 26.145 | 2.714 | 33.763 |
| rate5 | 60 | 3.835 | 2.06 | 1.345 | 1.468 | 28.352 | 2.709 | 38.461 |
| clients1 | 36 | 1.755 | 0.627 | 0.379 | 0.341 | 18.027 | 2.09 | 23.497 |
| clients4 | 36 | 10.3 | 8.567 | 6.178 | 7.246 | 49.3 | 6.475 | 80.622 |
| Pooled | 189 | 10.936 | 16.084 | 9.441 | 14.262 | 98.08 | 6.064 | 148.629 |

### Share of total gateway time

| Population | n | Auth read | Redis | Submit | Resume | Ledger | Residual |
|---|---:|---:|---:|---:|---:|---:|---:|
| Pooled | 189 | 9.0% | 6.9% | 4.5% | 6.6% | 67.1% | 6.0% |
| Slowest 10% | 19 | 8.6% | 8.1% | 6.8% | 6.6% | 67.0% | 2.9% |

### Requests at or above 50 ms

| Case | Total | Gateway | Ledger alone | In slowest 10% of all JSON requests |
|---|---:|---:|---:|---:|
| baseline-json | 3 | 0 | 0 | 0 |
| smoke10 | 30 | 30 | 19 | 19 |
| rate2 | 24 | 0 | 0 | 0 |
| rate5 | 60 | 1 | 1 | 0 |
| clients1 | 36 | 0 | 0 | 0 |
| clients4 | 36 | 15 | 1 | 0 |
| Pooled | 189 | 46 | 21 | 19 |

## Ledger timing and worker scheduling · 20 December 2026

**Keep the original scheduling.** Sending reservation and dispatch intent to
one worker reduced the ten-request burst's admission p95 from 82.162 to
65.960 ms. Overall gateway p95 for that burst stayed near 170 ms. Four-client
gateway p95 rose from 51.685 to 113.848 ms. Pooled p95 remained above the
50 ms target in both runs. The separate hosted runners limit causal conclusions.

The [baseline](https://github.com/COolAlien35/Aperture/actions/runs/50595149505/attempts/1)
at 45489a6 used two thread submissions. The [experiment](https://github.com/COolAlien35/Aperture/actions/runs/50595772808/attempts/1)
at 3b3aaf7 used one. Both required a confirmed reservation and separate
dispatch intent before calling the provider. Both matrices completed all
204 gateway requests and independently reconciled 839 settlements, 66 free
hits and two expected fault holds across workloads and drills.

Run `python3 -m scripts.ledger_profile` to reproduce the following tables.
Durations are milliseconds. Admission covers the blocking reservation
including the age check, plus dispatch intent. Settlement covers evidence
persistence and commit. Other includes authentication, Redis, thread
scheduling and any remaining gateway work. Each percentile is ranked
independently. Adding the p95 columns would misstate total latency.

| Case | Revision | n | Admission p95 | Settlement p95 | Other p95 | Gateway p50 | Gateway p95 | Client p95 |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| baseline-json | 45489a6 | 3 | 19.326 | 18.88 | 6.601 | 35.49 | 44.452 | 50.349 |
| baseline-json | 3b3aaf7 | 3 | 21.825 | 19.851 | 8.48 | 45.793 | 50.156 | 57.919 |
| smoke10 | 45489a6 | 30 | 82.162 | 50.192 | 61.327 | 104.557 | 169.137 | 217.292 |
| smoke10 | 3b3aaf7 | 30 | 65.96 | 54.983 | 68.332 | 98.145 | 169.973 | 225.822 |
| rate2 | 45489a6 | 24 | 14.358 | 12.231 | 7.579 | 21.671 | 31.219 | 39.912 |
| rate2 | 3b3aaf7 | 24 | 16.269 | 16.354 | 9.033 | 21.862 | 44.841 | 52.917 |
| rate5 | 45489a6 | 60 | 11.666 | 11.334 | 7.941 | 18.74 | 31.706 | 37.923 |
| rate5 | 3b3aaf7 | 60 | 12.795 | 13.803 | 9.941 | 22.11 | 35.041 | 44.598 |
| clients1 | 45489a6 | 36 | 10.9 | 10.03 | 5.907 | 17.356 | 25.671 | 30.473 |
| clients1 | 3b3aaf7 | 36 | 11.773 | 9.649 | 6.034 | 19.742 | 26.544 | 32.72 |
| clients4 | 45489a6 | 36 | 22.313 | 22.217 | 19.054 | 42.416 | 51.685 | 65.679 |
| clients4 | 3b3aaf7 | 36 | 53.101 | 39.195 | 32.63 | 51.73 | 113.848 | 135.515 |
| Pooled | 45489a6 | 189 | 39.283 | 30.888 | 51.282 | 22.574 | 116.199 | 157.56 |
| Pooled | 3b3aaf7 | 189 | 47.108 | 34.769 | 55.469 | 25.012 | 116.307 | 167.899 |

### Share of cumulative JSON gateway time

| Revision | Age check | Reservation | Intent | Usage evidence | Commit | Other |
|---|---:|---:|---:|---:|---:|---:|
| 45489a6 | 9.1% | 18.3% | 10.5% | 10.6% | 18.5% | 33.0% |
| 3b3aaf7 | 8.7% | 18.9% | 9.9% | 9.2% | 19.5% | 33.8% |

Shares divide summed per-request durations by total gateway time across
189 JSON requests. They describe elapsed time including waits, not CPU
utilization. Ledger work accounted for 67.0% of the original total.
The two largest measured components were reservation and settlement commit.
The request profile above breaks down the remaining time.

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
settled all eight attempts. The ledger profile above separates these waits.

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
