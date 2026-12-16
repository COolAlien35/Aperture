# Aperture engineering progress

Updated 16 December 2026 for the codex/usage-consumer branch through code commit 9f0b2e0. This branch includes the Phase 2 and Phase 3 work. The [baseline](BASELINE.md) records the four original upstream branches and their relationship to main.

**184 local Python tests passed** with one Starlette TestClient deprecation warning. Run `make bootstrap` and `make test-unit` from the repository root with uv installed. The suite includes both root test files. Provider, Kafka and DynamoDB interactions in the new tests use mocks. All release gates G0–G11 remain open.

**Next priority** is Phase 3. A strict spending cap depends on a conservative price bound and a confirmed durable hold before every provider dispatch. The Phase 4 consumer can already record unknown charges as pending. Completing that record still requires a settlement event and reconciliation logic.

## Coverage by phase

| Phase and gates | Covered in the branch | Remaining work and evidence |
|---|---|---|
| 1 · Baseline and local setup · G0–G1 | Inventoried four branches, incorporated Team B tests, locked Python dependencies, added Make targets and validated Compose configuration without an env file. | Confirm ownership, measure coverage, align endpoint settings, replace legacy seed credentials, add mock mode and readiness checks, and run the clean-clone stack on the second machine. |
| 2 · Security and API · G2 | Validates supported text options and role permissions before reservation. Scopes governance requests to the authenticated team. Uses one-way key identifiers, consistent reads and operator issuance and revocation. | Migrate old keys, complete the admin and team-lead permission matrix, restrict CORS, enforce request size, rate and concurrency limits, and verify both providers through the SDK. |
| 3 · Financial correctness · G3 | Redis admission requires a configured limit and confirmation. The reconciliation helper retains the original UTC month. Usage records distinguish provider counts, estimates, unknown charges and measured zero. | Replace the fixed 50-token input estimate, example prices and float arithmetic. Add exact per-attempt prices, DynamoDB reservations, idempotent settlement, uncertain holds and recovery. Connect settlement to every provider path. Verify contention, crash and cross-month behavior. |
| 4 · Delivery and reporting · G4 | Adapted Team C's consumer. The transaction groups the replay marker, usage row and monthly update. Unpriced requests increment a pending counter. Kafka offsets advance after successful handling. | Add an outbox, relay, attempt and event IDs, pending-to-priced updates, legacy marker migration, poison-message handling and an independent audit. Exercise live replay and outages. |
| 5 · Routing and streaming · G1, G8 | Existing process-local breaker, fallback and SSE translation. Streaming receives 503 when only a nonstreaming fallback is available. Tests cover partial output and provider-reported zero tokens. | Share breaker state and probe leases, enforce retry deadlines, authorize and reserve each route, and exercise disconnects, malformed streams and backpressure across replicas. |
| 6 · Cache, dashboard and telemetry · G5, G8 | Governance, forecast and summary APIs exist. Team C's React dashboard and lockfile were located on team-c-integration. | Integrate the dashboard with authenticated data. Build tenant-isolated caching, measure precision and savings, and add traces, reporting lag, stream timing and alarms. |
| 7 · CI and containers · G7 | Inventory identified a workflow that masks pytest failures. The gateway build uses locked dependencies and a Docker ignore file. | Enforce failing checks, security scans and coverage, harden images and collect green CI evidence at one SHA. |
| 8 · AWS staging · G6–G7 | Deployment requirements recorded in the plan. | Obtain approved account, region and spending limit before provisioning. Build Terraform and OIDC deployment, verify private dependencies, HTTPS, multiple healthy tasks and rollback. |
| 9 · Benchmarks · G9 | Local regression counts are available. | Run mock workloads, contention and fault tests, collect latency and throughput distributions, and reconcile observed charges against the ledger. Performance and cache targets remain unmeasured. |
| 10 · Recovery and release · G10–G11 | Baseline, [API contract](API.md) and [key lifecycle](adr/001-virtual-key-lookup.md) are documented. | Exercise restore and replay, finish runbooks, verify attribution and costs, audit teardown, collect same-version evidence and obtain final sign-off before tagging. |

## Test history

| Code revision | Passing tests | Scope added |
|---|---:|---|
| e42f29c | 117 | Original main |
| 9b3fe02 | 147 | Team B governance cases |
| 5a84bf6 | 170 | Tenant access, key lifecycle and chat contract |
| 4ffa7f7 | 180 | Admission, month handling and usage reporting |
| 9f0b2e0 | 184 | Consumer transaction construction, simulated replay and offset failure |

## Separate-machine checks

The original image pull ended with a storage I/O error. Use a clean checkout on a Docker-capable machine and record the SHA, architecture, service versions and sanitized results.

1. Validate Compose, build images and check Redis, Kafka and DynamoDB Local readiness. The current Compose file still needs the consumer and controlled mock provider wired in.
2. Initialize the schema and topic, issue a disposable key and configure a tenant limit. Send mock streaming and nonstreaming requests. Confirm usage persistence and verify an over-budget request causes zero provider calls.
3. Replay a priced event and an unpriced event. Verify one usage row per event, one spend increment for the priced event and one pending increment for the unpriced event.
4. Interrupt the consumer between transaction success and offset commit. Restart it and compare rows, counters and offsets. Repeat with a failed transaction and verify redelivery.
5. After durable settlement lands, test concurrent admissions, month rollover, client disconnects and dependency outages. Retain the ledger audit and stop the disposable stack.
