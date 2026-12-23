# Aperture execution tracker

This is the working checklist for the AWS-backed Aperture v1. The 15 December 2026 [APERTURE_COMPLETION_PLAN.md](APERTURE_COMPLETION_PLAN.md) remains the engineering specification. References to its sections and G0–G11 below preserve the original acceptance criteria.

The planned release supports OpenAI-compatible text chat, streaming and non-streaming, through OpenAI and Anthropic. It includes tenant roles and keys, enforceable monthly limits, durable per-attempt accounting, safe routing, cache and dashboard, and a reproducible AWS deployment. P0 covers financial correctness and security. P1 covers the remaining requirements for the planned AWS v1. Benchmark measurements are required. The numerical stretch targets are recorded in P16.

## Starting state and evidence

These checked items record historical observations on 17 December 2026. Each implementation phase is open until its own closure conditions are met.

- [x] Verified that GitHub `main` was at `e42f29c` and the cumulative implementation was on `codex/consumer-recovery` at `c37684b`. The latter contains all 28 `codex/*` branch tips as of that review. Team A is already in main, Team B's tests are in the cumulative branch, and Team C's original branch has separate history. [Comparison](https://github.com/COolAlien35/Aperture/compare/main...codex/consumer-recovery) · [Baseline](https://github.com/COolAlien35/Aperture/blob/c37684b/docs/BASELINE.md)
- [x] Verified successful CI and Security runs at `c37684b`. The branch tracker reports 276 Python tests passing, 86.30% overall coverage and 90.56% for billing and access. It records all 12 release gates as open. [CI](https://github.com/COolAlien35/Aperture/actions/runs/49902476606) · [Security](https://github.com/COolAlien35/Aperture/actions/runs/49902476667) · [Progress](https://github.com/COolAlien35/Aperture/blob/c37684b/docs/PROGRESS.md)
- [x] Located hosted evidence for mock JSON/SSE, budget rejection, priced/unpriced replay, interrupted consumer recovery and fail-closed Redis loss. Redis was restored by recreating the gateway. [Integration notes](https://github.com/COolAlien35/Aperture/blob/c37684b/docs/INTEGRATION.md)

## Execution order

Phase IDs are stable references. **Start with P00.01.** Treat dependencies as prerequisites for closing a phase. Start independent subtasks earlier where indicated. Reuse existing passing work after checking its scope and revision.

| When | Work that can proceed together | Exit |
|---|---|---|
| Integration | P00 inventory and contract review, P13 workflow review, P10.01 setup review | Reviewed base and a working PR test path |
| Core | P01 shared budget, P05 limits, P06 roles, P13 enforcement, P14 infrastructure design | Shared admission tests and security controls available |
| Recovery | P02 accounting, P03 streams, P04 outages, P11 cache once P05/P06 pass | Evidence for each failure boundary |
| Delivery | P07 per-attempt accounting, then P08 quarantine and P09 routing in parallel | Replay and fallback reconcile |
| Preflight | Finish P10 browser, P12 operations, P13 and P14. Run P16 local matrix and draft P18 docs | Select one reviewed release candidate and check cloud authorization |
| Staging | P15 deployment, then P16 cloud benchmarks and P17.01 isolated restore in separate measurement windows | All live evidence collected and candidate restored after drills |
| Release | P18.01 evidence review → P17.02 teardown or retention → P18.02 gate sign-off → P18.03 publish | Approved release and cost disposition |

**Shared contracts** · DynamoDB owns the UTC monthly ledger. Redis provides advisory checks and shared controls. Kafka feeds reporting. A paid attempt needs authorization and a durable hold before dispatch. For normal operation, available + reserved + settled equals the configured limit, with each balance nonnegative. An over-bound obligation is an incident requiring the actual amount recorded, admission frozen and reconciliation. An ambiguous outcome retains an owned, visible hold. Replay never repeats a financial effect. Apply these checks to team and configured key limits at every relevant boundary.

## How to update this tracker

1. At the start of a session, read this file, the latest handoff, the linked issue or PR, and the relevant specification sections. Check the worktree, base/head SHAs, and actual GitHub checks. Reuse an active phase branch or PR where appropriate. Leave existing contributor changes intact.
2. Assign a human owner or reviewer and record the branch/base SHA in the phase note. Pick a small PR scope. Record acceptance criteria, affected invariants, test IDs, migration or rollback implications, and an ADR for architectural changes.
3. While implementing, update the checkbox as soon as the listed work has passed its acceptance test. Add a short dated comment keyed to that item in the phase note with what changed, the decisive command and outcome or evidence link, and any decision or limitation. A child checkbox is complete after its own evidence exists. A parent task is complete after all its children pass and its combined acceptance criterion holds.
4. Keep work reviewable. Run the narrow regression first, then the required local checks. Commit with a descriptive message, push the feature branch and open or update a PR. Include the tracker IDs, tests, risk, migration and rollback notes, and sanitized evidence. Open a draft PR early if feedback would help.
5. Resolve both human review and failing checks. After each revision, verify the required GitHub jobs on the latest applicable SHA. Inspect job results and any intentional skips. A required failure, cancellation or unexplained skip leaves the corresponding acceptance item open.
6. Close a phase once its tasks pass, implementation PRs are reviewed and merged, and checks on the resulting base commit succeed. Record the merge run and closure in the next tracker update or a documentation PR. A tracker-only change can reference the verified implementation commit directly. Reopen affected items if a regression invalidates their evidence.
7. Before pausing, update the phase note and **Latest handoff** with task ID, owner, branch/PR, last verified SHA, outcome, next action and blockers. In parallel work keep one row per active branch and preserve other owners' entries. Mark blockers with their unblock condition. Link approved scope changes. Keep this tracker authoritative for status and link historical summaries from it.

**Comment format** · `date | task ID | contributor | verified/blocked/reopened | decision and reason | SHA + command/result or run URL | next step`. Use the phase note for item comments. In code, explain non-obvious invariants, failure handling and migration assumptions beside the relevant logic. Every bug fix includes a regression that reproduces the failure before the fix.

### CI and delivery contracts

At `c37684b`, [CI](https://github.com/COolAlien35/Aperture/blob/c37684b/.github/workflows/ci.yml) and [Security](https://github.com/COolAlien35/Aperture/blob/c37684b/.github/workflows/security.yml) target PRs into main, pushes to main and `codex/**`, and manual runs. Security also runs weekly. An intermediate PR base needs explicit trigger coverage. The integration and security jobs currently build separately. The contracts below define the required end state. Extend existing jobs or share reusable workflows.

| Trigger and owner | Required result |
|---|---|
| PR and main push · P00/P13 | Python services, React dashboard, Prometheus and Grafana, Isolated settlement integration. Include browser smoke after P10. Verify both root test modules, JUnit, branch coverage ≥80% overall and ≥90% on the existing billing/access subset. Include new critical modules in scope. |
| PR, main and weekly · P13 | Secret history, both Python locks, dashboard dependencies, both CodeQL languages, dependency inventories, runtime smoke, SBOM and vulnerability policy. Fail for missing/invalid reports and unapproved high/critical findings. Exceptions need owner, rationale and expiry. |
| Workflow or IaC change · P13/P14 | actionlint, Terraform fmt, backend-free init and validate, IaC policy checks. Trusted plan review only. |
| Hosted PR smoke and scheduled/manual faults · P01–P12 | Isolated Compose project per run, synthetic tenants and providers, bounded readiness, deterministic seeds and timeouts. Always collect sanitized diagnostics and remove the stack. Run focused regressions on PRs and the full fault matrix on the release SHA. |
| Trusted candidate build · P14 | Build once per candidate platform, scan and exercise that artifact in integration, publish with provenance and SBOM. Verify registry digest against the tested artifact and record dashboard asset checksum. |
| Protected manual apply, deploy and rollback · P14/P15 | Apply only the reviewed environment plan. Deploy by digest, wait for stability, verify authenticated persisted usage, roll back on failed smoke and fail the deployment run even after recovery. |
| Manual benchmarks · P16 | Validate target, cap, duration and mock mode before generating traffic. Save samples and independent audit. Fail on correctness errors or invalid measurements. |
| Authorized cleanup · P17 | Check resource scope, archive evidence, remove only approved resources, verify inventory and billing. |
| Protected release · P18 | Verify signed-off candidate, required runs, evidence checksums and digest. Publish the approved version once. A retry verifies existing artifacts before resuming. |

**Local equivalents** · On the cumulative branch run `make bootstrap` then `make test-python-ci` with Redis installed. For React use `npm --prefix dashboard ci` then `make test-frontend`. For monitoring use `make test-alerts test-dashboards` with promtool. Use hosted Docker for integration. [Makefile](https://github.com/COolAlien35/Aperture/blob/c37684b/Makefile)

**Evidence retention** · The reviewed integration job retains artifacts for seven days and image evidence for fourteen. Archive sanitized release evidence before expiry with run ID, tested SHA, environment, timestamps, checksums and durable link. Keep secrets, real prompts and sensitive state out of reports.

### Latest handoff

- **Maintainer** · COolAlien35. The cumulative handoff merged at `74e45fd`. [Integration PR #45](https://github.com/COolAlien35/Aperture/pull/45) · [Original handoff](MAINTAINER_HANDOFF.md)
- **Verified** · Main CI and Security passed on `74e45fd`. GitHub reports active main protection and four main-only environments with independent reviewers. The protected offline rehearsal passed 236 tests. [Main CI](https://github.com/COolAlien35/Aperture/actions/runs/50736340212) · [Main Security](https://github.com/COolAlien35/Aperture/actions/runs/50736340164) · [Ruleset](https://github.com/COolAlien35/Aperture/rules/30095762) · [Staging rehearsal](https://github.com/COolAlien35/Aperture/actions/runs/50740605440)
- **Next item** · P14.02.3, add protected image publication and credentialed operations. Obtain independent cache labels and contributor credit decisions. Exercise failed-check and stale-review enforcement separately.
- **External dependencies** · Approved AWS target, Paid plan for the managed Kafka deployment, region and spend ceiling before provisioning. Provider credentials for bounded live smoke and notification credentials for staging delivery.

## P00 — Establish the integration baseline

**Depends on** · None. **Spec** · §§0–3, 18. **Gates** · G0, G7.

- [x] P00.01 Refresh branch heads, PRs, tests and workflow inventory.
  - [x] P00.01.1 Confirm current main and cumulative candidate SHAs. Compare Team C's remaining history and record which material is adopted, superseded or still needed.
  - [x] P00.01.2 Assign component and review owners. Record authorship and PR links in a contribution log.
  - [x] P00.01.3 Make the dated specification accessible to the team through a stable repository or shared link. Record agreed API, event version, financial units, ownership and migration boundaries before parallel changes.
  - [x] P00.01.4 Capture the original test outcome and a reproducible uncached mock baseline on the first runnable revision. Record unsupported baseline cases and environment for P16.
- [x] P00.02 Establish a reviewed integration base.
  - [x] P00.02.1 Review the cumulative change in logical slices across schema, accounting, gateway, dashboard and infrastructure. Resolve conflicts and uncovered regressions while preserving authorship.
  - [x] P00.02.2 Verify the candidate's failure-propagating CI and Security jobs on the tested PR merge revision and record the PR head SHA. Review the workflow change before relying on the old main check.
  - [x] P00.02.3 Record the agreed integration path and the resulting base SHA for dependent phases. Merge the reviewed cumulative work through PRs.
- [x] **Close P00** when future contributors have a reviewed shared base, reproducible baseline results, and documented ownership.

**Phase note** · [P00 integration review](BASELINE.md#p00-integration-review) records branch selection, contract boundaries and Team C follow-ups. The repository owner delegated component implementation and review for this execution to Codex. That review used the change diff and passing CI, with no independent GitHub approval recorded. [Merged CI](https://github.com/COolAlien35/Aperture/actions/runs/49913102586) · [Security](https://github.com/COolAlien35/Aperture/actions/runs/49913102717).

## P01 — Prove shared-budget admission under contention

**Depends on** · P00. **Spec** · §§2, 5, 11 BUD-01–03/BUD-08. **Gate** · G3. **Priority** · P0.

- [x] P01.01 Extend the hosted test to race real HTTP requests against a fixed tenant cap.
  - [x] P01.01.1 Synchronize requests across independent gateway processes using multiple keys under the same tenant. Include a separate per-key cap case and an exact-boundary case.
  - [x] P01.01.2 Exercise transaction conflicts and ambiguous reservation results. Confirm the gateway dispatches only after a confirmed durable hold.
  - [x] P01.01.3 Hold mock responses behind a barrier until concurrent admission is observed. Verify distinct gateway process IDs, the expected winners for a fixed price and cap, and rejection before dispatch. Release the barrier on timeout and fail an inconclusive run. Include zero, negative, missing and oversized limits or requests.
- [x] P01.02 Prove the accounting result independently.
  - [x] P01.02.1 Record rejected and admitted requests, mock dispatch count, and authoritative available/reserved/settled amounts at the relevant checkpoints.
  - [x] P01.02.2 Drain relay and consumer, verify each dispatched attempt is accounted for once, and check for duplicate charges and unexplained holds. Retain the audit and repeat deterministically.
- [x] **Close P01** when hosted concurrency evidence shows tenant and key caps hold across replicas and the ledger reconciles after drain. Repeat the applicable cases on managed AWS in P15.

**Phase note** · The hosted suite now holds two provider responses while each replica receives a competing request. It checks exact team and key caps, independent replica identities, provider call counts, and drained accounting. Both cases admitted two requests, rejected two before dispatch, and reconciled 82 nano-USD with no outstanding holds on `af03c58`. [Hosted CI](https://github.com/COolAlien35/Aperture/actions/runs/49913526683) · [Security](https://github.com/COolAlien35/Aperture/actions/runs/49913526540). The follow-up repeated both cap cases, verified invalid inputs and simulated a lost DynamoDB acknowledgement after a durable commit. The gateway made no provider call and the uncertain hold remained visible for recovery. PR #18 merged as `83dad86` after review. [Expanded evidence](https://github.com/COolAlien35/Aperture/actions/runs/49914673748) · [Merged CI](https://github.com/COolAlien35/Aperture/actions/runs/49915177184) · [Security](https://github.com/COolAlien35/Aperture/actions/runs/49915177138).

## P02 — Verify rollover, pricing and recoverable holds

**Depends on** · P01. **Spec** · §§2, 5, 11 BUD-04–10. **Gate** · G3. **Priority** · P0.

- [x] P02.01 Exercise UTC rollover and budget changes.
  - [x] P02.01.1 Use a controllable clock to span midnight UTC with an in-flight stream. Verify new admission uses the new month and the original hold settles in its reservation month.
  - [x] P02.01.2 Test concurrent reductions, missing policy, legacy budget migration and repeat-safe migration/rollback. Verify durable team/key limits and the Redis view agree after recovery.
- [x] P02.02 Validate the supported pricing and attempt transitions.
  - [x] P02.02.1 Document price versions, token ceilings, units and rounding. Verify conservative bounds for supported models and reject strict-cap dispatch when a reliable bound is unavailable.
  - [x] P02.02.2 Test duplicate transitions, partial/definitive/unknown charge cases, excessive actual cost, and gateway interruption at reservation and dispatch boundaries. Assert visibility, safe admission and an audited recovery outcome.
  - [x] P02.02.3 Compare randomized transitions and money conversions against an independent reference model. Verify the reconciliation worker detects missing outbox entries and Redis drift.
  - [x] P02.02.4 Persist dispatch intent and version conditional transitions. Inject lost acknowledgements before and after commit. Distinguish authoritative zero from estimated or unavailable counts. Exercise duplicate and conflicting admin resolutions with tenant, owner, age, reason and immutable audit evidence.
  - [x] P02.02.5 Test interrupted migration, restart and rollback on legacy fixtures. Compare balances and key commitments before and after, including a limit reduction below committed spend.
- [x] **Close P02** when hosted rollover and crash evidence, pricing checks and a migration rehearsal preserve the ledger invariants. Link bounded live pricing validation from P15 for final G3 sign-off.

**Phase note** · The hosted UTC test settled one 41 nano-USD charge in each reservation month, with no remaining holds or reconciliation discrepancies. [PR #19](https://github.com/COolAlien35/Aperture/pull/19) · [Hosted audit](https://github.com/COolAlien35/Aperture/actions/runs/49915227419). [PR #21](https://github.com/COolAlien35/Aperture/pull/21) made approval atomic with the monthly balance update, added replay-safe legacy initialization and rollback, and verified lost acknowledgements, stale resize conditions and over-bound recovery. The 299 Python tests passed and the hosted DynamoDB Local run exercised migration, fault and rollover cases. [PR CI](https://github.com/COolAlien35/Aperture/actions/runs/49918368112) · [Merged CI](https://github.com/COolAlien35/Aperture/actions/runs/49918978824) · [Merged Security](https://github.com/COolAlien35/Aperture/actions/runs/49918978831). The [budget runbook](adr/003-durable-holds.md#budget-administration-and-migration) records the limit on legacy imports and the Redis repair procedure. Live provider price and input ceiling validation remains part of P15.

## P03 — Close the streaming lifecycle

**Depends on** · P01, P05. **Spec** · §§4.2, 11 API-02/STREAM-01, 12. **Gates** · G1, G3, G8. **Priority** · P0.

- [x] P03.01 Add hosted client disconnect and slow-client tests.
  - [x] P03.01.1 Disconnect before first output and during SSE. Assert provider and connection cleanup, bounded memory/resource usage, admission slot release, and an auditable settled or pending outcome.
  - [x] P03.01.2 Test malformed/split chunks, idle timeouts, partial output and stalled downstream sends. Verify terminal semantics and absence of midstream replay or failover after output.
- [x] P03.02 Verify deadlines and buffering through a proxy. Record time to first token, full duration and cancellation behavior. Repeat the applicable check through the ALB in P15.
- [x] **Close P03** when the hosted SSE matrix passes and each disconnect or upstream fault has an independently checked ledger outcome.

**Phase note** · 2026-12-17, [PR #25](https://github.com/COolAlien35/Aperture/pull/25) delays the successful finish until the provider's terminal event. Code review was performed in the implementation session and GitHub records no independent approval.

- **P03.01.1** · The hosted disconnects before and during output and the stalled send closed the upstream and released the Redis admission slot. The byte and line limit tests verify bounded reads, and the stalled-send regression checks that the gateway does not read ahead. [Limit tests](../tests/test_provider_limits.py) · [Hosted evidence](https://github.com/COolAlien35/Aperture/actions/runs/49925135998/job/153873858634)
- **P03.01.2** · The split frame was reassembled. Malformed data, premature EOF and provider idle timeout each produced one error finish and one `[DONE]` with no replay or fallback. The unit regression also covers EOF after usage arrives and before the provider terminator. [Streaming tests](../tests/test_streaming.py)
- **P03.02** · NGINX forwarded the first text while the mock provider was paused and forwarded disconnects. One fixture run measured 5,284 ms to first text and 5,453 ms to completion with shortened test deadlines and a deliberate provider pause. P15.02.2 covers the deployed ALB. [Proxy configuration](../integration/stream-proxy.conf) · [Hosted evidence](https://github.com/COolAlien35/Aperture/actions/runs/49925135998/job/153873858634)
- **Close P03** · The independent DynamoDB Local audit verified one settlement of 41 nano-USD and six fault cases with one owned hold and no charge each. PR CI ran 309 Python tests with 86.34% overall and 90.73% billing/access coverage. [PR CI](https://github.com/COolAlien35/Aperture/actions/runs/49925135998) · [Merged CI](https://github.com/COolAlien35/Aperture/actions/runs/49926668272) · [Merged Security](https://github.com/COolAlien35/Aperture/actions/runs/49926668337)

## P04 — Recover from Redis, Kafka and DynamoDB outages

**Depends on** · P01. **Spec** · §§5–6, 11 BUD-07–09/EVENT-02–05, 12. **Gates** · G3, G4, G8. **Priority** · P0.

- [x] P04.01 Restart Redis while gateways remain running.
  - [x] P04.01.1 Verify readiness and paid admission fail safely during loss, recover automatically, and rebuild advisory state from durable records. Cover reconnect/NOSCRIPT and stale state.
- [x] P04.02 Interrupt Kafka and worker processes.
  - [x] P04.02.1 Stop Kafka, verify the durable outbox grows within documented bounds, and assert backpressure when full or too old.
  - [x] P04.02.2 Restart the broker and relay. Crash after publish ack/before mark and after consumer transaction/before offset commit. Verify replay, lag drain and deduplicated reporting.
- [x] P04.03 Exercise DynamoDB unavailability, throttling and ambiguous writes. Verify safe dispatch and offset behavior, recovery after return, and observable outstanding holds.
- [x] **Close P04** when the hosted fault suite records recovery timing, restores its environment and finishes with an independent audit of balances, outbox and projection.

**Phase note** · 2026-12-17, P04.01/P04.01.1 verified in [PR #27](https://github.com/COolAlien35/Aperture/pull/27). Both gateways stayed live, returned 503 for readiness and paid chat during Redis loss, and recovered with the same container and process start identities. The drill forced a Lua script flush, corrected a stale low snapshot from DynamoDB and blocked an excess request even with a stale permissive snapshot. The independent audit found three settlements totaling 123 nano-USD and zero remaining holds. This fixture took four seconds from Redis start to audited recovery. The local Python CI target passed 312 tests and 91.02% billing/access coverage. GitHub records no independent reviewer approval. [Hosted audit](https://github.com/COolAlien35/Aperture/actions/runs/49928613910/job/153885913923) · [Merged CI](https://github.com/COolAlien35/Aperture/actions/runs/49929216460) · [Merged Security](https://github.com/COolAlien35/Aperture/actions/runs/49929216621)

- **P04.02.1** · 2026-12-17, [PR #29](https://github.com/COolAlien35/Aperture/pull/29) reserves delivery capacity atomically with each new hold. The hosted Kafka outage filled the two-slot fixture cap and blocked two more requests across both gateways before provider dispatch. The Python regression verified the oldest pending entry also blocks admission past the configured age. Default limits and upgrade order are recorded in the [relay runbook](adr/004-settlement-relay.md).
- **P04.02.2** · The relay process exited after Kafka acknowledged a record. The resumed workers committed offsets for three deliveries of two events and retained one projection per event. The existing consumer-restart drill also exited after writing the projection and before committing the offset, then replayed without a second charge. The Kafka fixture took 24 seconds from broker restart through audit. A third paid request succeeded after the backlog drained. Its final ledger settled 123 nano-USD across three requests with zero holds and zero occupied slots. [Hosted audit](https://github.com/COolAlien35/Aperture/actions/runs/49932567230/job/153899688740)
- **P04.03** · The DynamoDB Local pause blocked gateway dispatch and left the consumer offset uncommitted. DynamoDB completed the timed-out projection transaction after resume. Replay advanced the offset to 1 with one usage row and one reporting charge. An injected reservation throttle created zero attempts or provider calls, and the next request settled 41 nano-USD. The recovery probe completed in 6,980 ms. Separate lost-acknowledgement cases retained one owned hold and zero charges each. [Hosted audit](https://github.com/COolAlien35/Aperture/actions/runs/49932567230/job/153899688740)
- **Close P04** · The hosted workflow restored both dependencies, compared balances, outbox, Kafka offsets and reporting projections, and removed the disposable stack. The Python CI target passed 313 tests and 90.87% billing/access coverage. GitHub records no independent reviewer approval. [PR CI](https://github.com/COolAlien35/Aperture/actions/runs/49932567230) · [Merged CI](https://github.com/COolAlien35/Aperture/actions/runs/49933361544) · [Merged Security](https://github.com/COolAlien35/Aperture/actions/runs/49933361569)

## P05 — Enforce request size, rate and concurrency limits

**Depends on** · P00. **Spec** · §§4.1, 8, 11 API-03. **Gate** · G2. **Priority** · P0.

- [x] P05.01 Define limits, errors and failure behavior for body bytes, tokens, queue depth, per-key and tenant rates, and in-flight requests.
  - [x] P05.01.1 Enforce size limits before paid admission, including streamed or chunked inputs.
  - [x] P05.01.2 Enforce atomic shared rate and concurrency limits across replicas. Cover cancellation, lease expiry, dependency failure and safe recovery.
- [x] P05.02 Test exact limits, rejection paths, tenant/key independence and cache hits. Verify bounded queues, sanitized OpenAI-style errors, and zero paid calls on rejected requests.
- [x] **Close P05** when tests prove the documented limits across multiple replicas and confirm cleanup after cancellation.

**Phase note** · The [API documentation](API.md#shared-chat-admission) records the defaults, operator settings, and limits of Redis recovery. [PR #23](https://github.com/COolAlien35/Aperture/pull/23) uses one Redis operation for tenant and key limits and holds concurrency slots through the response. Hosted tests verified two replicas, byte and rate rejection, five paid calls for five accepted requests, a reconciled ledger, and admission on a peer after SSE disconnection. Local tests verified cache-hit accounting, Redis script reload, lease expiry and request timeout cleanup. [Hosted evidence](https://github.com/COolAlien35/Aperture/actions/runs/49921607854) · [Security](https://github.com/COolAlien35/Aperture/actions/runs/49921607757).

## P06 — Finish permissions, key migration and security documentation

**Depends on** · P00. **Spec** · §§4.1, 8, 11 AUTH-01–04. **Gate** · G2. **Priority** · P0.

- [x] P06.01 Complete the developer/team-lead/admin matrix for models, governance, budget changes, usage and keys.
  - [x] P06.01.1 Verify malformed input, disallowed models, wrong roles and cross-tenant access deny before reservation. Cover key revocation across replicas and during dependency loss.
  - [x] P06.01.2 Test deployed-origin configuration, trusted proxy behavior, redirect rules and session/CSRF controls where applicable. Verify log redaction and unavailable dependency behavior.
- [x] P06.02 Rehearse legacy-key migration and credential rotation.
  - [x] P06.02.1 Verify one-time secret display, versioned hash/pepper handling as applicable, revocation, rollback, and local/staging seed isolation. Use synthetic keys in tests.
  - [x] P06.02.2 Complete the threat model, incident and key-rotation runbooks, vulnerability exception procedure and reporting contact.
- [x] **Close P06** when the authorization matrix and migration rehearsal pass, security findings are resolved or approved under policy, and evidence confirms protection of tenant data and credentials.

**Phase note** · 2026-12-17, [PR #31](https://github.com/COolAlien35/Aperture/pull/31) makes budget decisions Admin-only and binds paid reservations and privileged mutations to current key authorization. Team leads retain same-tenant reporting and proposal access.

- **P06.01.1** · Hosted tests exercised three roles, two tenants and two gateways. Three authorized requests settled 123 nano-USD. Invalid and expired keys, a prohibited model, malformed requests and wrong-tenant or wrong-role actions produced no holds or provider calls. The peer rejected a revoked key. The DynamoDB outage drill verified fail-closed behavior during loss and rejection after recovery. Local regressions cover role changes during a hold and revocation before a budget decision transaction. [Hosted audit](https://github.com/COolAlien35/Aperture/actions/runs/49936199669/job/153912210617)
- **P06.01.2** · CI tested explicit dashboard origins, disallowed origins, forwarded-header handling, canonical paths, cookie-only denial and credential-free validation errors. The provider redirect regression verified one outbound request. The gateway launcher disables URL access logging. P15 covers the deployed AWS ingress. [Security guide](SECURITY.md)
- **P06.02.1** · The synthetic rotation rehearsal rejected raw-key metadata, issued a replacement v1 credential with one-time display and revoked the previous v1 key. The table and key listing excluded active bearer tokens. Schema initialization now requires explicit local opt-in for demo seeding and rejects remote seed endpoints. [Migration rehearsal](../tests/test_key_admin.py) · [Rotation runbook](adr/001-virtual-key-lookup.md)
- **P06.02.2 / closeout** · The security guide links the threat model, key and incident procedures, reporting contact and exception policy. The Python CI target passed 324 tests with 91.23% billing/access coverage. Security passed and the repository reported zero open code-scanning alerts at merge. GitHub records no independent reviewer approval. [PR CI](https://github.com/COolAlien35/Aperture/actions/runs/49936199669) · [Merged CI](https://github.com/COolAlien35/Aperture/actions/runs/49936932834) · [Merged Security](https://github.com/COolAlien35/Aperture/actions/runs/49936932824)

## P07 — Account for multiple attempts and pending-to-priced transitions

**Depends on** · P02. **Spec** · §§2, 5–6, 11 BUD-04/EVENT-01–04. **Gates** · G3, G4. **Priority** · P0.

- [x] P07.01 Version request, attempt and event identity.
  - [x] P07.01.1 Give each authorized billable attempt an independent hold. Persist provider, model, price version and outcome.
  - [x] P07.01.2 Document client retry semantics. If supporting the optional Idempotency-Key, test simultaneous retries, tenant scope, payload conflicts, retention and stream replay policy. Always enforce internal attempt and settlement idempotency.
  - [x] P07.01.3 Define versioned event fields and transitions. Distinguish request, attempt and immutable event IDs, currency, amount, pricing version, status, timestamps and trace context. Validate older fixtures and detect same-ID payload conflicts.
  - [x] P07.01.4 Commit settlement and outbox atomically. Fence expired relay leases, require broker acknowledgement before delivery marking, and bound retries. Test an indexed, paginated backlog with concurrent workers and verify no hot-path full-table scans.
- [x] P07.02 Apply late pricing and replay safely.
  - [x] P07.02.1 Atomically apply pending-to-priced updates exactly once to reporting. Verify out-of-order updates, conflicting event payloads and duplicate messages.
  - [x] P07.02.2 Rehearse legacy marker and event compatibility, including mixed-version consumers, rollback and large duplicate batches.
  - [x] P07.02.3 Keep reporting separate from budget mutations. Compare the ledger to an independent mock dispatch and charge journal by attempt ID. Inject a missing attempt, duplicate projection, conflicting payload and stale pending count separately. Each must fail the checker with a machine-readable discrepancy.
- [x] **Close P07** when tests and the independent audit reconcile multiple attempts, pending counts, priced updates, and retries to single logical effects.

**Phase note** · Record the schema/version decision, compatibility rehearsal and audit here.

- **P07.01.1 / P07.01.2** · The gateway assigns a distinct attempt ID at admission and retains the logical request ID in the ledger and reporting. The local two-attempt regression reconciled 77 nano-USD. Hosted integration verified separate IDs through concurrent gateway calls, SSE, replay and rollover. The API documents that a client retry is a new submission and SSE cannot be replayed. [Merged CI](https://github.com/COolAlien35/Aperture/actions/runs/49969867549) · [Merged Security](https://github.com/COolAlien35/Aperture/actions/runs/49969867658)
- **P07.01.3** · Version 1 settlement events carry request, attempt and event IDs, provider and price version, USD nano-units, usage source, reservation month, settlement timestamp and trace context. The consumer validates explicit versions before projection and preserves the replay digest of historical payloads. [Event contract](adr/002-consumer-projection.md) · [Merged PR #33](https://github.com/COolAlien35/Aperture/pull/33)
- **P07.01.4** · The relay uses the existing DynamoDB GSI to page due settlements, fences the sent mark with an unexpired lease and pauses delivery after 12 unconfirmed sends. Local regressions exercised concurrent workers, pagination, expiration, legacy indexing and resumption with the same event ID. Hosted CI verified that a post-acknowledgement crash produced three deliveries for two charges. [Merged PR #34](https://github.com/COolAlien35/Aperture/pull/34) · [Merged CI](https://github.com/COolAlien35/Aperture/actions/runs/49970864916) · [Upgrade and recovery](adr/004-settlement-relay.md#upgrade-and-recovery)
- **P07.02.1** · Hosted Kafka and DynamoDB Local reconciled duplicate pending and priced events in both arrival orders to two priced rows, 82 nano-USD and zero pending usage. Local regressions rejected conflicting events and verified that the authoritative budget did not change.
- **P07.02.2** · Hosted CI replayed 100 historical messages without changing totals, ran the previous and new consumers in one group, and rolled back the worker on compatible messages. The previous worker rejected the new pending transition without committing its offset. The updated worker resumed at that offset and settled both fixtures.
- **P07.02.3** · The mock provider's dispatch journal reconciled two attempts and 82 nano-USD independently of DynamoDB. The audit rejected a missing attempt, duplicate usage, conflicting charge and stale pending count with machine-readable discrepancies. [Hosted reporting and audit](https://github.com/COolAlien35/Aperture/actions/runs/49971060313/job/154029151081) · [Ledger audit](LEDGER_AUDIT.md)
- **Closeout** · The Python CI gate passed 348 tests with 91.91% billing/access coverage. The gateway continues to retain ambiguous attempts as durable holds. Versioned pending messages enter through the reporting consumer, as exercised by the hosted producer fixture. GitHub recorded no independent approval on the implementation PRs. [Merged PR #35](https://github.com/COolAlien35/Aperture/pull/35) · [Merged CI](https://github.com/COolAlien35/Aperture/actions/runs/49971706498) · [Merged Security](https://github.com/COolAlien35/Aperture/actions/runs/49971706470)

## P08 — Quarantine poison messages and protect replay

**Depends on** · P04, P07. **Spec** · §§6, 11 EVENT-04–05, 12. **Gate** · G4. **Priority** · P0.

- [x] P08.01 Define version and error classification, retry limits, quarantined metadata, retention, partition key and replay permissions.
  - [x] P08.01.1 Exercise malformed and unknown-version events. Record sanitized metadata and advance an offset only after durable processing or acknowledged quarantine. Verify contiguous commits during rebalance.
  - [x] P08.01.2 Test failed quarantine delivery and operator replay with original identity. Verify safe handling of expired replay windows and alert on oldest pending/DLQ.
- [x] **Close P08** when hosted poison/rebalance/replay evidence shows every event is delivered, pending or quarantined with a traceable outcome and no double-counted charge.

**Phase note** · Record DLQ policy, replay runbook and hosted evidence here.

- **P08.01** · The reporting consumer classifies raw records at their source offsets, acknowledges metadata-only quarantine before committing poison records and leaves transient projection failures pending. The replay command verifies source identity, digest and retention before publishing the original bytes and key. The collector reports oldest retained quarantine age. [Quarantine and replay runbook](KAFKA_QUARANTINE.md)
- **P08.01.1** · Hosted Kafka kept the group at offset 1 while the quarantine topic was missing. Once the topic was available, malformed, unsupported and conflicting records produced sanitized broker-acknowledged envelopes. A real group rebalance occurred after a durable projection and before offset commit. The workers resumed from committed offsets and reached offset 9 with three projected charges totaling 123 nano-USD.
- **P08.01.2** · The hosted operator replay refused an expired source record and republished the valid source bytes, key and partition within the replay window. Prometheus fixtures verified the retained-quarantine age alert, and local tests covered broker timeout exhaustion and revoked-offset fencing. The alert remains active while old reviewed records are retained. Hosted tests used a disposable local broker. Staging permissions remain part of P14/P15. [Hosted drill](https://github.com/COolAlien35/Aperture/actions/runs/49974772816/job/154041402646)
- **Closeout** · The Python CI gate passed 363 tests with 91.80% billing/access coverage. GitHub recorded zero independent approvals. [Merged PR #37](https://github.com/COolAlien35/Aperture/pull/37) · [Merged CI](https://github.com/COolAlien35/Aperture/actions/runs/49975526195) · [Merged Security](https://github.com/COolAlien35/Aperture/actions/runs/49975526182)

## P09 — Validate provider contracts and failover across replicas

**Depends on** · P03, P06, P07. **Spec** · §§4.2, 11 API-01–02/ROUTE-01–03. **Gates** · G1, G3, G8.

- [x] P09.01 Verify OpenAI SDK calls against mock OpenAI and Anthropic adapters in JSON and SSE. Check role mapping, aliases, finish reason, usage, unsupported options and error translation.
- [x] P09.02 Prove multi-replica breaker and failover behavior.
  - [x] P09.02.1 Test transient vs permanent errors, Retry-After, deadline/jitter, bounded attempts and all-providers-down behavior.
  - [x] P09.02.2 Verify one half-open probe across replicas, stale lease fencing and safe shared-state loss.
  - [x] P09.02.3 Verify fallback authorization and a separate provider-specific durable hold. Preserve uncertain outcomes.
- [x] **Close P09** when the dual-provider contract and cross-replica fault matrix pass. Keep credentialed provider smoke as P15 evidence.

**Phase note** · 2026-12-17, [PR #39](https://github.com/COolAlien35/Aperture/pull/39) adds OpenAI SSE fallback when routing selects it before dispatch.

- **P09.01** · The official OpenAI Python SDK exercised JSON and SSE through both mock adapters. Tests verified the `gpt-4o` alias, system and developer role translation, terminal usage, unsupported options and partial-stream errors. [SDK contract tests](../tests/test_provider_contract.py) · [Chat API](API.md)
- **P09.02.1–P09.02.2** · Permanent upstream 400 responses left the breaker failure count clear. A 429 with a 45-second Retry-After opened the shared cooldown. The hosted drill verified one probe across two gateways, rejected an expired probe's completion and returned 503 without reserving when both routes were unavailable. Local regressions exercised shared Redis loss and bounded connection retry backoff. [Hosted drill](https://github.com/COolAlien35/Aperture/actions/runs/49977509491/job/154050563308) · [Breaker policy](adr/007-shared-breakers.md)
- **P09.02.3 / closeout** · Denied fallback made zero new holds. The independent provider journal and ledger audit reconciled eight attempts, with 149 nano-USD settled across four attempts and 1,080 nano-USD reserved across four intentionally uncertain attempts. It reported zero discrepancies. Local CI passed 369 tests with 91.80% billing/access coverage. GitHub recorded no independent reviewer approval. [PR CI](https://github.com/COolAlien35/Aperture/actions/runs/49977509491) · [Merged CI](https://github.com/COolAlien35/Aperture/actions/runs/49978447174) · [Merged Security](https://github.com/COolAlien35/Aperture/actions/runs/49978447153)

## P10 — Prove clean-clone setup and dashboard workflows

**Depends on** · P00 for setup, P06 for role-sensitive browser tests, P09 for final API smoke. **Spec** · §§3, 7.2, 11 DASH-01, 14. **Gates** · G0–G2.

- [x] P10.01 Reproduce local mock mode from a clean checkout.
  - [x] P10.01.1 Validate pinned toolchains and dependencies, explicit local/test/staging configuration, readiness/liveness, loopback bindings, deterministic schema/seed and repeatable cleanup. Separate deploy configuration from local defaults.
  - [x] P10.01.2 Exercise setup, authenticated SDK requests, and persisted usage. Document supported platforms, equivalent Make targets, demo keys and provider feature matrix.
- [x] P10.02 Add a hosted browser suite with synthetic tenant fixtures.
  - [x] P10.02.1 Verify budget/reserved/settled/available display, freshness, pagination and usage filters. Cover loading, empty, error and basic accessibility states.
  - [x] P10.02.2 Verify key creation/one-time reveal, role and cap edits, revoke and cross-tenant denials. Verify clear separation of estimated cache savings and actual spend in labels.
  - [x] P10.02.3 Choose and document dashboard hosting and protected API origin. Exercise staging origin and browser smoke in P15.
- [x] **Close P10** when a clean checkout reproduces persisted mock usage and the browser suite passes for the documented roles.

**Phase note** · 2026-12-17, [PR #41](https://github.com/COolAlien35/Aperture/pull/41) adds the clean-checkout demo and Chromium gate.

- **P10.01** · Hosted Ubuntu 24.04 amd64 built the static assets and started the mock stack from a fresh checkout. The OpenAI SDK checked liveness and readiness, then verified a 41 nano-USD charge in the tenant dashboard. The job removed the disposable containers, networks and credential file. [Demo runbook](DEMO.md) · [Hosted evidence](https://github.com/COolAlien35/Aperture/actions/runs/49980738401/job/154061036183)
- **P10.02.1–P10.02.2** · Three Chromium scenarios passed. Coverage includes exact balances, loading and error feedback, filters, pagination, keyboard focus, key issuance and reveal, role and cap updates, revocation and tenant isolation. The table labels billed usage as actual charges. The follow-up budget view explicitly marks estimated savings unavailable because hit audits store no avoided price. P11 owns cache savings measurements. [Browser evidence](https://github.com/COolAlien35/Aperture/actions/runs/49980738401/job/154061036183)
- **P10.02.3 / closeout** · The runbook records same-origin HTTPS hosting through an ingress with a private gateway origin. The demo verifies the same API path on loopback. P15 owns live staging ingress and browser smoke. All 27 PR checks passed. GitHub recorded no independent reviewer approval. [Merged CI](https://github.com/COolAlien35/Aperture/actions/runs/49982293059) · [Merged Security](https://github.com/COolAlien35/Aperture/actions/runs/49982293037)

## P11 — Validate semantic cache quality and net savings

**Depends on** · P05, P06. **Spec** · §§7.1, 11 CACHE-01–03, 13. **Gate** · G5.

- [x] P11.01 Implement and validate the planned versioned embedding model and compatible vector index against an exact similarity baseline, or document an approved scope change. The existing ten-concept glossary is a narrow baseline.
  - [x] P11.01.1 Confirm isolation by tenant and compatible request attributes, sensitive/time-dependent exclusion, opt-out, TTL, eviction, stampede fencing and audit behavior.
  - [x] P11.01.2 Validate timeout/outage and corrupt-cache behavior. Confirm a safe uncached path still enforces auth, rate and budget controls.
- [ ] P11.02 Build a human-reviewed corpus with separate tuning and evaluation splits and hard negatives.
  - [x] P11.02.1 Report sample size, exact and semantic hit rates, precision, false hits, coverage and latency across three thresholds against the preliminary 98% precision target.
  - [x] P11.02.1 Prepare the [unlabeled review worksheet](CACHE_EVALUATION.md#independent-reviewer-worksheet) and disagreement checks.
  - [x] P11.02.1 Record the maintainer's approval of the [glossary acceptance criteria](CACHE_EVALUATION.md#december-23-worksheet-and-regression).
  - [ ] P11.02.1 Obtain independent corpus review before confirmatory evaluation.
  - [x] P11.02.2 Matched mock baseline, provider call reduction, [cost sensitivity](CACHE_COST.md) and isolation tests.
  - [ ] P11.02.2 Measure representative net savings with actual avoided charges and incremental matching, embedding, storage and infrastructure costs.
- [ ] **Close P11** when the agreed quality threshold and isolation tests pass and measurements with methodology, cost and limitations are published.

**Phase note** · 2026-12-17, the gateway uses the 20-concept `glossary-en-v2` local embedding and a bounded Redis index with up to five independently expiring phrasings per compatible group. The unit suite compares the sparse matcher with exhaustive dense cosine and exercises cache isolation and safe bypass. All 372 local Python tests and 27 PR checks passed. GitHub recorded no independent reviewer approval. [PR #43](https://github.com/COolAlien35/Aperture/pull/43) · [Main CI](https://github.com/COolAlien35/Aperture/actions/runs/49984826316) · [Main Security](https://github.com/COolAlien35/Aperture/actions/runs/49984826260)

- **P11.02 preliminary evidence** · At 0.94, the 36-pair synthetic evaluation observed 6 exact hits, 10 semantic hits and zero false hits. Each hosted mode replayed 72 requests. The provider received 72 uncached, 66 exact-mode and 56 semantic-mode calls. Every cache hit had a zero-cost audit. [Methodology and measurements](CACHE_EVALUATION.md)
- **P11.02 criteria approval** · On December 23, 2026, COolAlien35 approved the existing 0.94 cutoff, at least 98% observed precision, at least one semantic hit, and zero isolation violations. The submitted worksheet matched all 46 corpus labels. Its recorded method was AI-assisted and non-blind, with human review reported by COolAlien35. [Worksheet and regression record](CACHE_EVALUATION.md#december-23-worksheet-and-regression)
- **P11.02 remaining evidence** · Independently review the corpus labels and calculate net savings on a representative workload with managed infrastructure and actual provider prices.

## P12 — Validate instrumentation, alerts and shutdown

**Depends on** · P08, P09. **Spec** · §§8, 11 OPS-01–02, 12. **Gate** · G8.

- [x] P12.01 Exercise trace propagation from gateway to relay/Kafka to consumer with a collector. Verify structured, redacted logs and bounded metric labels and sampling.
- [x] P12.02 Validate dashboard rendering and operational thresholds.
  - [x] P12.02.1 Include gateway, provider, cache, ledger, outbox, Kafka, DLQ, infrastructure and cost signals. Define reporting lag and reconciliation objectives.
  - [x] P12.02.2 Link alarms to runbooks and test notification routing with an isolated receiver. Hosted results below. Staging delivery tracked in P15.02.2.
- [x] P12.03 Test readiness on SIGTERM, bounded stream drain, pool closure and persisted uncertain attempts. Document shutdown and ALB timing assumptions.
- [x] **Close P12** when hosted instrumentation, alert rules, dashboards and shutdown checks pass and the staging verification cases are recorded for P15.

**Phase note** · 2026-12-17 · P12.01 · Codex · [Hosted OTLP verification](https://github.com/COolAlien35/Aperture/actions/runs/50081540280/job/154403348235) passed as a step on `d125384` before the job was cancelled. JSON and SSE produced two sampled roots, two relay publications and three consumer projections including replay. The [fixture](INTEGRATION.md#settlement-trace-verification-p1201) checks log correlation and metric labels with worker root sampling disabled. Local `make test-python-ci` passed 375 tests including three verifier regressions. P15 must repeat with a deployed collector.

**P12.02.2** · 2026-12-17 · Codex · [Hosted routing drill](https://github.com/COolAlien35/Aperture/actions/runs/50083398628/job/154409897104) at `1b27a9b` verified six critical and four warning alerts, each firing and resolving with its runbook. Local `make test-python-ci` passed 377 tests. The [test configuration](ALERTS.md#hosted-notification-drill) has no external recipients. New alarms must pass the same drill.

**P12.02.1 and P12.02** · 2026-12-17 · Codex · [Hosted monitoring](https://github.com/COolAlien35/Aperture/actions/runs/50086086757/job/154419819816) at `0bc2588` passed 81 query cases, alert fixtures, loopback routing and Chromium rendering of 37 panels. Local `make test-python-ci` passed 378 tests. [Reporting and reconciliation objectives](GRAFANA.md#operating-objectives) are initial targets. P15 must validate deployed sources, managed infrastructure, AWS costs and redacted staging screenshots. The new settled spend gauge reuses the existing scan. No migration is needed. Revert collector and panel changes together.

**P12.03** · 2026-12-17 · Codex · [Hosted SIGTERM drill](https://github.com/COolAlien35/Aperture/actions/runs/50093558769/job/154445933710) at `48b5156` exited in 15.18 seconds. Readiness and admission returned 503 while liveness returned 200. One stream settled, one retained a recoverable hold and shared clients closed. Local `make test-python-ci` passed 381 tests. The separate demo job hit a registry timeout fetching Redis. [Timing and staging checks](INTEGRATION.md#gateway-shutdown-p1203) cover P15. Roll back using the previous gateway image. No schema changes.

**P12 closure · 2026-12-21** · On c86186d, [integration](https://github.com/COolAlien35/Aperture/actions/runs/50726700911/job/156531084332) passed OTLP lineage, log and metric checks plus SIGTERM admission, drain and uncertain billing. [Monitoring](https://github.com/COolAlien35/Aperture/actions/runs/50726700911/job/156531083785) passed alert fixtures, routing, resolution and dashboard rendering. P15.02.2 records the live verification cases. G8 remains open.

## P13 — Enforce repository governance and CI

**Depends on** · P00 for final enforcement. Start workflow review during P00. **External** · GitHub repository administrator. **Spec** · §§0, 10, 17. **Gate** · G7.

- [ ] P13.01 Protect the integration/main path.
  - [x] P13.01.1 Prepare the [ruleset proposal and read-only comparison](CI.md#read-only-main-rules-check).
  - [x] P13.01.1 Add oki-dokii and xerlixx alongside COolAlien35 to existing CODEOWNERS paths.
  - [ ] P13.01.1 Require review and green checks, block direct/force pushes, and verify stale-review behavior.
  - [ ] P13.01.2 Exercise a required check failure and verify merge is blocked. Verify a corrected candidate can pass. Record required job names and resulting checks.
- [ ] P13.02 Review workflow safety and quality.
  - [ ] P13.02.1 Confirm minimal permissions, pinned actions, dependency update rules, timeouts, cancellation/concurrency, log redaction, artifact retention and always-run cleanup.
  - [ ] P13.02.2 Verify Python, frontend, monitoring and hosted integration jobs propagate failures, maintain reviewed coverage floors, and publish JUnit/coverage. Verify secrets, dependency scans, CodeQL, image scan and SBOM policies.
  - [ ] P13.02.3 Set up protected staging environment and trusted image build/publish and deploy contracts. Implement credentialed workflows with P14/P15, using reusable jobs where appropriate.
  - [ ] P13.02.4 Test PR synchronization, actual target branches, fork-safe and docs-only changes, and merge queue events if enabled. Ensure required checks always report. Verify a failed, missing, canceled or unexpectedly skipped dependency blocks the gate, including matrix children and piped commands. Run actionlint on workflow changes.
  - [ ] P13.02.5 Use read-only PR jobs without deployment credentials. Cancel superseded PR runs, preserve evidence for protected candidates, and serialize environment mutations without mid-deploy cancellation. Verify the workflow reports cleanup failures.
  - [ ] P13.02.6 Wire the full hosted fault suite to trusted scheduled and manual runs. Exercise a failing scenario and verify cleanup, bounded retries and accessible evidence. Keep a fast subset on PRs.
- [ ] **Close P13** when GitHub demonstrably enforces review and required checks and trusted/untrusted workflow boundaries are verified. Final OIDC and rollback proof is required in P15 for G7.

**Phase note** · 2026-12-17 · P13.01.1, P13.01.2 and P13.02.4 · Codex · GitHub reported main unprotected and no active rules. The connected account has push access without admin permissions. GitHub returned no CODEOWNERS validation errors on `0670578`. The repository owner is the initial reviewer pending independent maintainer assignment. [Admin handoff and required checks](CI.md#required-checks-and-administrator-handoff).

The [lint job](https://github.com/COolAlien35/Aperture/actions/runs/50096056966/job/154455042624) caught two unquoted shell expansions. The [CI gate](https://github.com/COolAlien35/Aperture/actions/runs/50096056966/job/154460228287) failed with all five other dependencies green. The [Security gate](https://github.com/COolAlien35/Aperture/actions/runs/50096057024) passed with eight successful checks. The fix passes two quoted container IDs to Docker. Local policy tests exercise failed, canceled, missing and skipped dependencies. Branch pushes cannot demonstrate blocked merges or stale approval dismissal. Keep P13 open until ruleset and PR testing, protected environments and trusted fault runs are verified.

**P13.02.1, P13.02.4–6** · 2026-12-17 · Codex · [CI](https://github.com/COolAlien35/Aperture/actions/runs/50099739352) and [Security](https://github.com/COolAlien35/Aperture/actions/runs/50099739211) passed on `490f41e`. Both read-only scans ran and publication was skipped as intended. The full feature push produced a verified cleanup receipt. Local `make test-python-ci` passed 394 tests including simulated cleanup failures. [Workflow policy](CI.md#integration-scope) retains smoke on PRs and adds weekly and manual full runs on main. GitHub still needs to exercise PR synchronization, fork, queue, main publishing and [intentional failure cleanup](INTEGRATION.md#fault-and-cleanup-runs). No staging environment or ruleset changes were made.

**P13.02.3** · 2026-12-17 · Codex · [Staging contract](STAGING.md) and 29 offline tests cover review, plan expiry, account and revision binding, image identity, checksums, tag conflicts and rollback prerequisites. `make test-python-ci` passed 423 tests. The read-only GitHub audit found no active main protection and no visible staging environment. The connected account cannot configure these controls. Keep the item open until independently approved settings pass verification. Trusted build, signature verification and AWS operations remain P14/P15 work.

## P14 — Build and review AWS infrastructure as code

**Depends on** · P00. Planning and code can proceed while application phases run. **Spec** · §§9–10, 16. **Gates** · G6, G7, G11.

- [ ] P14.01 Design and implement one-region staging topology.
  - [x] P14.01.1 Define VPC/subnets, security groups, HTTPS ALB/TLS, private service connectivity, egress, dashboard hosting, secrets and task IAM.
  - [x] P14.01.2 Define DynamoDB Standard with provisioned capacity within the account’s available free-tier allocation, including indexes, alongside the DynamoDB schema and encryption, Redis or Valkey persistence/eviction settings, MSK durability/TLS/IAM, retention and CloudWatch tooling. Check the cost of any added backup features before enabling them.
  - [x] P14.01.3 Define independent ECS gateway, relay, consumer and reconciliation services/tasks. Configure at least two gateway tasks, bounded scaling, health/drain settings, and environment-specific defaults.
  - [ ] P14.01.4 Pin Terraform and providers, commit the lockfile and bootstrap private encrypted, versioned and locked remote state separately. Test environment validation, two-AZ routing, DNS/certificate inputs and service-specific permissions. Keep state and saved plans private.
  - [x] P14.01.5 Align endpoint settings across gateway, workers, scripts and Compose. Reject local credentials/endpoints, debug settings and legacy seeds in AWS mode. Verify Redis TLS and reconnect, Kafka auth refresh, and cloud SDK credentials with controlled fixtures.
- [ ] P14.02 Implement trusted image/deployment workflows and infrastructure checks.
  - [x] P14.02.1 Run Terraform fmt/validate, IaC scan and actionlint. Review protected state, least-privilege GitHub OIDC trust, immutable ECR image/SBOM/provenance, serialized deployments and rollback inputs.
  - [x] P14.02.2 Document [cost estimate, allowed resources/tags, migration order, safe cleanup and rollback](STAGING_PLAN.md).
  - [ ] P14.02.2 Live review · Validate the calculator estimate and quotas and prepare a reviewed saved plan for the approved account, region and budget when access is available.
  - [x] P14.02.3 [Dry-run contracts](STAGING.md#p14023-staging-operations) for build, apply, deployment, rollback and cleanup with separate role identities, exact OIDC trust and rejection tests.
  - [ ] P14.02.3 Live integration · Provision protected identities after approval, implement credentialed adapters and verify end-to-end deployment, recovery and cleanup. The rehearsal uses fixtures only.
  - [x] P14.02.4 [Release validation](STAGING.md#p14024-release-validation) before candidate selection and publication. Dry runs cover missing evidence, superseded attempts, wrong digests, conflicting tags and safe retries. P18 retains live approval and publication.
- [ ] **Close P14** when IaC and workflows pass PR checks and the reviewed design defines provisioning, rollback and teardown. Apply authorization is recorded in P15.

**Phase note** · 2026-12-17 · P14.01.1 and P14.01.4 · Codex · [Network design and boundaries](../infra/terraform/README.md). Hosted Terraform validation passed with mocked AWS on `68c2a1d`. Five Node fixtures exercise dashboard path handling. The branch defines two-zone routes, security groups, HTTPS ingress, CloudFront with private S3, empty secret containers and distinct task identities. Leave P14.01.1 open for scoped runtime policies against P14.01.2–3 ARNs. Live remote state bootstrap, IaC scanning, cost approval, real TLS and connectivity tests remain open. No live plan or apply.

**P14.01.1 follow-up · 2026-12-21** · The [runtime policies](../infra/terraform/README.md#dashboard-and-identities) now reference ledger, cache, topic, consumer group, secret, image and log resources. The [Terraform job](https://github.com/COolAlien35/Aperture/actions/runs/50726700911/job/156531084350) passed mock planning, formatting and scans of both roots. Remote state bootstrap and runtime verification remain open.

**P14.01.2** · 2026-12-17 · Codex · [Managed data definitions](../infra/terraform/README.md#managed-data-and-monitoring). Terraform mock tests passed on `ee32ed9`, including excess capacity and wrong-account alarm rejection. Local `make test-python-ci` passed 423 tests. No new backup features enabled. Recheck actual unused capacity, sizing, costs, subscription and regional engine support before apply. The topic contract still requires a private initializer. No cloud resources, subscriptions or data were created.

**P14.01.3** · 2026-12-18 · Codex · [Fargate services](../infra/terraform/README.md#fargate-services) define four task families, execution permissions, private networking, bounded scaling, rolling rollback and service floor alarms. Local Python suite passed 423 tests. Hosted plan fixtures include image-free bootstrap, private services, tag rejection and empty price rejection. P15 must prove placement, workload health, scaling and rollback on the deployed digest.

**P14.01.4** · 2026-12-18 · Codex · [Bootstrap and migration runbook](../infra/bootstrap/README.md). Both roots validate with matched provider locks. Three bootstrap and nineteen staging mock plans passed on `ca0b86f`. Local Python suite passed 426 tests. State uses a separate versioned S3 bucket and native lock file. Keep this item open until an approved administrator provisions the backend and verifies live access, versioning and concurrent writer exclusion. No AWS plan, migration or apply occurred.

P14.01.5 uses the SDK credential chain for staging DynamoDB, TLS and per-connection IAM signing for Valkey, and shared MSK IAM token refresh for relay and consumer. See [runtime settings](../infra/terraform/README.md#kafka) and [controlled fixtures](../tests/test_cloud_clients.py). Compose keeps its local defaults. Private topic provisioning still requires a separate authorized operator.

## P15 — Deploy and verify AWS staging

**Depends on** · P10, P11, P12, P13, P14 and P16.01.1. **External** · Approved account, region, spend ceiling and protected environment for provisioning. Credentials are needed for their respective live tests. **Spec** · §§9–12, 15–17. **Gates** · G2–G4, G6–G8, G11.

- [ ] P15.00 Select the reviewed candidate SHA, platform, image digest, frontend checksum and infrastructure revision. Confirm the full CI, Security and hosted fault matrix passed for that source. Verify service quotas, DNS, cost estimate for the run and idle month, tags, billing alerts, scaling caps, expiry and cleanup owner before apply.
- [ ] P15.01 Obtain deployment authorization and provision the reviewed plan.
  - [ ] P15.01.1 Record account/region, approved spend and teardown window, confirm the intended environment and enable monitoring/alerts. Apply from the protected workflow and retain sanitized evidence.
  - [ ] P15.01.2 Deploy the same scanned, tested digest via OIDC. Verify private encrypted dependencies, HTTPS and target health, task IAM, secrets, origins and two or more healthy gateway tasks.
  - [ ] P15.01.3 Establish a healthy baseline deployment and save its task definitions and digest before the rollback drill. For a first deployment, use the verified healthy revision as the recovery target for a deliberately failing readiness revision.
- [ ] P15.02 Run staging validation at the deployed digest.
  - [ ] P15.02.1 Exercise authenticated SDK JSON/SSE and persisted usage, managed DynamoDB budget contention, routing/failover, replay and dashboard login/roles. Run bounded authorized OpenAI and Anthropic smoke and reconcile real usage/prices where supported.
  - [ ] P15.02.2 Verify traces and dashboards render, the [staging notification drill](ALERTS.md#staging-drill) delivers and resolves one safe alarm with timestamps and redacted evidence, scaling/drain works within configured limits, and ALB streaming policies behave as documented.
  - [ ] P15.02.3 Exercise a bad deployment and controlled rollback to a known-good digest. Verify API, worker and ledger compatibility after rollback and record recovery time.
  - [ ] P15.02.4 Prove traffic reaches both tasks via traces. Test negative authorization, cache isolation, budget rejection, managed database conflicts, Redis recovery, broker reconnect/rebalance and outbox drain. Recheck the selected healthy candidate after drills. Separate capped live provider checks from all synthetic loads.
- [ ] **Close P15** when approved staging has passing smoke and fault evidence, exact SHA/digest and rollback record, including the outcomes of any real-provider checks.

**Single-host EC2 demo · 2026-12-22** · COolAlien35 ran the Docker Compose mock stack on Ubuntu 24.04 amd64 in N. Virginia from `74e45fd`. Kafka initialized, the gateway, relay, consumer and dashboard reported healthy, and the SDK smoke confirmed persisted usage. The Admin dashboard over SSH showed the 09:41:44 UTC request settled for 41 nano-USD with 13 tokens and 1,262 ms reporting lag. The provider and datastore were local fixtures. The operator reported stopping the instance. This verifies the demo. P15 still requires the managed deployment and its approved smoke, fault and rollback evidence. [Demo runbook](DEMO.md)

## P16 — Benchmark and independently audit the results

**Depends on** · P04, P09, P11 for P16.01.1. P15 for cloud runs and closure. **Spec** · §§11–13, 15–16. **Gate** · G9.

- [ ] P16.01 Build a manually triggered benchmark workflow and reproducible mock-provider harness with versioned workloads and preset thresholds. Verify provider isolation, generator capacity, steady-state windows and machine-readable audit outputs.
  - [x] P16.01.1 Repeat the P00 baseline under comparable conditions. Run local smoke, rate/concurrency sweeps, SSE, contention and fault/drain profiles. Confirm the generator cannot reach live providers and prove a failed invariant fails the run.
  - [ ] P16.01.2 Run the approved AWS matrix at 1, 2 and 4 replicas with comparable per-task resources and workloads. Record admitted successes, 402/429/5xx, failures, dropped iterations, peak in-flight, p50/p95/p99, TTFT, full SSE and gateway overhead. Fix the intended success, latency and resource envelope before the run.
  - [x] P16.01.3 Local · [Map B0–B10](BENCHMARKS.md#b0b10-coverage). Exercise synchronized shared limits, replay, matched caching, relay interruption and same-image gateway replacements under bounded traffic.
  - [ ] P16.01.3 Cloud · Verify full-scale synchronized pressure, cold starts, rolling deployment, autoscaling, failure under load and restoration of the normal replica count. Reuse evidence only for equivalent conditions.
- [ ] P16.02 Publish measured throughput, latency, scaling, contention, cache and cost results.
  - [x] P16.02.1 Hosted mock profiles · [Independent audit and archives](BENCHMARKS.md#accounting-results-on-19-december-2026) cover dispatches, charges, holds, duplicates, reporting, drained outboxes, synthetic cost, environment and configuration.
  - [ ] P16.02.1 Cloud · Repeat the audit for each authorized cloud workload with approved data handling and actual cost evidence.
  - [x] P16.02.2 [Hosted mock report](PERFORMANCE.md). Report stretch targets against actuals, including 2,000 in-flight requests, 2,000 successful RPS, 1M+ arrivals, p95 gateway overhead under 50 ms and 40% cache call reduction. Disclose any misses and sample/population definitions. Separate attempted rate, successful completions and expected rejects. Compute percentiles from raw samples and gateway overhead from critical-path intervals.
  - [x] P16.02.2 [Default TLS context reuse and matched hosted measurements](PERFORMANCE.md#provider-setup-follow-up). Pooled latency remains above target.
  - [x] P16.02.2 [Admission and settlement profiling](PERFORMANCE.md) with separate trial of worker scheduling.
  - [x] P16.02.2 [Authentication, Redis and scheduling profile](PERFORMANCE.md#request-time-breakdown).
  - [x] P16.02.2 [Matched shared and independent tenant bursts](PERFORMANCE.md#shared-and-independent-tenant-budgets) at concurrency 4 and 10.
  - [x] P16.02.2 [Dedicated worker pools](PERFORMANCE.md#dedicated-worker-pools) at concurrency 4 and 10.
  - [x] P16.02.2 [Ledger transport timing](PERFORMANCE.md#ledger-transport-timing) at concurrency 4 and 10.
  - [x] P16.02.2 [Reservation HTTP timing](PERFORMANCE.md#reservation-http-timing) at concurrency 4 and 10.
  - [x] P16.02.2 [Reservation CPU timing](PERFORMANCE.md#reservation-cpu-timing) at concurrency 4 and 10.
  - [x] P16.02.2 [Thread switch intervals](PERFORMANCE.md#python-thread-switch-intervals) at concurrency 4 and 10.
  - [ ] P16.02.2 AWS follow-up. Measure sustained throughput and actual spend. Report speedup and efficiency per replica count.
- [ ] **Close P16** when the measurement matrix and independent audit are reproducible and all correctness criteria pass. Stretch-target misses are documented outcomes.

**Phase note** · [P16.01.1 hosted rehearsal](BENCHMARKS.md) · [Matrix](https://github.com/COolAlien35/Aperture/actions/runs/50235733855), [CI](https://github.com/COolAlien35/Aperture/actions/runs/50235733921) and [Security](https://github.com/COolAlien35/Aperture/actions/runs/50235733816) passed on a129ecf. Shared-runner microbenchmarks only. AWS and sustained-load gates remain open.

## P17 — Rehearse disaster recovery and teardown

**Depends on** · P15 for restore. P16 and P18.01 for final cleanup. **External** · Approved isolated cloud recovery and cleanup scope. **Spec** · §§12, 15–17. **Gates** · G4, G6, G8, G11.

- [ ] P17.01 Restore an authorized DynamoDB backup/PITR into an isolated table.
  - [x] P17.01.1 [Offline restore checks](INCIDENT_RUNBOOKS.md#offline-backup-restore-and-replay). Simulated backup lineage, schema, missing writes, duplicate replay, ledger and key balances, recovery timeline calculations.
  - [x] P17.01.1 [Offline Redis budget rebuild and bounded Kafka replay](INCIDENT_RUNBOOKS.md#offline-redis-rebuild-and-kafka-replay). Local Redis, simulated offsets, duplicate replay and post-drain audit.
  - [ ] P17.01.1 Verify schema, access and ledger integrity. Rebuild Redis and replay Kafka from safe offsets while measuring interruption, drain and restoration times.
  - [x] P17.01.2 [Offline rehearsal and incident procedures](INCIDENT_RUNBOOKS.md) for all seven incidents.
  - [ ] P17.01.2 Live follow-up. Verify runbooks for stuck holds, ledger mismatch, DLQ, provider outage, leaked keys, excessive cost and broken deploy. Record measured recovery objectives and limitations.
- [ ] P17.02 Exercise scoped teardown or explicit retention.
  - [x] P17.02.1–2 [Offline cleanup rehearsal](OFFLINE_BUNDLE.md#offline-cleanup-rehearsal). Verify pre-cleanup evidence, simulated hook and key state, approved removal scope, remaining resources and retention policies.
  - [ ] P17.02.1 Verify the P18.01 archive, disable fault hooks and revoke demo keys. Validate account, region, tags and the authorized resource list before executing cleanup.
  - [ ] P17.02.2 Compare the final inventory to the approved retention list. Record each retained resource, accepted budget, owner and follow-up date for delayed billing.
- [ ] **Close P17** when the restore/replay exercise reconciles and completed teardown or approved ongoing retention is documented and verified.

**Phase note** · Record recovery timeline, authorization, restore audit, resource and cost evidence here.

## P18 — Assemble release evidence and sign off

**Depends on** · Draft early. P16 and P17.01 for P18.01, then P17.02 before P18.02. **Spec** · §§14–18. **Gates** · G0–G11.

- [x] P18.01 [Repository readiness review](RELEASE_EVIDENCE.md#release-readiness-audit) of four branch tips, archived evidence, phase status and GitHub settings.
- [ ] P18.01 Merge source documentation before P15.00 and finalize the external evidence bundle after measurements. Finish README, architecture/sequence/schema diagrams, API and SDK examples, testing, security, deployment, monitoring, performance, disaster recovery, costs and cleanup documentation.
  - [x] P18.01 [Source guide](../README.md), [architecture](ARCHITECTURE.md) and [historical evidence inventory](RELEASE_EVIDENCE.md) prepared for review.
  - [x] P18.01.1 Review [implementation and PR credit, known limits, measured results and sanitized demo](ATTRIBUTION.md) and [runtime licenses](DEPENDENCIES.md).
  - [x] P18.01.1 [Reconcile seven Team C commits](ATTRIBUTION.md#team-c-reconciliation) against the cumulative implementation.
  - [x] P18.01.1 Record the team's choice of [MIT for original contributions](ATTRIBUTION.md#distribution-review), confirmed by COolAlien35 on December 23, 2026.
  - [ ] P18.01.1 Confirm team credit and final notices. Publish changelog only after release gates pass.
  - [x] P18.01.2 [Offline index and historical archive rehearsal](OFFLINE_BUNDLE.md).
  - [ ] P18.01.2 Archive all live evidence before cleanup. Link the candidate SHA and digest to CI/coverage, benchmarks, fault timelines, ledger audit, staging, rollback and restore. Verify access and checksums, and reserve the cleanup entry for P18.02.
- [x] P18.02 Offline rehearsal of archive, phase closure, inventory and billing checks with synthetic inputs.
- [ ] P18.02 Append P17 cleanup or retention proof. Verify P00–P17 closures and G0–G11 against the candidate with team review. Keep final results and signatures in the release evidence bundle so tracking updates do not move the tag target. If the candidate changes, invalidate superseded evidence and repeat candidate checks and applicable deployment, benchmark, recovery and cleanup steps before signing.
- [ ] P18.03 Tag the verified candidate SHA explicitly and publish its existing artifacts and notes through the protected release process. Record final resource and cost disposition and update the handoff for maintenance.
- [ ] **Close P18** when all gates below are signed off, release evidence matches the published artifact, and final cleanup or ongoing ownership is recorded. If the team explicitly chooses a local-only release, label it accordingly and leave the applicable AWS v1 gates and this closure open.

**Phase note** · Record sign-off, release SHA/digest, tag, evidence index, and operations owner here.

## AWS v1 release gates

Every gate needs a reviewer, date, candidate SHA/digest where applicable, and an evidence link. Tick a gate when its criteria pass. Evidence may come from multiple phases.

- [ ] G0 Baseline · Reviewed branch inventory, original results, contribution record and ownership. P00, P10.
- [ ] G1 Local functionality · Clean mock setup, supported SDK and dashboard core flows, with persisted usage. P03, P09, P10.
- [ ] G2 Security · Tenant/role isolation and request controls, credential protection, resolved/approved findings and staging settings. P05, P06, P10, P13, P15.
- [ ] G3 Financial correctness · Durable admission and conservative pricing, safe settlement, no unexplained contention/crash/reconciliation mismatches. P01–P04, P07, P09, P15–P17.
- [ ] G4 Event durability · Transactional delivery and reporting, safe quarantine/replay, outage recovery and verified audit. P04, P07, P08, P15, P17.
- [ ] G5 Cache · Tenant/compatibility isolation, quality threshold and workload-specific savings evidence. P11, P16.
- [ ] G6 Cloud · IaC staging, HTTPS, private dependencies, tested multi-replica operation and recovery. P14, P15, P17.
- [ ] G7 CI/CD · Enforced jobs green at candidate SHA, provenance, OIDC deployment, rollback and evidence. P00, P13–P15, P18.
- [ ] G8 Observability · Staging traces/logs/metrics, alert delivery, readiness and bounded drain, accounting runbooks. P03, P04, P12, P15.
- [ ] G9 Performance · Reproducible local/AWS results and error counts, independent ledger audit, disclosed limitations. P16.
- [ ] G10 Documentation · Accurate public docs, benchmarks, attribution, release and recovery instructions. P17, P18.
- [ ] G11 Cost and cleanup · Approved spend, audited resources, verified teardown or explicit ongoing ownership and budget. P14–P18.
