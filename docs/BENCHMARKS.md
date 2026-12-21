# Isolated mock benchmark

Run **Mock benchmark** in GitHub Actions on a reviewed revision. The
[workflow](../.github/workflows/benchmark.yml) offers two fixed profiles
and accepts no URL, key, account, arbitrary command or load override.
Changes to the harness on Codex branches exercise both profiles in separate jobs.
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
throughput, AWS latency or replica scaling.

The [provider setup comparison](PERFORMANCE.md#provider-setup-follow-up) uses version 2 samples. The
[test gateway](../benchmarks/timed_gateway.py) captures nanoseconds from
ASGI entry to provider dispatch, the outbound call, and its return to
response start. Sum the first and third intervals per JSON request before
ranking. Version 1 and streams have no gateway-only measurement.

Version 3 adds [ledger timings](../benchmarks/ledger_gateway.py) for paid JSON requests.
The hosted overlay times five synchronous calls with a monotonic clock in the
worker threads. The collector uses the request context carried by asyncio.to_thread.
It subtracts the nested outbox query from reservation and the nested transaction
from settlement before calculating shares. Durations include serialization
and DynamoDB waits. The verifier checks call order, positive intervals, nesting
and pre/post-provider bounds. See the [comparison](PERFORMANCE.md).
Changes to budget middleware or ledger code also trigger both profiles.

Version 4 adds [worker and Redis timings](../benchmarks/request_gateway.py).
The isolated fixture records the key metadata read and the three expected Redis
commands before dispatch. It measures submission, execution and event loop
resumption for authentication, reservation, dispatch intent and settlement.
No Redis arguments or credential values enter the timing header. A different
call sequence, invalid duration or nested worker mismatch fails validation.
Run `python3 -m scripts.request_profile` to regenerate the [breakdown](PERFORMANCE.md#request-time-breakdown).

## Tenant comparison

After the matrix snapshot, the workflow recreates the primary gateway to
restore normal capacity after the Kafka outage drill. It then runs the
[tenant comparison](../benchmarks/tenant_comparison.py) on the isolated stack.
Every request in a burst must overlap, return a valid completion and have a
matching provider dispatch. The separate artifact contains raw samples and
a sanitized ledger export. Verification checks the fixed trial sequence,
one charge per key, budget conservation, projection, delivery and cleanup.
The [report](PERFORMANCE.md#shared-and-independent-tenant-budgets) explains
the warmups and paired comparisons. Never add these samples to the earlier
matrix population.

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

## B0–B10 coverage

The matrix runs the added [scenarios](../benchmarks/scenarios.py) on the same
internal network after the v1 throughput cases. The Compose services share
one GitHub runner. The hot-tenant, cache and replacement scenarios are
separate workloads. Do not add them to throughput samples.

| Case | Local coverage | Remaining work |
|---|---|---|
| B0 | Ten clients, response validation and accounting | Repeat on the selected release |
| B1 | P00 smoke plus uncached warm trials | Pin comparable hardware for a performance claim |
| B2 | Short two- and five-arrival-per-second windows | AWS one-replica ramp |
| B3 | Two gateway containers for functional checks | AWS two- and four-replica ramp and efficiency |
| B4 | No soak in this profile | One million arrivals with independent generator capacity checks |
| B5 | Two active streams, client TTFT and full response time | Staged ramp to 2,000 active streams |
| B6 | Three ten-key simultaneous races across two gateways | 2,000 synchronized attempts |
| B7 | Duplicate event replay and crash after broker acknowledgement | Candidate-specific cloud replay and worker recovery |
| B8 | Three matched passes per mode on the labeled evaluation corpus | Representative traffic, quality and infrastructure cost |
| B9 | Pause the relay under traffic and check recovery, plus a separate Kafka outage | Cloud faults under sustained load |
| B10 | Initial Compose readiness, idle requests, sequential same-image replacements | Timed cloud cold starts, deployment and autoscaling with replica restoration |

### Scenario acceptance criteria

* **B6** releases ten clients at one barrier, five per replica. Keep mock
  responses pending until eight budget rejections arrive. Require two holds
  totaling 540 nano-USD, two dispatches and two final charges of 41 nano-USD.
* **B8** reuses the [P11 evaluation pairs](../benchmarks/datasets/glossary-v2.json)
  in the same order. Each repetition and mode uses fresh tenant identities.
  Check labeled hits, cross-tenant negatives, zero-cost hit records and the
  full provider journal against the ledger of both tenants. Require fewer
  calls in exact mode than off, fewer in semantic mode than exact and zero
  false hits. Semantic mode includes exact hits. Compute call reduction from
  total requests across three runs. Use pooled nearest-rank percentiles
  from raw timings for comparison. The existing per-run cache probe also
  records an interpolated p95. Synthetic tariff savings exclude infrastructure.
* **B9** pauses the relay for at least three seconds during traffic. Confirm
  pending outbox records while paused, then resume and require zero outstanding
  capacity, matching reporting totals and no unexplained holds. The audit
  timer measures the final check and polling after traffic ends.
* **B10** times Compose startup through gateway health with dependencies
  already running. The initial interval includes worker launch. A separate
  three-second idle interval precedes traffic on both gateways. During each
  replacement the probe explicitly directs traffic to the surviving peer.
  Check container identities before, between and after replacements. This
  measures planned client routing, not automatic balancing or in-flight drain.
  Docker control stays on the runner. The probe reads only transition markers.

Recompute the additional comparison, replica and ledger checks from the
artifact directory using `python3 -m benchmarks.scenario_report DIRECTORY`.
The reader requires comparisons.jsonl, continuity.jsonl and readiness-ms.txt.

## Expanded matrix results

[Hosted run 50246106385](https://github.com/COolAlien35/Aperture/actions/runs/50246106385)
on `e86c53f` used a disposable four-vCPU runner. The [archive](evidence/p16/e86c53f/)
contains the original reports and samples, with log extensions changed to
.txt. The [scenario summary](evidence/p16/e86c53f/scenarios.json) was
computed after download. From the repository root, reproduce it with
`python3 -m benchmarks.scenario_report docs/evidence/p16/e86c53f`.
Verify files with `shasum -a 256 -c SHA256SUMS` in the archive directory.

[Three synchronized races](evidence/p16/e86c53f/comparisons.jsonl) admitted
two clients and rejected eight per trial. Only six requests reached the
provider across 30 attempts. Each trial held 540 nano-USD before release
and settled 82 nano-USD. The separate Kafka drill [recovered in 24 seconds](evidence/p16/e86c53f/kafka-outage.txt)
from restart through audited recovery.

| Mode | Requests | Provider calls | Exact / semantic hits | Call reduction | Synthetic nano-USD | Client p95 ms |
|---|---:|---:|---:|---:|---:|---:|
| Off | 216 | 216 | 0 / 0 | 0% | 8,856 | 54.46 |
| Exact | 216 | 198 | 18 / 0 | 8.33% | 8,118 | 57.38 |
| Semantic | 216 | 168 | 18 / 30 | 22.22% | 6,888 | 40.28 |

Semantic mode avoided 48 calls and 1,968 synthetic nano-USD. No false hits
were observed. The 40% reduction target was missed by 17.78 percentage
points. Repeating the same 36 pairs three times tests reproducibility
without adding new labeled examples. These figures exclude Redis and CPU
costs and cannot establish net production savings.

[Initial readiness](evidence/p16/e86c53f/readiness-ms.txt) took 3.80 s.
The two replacements took 4.55 s and 4.12 s. All [32 continuity requests](evidence/p16/e86c53f/continuity.jsonl)
succeeded and reconciled, with a pooled client p95 of 153.31 ms. During
the relay pause 13 events were pending. The final audit observed no
remaining backlog or holds after 5.07 s of polling and verification.
The stack was [removed](evidence/p16/e86c53f/cleanup.txt) after the drills.

## Independent accounting and archive verification

P16.02.1 adds a final read-only scan to both profiles after the workload
audits and before teardown. [Snapshot export](../benchmarks/snapshot.py)
uses strongly consistent reads across all pages of the disposable fixture
table. It checks record linkage and refuses pending outbox rows, residual
delivery indexes or unknown record types. It reads the mock's complete
dispatch journal. These reads require quiescent writers. They do not form
an atomic cross-service snapshot.

The exporter assigns numeric join IDs within each run. It keeps synthetic
tenant labels, months, token counts, balances, replay counts and cache hit
types. It omits keys, prompts, responses and trace headers. The gzip file
contains JSON arrays in the field order defined by the exporter. The
[accounting verifier](../benchmarks/accounting.py) runs on the host with
the Python standard library. It recomputes expected totals independently
of the live application audit.

* Each paid attempt needs one dispatch, one sent outbox event, one processing
  marker and one priced usage row with matching identities. Recompute 10 × 2
  plus 3 × 7 nano-USD, verify the original 270-unit reservation bound and
  reconcile team, key and reporting balances.
* Direct mock calls bypass billing. Cache hits must have zero cost and no
  overlapping paid request. For the broker crash, verify delivery counts of
  one, one and two across three charges, including the post-recovery call.
* Only the matrix intentionally leaves two unresolved fixture holds. Require
  one reserved amount of 270 and one outstanding slot for each lost-ack
  tenant. Neither may have a dispatch or usage row. All other slots must
  drain. Report holds separately from paid charges.
* The accounting totals include the original smoke and fault probes, unlike
  the narrower throughput population. All totals are synthetic nano-USD.
  They exclude runner charges and do not estimate a cloud bill.

### Replay an artifact

Use the tested checkout and supply the exact commit and run attempt from
the trusted GitHub run, independently of the downloaded files. Extract the
profile into a clean directory. Run the following from the repository root.

```sh
python3 -m benchmarks.archive "$DIRECTORY" "$PROFILE" "$REVISION" "$RUN_ATTEMPT_URL"
```

[Archive verification](../benchmarks/archive.py) rejects missing, extra or
linked files and checksum mismatches. It checks the workload configuration,
recomputes the summaries and accounting, and verifies replay, negative-control
and cleanup receipts. Checksums detect changes relative to the inventory.
They do not authenticate the publisher. Verify GitHub provenance separately.
The original a129ecf and e86c53f archives predate snapshots. The command
accepts their full revisions without the run URL and explicitly reports
`reports only`. Never treat those receipts as a row-level reconciliation.

### Accounting results on 19 December 2026

[Run 50443871826, attempt 1](https://github.com/COolAlien35/Aperture/actions/runs/50443871826/attempts/1)
tested revision `89c3a3581688cf175fffa9c82477d1046e42b95b`. Both isolated
jobs passed the accounting, archive and cleanup checks. The downloaded
archives reproduced the reported totals.

| Profile | Tenants | Attempts | Settled | Held | Charged nano-USD | Reserved nano-USD |
|---|---:|---:|---:|---:|---:|---:|
| [Smoke](evidence/p16/89c3a35/smoke/accounting.json) | 7 | 8 | 8 | 0 | 328 | 0 |
| [Matrix](evidence/p16/89c3a35/matrix/accounting.json) | 58 | 846 | 844 | 2 | 34,604 | 540 |

The matrix journal contained 964 calls. Removing the 120 direct generator
checks left 844 billable mock calls. Each matched one settlement, sent
outbox event, processed marker and usage row. All 66 cache hits were free.
The forced broker replay delivered one event twice with one resulting charge.
Both lost-acknowledgement holds remained open as intended. No other pending
or mismatched records were found. The matrix includes variable-duration
traffic during container replacement, so its count can change between runs.
The smoke and matrix jobs each run the initial probe. Do not pool their
counts for a throughput estimate.

To reproduce from the tested checkout, download both profile artifacts or
point the commands at the [archived directories](evidence/p16/89c3a35/).
The configuration check reads the tested repository files relative to the
working directory.

```sh
revision=89c3a3581688cf175fffa9c82477d1046e42b95b
run=https://github.com/COolAlien35/Aperture/actions/runs/50443871826/attempts/1
for profile in smoke matrix; do
  python3 -m benchmarks.archive "docs/evidence/p16/89c3a35/$profile" "$profile" "$revision" "$run" || exit 1
done
```

## Dedicated worker pools

The hosted matrix recreates the primary gateway after the tenant comparison
with `benchmarks/pool-compose.yml` appended to the Compose files. Only the
instrumented authentication, budget and settlement calls use the selected
executor. The overlay copies the current context into each worker and echoes
the selected pool and its configured thread limit. The default pool uses
Python's default size in a dedicated executor. It does not share unrelated
event-loop jobs. Thread limits describe capacity, not observed utilization.

The probe runs `python -m benchmarks.tenant_comparison run "$GITHUB_SHA" workers`
in the isolated stack. Each burst gets one fresh shared tenant and one key per
request. At widths 4 and 10, the default, two-thread and twelve-thread pools
each get one warm-up burst followed by six rounds covering all orderings.
Projection must finish between bursts. The verifier checks overlapping
requests, pool identity, stable capacity, dispatch counts, timings and
settlement including warm-ups. Worker evidence uses a separate journal slice
and tenant prefix. Run `python3 -m scripts.worker_report` from the repository
root to verify the archived run and reproduce the [results](PERFORMANCE.md#dedicated-worker-pools).

## Ledger transport timing

The matrix adds `benchmarks/transport-compose.yml` only during matched
tenant bursts. Run `python -m benchmarks.transport run "$GITHUB_SHA"` in
the isolated probe. The gateway records urllib3 pool checkout (`_get_conn`)
and HTTP execution (`_make_request`) against the DynamoDB Local host within
each of five ledger operations. The operation label follows nested calls
so the outbox query and settlement transaction are counted once. Authentication
and background work are outside the capture. Only labels and durations
are added to the archived samples.

The verifier requires one checkout and one HTTP exchange per operation
in order, with positive durations bounded by the enclosing operation.
Retries therefore invalidate this single-attempt profile. It also checks
the original tenant schedule, overlapping requests and ledger reconciliation.
Run `python3 -m scripts.transport_report` to verify the archive and reproduce
the [transport results](PERFORMANCE.md#ledger-transport-timing).

## Reservation HTTP timing

The earlier reservation run (7dc4dc4) added `benchmarks/reservation-compose.yml` after
the transport overlay and ran `python -m benchmarks.reservation run "$GITHUB_SHA"`
inside the probe. Only the reservation call to DynamoDB Local records the
additional botocore connection events. The verifier requires a request followed
by response headers, optionally preceded in completion order by a nested
connection setup. It subtracts setup from request duration and checks both
the HTTP envelope and the five original ledger operations, including warm-ups.
Only method labels and durations are added to the evidence.

Run `python3 -m scripts.reservation_report` from the repository root to verify
the archived configuration, samples, accounting and [timing table](PERFORMANCE.md#reservation-http-timing).

## Reservation CPU timing

The hosted tenant comparison loads `benchmarks/cpu-compose.yml` after the
transport overlay and runs `python -m benchmarks.reservation_cpu run "$GITHUB_SHA"`
in the probe. The fixture wraps the same three HTTP connection methods as
the reservation profile. It reads the worker thread CPU clock inside each
monotonic elapsed interval. Both clocks exclude nested connection setup from
send time. The verifier checks every CPU interval including warm-ups, then
replays the original reservation, transport and accounting checks on a copy.

Run `python3 -m scripts.cpu_report` to verify the [archived profile](PERFORMANCE.md#reservation-cpu-timing).
The off-CPU estimate is calculated for each sample before ranking. It includes
blocking, scheduler delays and clock overhead. It cannot separate these causes.

## Python thread switch intervals

After the worker comparison the hosted matrix recreates the gateway with
`benchmarks/switch-compose.yml` over the original request instrumentation.
The probe runs `python -m benchmarks.switch_comparison run "$GITHUB_SHA"`.
The executor and ledger settings stay fixed. Each burst requests one
process-wide CPython switch interval. The fixture rejects mixed settings
within a burst, echoes the effective interval and restores the original
setting when the last request exits. The verifier expects a 5 ms default.

The schedule uses 4 and 10 concurrent requests, a fresh shared tenant per
burst and a fresh key per request. Each setting gets a warm-up at each width.
Six measured rounds cover every ordering of the three settings. The probe
waits for reporting to drain between bursts. A separate journal slice and
tenant prefix keep the results independent of the earlier accounting scans.

Run `python3 -m scripts.switch_report` to reproduce the [comparison](PERFORMANCE.md#python-thread-switch-intervals).
