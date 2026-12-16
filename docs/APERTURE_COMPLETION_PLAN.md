# Aperture — End-to-End Engineering Completion Plan

**Repository:** https://github.com/COolAlien35/Aperture
**Prepared:** 15 December 2026
**Goal:** Turn the existing hackathon gateway into a reproducible, tested, AWS-deployed distributed LLM gateway with credible performance and financial-accounting guarantees.
**Audience:** Pulkit and the Aperture team, including an implementation agent working in the repository.
**Status:** Engineering specification, not a report of completed work. Every checkbox starts unchecked. Do not declare success or invent benchmark measurements.

---

## 0. Execution rules and definition of done

- [ ] Start from the actual current checkout, run `git status --short`, `git rev-parse HEAD`, and inventory the existing code, workflows and tests. Record the baseline SHA in `docs/BASELINE.md`.
- [ ] Preserve working features and API contracts. Make small reviewable changes; do not rewrite the whole application just to introduce infrastructure.
- [ ] Work on feature branches and use pull requests. Agree on component ownership with the other contributors. Record Pulkit's actual implementation and review contributions.
- [ ] Every bug fix requires a regression test. Every architectural change requires a short ADR (architecture decision record) explaining alternatives, failure behavior and tradeoffs.
- [ ] Run local tests before provisioning paid services. Never use actual provider API calls in automated high-volume benchmarks. Use synthetic data and a controlled mock provider.
- [ ] Do not turn security or accounting checks off to reach a throughput target. Report unsuccessful targets, errors and limitations as well as successful results.
- [ ] Do not deploy or create billable resources without an approved account, region and spending limit. AWS Budgets alerts do not provide an instantaneous hard cap.
- [ ] No long-lived AWS credentials, provider tokens, customer prompts, real user data or raw virtual keys in Git, screenshots, logs or benchmark artifacts.

**P0 = mandatory correctness/security. P1 = mandatory for the planned AWS-backed v1 release. P2 = valuable improvement after the mandatory gates, not an excuse to defer P0/P1.** A P2 feature becomes mandatory if claimed in the release or resume. The semantic cache and its evaluation are P1 for the intended resume.

The project is finished when the P0/P1 checklist and release gates in section 17 pass, reproducible evidence is committed or linked, actual AWS deployment has been smoke-tested, and the environment can be safely torn down. The performance targets in section 13 are stretch goals, not permission to falsify results.

## 1. Baseline findings and scope

The public main branch was inspected on the preparation date. It contains a Python FastAPI gateway, a usage consumer, React dashboard, scripts, tests, a Dockerfile, Docker Compose and a workflows directory. The README describes Redis budget checks, Kafka usage streaming, DynamoDB Local and model translation/failover. Existing code and docs, not the resume, determine what is already implemented.

| Finding from inspected public code/docs | Required correction | Priority |
|---|---|---|
| `gateway/middleware/auth.py` catches broad exceptions around model authorization, potentially swallowing its own 403. | Explicit parsing and authorization, propagate denials, add negative tests. | P0 |
| Authentication references a table name that differs from the documented single-table schema. | Verify actual schema and unify configuration and access patterns. | P0 |
| `gateway/main.py` reserves before validating the request schema and translating the model. | Validate/authenticate/authorize before reservation; guarantee cleanup for every subsequent exit. | P0 |
| Startup hardcodes local DynamoDB endpoint, region and dummy credentials. | Explicit local vs AWS configuration; use task IAM roles in AWS. | P0 |
| `gateway/middleware/budget.py` uses a fixed prompt-token estimate, default $50 limit and per-process fail-open logic. | Provider-specific conservative pricing, actual configured budgets, fail closed, durable reservation authority. | P0 |
| `gateway/events/producer.py` permits lost events by design. | Durable outbox, acknowledged delivery, retry and reconciliation. | P0 |
| README describes a separate replay marker before updating spend. | Verify consumer code and make accounting effects and deduplication atomic. | P0 |
| Circuit breaker lives in a gateway process. | Shared state across replicas and bounded probes. | P1 |
| Streaming code estimates partial usage with a tokenizer or character approximation. | Separate authoritative, estimated and unknown usage; preserve conservative holds for uncertain outcomes. | P0 |
| Main exposes permissive CORS and measures response creation rather than full SSE duration. | Explicit origins; separate TTFT, gateway processing and full stream latency. | P0/P1 |
| README advertises semantic caching; implementation completeness has not been established. | Inspect, implement or finish, isolate by tenant, measure quality and cost. | P1 |
| Current AWS deployment, CI status, full consumer and dashboard implementation and benchmark results not independently verified. | Inventory and test actual checkout, extend existing workflows rather than duplicate them. | P1 |

**Scope:** OpenAI-compatible text chat completions (streaming/non-streaming), at least two supported upstream providers (OpenAI and Anthropic), tenant API keys and roles, enforceable monthly spending limits, durable per-attempt accounting, provider routing, cache, dashboard, observable AWS deployment. Gemini, embeddings API, multimodal input, tool calls, structured output and multi-region replication are not mandatory; explicitly reject/document unsupported features. Add them only with contract tests and valid cost bounds. Do not claim full OpenAI compatibility beyond tested endpoints.

## 2. Target architecture and core guarantees

### 2.1 Architecture

```mermaid
flowchart LR
    C[Client or dashboard] --> ALB[HTTPS Application Load Balancer]
    ALB --> G[FastAPI ECS Fargate gateway replicas]
    G --> R[ElastiCache Redis or Valkey]
    G --> D[(DynamoDB authoritative ledger and outbox)]
    G --> P[OpenAI / Anthropic / mock providers]
    O[Outbox relay ECS worker] --> D
    O --> K[Amazon MSK Kafka]
    K --> W[Usage consumer ECS worker]
    W --> D
    J[Reconciliation worker] --> D
    J --> R
    G --> T[OpenTelemetry / CloudWatch]
    O --> T
    W --> T
    J --> T
    C --> UI[Dashboard / protected governance API]
    UI --> G
```

Use one AWS region. Gateway replicas are stateless; use shared durable state rather than sticky sessions. Separate gateway, relay, consumer and reconciliation processes even if built from the same image. Keep the dashboard read model distinct from authoritative budget state.

**Recommended design choice:** Redis is the low-latency admission/pre-reservation and rate-limiting layer. DynamoDB is the durable, authoritative reservation and charge ledger. Kafka distributes durable usage events to reporting consumers. Redis alone cannot safely guarantee a strict cap across lost writes/failover. If a different design is selected, document and test equivalent durability and consistency before claiming strict spending enforcement. Do not build two independent budget authorities.

### 2.2 Invariants (must hold under tested faults)

1. Every provider dispatch has an authenticated, authorized request and a durable reservation sized to a conservative maximum possible cost of that provider attempt.
2. For each tenant, UTC month and currency: `settled_spend + outstanding_reserved <= configured_limit`, subject to clearly documented pricing/provider assumptions. Budget reductions below current commitments must be rejected or freeze new dispatches until resolved.
3. Each provider attempt is accounted for at most once. A logical request can incur multiple charges only if separately authorized and reserved attempts actually occur.
4. An uncertain provider outcome is never silently treated as free. Maintain an outstanding conservative hold until reliable reconciliation or explicit audited administrative resolution.
5. A settled usage record and durable outbox entry are committed together. Replaying events does not add duplicate reporting records or totals. No claim of exactly-once external inference: provider side effects cannot be made transactional with the gateway.
6. No cross-tenant cache hits, keys, usage, audit data or admin actions. Never authorize a failover model that the caller could not request directly.
7. Every admitted request reaches a terminal state or a durable, visible pending-reconciliation state. Every unreconciled item has a reason, age, attempt history and owner.
8. Returning an SSE success does not imply that asynchronous reporting has completed. Define a bounded reporting lag objective and expose it.

### 2.3 Request lifecycle

```text
received -> authenticated -> validated/authorized -> cache lookup
    -> cache hit (audit + configured cache charge policy) -> complete
    -> miss -> Redis pre-reservation -> durable reservation
    -> attempt dispatched -> completed / partial / definite rejection / uncertain
    -> settle or retain hold (durable) + outbox
    -> relay publishes -> consumer transaction -> reporting visible
```

Use distinct `request_id` (logical request), `attempt_id` (billable attempt), and `event_id` (immutable event/version). An optional tenant-scoped `Idempotency-Key` maps to request payload digest; replay must never accidentally dispatch another provider call. Same key with a different digest returns conflict. Define retention and streaming retry semantics; if prior stream cannot be replayed, return explicit status rather than synthesizing it.

## 3. Phase A — Baseline and developer environment (P0)

### A1. Reproducible setup

- [ ] Pin a supported Python version, Python dependencies and Node package manager lockfile. Use the actual supported versions from the repo and record them. Pin base images by digest for releases; automate update reviews.
- [ ] Add `.env.example` with safe values, typed settings and documented validation. Ignore real `.env` files. Provide separate `local`, `test`, `aws-staging` modes and explicit provider `mock` mode. AWS mode must reject dummy credentials, localhost endpoints, default secrets and public debug settings.
- [ ] Keep Docker Compose services for gateway, Redis, Kafka KRaft, DynamoDB Local, consumer, relay, reconciliation worker, mock provider and dashboard as appropriate. Add named volumes for durability tests, health checks, initialization jobs and dependency readiness. Bind sensitive development ports to loopback. Verify ARM64 and Linux target architectures as needed.
- [ ] Implement idempotent local schema/topic setup, deterministic seed data, key creation CLI and cleanup command. Never seed public default credentials in AWS.
- [ ] Use non-root containers, multi-stage builds, small runtime images, `.dockerignore`, explicit entrypoints and graceful SIGTERM handling. Do not embed secrets in layers.
- [ ] Expose `GET /health/live` for process liveness and `GET /health/ready` for dispatch readiness. Separate an internal dependency status endpoint. Do not expose secret values or provider credentials.
- [ ] Add `Makefile` or equivalent documented scripts (proposed contract below). These commands are deliverables to implement, not commands assumed to already exist.

```bash
# Existing baseline: confirm these against the checkout.
git status --short
git rev-parse HEAD
docker compose config --quiet
docker compose up -d --build
python scripts/init_dynamodb.py
python -m pytest tests/ -v
# Inventory and run root test_gateway.py and test_reconciliation.py if they are pytest suites.
docker compose logs --tail=100

# Proposed uniform commands after implementation:
make bootstrap
make up
make seed
make lint
make test-unit
make test-integration
make test-e2e
make test-faults
make benchmark-local
make evidence
make down
```

- [ ] Save baseline test collection/counts and failures, code coverage, provider feature matrix and a small mock-only baseline benchmark. Record any pre-existing defects; do not silently delete failing tests.

**Exit:** A new contributor can run the local mock-mode stack from a clean clone without real cloud/provider credentials and reproduce a successful request plus persisted usage.

## 4. Phase B — Request pipeline, security and provider routing (P0/P1)

### B1. Authentication and authorization (P0)

- [ ] Fix the broad exception handler in `gateway/middleware/auth.py`. Explicitly separate JSON parsing errors from authorization failures. Validate Pydantic schema, model alias, requested options, input/output bounds and role before paid work. Reject invalid payloads before reservation.
- [ ] Remove conflicting hardcoded table names. Use configured table and typed metadata. Scope all keys and queries by authenticated tenant, not caller-provided team IDs. Use consistent reads when strong security guarantees require them.
- [ ] Generate high-entropy virtual keys, show plaintext only on creation, store only a safe lookup identifier and keyed hash (HMAC with protected server-side pepper, or equivalent documented scheme). Never put raw keys in DynamoDB partition keys, Redis keys or log fields. Rotate pepper using versioned verification/migration strategy.
- [ ] Enforce role matrix for developer, team lead and admin, including budget changes, key issuance/revocation, usage reads and allowed provider models. Test every role against another tenant. Require explicit admin privileges for governance endpoints.
- [ ] Make revocation propagation explicit: invalidate shared Redis metadata on revocation; enforce durable key status before provider admission where immediate revocation is claimed. During dependency failures, deny paid calls rather than rely on stale positive auth.
- [ ] Add Redis atomic rate limit per tenant/key, concurrency admission limits, request size limits, timeouts and bounded queues. Return useful 401/403/402/429/503 errors with OpenAI-style error payloads. Never leak internal traces.
- [ ] Restrict CORS to dashboard origins; never combine wildcard origins with credentialed browser sessions. Validate trusted proxy headers, CSRF if using cookie sessions, and avoid exposing long-lived provider tokens to the browser.
- [ ] Restrict outbound provider URLs to configuration, do not accept arbitrary upstream endpoints from clients, validate redirects, and require HTTPS in AWS. Redact secrets and prompts by default.

### B2. Provider adapters and SSE (P0/P1)

- [ ] Extract a provider adapter interface (suggested `prepare`, `estimate_bound`, `stream`, `complete`, `parse_usage`, `map_error`). Reuse async HTTP clients and connection pools via lifespan; do not make blocking SDK calls on the event loop (bounded thread pool or async clients).
- [ ] Maintain a tested capability registry and dated model price catalog. Map aliases to actual provider models explicitly. Add only models that have compatible features and documented pricing. Unsupported options return clear 400 errors.
- [ ] Validate translation for system/user/assistant messages, max token settings, response fields, finish reasons, error mapping and usage fields. Never silently discard important options. Test both streaming and non-streaming via OpenAI SDK against mock adapters.
- [ ] Preserve SSE ordering, completion markers and backpressure; handle split/malformed chunks, idle connections, cancellation, disconnect and provider failure. Do not buffer unbounded output; enforce maximum response size and request deadline.
- [ ] Do not fail over automatically once any stream output has reached the client. Return a documented partial/error outcome and reconcile the original attempt. Do not replay uncertain billable attempts unless explicitly permitted and a separate reservation is made.
- [ ] Use provider-specific retry classification: retry only eligible transient failures with capped exponential backoff and jitter, respect Retry-After and total deadline, avoid retry storms. 400/401/403 and invalid model errors are not generic failover triggers. Unknown provider outcome is separately tracked.
- [ ] Move breaker state to Redis with atomic transitions, provider/model scope, failure window, cooldown and lease/fencing for half-open probes. Ensure one probe across replicas, prevent stale probes from closing a newer breaker, and define fail-closed behavior if shared breaker storage is unavailable. Expose state via metrics.
- [ ] Test fallback eligibility and price change before dispatch, including roles allowed for primary but not fallback. Track attempt provider, model, retry reason and charged amount distinctly.

**Exit:** Every supported request has deterministic validation, permitted routing, bounded resource use, correct stream lifecycle and no silent authorization bypass.

## 5. Phase C — Financial correctness and durable budget enforcement (P0)

### C1. Monetary representation and cost bounds

- [ ] Use integer fixed-point monetary units (e.g. nano-USD if adequate for price catalog) or exact Decimal end to end. Document unit, rounding rule and upper bounds. If using Redis Lua numeric arithmetic, prove all intermediate integers remain exactly representable (within the safe integer range), or implement safe alternative. Never mix float and Decimal in accounting.
- [ ] Use provider-specific token counting when available; count complete formatted payload, system messages and overhead. Require explicit maximum output tokens and include reasoning/cached/input/other charge dimensions if supported. If a reliable conservative bound is unavailable, reject the request in strict-budget mode or clearly distinguish best-effort mode.
- [ ] Round reservation bounds up, version prices and persist pricing/model version with each attempt. Do not bill cache hits as provider calls. Make actual cost from authoritative usage distinct from estimated cost and unknown outcome. Use UTC month anchored at reservation for settlement, including cross-month streams.
- [ ] Load team/key limits from durable configuration. Define budget precedence (team aggregate plus optional key limits), currency, month boundaries, limit change behavior and default policy. Remove the implicit `$50` fallback in AWS; missing policy denies dispatch.

### C2. Durable reservation protocol

- [ ] Extend existing Redis Lua reservation to use request/attempt ID, tenant/month key, integer amount, explicit state and idempotent release/settlement. If cluster mode, use hash tags so a script's keys share a slot; handle NOSCRIPT and reconnects. Use separate eviction-safe budget storage or enforce a noeviction policy for financial state. Rate/cache eviction must not erase financial authority.
- [ ] Treat Redis approval only as provisional. Perform a DynamoDB conditional transaction to increase authoritative outstanding reservation and create the immutable attempt/reservation record before provider dispatch. Condition checks enforce configured available limit and no duplicate attempt. If transaction outcome is ambiguous, consistently read reservation record before deciding; do not dispatch until durable confirmation.
- [ ] Update Redis mirror idempotently after durable reservation/settlement; compensate failed provisional holds and rebuild Redis from durable records after failover. Stale mirror may deny service conservatively but must never approve an over-limit dispatch without DynamoDB approval. Never allow paid dispatch solely because Redis or DynamoDB failed.
- [ ] Persist dispatch intent before external call. Use attempt state/version conditional transitions. If gateway crashes after intent and before known response, retain hold for reconciliation. Do not release a reservation based solely on age or connection failure.
- [ ] Settle with a transaction: conditional attempt state update, atomic decrement of outstanding reservation, increment of authoritative settled spend, and creation of durable usage/outbox data. For definitive no-charge failures release reservation; for partial known usage settle supported amount; for uncertain outcomes retain conservative hold. If actual cost exceeds reserved upper bound, record actual obligation, freeze new dispatches, raise alert and investigate; never conceal overspend.
- [ ] Protect all state transitions from retries and concurrent stale writers. Use idempotency records, version checks and transaction retry with jitter. Do not rely on DynamoDB TTL for exact expiry or strict dedupe. Preserve durable unique attempt records for the replay horizon (or indefinitely for the demo ledger), and restrict replay after archive expiry.
- [ ] Implement scheduled reconciliation: inspect stale holds, missing outbox events, provider usage where supported, discrepancies between ledger and reporting, Redis mirror drift. Use explicit audit trail for manual corrections; no silent counter rewrites.

### C3. DynamoDB data model and hot keys

Keep existing single-table design where practical. Proposed entities to adapt, not a migration to blindly apply:

| Entity | Key shape (illustrative) | Function |
|---|---|---|
| Key metadata | `KEY#<safe_id>` / `METADATA` | Tenant, role, key status/hash/version |
| Budget | `TEAM#<id>` / `BUDGET#<YYYY-MM>` | Limit, settled, outstanding, version |
| Attempt | `ATTEMPT#<uuid>` / `STATE` | Reservation, dispatch, usage, provider outcome |
| Outbox | `OUTBOX#<bucket>` / `<event_id>` | Pending durable event, delivery lease, retry metadata |
| Usage | `KEY#<safe_id>` / `USAGE#<timestamp>#<attempt_id>` | Uniquely keyed usage history |
| Projection marker | `PROCESSED#<event_id>` / `MARKER` | Idempotency of reporting transaction |
| Reporting aggregate | `TEAM#<id>` / `SPEND#<month>#<shard>` | Dashboard totals, not admission authority |

- [ ] Use base-table conditional operations for strict consistency, not eventually consistent GSI reads. Include unique ID in time series SK to prevent collisions. Add pending-outbox lookup index and bounded pagination; avoid full-table scans on hot path.
- [ ] Verify schema initialization, backwards compatibility, migrations, key hashing and backup/restore. Separate local seed from staging/prod provisioning. Set billing mode, retention, encryption, PITR where supported and deletion protection policy.
- [ ] Measure transaction conflicts/throttling, especially one heavily loaded tenant. Distributed-tenant 2,000 RPS does not imply single-tenant 2,000 RPS. Do not shard authoritative budget without a safe escrow/partitioned quota protocol; conservative per-shard quotas are a possible later ADR. Reporting aggregation can be sharded independently.

**Exit:** Concurrency tests, process-kill tests, cache-loss tests and ambiguous-outcome tests preserve the invariants. Any provider without a defensible maximum charge is excluded from strict-cap claims.

## 6. Phase D — Kafka, outbox, consumer and recovery (P0)

- [ ] Replace `gateway/events/producer.py` fire-and-forget design. Gateway writes durable outbox with financial transition. A separate relay claims pending events with expiring lease and fencing token, publishes with broker acknowledgements and retries, then marks delivered after ack. Crash between publish and mark can duplicate delivery and is expected.
- [ ] Use versioned event schema (Pydantic), immutable event ID, tenant ID, request/attempt IDs, timestamps, precise amount, currency, outcome, pricing version, trace context and schema version. No raw prompts or API keys. Document event compatibility and reject unknown major versions safely.
- [ ] Configure Kafka producer idempotence where supported, `acks=all`, bounded retries/backpressure, batching/linger measured rather than guessed, TLS and IAM authentication in AWS. Broker replication/minimum ISR depend on deployment; record actual durability configuration. Producer idempotence does not replace consumer deduplication.
- [ ] Define usage and dead-letter topics (e.g. `aperture.usage.v1`, `aperture.usage.dlq.v1`), partitions, retention and keys. Key by attempt ID or tenant ID according to ordering requirements; if keying by tenant, measure skew. Do not assume global ordering across partitions. Set retention to cover planned replay and outage horizon.
- [ ] Consumer uses manual offset commits after durable processing. Atomically write dedupe marker, per-attempt usage log and dashboard aggregate using `TransactWriteItems`. A duplicate marker only counts as successful duplicate if the prior transaction actually committed. No marker-first separate transaction. Treat transient conflicts as retryable, not duplicates. Do not add costs a second time to authoritative budget ledger.
- [ ] Handle partition rebalance, duplicate and out-of-order messages, schema errors, broker unavailability, DynamoDB throttling and crash before/after DB commit. Preserve contiguous processed offsets per partition. Avoid committing past failed records unless safely quarantined with durable evidence and replay procedure.
- [ ] Poison messages go to DLQ only after durable capture of error metadata, bounded retries and successful quarantine acknowledgement. Alert, provide authenticated/operator replay tooling and maintain same event ID. Financial source of truth remains available even if reporting lags.
- [ ] Enforce maximum outbox backlog/age and storage budget. If durable writes unavailable, reject paid work. If only Kafka unavailable, allow bounded admission while durable outbox works, then apply backpressure. Recover outstanding events on restart. Monitor lag and reconciliation age.
- [ ] Implement end-of-run independent invariant checker: compare authoritative ledger, outbox events and projection records by attempt ID; verify aggregate amounts and uniqueness after draining. Produce machine-readable discrepancies, exit nonzero if any unexplained difference.

**Exit:** Stop Kafka/consumer, restart them, replay duplicates and kill processes at each failure boundary. Every durable event is delivered or visibly pending/quarantined, and no reporting total is counted twice.

## 7. Phase E — Semantic caching and dashboard (P1)

### E1. Cache correctness

- [ ] Implement exact normalized request cache first, with canonical serialization and tenant namespace. Include model/provider or approved equivalence group, system prompt, messages, parameters, tool/schema version and policy version in key or namespace. Authenticate, authorize and rate-limit cache hits too.
- [ ] Implement semantic cache with a fixed embedding model and versioned vector store (e.g. Redis/Valkey deployment with verified vector-search support, or a separate bounded index service; do not assume every ElastiCache engine/version supports vector search). Validate engine compatibility, persistence and cost. Use an exact similarity baseline for a small corpus.
- [ ] Filter by tenant and compatible request attributes before similarity selection. Apply configurable threshold and TTL, max size, safe eligibility rules and explicit opt-out. Disable semantic reuse for private/sensitive prompts, time-sensitive answers, tools, user-specific context and unsupported response options unless separately proven safe.
- [ ] Add single-flight or bounded stampede control for identical in-flight requests. Handle lock expiry/fencing, owner crash, cache invalidation and eviction. Fail safely to uncached path when cache unavailable without bypassing budget authority.
- [ ] Record cache hit/miss, exact/semantic type, score, avoided provider call, embedding cost and latency. Audit cache hits without misrepresenting actual provider charges.
- [ ] Create a versioned test dataset: exact repeats, paraphrases with equivalent meaning, hard negatives (negation, numbers, entity changes), multi-tenant duplicates and sensitive exclusions. Split tuning and evaluation. Sweep thresholds and report precision/false-hit rate, eligible coverage, hit rate, provider call reduction and net cost including embedding. Human-label equivalence for a representative sample; do not count synthetic hit rate as production cost savings.

### E2. Dashboard and governance

- [ ] Inspect existing React dashboard and finish functional integration with protected APIs. Show budgets, reserved/settled/available funds, model usage, per-request outcomes, reporting freshness and time window. Paginate and filter queries; never scan every log for every render.
- [ ] Support key creation, one-time secret display, revoke, role/limit edits with confirmation and audit trail. Prevent cross-tenant access in backend regardless of UI filters.
- [ ] Add clear cache savings estimate vs actual spend labels, error/loading/empty states, mobile/basic accessibility, no provider secrets or prompts in browser logs, and dashboard component tests plus end-to-end role scenarios.
- [ ] Document known eventual consistency of reporting. Provide a demo tenant with synthetic data, not real credentials. Host via S3 + CloudFront (private origin and OAC) or a separate ECS static frontend; choose one and document exact deployment. Use protected API origin, TLS and explicit CORS.

## 8. Phase F — Observability, security operations and resilience (P1)

- [ ] Instrument gateway, provider adapters, Redis, DynamoDB, relay and consumer with OpenTelemetry spans and propagation across Kafka headers. Use an ADOT/OTel collector or supported export to CloudWatch/X-Ray; choose one path, verify actual trace arrival. Sampling is configurable and documented. No prompts, raw keys, full request bodies or high-cardinality tenant/request IDs in metric dimensions.
- [ ] Structured JSON logs with request/attempt/event IDs, outcome, component, duration and sanitized reason. Set retention, encryption and access control. Use request IDs in logs/traces rather than labels.
- [ ] Metrics: request rate, status, active streams, p50/p95/p99 processing overhead, TTFT, full-stream duration, provider latency/error/429, breaker state, retry count, budget rejects, reservation and reconciliation failures, unresolved holds, outbox age/backlog, consumer lag/DLQ, Redis memory/evictions, Dynamo throttling/conflicts, cache stats, CPU/memory/network and ECS desired/running tasks.
- [ ] Dashboards: gateway health and latency, provider health, budget/accounting correctness, async pipeline, cache, infrastructure and costs. Provide checked-in dashboard definitions and an example redacted screenshot from real staging.
- [ ] Alarms with documented thresholds and runbooks: unexpected 5xx, p95 breach, no healthy targets, task restart loop, Redis failures, Dynamo throttling, ledger mismatch, oldest outbox age, consumer lag, DLQ nonzero, old reservations and cost. Test at least one alarm end to end using deliberate safe fault in staging.
- [ ] Set request deadlines, connection pool bounds, memory budgets, worker concurrency, backpressure, graceful shutdown and ALB deregistration. On SIGTERM stop readiness/admission, drain existing streams within timeout, persist unresolved states and close clients. Do not rely on shutdown hooks for durability.
- [ ] Add threat model (`docs/SECURITY.md`): tenant isolation, stolen virtual keys, secret leakage, abuse/DoS, injection/untrusted prompt content, SSRF, dependency vulnerabilities, replay and spend abuse. Include incident response and key rotation procedure.
- [ ] Scan dependencies/images, generate SBOM, enforce secret scanning, patch policy and vulnerability exceptions with expiry. Add `SECURITY.md` reporting contact and clear license attribution. Verify all cloud storage and topics private/encrypted as configured.

## 9. Phase G — AWS infrastructure and deployment (P1)

### G1. Account, cost and topology decisions

- [ ] Use a dedicated sandbox account or isolated environment, MFA for administrator, short-lived credentials for humans, and no root access keys. Choose a single region where all required services and instance families are available; `ap-south-1` is a candidate for an India-based team, not a requirement.
- [ ] Run AWS Pricing Calculator for ECS task hours, ALB capacity units, MSK brokers or serverless capacity, ElastiCache, DynamoDB transactional reads/writes, NAT gateways and data processing, CloudWatch logs/custom metrics/traces, S3, CloudFront and data transfer. Price both a short benchmark session and an accidentally left-running month. Check account quotas before provisioning. Do not assume free tier covers these services.
- [ ] Set billing alerts and an AWS Budget before provisioning, tag all resources `Project=Aperture`, `Environment=staging`, `Owner`, `ExpiryDate`. Assign a person responsible for teardown. Do not leave MSK, NAT or ALB running unnecessarily. An alert is not an instant spending stop; use quotas, scheduled cleanup and manual limits as additional controls.
- [ ] Use managed MSK and ElastiCache for the final architecture if budget allows. A cheaper short-lived demonstration may run Kafka/Redis on a private EC2 host with encrypted EBS, but explicitly call these self-managed, document the single failure domain, and do not claim managed-service deployment or high availability. Do not deploy stateful Kafka as ephemeral Fargate containers. Use real DynamoDB for cloud validation.
- [ ] Use two availability zones for the managed staging setup. This is regional redundancy, not multi-region disaster recovery. Choose initially small gateway tasks (e.g. 1 vCPU/2 GiB as a trial configuration), 2 replicas, independently scaled consumer/relay, and experiment with sizing. Record actual configuration.

### G2. Infrastructure as code

- [ ] Create `infra/terraform/` with modules or clear files for network, IAM, ECR, compute, load balancer, Redis, Kafka, DynamoDB, secrets, observability, DNS and frontend. Prefer simple Terraform over unnecessary Kubernetes. Pin Terraform and AWS provider versions and commit `.terraform.lock.hcl`.
- [ ] Bootstrap remote state separately: encrypted private S3 bucket, versioning, tightly scoped access, state locking supported by the selected Terraform version. Treat state and plan files as sensitive. Do not commit them. Explicitly document bootstrap, import, migration, and destroy behavior.
- [ ] Make environment configuration explicit: region, environment, tags, VPC CIDR, instance sizes, number of AZs, task min/max, domain, retention, TLS, and budget. No secrets in `.tfvars` or Terraform state; create secret containers/references and populate values separately with authorized tooling.
- [ ] Use `terraform fmt -check -recursive`, `terraform validate`, policy/security scanning, plan review and an approved apply workflow. Document what is created and which resources are expensive. Protect persistent data in non-ephemeral environments; provide a separately approved sandbox teardown.

### G3. Network and HTTPS

- [ ] Create VPC with public subnets in two AZs for internet-facing ALB and private subnets for ECS tasks, Redis, Kafka and private dependencies. No public IPs on gateway/worker tasks. Public access only to HTTPS load balancer and intended dashboard.
- [ ] Use NAT or an approved outbound design for provider APIs and required public endpoints. Calculate NAT cost; VPC endpoints for S3/DynamoDB and, where appropriate, ECR, logs, Secrets Manager and STS can reduce public dependencies but interface endpoints also cost money. Ensure ECR image pulls and CloudWatch logging work from private tasks.
- [ ] Security groups: ALB ingress 443 (80 only for HTTPS redirect), gateway ingress only from ALB security group, Redis/Kafka ingress only from required client task groups, worker ingress none unless needed, no database/admin ports open to public internet. Restrict egress to needed dependencies where feasible.
- [ ] Use ACM certificate and Route 53 or existing DNS for a valid HTTPS hostname. Confirm certificate region and DNS validation. If no domain is available, use an approved private benchmark path or document an HTTP-only disposable demo without sensitive requests; do not claim public TLS until actually verified.
- [ ] Configure ALB target type `ip` for Fargate, `/health/ready` checks, deregistration/drain and idle timeout suitable for measured SSE duration (e.g. start with 120 seconds, adjust). SSE heartbeat bytes when compatible; HTTP/2 PING does not reset ALB idle timeout. Verify slow streaming and scale-in behavior.

### G4. IAM, secrets and images

| Role | Minimal responsibilities |
|---|---|
| ECS task execution role | Pull approved ECR images, publish container logs, retrieve only referenced task secrets if using ECS secret injection. |
| Gateway task role | Read authorized key/config data, transact on ledger/outbox, read required secret references, access only needed monitoring APIs; no infrastructure administration. |
| Relay task role | Query/update pending outbox and publish only allowed Kafka topics. |
| Consumer task role | Consume designated Kafka topic/group, transact on usage/projection entities, publish DLQ as required. |
| Reconciliation task role | Read ledger and reconcile via explicitly authorized transitions, limited Redis/Dynamo operations. |
| Deployment role | Push specific ECR repos, register task definitions, update named ECS services, pass only the relevant roles. |
| Infrastructure role | Terraform-managed infrastructure access, separate from application deployer; protect apply/destroy by approvals. |

- [ ] Establish AWS Secrets Manager entries for upstream provider keys, virtual-key pepper, Redis auth if applicable and other private values. Reference secrets by ARN; rotate and trigger service restart/reload as necessary. Do not print `describe` or task environment secrets in logs. Use AWS SDK default credential chain for task IAM credentials in cloud mode.
- [ ] Create private ECR repositories for gateway/worker/dashboard images as needed. Enable immutable tags, vulnerability scanning and lifecycle policy. Use commit SHA and image digest rather than mutable `latest`; use compatible image architecture (Mac ARM builds must match configured ECS runtime platform).
- [ ] Use least-privilege IAM, scoped resource ARNs, no unrestricted `iam:PassRole`, and no unnecessary wildcard policy actions/resources. Verify denied access in staging. Run IAM access review before release.

### G5. Managed backing services

**DynamoDB**

- [ ] Terraform creates table(s), PK/SK, required GSI(s), on-demand billing initially or explicitly provisioned capacity, TTL only for eligible ephemeral records, encryption, backups/PITR appropriate to environment and monitoring. Use `DYNAMODB_URL` only in local mode, real region/table settings in AWS. Do not call local initialization scripts against real account without explicit guard.
- [ ] Verify transaction limits, conditional failures, item size, throughput quotas, GSI lag and hot-key behavior. Measure actual read/write consumption. Run cloud schema tests against a dedicated staging tenant/table.

**ElastiCache**

- [ ] Select supported Redis OSS/Valkey engine and version, provision private subnet group/replication group, encryption at rest/in transit, auth/ACL and failover if required by architecture. Verify `rediss://` client support and certificate validation; use secure auth config. If cache engine vector feature unavailable, deploy a supported alternative and document it.
- [ ] Separate cache eviction policy from authoritative admission data. Test Redis loss/restart, Lua script reload, cluster key slots if enabled, reconnect and mirror reconstruction. Record actual failover/replication configuration; do not assume zero data loss.

**Amazon MSK**

- [ ] Compare serverless vs provisioned costs/quotas and supported features. Choose one, enable private networking and TLS, use IAM authentication if appropriate. Verify Python Kafka client support for the chosen SASL mechanism; for IAM use supported AWS MSK IAM signer/OAUTHBEARER integration and automatic refresh, or another documented supported client configuration.
- [ ] Configure producer and consumer bootstrap endpoints for AWS rather than Docker names, use IAM permissions for cluster/topic/group access, create topics with controlled init tooling and document partition count, retention and broker durability. No publicly exposed broker ports.
- [ ] Test real produce/consume, retries, replay, rebalance and broker connection restoration in staging. Verify Kafka metrics and access permissions. If managed MSK is not deployed, explicitly label the alternative.

### G6. ECS services and operations

- [ ] Create cluster and task definitions for gateway, relay, consumer and reconciliation worker/scheduled task. Use Fargate with `awsvpc` networking, explicit CPU/memory, task roles, execution roles, log groups, secret references and immutable image digest. Use separate commands for worker roles.
- [ ] Start with two gateway tasks across AZs, bounded worker count, rolling deployments, ECS deployment circuit breaker with rollback, healthy deployment thresholds and appropriate grace periods. Set autoscaling min/max and policies based on request count/CPU/memory; consumer scale based on observed lag and partition count. Record exact autoscale settings.
- [ ] Make application code compatible with rolling deployments: additive schema changes, backward-compatible Kafka events, staged migration, no destructive changes in deploy path. Maintain previous task revisions and rollback instructions.
- [ ] Provision CloudWatch logs/metrics/alarms, optional ADOT collector, HTTPS endpoint and frontend. Use ECS Exec only with controlled role/access and audit, never open SSH for containers.
- [ ] Run smoke checks from the actual environment: HTTPS, liveness/readiness, auth denial, valid completion, SSE, usage record, budget rejection, cache behavior, provider failover, tenant separation and consumer drain. Verify across at least two gateway tasks (use trace/task identity evidence, not only a task count screenshot).
- [ ] Validate rolling deployment and rollback intentionally with a harmless broken readiness configuration in staging. Confirm old revision recovers and durable requests survive; remove test changes afterward.

### G7. Suggested provisioning order

1. Account MFA, budget/alerts, region/quota check, Terraform backend and OIDC/IAM bootstrap.
2. VPC, subnets, security groups, NAT/endpoints, ECR and logging.
3. DynamoDB, Redis, MSK, topic/schema init, secret references.
4. ACM/DNS, ALB, ECS cluster/task definitions and gateway/worker services.
5. Build/push immutable image, deploy, run smoke checks, verify tracing/dashboard.
6. Enable CI/CD, deploy again from protected pipeline, exercise rollback.
7. Run benchmark/fault matrix; export evidence, then destroy expensive staging resources or leave an explicitly approved low-cost demo.

**Example operator commands (adapt names/paths after implementing IaC):**

```bash
aws sts get-caller-identity
aws configure list
terraform -chdir=infra/terraform init
terraform -chdir=infra/terraform fmt -check -recursive
terraform -chdir=infra/terraform validate
terraform -chdir=infra/terraform plan -var-file=staging.tfvars -out=staging.plan
# Review account, region, resources, plan and budget before any apply.
terraform -chdir=infra/terraform apply staging.plan
aws ecs describe-services --cluster "$ECS_CLUSTER" --services "$GATEWAY_SERVICE"
aws ecs wait services-stable --cluster "$ECS_CLUSTER" --services "$GATEWAY_SERVICE"
curl --fail --silent --show-error "$BASE_URL/health/ready"
# Protected smoke runner must obtain a short-lived demo key without printing it.
make smoke-aws
```

Do not upload an unredacted Terraform plan or secrets as public artifacts.

## 10. Phase H — GitHub Actions, CI/CD and repository governance (P1)

The repository already has `.github/workflows/`. Inventory its actual files and merge/extend them rather than creating conflicting pipelines. The names below are the desired final contracts, not proof these files exist today.

### H1. Branch and environment controls

- [ ] Protect `main`: pull request review, required passing CI checks, no direct force pushes, required status checks, CODEOWNERS for financial/security/infra changes, and dismiss stale review when relevant. Use signed commits if team policy supports them.
- [ ] Create `staging` GitHub environment restricted to main/release branches and authorized deployers. If using a separate `production` environment, require approval and promotion of the same tested image digest. Do not auto-deploy untrusted PR code with secrets or cloud access.
- [ ] Default workflow `permissions: contents: read`; only deployment jobs receive `id-token: write`, and only publishing jobs get required artifact/release permissions. Pin third-party actions to reviewed full commit SHAs with version comments. Use Dependabot for action and dependency updates. Never use `pull_request_target` to run untrusted checkout with elevated permissions.
- [ ] Configure GitHub OIDC provider with audience `sts.amazonaws.com`; trust exact repository and protected branch/environment `sub`, matching actual immutable subject format when applicable. Separate deploy and infrastructure roles, short session lifetime, no permanent AWS keys in repository secrets. Restrict environment and tag rules.
- [ ] Add workflow concurrency groups: cancel outdated PR CI, serialize deploys per environment (do not cancel halfway through deployment), disallow overlapping destructive infrastructure actions. Set job timeouts, artifact retention and cleanup.

### H2. Required workflows

| File / workflow | Trigger | Required jobs and exit criteria |
|---|---|---|
| `ci.yml` | PR to main, push main | Lint/format, static typing on core code, unit tests, integration tests using real local Redis/Kafka/DynamoDB Local + mock provider, dashboard lint/typecheck/test/build, report coverage and JUnit. Fail on any required job. |
| `security.yml` | PR, main, weekly schedule | Secret scan, Python dependency audit, npm audit according to reviewed policy, container scan, CodeQL where supported, SBOM. Block exposed credentials and unapproved critical/high findings. |
| `infra-check.yml` | PR touching infra/workflows, main | Terraform fmt/init without backend/validate, IaC scan, actionlint, optional read-only plan on trusted branches only. No PR apply. |
| `build-image.yml` | Main push, version tag or reusable workflow | Build and test container, scan image, generate SBOM, push immutable SHA/digest to ECR from trusted environment using OIDC. No cloud access for forks. Record digest and provenance. |
| `deploy-staging.yml` | Trusted main after CI, manual dispatch | Authenticate via OIDC, select tested digest, render/register gateway and worker task definitions, update services, wait stable, run authenticated smoke, verify usage persistence and rollback on failure. |
| `infra-apply.yml` | Manual dispatch, protected environment | Validate reviewed plan and selected commit, explicit approval, apply only to selected environment, smoke dependencies and publish sanitized outputs. Separate destroy procedure with confirmation. |
| `benchmark.yml` | Manual dispatch against approved staging or local mock environment | Require workload profile, duration, concurrency/rate, environment and commit; verify mock provider, warmup, run load and invariant checks, collect sanitized raw data and report; fail gate on correctness/errors. Never automatically start 1M real-provider calls. |
| `fault-tests.yml` | Trusted scheduled/manual run | Isolated local full-stack crash/replay tests; optional approved staging fault suite. Upload logs/JUnit, restore state in always-run cleanup. |
| `release.yml` | Protected version tag/manual promotion | Confirm required checks and evidence for same SHA/digest, generate release notes, publish changelog/artifacts; optionally promote same digest to production with approval. No fabricated benchmark values. |
| `rollback.yml` | Authorized manual dispatch | Select known-good task revision/digest, verify schema compatibility, redeploy gateway/worker services, wait stable and run smoke; record operator, time and reason. |
| `cleanup.yml` | Manual approval or controlled sandbox expiration | Validate account/region/tags/explicit environment, archive evidence, destroy only authorized sandbox resources, verify no remaining billable services. Never target shared/prod by default. |

Keep number of workflows manageable; reusable jobs may combine security/infra checks, build/deploy or release. The checks themselves must not disappear.

### H3. CI job implementation details

- [ ] Setup Python using pinned repo version and cache lockfile-based dependencies; setup Node and `npm ci` or actual lockfile-equivalent for dashboard. Run `ruff check`, `ruff format --check`, selected type checker and `pytest` with coverage/JUnit. Make lint exceptions explicit rather than global ignores.
- [ ] Use `docker compose -f ... up -d --build` and bounded readiness checks for integration tests. Initialize schema/topics, seed synthetic tenants, test authenticated completions and consumer drain. Use unique topic/table namespaces per job or isolated stack. Avoid `sleep 30` as only readiness method.
- [ ] Run tests for the root-level existing test files as appropriate, not only `tests/`. Confirm coverage collection includes gateway and consumer (plus new worker code). Enforce a sensible initial global threshold (e.g. 80% if achieved) and stronger coverage on financial/security transition logic; do not game coverage. Test critical branches directly.
- [ ] Upload JUnit XML, coverage report, frontend build/test reports and sanitized Compose logs on failure. `if: always()` teardown removes CI volumes and containers. All commands fail on nonzero status.
- [ ] Use mock adapter by default; a separately approved real-provider smoke uses very few calls and strict caps. Never expose cloud/provider secrets to PR tests or fork jobs.

### H4. Deployment workflow skeleton (illustrative, not a drop-in file)

Replace every `REVIEWED_FULL_SHA` with the audited action commit and wire real variable names/paths/scripts. Do not commit unresolved placeholders. The official AWS actions may be used for ECR login and ECS task render/deploy; the sequence is the required behavior.

```yaml
name: Deploy staging
on:
  workflow_dispatch:
    inputs:
      image_digest:
        description: Tested image digest from build workflow
        required: true
        type: string
permissions:
  contents: read
concurrency:
  group: aperture-staging-deploy
  cancel-in-progress: false
jobs:
  deploy:
    environment: staging
    runs-on: ubuntu-latest
    timeout-minutes: 30
    permissions:
      contents: read
      id-token: write
    steps:
      - uses: actions/checkout@REVIEWED_FULL_SHA
      - uses: aws-actions/configure-aws-credentials@REVIEWED_FULL_SHA
        with:
          role-to-assume: ${{ vars.AWS_DEPLOY_ROLE_ARN }}
          aws-region: ${{ vars.AWS_REGION }}
      - name: Verify account and approved image
        env:
          IMAGE_DIGEST: ${{ inputs.image_digest }}
        run: ./scripts/ci/verify_release_image.sh
      - name: Deploy task revisions and wait for health
        env:
          IMAGE_DIGEST: ${{ inputs.image_digest }}
        run: ./scripts/ci/deploy_staging.sh
      - name: Authenticated smoke tests
        run: ./scripts/ci/smoke_staging.sh
      - name: Roll back if deployment or smoke failed
        if: failure()
        run: ./scripts/ci/rollback_staging_if_needed.sh
```

Implement scripts with `set -euo pipefail`, validated inputs, explicit environment/region, no raw secret logging, saved prior task revision(s), and no blind rollback if deployment never started. The image validation must verify repository, digest format, matching CI commit and completed checks. Capture previous revisions before changes. Rollback both gateway and affected workers if compatible; if a migration is incompatible, use a documented forward-fix recovery path.

### H5. Infrastructure and secret governance

- [ ] `.github/dependabot.yml`, CODEOWNERS, PR template (scope, tests, security, metrics, ownership, rollback), issue templates, CONTRIBUTING, SECURITY and release notes. No duplicate workflows executing the same paid actions.
- [ ] Keep non-secret deployment settings in GitHub environment variables, credentials in AWS IAM/Secrets Manager. Use protected environment only when necessary. Review action outputs and logs for accidental secret disclosure. Add status badges only for real workflows, not manually asserted success.

## 11. Phase I — Comprehensive automated test matrix (P0/P1)

Use pytest, pytest-asyncio/AnyIO, parametrization, property-based tests (Hypothesis where helpful), real service containers, and deterministic provider mocks. Distinguish unit, contract, integration, end-to-end and cloud tests. Do not claim production guarantees solely from mocks.

| ID | Required test scenarios | Pass condition |
|---|---|---|
| AUTH-01 | missing, malformed, invalid, expired/revoked key | Deny; no dispatch or reservation |
| AUTH-02 | disallowed model; malformed JSON; caller role matrix | 400/401/403 as defined; exceptions not swallowed |
| AUTH-03 | tenant A attempts tenant B usage/key/cache/admin access | No access or disclosure |
| AUTH-04 | revocation on replica A then request on B, dependency outage | Deny per documented revocation guarantee |
| API-01 | valid OpenAI SDK requests, invalid schema, aliases and unsupported options | Compatible responses or explicit validation errors |
| API-02 | non-stream/stream translation for each supported provider | Correct fields, usage, finish reasons, ordered SSE |
| API-03 | payload too large, excessive max tokens, rate/connection limits | Bounded resources; no paid dispatch on rejected request |
| BUD-01 | zero budget, exact boundary, oversize, missing limit, negative value | Correct acceptance/rejection; nonnegative balances |
| BUD-02 | simultaneous reservations against one small budget | No admitted amount beyond actual available budget |
| BUD-03 | tenant/key caps and concurrent limit updates | Both limits honored; policy version enforced |
| BUD-04 | repeated reservation/release/settle, conflicting request idempotency key | Single effects; conflicts rejected |
| BUD-05 | provider-specific costs, long prompts, max output, price version, precision | Conservative bounds and exact accounting |
| BUD-06 | UTC month change during stream | Settlement applied to documented reservation period |
| BUD-07 | Redis unavailable, flushed, failover, NOSCRIPT, stale cache | Fail closed or durable validation; never overspend |
| BUD-08 | Dynamo transaction conflict, throttle, timeout with ambiguous commit | Resolve safely; no dispatch before durable reservation |
| BUD-09 | kill gateway before reserve, after reserve, after dispatch intent | No untracked attempts; holds visible and reconciled |
| BUD-10 | actual charge unknown or above reservation | Preserve hold or record incident/freeze admission; no silent release |
| STREAM-01 | complete, empty, malformed, interrupted, slow SSE and disconnect | Bounded stream, correct terminal/uncertain state, no leakage |
| ROUTE-01 | provider 429, 5xx, timeout, 400, unauthorized, all providers down | Correct retry and failover classification, bounded attempts |
| ROUTE-02 | multiple replicas competing for half-open probe | Shared state; at most one valid probe lease |
| ROUTE-03 | fallback more expensive, unsupported or disallowed; midstream failure | Reserve authorized fallback or reject; no midstream replay |
| EVENT-01 | normal event through outbox/Kafka/consumer | Durable usage and exact projection totals |
| EVENT-02 | relay dies after publish before mark | Duplicate deliveries handled without duplicate effects |
| EVENT-03 | consumer dies before/after transaction and before offset commit | Replay-safe complete reporting transaction |
| EVENT-04 | duplicate ID, out-of-order and malformed event, rebalance | Stable totals; quarantine/recovery as specified |
| EVENT-05 | broker outage, Dynamo outage, full outbox, lag | No silently lost events; bounded backlog/admission |
| CACHE-01 | exact repeat, paraphrase, hard negatives, prompt parameter changes | Expected eligibility, correctness and version isolation |
| CACHE-02 | cross-tenant repeated prompt, revoked key, stale cache, stampede | Zero tenant leaks; auth honored; bounded concurrency |
| CACHE-03 | cache unavailable or eviction, embedding failure | Safe uncached behavior and budget enforcement |
| DASH-01 | dashboard auth, pagination, budget display, key revoke, cache metrics | Accurate data scoped to authorized tenant |
| OPS-01 | SIGTERM, task restart, rolling deploy, rollback | Stream handling documented; durable reconciliation intact |
| OPS-02 | logs/metrics/traces, secrets redaction, alert delivery | Trace links and alarms work; no sensitive fields |
| AWS-01 | actual cloud credentials, private endpoints, HTTPS, target health | Real services reachable only through intended paths |
| AWS-02 | two or more replicas, provider fault, worker restart and replay | Invariants hold in AWS staging with evidence |

### Property/invariant tests

- [ ] Generate random sequences of reserve/dispatch/settle/release/retry/duplicate/fault operations; compare ledger to a simple reference state machine. Assert budget conservation and valid transitions.
- [ ] Generate random exact monetary inputs and verify fixed-point/Decimal conversion, rounding and aggregation without drift.
- [ ] Simulate thousands of duplicate events and compare sums to distinct committed attempt IDs. Verify same ID with conflicting payload is detected, not silently deduped.
- [ ] Use synchronized barriers for true simultaneous requests across independent gateway processes rather than sequential loops. Repeat tests with deterministic seeds and timeouts to avoid flaky results.

## 12. Phase J — Fault injection and disaster recovery (P1)

Run only on the team's isolated authorized local/staging environment, with mock providers and capped traffic. Record fault time, expected invariant, actual timeline and recovery time. Restore dependencies afterward.

| Fault | Injection method (example) | Verify |
|---|---|---|
| Gateway crash | Stop/kill one test container or staging ECS task | Other healthy tasks serve; interrupted holds accounted for |
| Redis outage | Stop local Redis or controlled staging failover | Paid calls fail safely; authoritative ledger intact; mirror rebuilt |
| Kafka outage | Stop broker locally or isolate test connection | Durable outbox grows within limits; relay resumes; no missing usage |
| Consumer crash | Kill after DB commit but before offset commit via test hook | Replay does not double count; lag drains |
| Relay crash | Kill after broker ack before outbox update via test hook | Duplicates safe; eventual delivery |
| DynamoDB failure | Inject throttling/timeout and transaction conflicts | No unauthorized dispatch; retry-safe recovery |
| Provider failure | Mock 429, 5xx, hang, malformed SSE, dropped connection | Bounded retries, breaker transitions, correct charge/hold semantics |
| Shared breaker outage | Multiple replicas and simulated Redis loss | No uncontrolled retry storm |
| Cache corruption/staleness | Expire version or inject invalid fixture | No wrong-tenant or incompatible response |
| Network latency | Controlled mock delay or isolated local proxy | Timeouts, backpressure, stable memory |
| Bad deployment | Staging revision with failed readiness | ECS/pipeline rollback to healthy version |

- [ ] Define recovery objectives: measured time to healthy gateway, ledger reconciliation time, outbox drain time, backup restore time. Do not promise an RTO/RPO without a recovery drill.
- [ ] Exercise restoring DynamoDB backup/PITR into an isolated table and verifying ledger integrity, schema and access. Treat recovery snapshots as sensitive. Document how to rebuild Redis and replay Kafka from safe offsets using durable records. Verify the replay horizon and event retention align.
- [ ] Build a runbook for stuck reservations, DLQ replay, budget mismatch, provider outage, leaked key, high lag, broken deployment and excessive cloud spend. Include exact commands once resource names are known, safe checks and rollback/recovery decision tree.

## 13. Phase K — Performance benchmarking and evidence (P1)

### K1. Agreed resume-level goals (unmeasured until actual run)

| Metric | Goal | Required interpretation |
|---|---:|---|
| Concurrent requests | 2,000 | Measured simultaneous in-flight requests, not simply configured virtual users |
| Sustained gateway throughput | 2,000 successful requests/sec | Controlled mock-provider workload, steady-state window and actual infrastructure specified |
| Total benchmark workload | At least 1,000,000 simulated requests | Report attempts, successes, rejects, errors and completed accounting separately |
| p95 gateway overhead | Below 50 ms | Precisely defined gateway-side interval, excluding mock/provider execution; report end-to-end separately |
| Redundant provider calls | 40% fewer | Same labeled repeat/paraphrase workload vs cache-disabled baseline, acceptable quality and isolation |
| Duplicate usage effects | 0 | Defined duplicate/replay/fault scenarios, independently verified ledger/projection |
| Budget violations | 0 | Controlled contention tests under conservative, known cost bounds |
| Scaling | 1, 2, 4 gateway replicas | Same per-task resources/workload/dependencies; report speedup and bottleneck |
| Stretch throughput | 5,000 RPS | Only after all correctness gates pass; optional, not a release claim |

At 2,000 requests/sec, a million arrivals take about 500 seconds (8 min 20 s) at the target rate, excluding ramp-up, warmup, drain and retries. Throughput and concurrency are not interchangeable; at steady state, average in-flight ≈ arrival rate × mean response duration. Use separate streaming tests with controlled duration to validate 2,000 in-flight streams/requests. Never imply 2,000 RPS of live model inference or real customer load from a mock test.

### K2. Reproducible load harness

- [ ] Add `benchmarks/` with k6 (recommended for open arrival-rate HTTP testing) or Locust, mock-provider server, configuration files, dataset generator and analysis scripts. Use an SSE-capable client/harness that actually consumes stream events and verifies completion; regular buffered HTTP response timing is not TTFT. Validate tooling against a tiny known workload.
- [ ] Mock provider implements deterministic output, configurable input/output token counts, chunk interval, duration, status/error patterns, simulated authoritative usage and attempt log. It must run independently of the gateway and have measured headroom. Block outbound real-provider access in benchmark mode and use test-only virtual keys.
- [ ] Use dedicated load-generator machine/tasks with adequate network/CPU/file descriptors; not the same gateway CPU unless explicitly measuring local resource contention. Measure generator saturation and dropped iterations. Run staging benchmark via ALB HTTPS; separately measure direct provider/mock baseline.
- [ ] Save commit SHA, image digest, IaC revision, test environment, region/AZ, instance/task sizes and counts, worker count, Kafka partitions, Redis/Dynamo configuration, price/token config, mock latency, workload distribution, random seeds, cache state, test tool version, warmup, duration, error thresholds, sampling rate and timestamp.
- [ ] Use two principal workloads: (a) representative uncached non-streaming small/medium prompts with many tenants; (b) streaming responses with declared chunk rate/duration and active-stream target. Add single hot tenant and mixed cached/uncached workloads. Report each separately. Avoid inflating throughput with cache hits or rejected requests.
- [ ] Run baseline from original commit where safe and repeat against final commit on equivalent environment. Report baseline correctness limitations; if baseline cannot safely support a workload, state that rather than compare misleadingly. Run at least 3 repetitions per main scenario; report range/median, not only best result.

### K3. Benchmark matrix

| Run | Workload | Primary evidence |
|---|---|---|
| B0 | Small functional smoke, 10–20 clients | Valid responses, complete usage lifecycle |
| B1 | Local baseline and final uncached mock, fixed resources | Overhead and throughput comparison |
| B2 | AWS fixed 1 replica, ramp 100/250/500/1,000/2,000 RPS | Sustainable throughput, errors, latency, saturation |
| B3 | AWS 2 and 4 replicas, same ramp and per-task sizing | Speedup, efficiency, dependency bottlenecks |
| B4 | Constant-arrival soak, target 1M+ requests | Sustained success rate, memory, lag, invariant audit |
| B5 | Gradual streaming concurrency 100/500/1,000/2,000 active | Active streams, TTFT, full duration, disconnects, memory |
| B6 | One tenant, small remaining budget, 2,000 synchronized attempts | Rejections expected; zero admitted-cost violations |
| B7 | Replay duplicate usage events + consumer/relay crashes | Unique usage count, exact totals, drain time |
| B8 | Cache disabled vs enabled, identical labeled corpus | Call reduction, false-hit rate, net cost, p95 latency |
| B9 | Failure while serving bounded concurrent mock requests | Recovery time, availability, pending holds, no double count |
| B10 | Cold start and idle-to-load, rolling deployment, autoscale | Startup/scale times, readiness, healthy traffic |

### K4. Measurement definitions and acceptance

- **Successful throughput:** completed valid successful logical requests / measured steady-state seconds. Report attempted RPS and 402/429/5xx separately; expected rejects in budget stress are not successful inference responses.
- **Gateway overhead:** sum of measured gateway processing intervals on critical path (auth, validation, budget admission, routing, translation, necessary reconciliation where on response path), excluding provider execution/wait. Instrument monotonic timestamps/spans; explicitly state whether network/ALB time is included. Report client-observed end-to-end latency and TTFT independently. Do not subtract unrelated p95 values or infer stream duration from response-object creation.
- **p50/p95/p99:** compute from raw samples for the defined population and time window. Report count and errors; do not average percentiles across workers. Avoid hiding unsuccessful or timed-out requests.
- **Peak in-flight:** observed gauge or independently tracked active requests; distinguish configured VUs, open connections and actual active streams.
- **Cache call reduction:** `(baseline_provider_calls - cached_provider_calls) / baseline_provider_calls × 100`; same corpus and eligibility. Report exact and semantic hit rates separately, false hits, exclusions, embedding calls/cost and net estimated cost. Cache quality gate: zero cross-tenant/incompatible hits in test suite, agreed precision threshold (e.g. ≥98% on labeled eligible pairs) and disclosure of sample size.
- **Accounting correctness:** compare durable attempt states and known mock charges against authoritative budgets, usage records and reporting aggregates after drain. Count unresolved holds, duplicates, missing events and mismatches. Use independent checker rather than log messages saying success.
- **Scaling speedup:** `throughput_N / throughput_1`; efficiency `speedup / N`. Fix success/latency constraints and comparable resources. Report if central ledger/Redis/Kafka/load generator becomes bottleneck. Do not claim linear scaling without results.
- [ ] Suggested general load gate: at least 99% valid requests succeed on intended non-overload workload, no unexplained 5xx, no dropped generator iterations hidden, no accounting mismatch, bounded memory and backlog that drains. For p95 goal, record pass/fail honestly. Set explicit benchmark thresholds in harness config before measurement.
- [ ] A target miss is acceptable as an engineering finding but not a resume result. Improve bottleneck only after profiling; document actual performance and limitations. Avoid disabling tracing/auth/accounting or using unrealistic no-op handlers to inflate numbers.

### K5. Example k6 open arrival-rate configuration (illustrative)

```javascript
export const options = {
  scenarios: {
    sustained: {
      executor: 'constant-arrival-rate',
      rate: Number(__ENV.RATE || 100),
      timeUnit: '1s',
      duration: __ENV.DURATION || '2m',
      preAllocatedVUs: Number(__ENV.PRE_VUS || 200),
      maxVUs: Number(__ENV.MAX_VUS || 1000),
    },
  },
  thresholds: {
    http_req_failed: ['rate<0.01'],
    dropped_iterations: ['count==0'],
    checks: ['rate>0.99'],
  },
};
```

Implement workload request/response checks, tenant selection, custom metrics and actual provider isolation. Tune VU count from observed duration and generator capacity, not the example values. This config is for normal non-streaming traffic; budget contention and SSE need separate checks and thresholds. Retrieve synthetic test keys from protected environment without printing them.

```bash
# Proposed script interface; implement it and use only approved test infrastructure.
make benchmark-local PROFILE=smoke
make benchmark-local PROFILE=baseline
make benchmark-aws PROFILE=throughput RATE=2000 DURATION=9m
make benchmark-aws PROFILE=streaming CONCURRENCY=2000
make benchmark-aws PROFILE=budget-contention CONCURRENCY=2000
make benchmark-aws PROFILE=cache-eval
make verify-ledger RUN_ID="$RUN_ID"
make report RUN_ID="$RUN_ID"
```

Use an actual test count from the harness; a 9 minute run at the requested rate is not proof that 1M requests succeeded.

## 14. Phase L — Documentation and public repository polish (P1)

- [ ] Rewrite README with concise problem, architecture, supported features, local mock quickstart, authenticated curl/OpenAI SDK examples, real deployment steps, test commands, benchmark results table, demo screenshots, known limits and project contributors. Remove obsolete hackathon decisions and unsupported marketing claims or mark them historical.
- [ ] Include diagrams: request sequence including reservation, attempt, settlement and Kafka replay; AWS network/service topology; data schema and state machine; fault/recovery paths. Use Mermaid or checked-in source diagrams.
- [ ] Document API schema, error codes, idempotency, model support, roles, budget units, pricing version, streaming semantics, cache policy, data retention and privacy. Include OpenAPI or generated docs where appropriate; no secret-bearing examples.
- [ ] Add docs for developer setup, design decisions, AWS deployment, CI/CD, operational runbooks, security, performance methodology, test matrix, disaster recovery and teardown. Add a changelog and tagged release only after passing release gates.
- [ ] Record contributor-specific implementation/PR links and ownership. Explicitly differentiate Pulkit's work from team work. Include licensed dependencies and third-party attributions.
- [ ] Create a short demo script: authorize tenant, make live mock completion, observe budget reservation and final usage, show budget reject, trigger provider failure and fallback, replay event without duplicate spend, show cache hit and dashboard, show AWS ECS tasks and tracing. A redacted short video is optional; evidence must match actual running code.

### Proposed repository organization (adapt existing files)

```text
Aperture/
  gateway/                  # existing; retain modular API, auth, budget, routing
  consumer/                 # existing; transactional projection consumer
  relay/                    # proposed durable outbox publisher
  reconciliation/           # proposed recovery and ledger verification
  dashboard/                # existing frontend
  tests/
    unit/
    contract/
    integration/
    e2e/
    faults/
  benchmarks/
    mock_provider/
    workloads/
    datasets/
    analysis/
    README.md
  infra/terraform/
    bootstrap/
    modules/                # optional; avoid excessive fragmentation
    README.md
  scripts/
    ci/
    init_dynamodb.py
    test_schema_comprehensive.py
    verify_ledger.py
    smoke.py
  docs/
    BASELINE.md
    ARCHITECTURE.md
    API.md
    ACCOUNTING.md
    DEPLOYMENT.md
    CI_CD.md
    SECURITY.md
    TESTING.md
    BENCHMARKS.md
    RUNBOOK.md
    COSTS_AND_TEARDOWN.md
    CONTRIBUTIONS.md
    adr/
    evidence/               # sanitized summaries, no credentials or real prompts
  .github/
    workflows/
    dependabot.yml
    CODEOWNERS
    pull_request_template.md
  Dockerfile
  docker-compose.yml
  .env.example
  Makefile
  README.md
  CHANGELOG.md
  CONTRIBUTING.md
  SECURITY.md
```

## 15. Final evidence bundle and benchmark reporting template

- [ ] Store raw results (sanitized JSON/CSV), workload config, test environment, JUnit and coverage report, ledger verification JSON, cache evaluation data, fault timeline, CI links, redacted AWS deployment evidence and report per run. Large artifacts can be retained in CI or private storage with checksums and a stable summary link. Never upload customer data or secret Terraform output.
- [ ] Generate `docs/BENCHMARKS.md` from actual measurements; do not hand-edit values merely to match resume. Preserve baseline and final results, failures and test dates. Add plots with units and conditions: throughput vs concurrency, p95/p99 vs rate, scaling by replicas, resource usage, outbox drain, cache precision vs threshold and savings. Include sample counts and error rates.
- [ ] Record AWS service names/region and image digest, two or more healthy gateway tasks, real endpoint smoke, traces across gateway and consumer, actual autoscaling exercise (if claimed) and load test against AWS endpoint (if cloud throughput claimed).

Use this results table only after each run. `NOT RUN` is the starting value for every row.

| Metric | Target | Actual | Workload / environment | Evidence |
|---|---:|---|---|---|
| Concurrent in-flight requests | 2,000 | NOT RUN | Streaming or contention, distinguish | run ID |
| Sustained successful RPS | 2,000 | NOT RUN | Mock, steady window, replica count | run ID |
| Total simulated requests / successful | 1M+ arrivals | NOT RUN | Soak; report both counts | run ID |
| Gateway overhead p95 | <50 ms | NOT RUN | Defined spans, successful requests | run ID |
| Client latency p50/p95/p99 | report | NOT RUN | End-to-end | run ID |
| Stream TTFT p50/p95/p99 | report | NOT RUN | Consuming SSE client | run ID |
| Cache provider call reduction | 40% | NOT RUN | Labeled corpus, matched baseline | run ID |
| Cache precision / false hits | ≥98% example gate | NOT RUN | Held-out corpus, sample size | run ID |
| Budget violations | 0 | NOT RUN | Known mock charges, concurrent cap | invariant report |
| Duplicate accounting effects | 0 | NOT RUN | Replay/crash tests | invariant report |
| Missing usage events / pending | 0 unexplained | NOT RUN | After drain | invariant report |
| 1/2/4 replica speedup | report | NOT RUN | Same resources per replica | run IDs |
| Fault recovery / lag drain | report | NOT RUN | Specific injected fault | timeline |
| Test suite pass count / coverage | all required pass | NOT RUN | Same release SHA | CI link |

**Claim rule:** use exact measured results, round conservatively, specify simulated provider workload and baseline. AWS deployment claims require actual ECS/ALB and backing services validated. Do not call DynamoDB Local cloud DynamoDB, or planned AWS deployment completed. Distinguish mock inference from real-provider smoke and local from cloud benchmarks.

## 16. Cost control, cleanup and maintenance (P1)

- [ ] Keep estimated and actual cost breakdown by service for the benchmark, including transactional DynamoDB operations, Kafka traffic and retention, logs/traces, NAT and idle costs. Limit log verbosity/sampling before a million-request test. Set time-bound test environments, autoscale max and per-tenant/provider spending caps.
- [ ] Use explicit account/region/profile and resource tags in cleanup. Export sanitized evidence and backups needed for reproduction before destroy. Do not delete persistent/shared resources or production data by default. Plan destroy and get approval.
- [ ] Scale test services down after measurement. Destroy disposable ECS services/tasks, ALB/target groups, MSK, ElastiCache, dedicated NAT/EIPs, endpoints, temporary Dynamo tables, ECR images if no longer needed, log groups and S3 artifacts as appropriate. Delete or retain secrets according to policy, revoke demo keys, remove orphaned security groups/ENIs/DNS. Disable temporary fault-injection hooks.
- [ ] Keep shared Terraform state backend separate; retain protected state and evidence safely. Check AWS console/CLI and cost explorer after teardown for leftover resources and delayed billing. Record teardown date and resource audit.
- [ ] If maintaining a demo, publish safe limited-use access, restrict tenant issuance, rate limit, set spending limits and monitor. Never expose a public endpoint that allows anonymous paid inference. Keep dependency updates, security scans and periodic tests active.

## 17. Release gates — final definition of done

| Gate | Mandatory pass criteria |
|---|---|
| G0 Baseline | Existing code/workflows inventoried, baseline SHA and test results recorded, ownership documented |
| G1 Local functionality | Clean-clone mock setup, supported API/SDK contract, dashboard basic functions, no real credentials required |
| G2 Security | Authorization bypass regression fixed, role/tenant tests pass, secrets protected, no unapproved severe findings |
| G3 Financial correctness | Durable reservation before dispatch, conservative bounds, retry-safe settlement, no unexplained invariant failures in contention/crash tests |
| G4 Event durability | Outbox and transactional consumer, replay and outage recovery verified, no silent loss or double-counting |
| G5 Cache | Tenant isolation, compatibility and quality evaluation complete; cache savings measured only on defined workload |
| G6 Cloud | Real authorized AWS staging provisioned via IaC, HTTPS and private dependencies verified, multiple tasks tested, no dummy cloud credentials |
| G7 CI/CD | Required workflows green at release SHA, OIDC deploy works, controlled rollback demonstrated, artifacts linked |
| G8 Observability | Trace/log/metric paths work, health/readiness/drain tested, accounting alarms/runbook available |
| G9 Performance | Reproducible local/cloud benchmark matrix, actual results and error counts, independent ledger audit, target misses disclosed |
| G10 Documentation | README, architecture, API, security, deployment, benchmark, contribution and recovery docs accurate |
| G11 Cost and cleanup | Budget approved, cloud resources accounted for, teardown verified or ongoing demo cost explicitly accepted |

**Do not mark the project complete until G0–G11 pass.** If 2,000 RPS or 40% cache savings is not reached but all correctness gates and benchmarking requirements pass, v1 can be released with the measured lower value; do not publish the unmet target as a result. If AWS is not deployed, release as local-only and leave G6 open for the AWS-backed version.

### Final sign-off checklist

- [ ] All P0 issues fixed and regressions pass.
- [ ] All required features tested locally and applicable tests pass in AWS staging.
- [ ] Every required workflow and release artifact references the same source SHA/image digest.
- [ ] No raw API keys, customer prompts, real credentials or sensitive outputs in history/artifacts.
- [ ] Actual benchmark report published, with unsuccessful scenarios and tradeoffs.
- [ ] Independent ledger verification confirms no unexplained missing or duplicate usage effects.
- [ ] Backup/restore and rollback/replay procedures exercised.
- [ ] Team members review attribution and technical claims.
- [ ] Tag `v1.0.0` (or agreed version), publish release notes and sanitized demo evidence.
- [ ] Cleanup or approve ongoing environment costs.
- [ ] Update resume only with implemented features and measured results that Pulkit can explain.

## 18. Implementation order for a coding agent/team

Use the phases as dependencies, not an instruction to implement all features simultaneously. Each PR should contain code, tests, documentation and an explicit completion report.

| PR / milestone | Scope | Gate before continuing |
|---|---|---|
| PR1 | Baseline, configuration, local reproducibility, regression tests | Clean clone works |
| PR2 | Auth/RBAC, validation order, secure virtual keys, SDK adapters | No bypass and no prevalidation reservation |
| PR3 | Exact pricing, durable budget state machine, Redis mirror, reconciliation | Contention and crash invariants pass |
| PR4 | Outbox, Kafka delivery, atomic consumer, replay and independent checker | No silent accounting loss |
| PR5 | Shared circuit breakers, retries, SSE lifecycle, backpressure | Fault tests and provider contract pass |
| PR6 | Cache exact/semantic, quality corpus, dashboard, telemetry | Isolation and correctness pass |
| PR7 | CI/security workflows, container hardening, docs | Required checks green |
| PR8 | Terraform, AWS networking/IAM/services, OIDC deploy/rollback | Actual cloud smoke and security checks pass |
| PR9 | Benchmark harness, full matrix, bottleneck fixes and evidence | Reproducible measured metrics |
| PR10 | Recovery drill, documentation, release/cleanup and final sign-off | G0–G11 pass |

Parallelize independent pieces across team members only after agreeing on event schema, financial units, state transitions and API contracts. Do not let competing changes to the financial ledger land without review. For a tight deadline, prioritize PR1–PR5 plus a minimal secure AWS deploy and a small measured benchmark; publish the rest as remaining work rather than pretending full completion.

## 19. Source references and verification limits

Public repository reviewed on 15 December 2026:

- https://github.com/COolAlien35/Aperture — README, documented architecture, schema, limitations and project layout.
- https://github.com/COolAlien35/Aperture/blob/main/docker-compose.yml — current local deployment definition.
- https://raw.githubusercontent.com/COolAlien35/Aperture/main/gateway/main.py — initialization, middleware order, routing and latency header.
- https://raw.githubusercontent.com/COolAlien35/Aperture/main/gateway/middleware/auth.py — authentication and authorization handling.
- https://raw.githubusercontent.com/COolAlien35/Aperture/main/gateway/middleware/budget.py — reservation and fallback policy.
- https://raw.githubusercontent.com/COolAlien35/Aperture/main/gateway/events/producer.py — current producer delivery policy.
- https://raw.githubusercontent.com/COolAlien35/Aperture/main/gateway/routing/streaming.py — streaming and partial-usage handling.
- https://raw.githubusercontent.com/COolAlien35/Aperture/main/gateway/routing/circuit_breaker.py — local breaker state.

Implementation references:

- DynamoDB transactions: https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/transaction-apis.html
- ALB idle timeout and attributes: https://docs.aws.amazon.com/elasticloadbalancing/latest/application/edit-load-balancer-attributes.html
- MSK IAM authentication: https://docs.aws.amazon.com/msk/latest/developerguide/iam-access-control.html
- GitHub OIDC for AWS: https://docs.github.com/en/actions/how-tos/secure-your-work/security-harden-deployments/oidc-in-aws
- AWS official OIDC credentials action: https://github.com/aws-actions/configure-aws-credentials
- AWS ECS deployment automation example: https://aws.amazon.com/blogs/containers/automated-deployments-with-github-actions-for-amazon-ecs-express-mode/
- Additional implementation documentation to consult for selected versions and region: https://docs.aws.amazon.com/ecs/ ; https://docs.aws.amazon.com/elasticache/ ; https://docs.aws.amazon.com/msk/ ; https://aws.amazon.com/aws-cost-management/aws-budgets/ ; https://calculator.aws/ ; https://developer.hashicorp.com/terraform/ ; https://grafana.com/docs/k6/ ; https://opentelemetry.io/docs/

**Review limitations:** Public GitHub subdirectory listings and full recursive tree were not accessible through the browser in this review. Selected source files and the README were accessible. The exact workflow filenames, complete consumer/cache/dashboard implementation, local test outcomes and latest commit SHA were not established independently. The specification explicitly requires inventorying them before edits. No code has been changed, no tests or cloud benchmarks have been executed, and no AWS resources have been provisioned by this document. Commands, workflow skeleton, proposed data model and resource sizes are implementation guidance, not verified runnable repository files. Costs, AWS service quotas and feature compatibility must be checked against the selected account, region and versions. No exhaustive engineering plan can promise absence of unknown defects; the gates define the bounded v1 scope and required evidence.
