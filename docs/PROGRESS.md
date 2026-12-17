# Aperture engineering progress

Updated 17 December 2026 for the codex/consumer-recovery branch. This branch includes the Phase 2 and Phase 3 work. The [baseline](BASELINE.md) records the four original upstream branches and their relationship to main.

For current phase status, use the [execution tracker](APERTURE_EXECUTION_TRACKER.md). The results below describe the historical baseline.

**276 local Python tests passed** with one Starlette TestClient deprecation warning. Run `make bootstrap` and `make test-unit` from the repository root with uv installed. The suite includes both root test files. The new ledger tests use Moto to emulate DynamoDB and mock Redis and provider calls. All release gates G0–G11 remain open.

**Next priority** is testing concurrent requests against a shared spending limit in the [hosted integration stack](INTEGRATION.md). [Ledger configuration and failure behavior](adr/003-durable-holds.md) describe the current assumptions.

## Coverage by phase

| Phase and gates | Covered in the branch | Remaining work and evidence |
|---|---|---|
| 1 · Baseline and local setup · G0–G1 | Inventoried four branches, incorporated Team B tests, locked Python dependencies, added Make targets and validated Compose configuration without an env file. | Confirm ownership, align deployment endpoints, replace legacy seeds and verify deployed readiness. The hosted integration job covers a fresh test stack. |
| 2 · Security and API · G2 | Validates supported text options and role permissions before reservation. Scopes governance requests to the authenticated team. Uses one-way key identifiers, consistent reads and operator issuance and revocation. | Migrate old keys, complete the admin and team-lead permission matrix, verify deployed CORS origins, enforce request size, rate and concurrency limits, and verify both providers through the SDK. |
| 3 · Financial correctness · G3 | Redis preflight, integer nano-USD pricing, conditional monthly DynamoDB holds and provider-count settlement with an atomic outbox write. The [recovery worker](adr/005-hold-recovery.md) retries saved counts and flags missing evidence. [Admin decisions](adr/006-admin-resolution.md) commit with the audit and outbox. | Validate provider price bounds, migrate budgets, verify operator resolution against real billing evidence, refresh Redis and exercise crashes and contention on real infrastructure. |
| 4 · Delivery and reporting · G4 | Adapted Team C's consumer. The transaction groups the replay marker, usage row and monthly update. Unpriced requests increment a pending counter. Kafka offsets advance after successful handling. A leased relay retries pending settlements. The [hosted test](INTEGRATION.md) verified Kafka publication, crash recovery, priced and unpriced replay and the ledger audit with DynamoDB Local. | Support multiple attempts, pending-to-priced updates, legacy marker migration and poison-message handling. |
| 5 · Routing and streaming · G1, G8 | [Redis breakers](adr/007-shared-breakers.md) scope routing by provider and model. Two local Redis clients competed for a single recovery lease. Streaming receives 503 when only a nonstreaming fallback is available. Tests cover partial output, provider-reported zero tokens and [bounded connection retries](adr/008-provider-deadlines.md) and [response limits and stalled sends](adr/009-bounded-provider-io.md). | Verify multi-process failover, proxy buffering and deadlines under live faults. |
| 6 · Cache, dashboard and telemetry · G5, G8 | An [opt-in exact cache](adr/010-exact-cache.md) scopes reuse to the tenant, key and role. Governance, forecast and summary APIs exist. The [React dashboard](../dashboard/README.md) reads tenant balances and paginated usage. [Operational metrics](adr/013-operational-metrics.md) cover chat status, cache results, SSE outcomes and timing, dependency probes and per-row reporting lag. [Provider and pipeline metrics](adr/014-pipeline-metrics.md) cover retries, HTTP outcomes, latency, pending outbox age, held reservations and Kafka offset lag. [Settlement tracing](adr/015-settlement-tracing.md) adds JSON operation logs, durable trace context and OTLP/HTTP export verified against a local receiver. Nine [alerts and incident runbooks](ALERTS.md) cover gateway errors, streaming latency, scrape failures, stale snapshots, overdue holds, relay delays and consumer offsets. Three [Grafana dashboards](GRAFANA.md) cover gateway, provider and billing pipeline health. Five React dashboard tests, lint and the production build passed. | Verify [key controls](adr/011-key-administration.md) and [per-key spending limits](adr/012-key-budgets.md) in live browser sessions. Expand the [glossary evaluation](CACHE_EVALUATION.md) with human-reviewed data and measure net savings, and verify traces and metrics with live Kafka and a deployed collector, verify Grafana rendering, add infrastructure and cost dashboards and alarms, and test notification delivery. |
| 7 · CI and containers · G7 | [CI](CI.md) now propagates failures across separate Python, React and monitoring jobs. Local coverage reached 86.30% overall and 90.56% in the billing and access subset. An intentional pytest failure stopped the CI target. Mypy checks all four Python service trees and strict TypeScript checks the React source. [Security checks](SECURITY_SCANS.md) scan Git history and both Python locks plus the dashboard lock. Four npm findings were fixed. CodeQL jobs cover Python and JavaScript/TypeScript. CycloneDX reports cover all three dependency locks. The [runtime image](SECURITY_SCANS.md#runtime-image) uses a pinned base, a non-root user and an allowlisted build context. GitHub runs restricted startup, shutdown, image inventory and vulnerability checks. | Verify required status checks, verify release image digests and provenance, run live fault tests and collect same-revision release evidence. |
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
| Durable reservations branch | 188 | Moto ledger transactions and gateway dispatch ordering |
| Settlement relay branch | 190 | Simulated publication failure and replay after lease loss |
| Hold recovery branch | 193 | Interrupted settlement, late evidence and lost acknowledgement |
| Audited resolution branch | 196 | Tenant and role restrictions, duplicate decisions and conflicting evidence |
| Ledger audit branch | 197 | Clean projection, pending work, missing rows, duplicates, limit and balance drift |
| Shared breakers branch | 199 | Local Redis contention, expired probe fencing and admission outage |
| Provider deadlines branch | 208 | Connect retry limits, uncertain dispatch, interrupted streams and deadlines |
| Bounded provider I/O branch | 216 | Response limits, stalled ASGI sends and provider cleanup |
| Exact cache branch | 218 | Local Redis isolation, zero-charge audit, rate limit and stale writer fencing |
| Semantic glossary branch | 220 | Eligibility, compatible namespaces and three-threshold Redis evaluation |
| Tenant dashboard branch | 225 | Dashboard access, tenant query scope, pagination, outages and CORS |
| Dashboard keys branch | 227 | Authenticated issuance, role changes, revocation, audit and tenant isolation |
| Key budgets branch | 229 | Per-key contention, UTC rollover, cap changes and prior charges |
| Operational metrics branch | 238 | Probe failures and cancellation, scrape authentication, first text, disconnects and reporting delay |
| Pipeline metrics branch | 244 | Provider retries and throttling, paginated ledger monitoring, offset reset handling and failed snapshots |
| Settlement tracing branch | 247 | Recovered trace continuity, consumer commit, sampling and redaction |
| Alert runbooks branch | 248 | Runbook links and fixture coverage. Promtool 3.5.0 also passed eight scenarios via `make test-alerts`. |
| Grafana dashboards branch | 252 | Dashboard layout, data sources and gateway metric names. Promtool passed 66 query checks via `make test-dashboards`. |
| CI enforcement branch | 252 | No skips, JUnit and branch coverage reports, coverage floors, Ruff, frontend lint, five Node tests, build and actionlint. |
| Static types branch | 252 | Mypy checked 44 service files. Strict TypeScript, lint, five frontend tests and the production build passed. |
| CodeQL and SBOM branch | 261 | Sanitized gateway errors, SARIF thresholds, missing reports and lockfile parity. Validated 54 runtime, 72 test and 114 dashboard package versions. |
| Image hardening branch | 268 | Seven image policy tests. Runtime lock reduced from 54 to 47 entries. Docker checks run only on hosted infrastructure. |
| Hosted integration branch | 271 | Network isolation, mock provider responses and sanitized diagnostics. [Hosted run](https://github.com/COolAlien35/Aperture/actions/runs/49900709442) verified both request modes, rejection, committed replay and balances. |
| Consumer recovery branch | 276 | Recovery audit tests cover duplicate charges, token and pending counts and unpriced usage. |

## Hosted checks and remaining work

GitHub Actions runs Docker on a separate machine. [Run 49900709442](https://github.com/COolAlien35/Aperture/actions/runs/49900709442) at `aa453ad` started the isolated stack, created the table and topic, exercised JSON and SSE, verified rejection before provider dispatch and replayed a priced event. Two attempts settled for 82 nano-USD total with no reserved balance, pending work or audit discrepancies. Compose cleanup passed. The provider was synthetic.

[Run 49901989732](https://github.com/COolAlien35/Aperture/actions/runs/49901989732) at `54a6706` verified that a rejected transaction left no writes or committed offset. A controlled consumer exit after the successful retry left one charge and no committed offset. Restarting the worker committed offset 1 without charging again. After an unpriced event and its replay, the separate recovery group reached offset 3 with two usage rows, 26 tokens, one pending item and 41 nano-USD charged. During a Redis outage, liveness returned 200 while readiness and chat returned 503. No hold or provider call occurred. The test recreated the gateway after restoring Redis.

Remaining hosted scenarios include concurrent admissions, month rollover, client disconnects, Kafka and DynamoDB outages and automatic recovery after Redis restarts. Retain ledger audits and teardown evidence for each run.
