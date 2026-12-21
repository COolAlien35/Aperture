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

## Offline backup restore and replay

Run the following from the repository root with the test dependencies installed.

```sh
.venv/bin/python -m pytest -q tests/test_restore_checks.py tests/test_ledger.py::test_isolated_backup_restore_and_replay
```

The [drill](../tests/test_ledger.py) uses Moto's in-memory DynamoDB and an
in-process relay callback. It creates an on-demand backup with one projected
settlement and one pending outbox event. It restores to a second table and
compares the complete fixture snapshot before replay. The callback uses
the application consumer to project events. Replaying both events and
draining again must leave two settlements totaling 82 synthetic nano-USD,
two usage records, no outstanding deliveries and an unchanged source table.

| Scenario | Required outcome |
|---|---|
| No writes after backup | Full dispatch journal reconciles after replay. |
| One settlement after backup | The recovered frontier stops at the second write. The full journal fails even though the backup prefix reconciles. |
| Altered key balance | A one nano-USD discrepancy fails the post-replay check. |
| Missing middle write | Later records cannot advance the contiguous frontier past the gap. |
| Wrong backup, incomplete restore or schema drift | Reject the target before replay. |

The [read-only checks](../scripts/restore_checks.py) cover a single isolated
team and month with zero opening key balances. Supply the expected source,
backup and target ARNs independently of the restored table description.
Before replay, compare settled attempt IDs with the ordered durable-write
journal and retain the missing IDs. After drain, use the full journal for
the final audit. Never treat a prefix-only audit as evidence of full recovery.

The timeline helper takes millisecond timestamps on a common clock. It
compares fault-to-readiness time with the recovery time objective and the
age of the last contiguous restored write at fault time with the recovery
point objective. It reports readiness-to-audit and total time separately.
An empty recovered prefix has an unknown gap. A noncontiguous recovery
fails the recovery point check even when the time gap fits the target.
The test timestamps are synthetic.

Live IAM isolation, DynamoDB backup availability, Redis rebuild, Kafka
offset selection, broker replay and measured recovery objectives still
require an authorized rehearsal. The staging [ledger configuration](../infra/terraform/ledger.tf)
currently disables point-in-time recovery. Confirm an approved recovery
source before planning a live restore.

## Offline Redis rebuild and Kafka replay

With the test dependencies and `redis-server` installed, run the drill from
the repository root. A skipped test provides no recovery evidence.

```sh
.venv/bin/python -m pytest -q tests/test_ledger.py::test_restore_budget_and_bounded_replay
```

The drill restores a Moto backup with two settlements. The relay published
both events before backup, but the consumer projected only the first.
A third settlement after backup leaves the source and target with different
balances. The fixture uses a temporary Redis Unix socket, simulated Kafka
records and commits, and the application consumer and ledger projection.

1. **Rebuild the advisory balance.** The cold budget Lua check requests a
   consistent ledger read. The restored table supplies 278 nano-USD, enough
   for a 270 nano-USD hold. The source would supply only 237. Verify the
   month-specific key expires within 60 seconds and an absent month returns
   503 without creating an entry. DynamoDB still authorizes reservations.
2. **Validate the backup checkpoint.** The [read-only planner](../scripts/restore_replay.py)
   checks every partition against its retained range. Partition 0 has an
   empty window. Partition 1 includes offsets 40 and 41 and stops before 42.
   A later group position of 43 would skip an unprojected settlement.
   Check topic, partition, offset, tenant key and decoded event against the
   restored sent outboxes before passing any records to the consumer.
3. **Replay twice and reconcile.** Each simulated commit advances to the
   next offset only after the processing marker exists. Both passes end at
   42. The restored ledger must report two settlements totaling 82 nano-USD,
   with no pending delivery or duplicate usage. Offset 42 belongs to the
   later source write. Account for that missing write separately before
   considering any live recovery complete.

The planner assumes a trusted backup checkpoint, a complete sent-outbox
inventory for the drill and contiguous offsets in an isolated usage topic.
It rejects holes, expired ranges, missing partitions and changed payloads.
It cannot infer a safe checkpoint from a live group or handle compaction
and transactional gaps. The drill does not reset a broker, restore unrelated
Redis state or establish live recovery times.
