# Incident runbooks and offline rehearsal

Use the [alert guide](ALERTS.md) to identify the affected tenant, UTC billing month and service. Assign an incident lead. Record UTC detection, containment, first successful probe and final reconciliation times, the last good revision and sanitized evidence IDs. Keep credentials and request bodies out of incident records. Escalate unresolved accounting differences to billing operations before restoring admissions.

## Response and exit checks

1. **Stuck hold · billing operations.** Inspect attempt age, dispatch intent and immutable counts. Follow [hold recovery](adr/005-hold-recovery.md) for a scoped recovery pass. The five-minute review threshold never authorizes a release. Without authoritative evidence leave funds reserved and assign review. With evidence verify one settlement, one outbox effect and an unchanged balance on retry.
2. **Ledger mismatch · billing operations.** Pause affected writes, drain relay and consumer, and run the [read-only audit](LEDGER_AUDIT.md) against the independent monthly allocation and attempt count. Compare dispatches, holds, charges and projection markers. Preserve inconsistent rows and escalate unexplained differences. Require a clean repeat audit after approved correction before reopening.
3. **DLQ · messaging on-call.** Capture topic, partition, offset and digest. Check quarantine acknowledgement before advancing the source offset. Keep transient projection failures pending. Follow [verified replay](KAFKA_QUARANTINE.md) after addressing the cause. Stop if original bytes are unavailable or the digest differs. Verify one projection per event and falling lag.
4. **Provider outage · gateway on-call.** Identify affected route and breaker state. Preserve healthy routes. If Redis is unavailable expect 503 and restore routing state first. Allow one half-open probe after cooldown. Require a current successful probe and normal admission before declaring recovery. Investigate continued failures without retrying ambiguous charges.
5. **Leaked virtual key · security on-call.** From a trusted admin session revoke the affected lookup ID immediately. Confirm 401 on the old credential. Issue a least-privilege replacement via a secure channel, verify its intended access and review the audit trail and spend since exposure. Escalate suspected upstream credential exposure separately.
6. **Excessive cost · billing operations.** Identify the affected tenant and month. Stop new spend, preserve outstanding holds and compare prices and confirmed usage against the reservation. Verify 402 for frozen admission even with available funds. Require billing review and an audited resolution before lifting restrictions. Cloud infrastructure cost containment needs a separate inventory and spend review.
7. **Broken deploy · release on-call.** Stop promotion. Follow the [staging rollback contract](STAGING.md) to restore recorded task revisions and dashboard. Verify readiness, JSON, streaming and accounting. Keep the rollout failed even after recovery. Escalate a failed recovery and review infrastructure or schema changes separately.

## Offline evidence · 19 December 2026

From the repository root run `.venv/bin/python -m scripts.rehearse_runbooks` with the test lock installed and redis-server on PATH. The [runner](../scripts/rehearse_runbooks.py) uses test fixtures, a temporary Redis Unix socket and simulated cloud adapters. Any skipped drill or failed check invalidates the run. CI repeats the command.

| Drill | Passed | Test body ms | Evidence boundary |
|---|---:|---:|---|
| Stuck hold | 2 | 73.335 | Interrupted settlement and late counts |
| Ledger mismatch | 1 | 69.416 | Pending work, clean drain and inconsistent inputs |
| DLQ | 15 | 946.645 | Mock acknowledgements, verified bytes and replay deduplication |
| Provider outage | 2 | 13.767 | Forced cooldown expiry, single probe, stale result fencing and Redis failure |
| Leaked key | 2 | 86.232 | Local revocation, audit and forward rotation |
| Excessive cost | 2 | 78.206 | Concurrent holds and over-bound freeze |
| Broken deploy | 3 | 4.281 | Simulated partial rollout, failed smoke and failed recovery |

The local run on fixtures from 1ddc7c6 passed 27 checks in 3,105.173 ms wall time including collection and setup. Each row sums pytest call durations across variants. The fixtures bypass real waits and human decisions. They do not measure outage duration or data loss.

## Open recovery measurements

For an authorized isolated restore, record the fault time, last independently confirmed durable write, latest contiguous recovered write, service readiness and final clean audit. Measure service interruption from fault through verified readiness and separately report time through final drain. Compare the recovered frontier with the pre-fault journal and enumerate any missing writes. Record the recovery point gap and compare both intervals against approved RTO and RPO targets. Neither objective has been verified. Live rotation, broker replay, rollback, table restore and teardown remain outside this rehearsal.
