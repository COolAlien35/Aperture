# Recovery after an interrupted settlement

The gateway records validated provider input and output counts on the held attempt before submitting the settlement transaction. The first accepted pair is immutable. A conflicting pair fails the condition. This extra write lets recovery use the original prices and reservation month after a gateway restart without calling the provider again.

Run `python -m reconciliation.main --once` for one recovery pass or omit the flag for a worker that waits 60 seconds between passes. Use the same DynamoDB endpoint, table and region as the gateway. The worker needs table scan, consistent reads and the ledger's conditional write permissions. A pass mutates eligible records. Stop the continuous worker with SIGTERM.

A paginated scan locates held attempts. Each candidate gets a strongly consistent read before processing. A completed attempt is skipped. A held attempt with evidence uses the same conditional settlement and outbox transaction as the gateway. If two workers race, one can report a failed attempt while the transaction conditions prevent a second charge. The next pass sees the committed state.

After five minutes without saved counts, the worker records a review reason, the flag time and the billing-operations owner label. This threshold is an operational default. It never authorizes a refund. Late valid counts can still settle the hold. The worker reports aggregate counts and exits with a failure code in single-pass mode if a recovery operation fails.

A crash before saving the counts still requires external evidence. Review flagged records using the attempt ID, owner, reason and creation time. Use the [audited resolution endpoint](../API.md#resolve-a-flagged-hold) after verifying the case. Automated provider lookups, an indexed work queue and live crash drills remain open.

P02 writes a conditional dispatch intent to the durable attempt before
calling the provider. A lost acknowledgement on either the reservation or
intent write blocks dispatch and leaves any committed hold visible. The
worker treats older records conservatively even when they lack the new
intent field. Provider counts of zero settle only when both counts are
authoritative. Missing or estimated counts remain pending.

If confirmed counts exceed the reserved bounds, the ledger records the
reported counts and computed cost, retains the hold and freezes new
admission for the affected tenant month. The worker keeps that record in
review. Clearing the freeze and booking the excess require a verified
billing incident decision. The normal in-bound admin settlement path cannot
release those funds.

Use `python -m reconciliation.main --inspect-team TEAM` for a read-only
check of one tenant's current month. It reports settled attempts missing an
outbox record and discrepancies between the durable monthly cap and the
Redis mirror. It exits nonzero on discrepancies. Run it on demand to control
read capacity. The budget policy command can refresh Redis by replaying a
verified current-month resize with the current limit as its target.
