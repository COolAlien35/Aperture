# Hosted settlement integration

The **Isolated settlement integration** job in [CI](../.github/workflows/ci.yml)
runs on a disposable Ubuntu runner. It builds the runtime image once for the
gateway, relay, reporting consumer, mock provider and probe. The separate
[integration Compose file](../integration/compose.yml) uses pinned Redis, Kafka
and DynamoDB Local images. Its internal network has no published ports. No
provider credentials, workstation environment file or cloud account are needed.

The test mounts a gateway entry point that points the Anthropic adapter at the
mock service. This entry point and the test provider stay outside the production
image. The probe creates the single-table schema and a three-partition Kafka
topic before the workers start. It generates one disposable key in memory,
stores its lookup ID and supplies a synthetic tenant allocation.

## Fault and cleanup runs

After merge, select CI on main in GitHub Actions to dispatch the full suite.
The Wednesday 03:43 UTC schedule uses the default branch. For a deliberate
failure, enable `exercise_cleanup` on a manual main run. Expect the job and
CI gate to fail after smoke. Confirm that diagnostics, removal and evidence
upload succeeded. Download `aperture-integration-<sha>` within seven days
(reruns append `-attempt-<number>`)
and verify `drill.log`, `services.log`, `diagnostics.log` and `cleanup.log`.
Run again without the flag on the same revision to obtain passing evidence.
The drill does not execute on PRs or non-main manual dispatches.

Each run attempt has a distinct Compose project. After Compose teardown,
the runner verifies no project containers (including stopped containers),
networks or volumes remain. Inventory command failures also fail cleanup.
Only successful verification writes the cleanup receipt. Do not retry
failed assertions automatically. Use a targeted job rerun for a diagnosed
transient registry or network failure.

## Expected evidence

The fixture charges two nano-USD per input token and seven per output token.
The input bound of 100 and requested output limit of 10 require a reservation of
270 nano-USD. Each response reports ten input and three output tokens, costing
41 nano-USD.

| Step | Expected result |
|---|---|
| JSON request | Translated text and 13 total tokens. The initial allocation of 311 leaves 270 available. |
| Streaming request | Matching text and usage, one terminal frame and 229 available. |
| Third request | HTTP 402. The mock has received exactly one JSON and one streaming call. |
| Delivery | The relay publishes both request IDs with the team partition key and trace context. The reporting group commits both offsets. |
| Replay | The probe republishes one original message on the same partition and waits for the reporting group to commit past the duplicate. |
| Audit | Two attempts, two dashboard rows, zero reserved, 82 settled, 229 available and 82 committed to the key. The [independent audit](LEDGER_AUDIT.md) must pass. |

The integration artifact retains the probe summary,
container status and selected diagnostic fields for seven days. On failure,
inspect the first failing step and the job artifact. The cleanup step runs
even after a failed assertion and removes the project's containers and volumes.

## Dependency and recovery drills

After the baseline check, CI settles one request on a disposable tenant and
stops the non-persistent Redis fixture with both gateways running. Liveness
must return 200 on both replicas while readiness and chat return 503. The
outage probe checks for zero new holds and provider calls. After Redis starts,
the recovery probe checks readiness, reconstructs the month's admission
snapshot from DynamoDB and explicitly flushes cached scripts to exercise the
request-side reload. It tests stale low and high snapshots and audits all
three settlements across the restart. The workflow checks gateway container
IDs and process start times and records recovery timing in `redis.log`.

After the ledger audit, the [recovery probe](../integration/recovery.py) runs
a separate reporting fixture on a single-partition topic and a dedicated
consumer group. Its three processes run the application consumer code. Only
the second worker wraps the projection handler, exiting immediately after
it returns successfully. No production image or application configuration
includes this fault injection.

| Stage | Required evidence |
|---|---|
| Failed transaction | A temporary legacy marker causes DynamoDB Local to reject the transaction. The worker exits with the expected cancellation, the group has no committed offset and no reporting rows exist. |
| Interrupted worker | The probe removes the marker and restarts consumption. After the write, the worker exits before the offset commit. One priced row and one charge exist, with no committed offset. |
| Normal restart | Kafka redelivers the record. The consumer commits offset 1 and the replay marker prevents another charge. |
| Unpriced event | At committed offset 2 the second row is pending and has no price. |
| Unpriced replay | At committed offset 3 the totals remain two requests, 26 tokens, one pending request and 41 nano-USD. |

The worker checks are in `recovery.log` and the Redis check is in `redis.log`.
The recovery fixture uses synthetic usage events independently of the gateway
ledger. Its 41 nano-USD charge is separate from the two gateway charges above.
The Kafka outage drill stops the disposable broker and workers, verifies a
two-entry outbox cap across two gateway replicas, and restarts the broker.
A fixture relay exits immediately after the broker acknowledges publication.
The normal relay then redelivers the same payload. The probe checks Kafka
offsets, one reporting effect per attempt, released slots and successful new
admission. The end-to-end ledger audit and recovery timing are in
`kafka-outage.log`.

The DynamoDB drill pauses DynamoDB Local without losing data. It checks
gateway readiness, rejection before provider dispatch, and an uncommitted
consumer offset. A timed-out projection write can finish after DynamoDB
resumes. The probe audits both the durable projection and the Kafka offset
before restarting consumption to verify replay in either case. It also injects one reservation throttle,
verifies the retry of the request succeeds and checks that projection
recovers exactly once. Check `dynamo-outage.log` and `contention.log` for
the audit and owned holds after ambiguous writes. Managed AWS throttling and
real provider billing are covered by the staging plan.

## Settlement trace verification (P12.01)

Hosted CI layers `integration/trace-compose.yml` over the integration stack.
The overlay routes OTLP/HTTP protobuf batches to a disposable FastAPI receiver
on the private network. The gateway samples every root. Relay and consumer
sample no independent roots, so their spans require a sampled parent.
The ordinary integration and demo configurations keep export disabled.

Immediately after the first settlement probe, the verifier correlates JSON
operation records with exported span IDs. It requires two gateway traces
(JSON and SSE), each with a reservation, settlement and relay publication.
One publication has two consumer deliveries because the probe replays its
Kafka headers. Each delivery must have a projection child. The verifier also
checks operation fields, span attributes and gateway metric label values for
this workload. Only the result message goes into `tracing.log`. The receiver
keeps at most 256 span summaries in memory and discards attribute values.
No external collector, production credentials or persistent volumes are used.

To diagnose a failure, check the first settlement probe, collector readiness,
worker sampling and OTLP export before inspecting the failing parent edge.
Reverting the CI overlay and verification step removes the drill without
changing production services or stored events. P15 still needs a deployed
collector and a staging verification of sampling, access and retention.

## Gateway shutdown (P12.03)

The production image runs `python -m gateway.server` as a single Uvicorn
process. The development Compose reload command bypasses this entry point.
Test deployment shutdown using the image command. Do not turn on reload.

| Time after SIGTERM | Expected behavior |
|---|---|
| Immediately | Stop admitting new HTTP work. Readiness and chat return 503 with a three-second retry hint. Liveness stays 200 while the listener is available. |
| About 3 seconds | Stop listening. Existing requests have another 12 seconds to finish. |
| About 15 seconds | Cancel remaining requests. Give their cleanup handlers up to two seconds to finish before closing shared clients. |
| During lifespan shutdown | Allow up to two seconds for Redis closure. Always attempt DynamoDB closure even if Redis fails. |

These are application timers. A blocked event loop, synchronous SDK work or
exporter flushing can extend process exit. The orchestrator must enforce its
own deadline. Each provider request owns its HTTP client. Cancellation can
leave an SSE response without a terminal frame. Never infer zero cost from
a missing frame or automatically replay an interrupted provider request.
Use the stored dispatch intent, attempt and reservation to [recover the
hold](adr/005-hold-recovery.md). Reconcile against provider evidence before
releasing funds. A hard kill cannot depend on lifespan cleanup.

For staging, start with a 30-second task stop timeout, a 160-second ALB
deregistration delay and a 160-second idle timeout. These are proposed
settings. Start target deregistration before terminating a task so normal
requests can use their 150-second application budget. Route readiness probes
to `/health/ready`. The three-second listener window helps late callers but
cannot guarantee that a load balancer observes an unhealthy probe. Keep a
second healthy task available. In P15 measure target removal, last admitted
request, first 503, final SSE frame, process exit and durable accounting
during scale-in. Adjust the timers from those observations.

The hosted `shutdown-probe` starts the production server with the synthetic
provider adapter in a child process. It sends SIGTERM after text arrives on
two separate streams. One receives final usage and must settle once. The
other must stay reserved with a recovery owner and no invented token count.
The check requires upstream and Redis lease cleanup, pool shutdown and
process exit within 25 seconds. Only the aggregate result is retained in
`shutdown.log`. The image smoke test separately checks idle container stop.
