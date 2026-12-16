# Recovery after an interrupted settlement

The gateway records validated provider input and output counts on the held attempt before submitting the settlement transaction. The first accepted pair is immutable. A conflicting pair fails the condition. This extra write lets recovery use the original prices and reservation month after a gateway restart without calling the provider again.

Run `python -m reconciliation.main --once` for one recovery pass or omit the flag for a worker that waits 60 seconds between passes. Use the same DynamoDB endpoint, table and region as the gateway. The worker needs table scan, consistent reads and the ledger's conditional write permissions. A pass mutates eligible records. Stop the continuous worker with SIGTERM.

A paginated scan locates held attempts. Each candidate gets a strongly consistent read before processing. A completed attempt is skipped. A held attempt with evidence uses the same conditional settlement and outbox transaction as the gateway. If two workers race, one can report a failed attempt while the transaction conditions prevent a second charge. The next pass sees the committed state.

After five minutes without saved counts, the worker records a review reason, the flag time and the billing-operations owner label. This threshold is an operational default. It never authorizes a refund. Late valid counts can still settle the hold. The worker reports aggregate counts and exits with a failure code in single-pass mode if a recovery operation fails.

A crash before saving the counts still requires external evidence. Review flagged records using the attempt ID, owner, reason and creation time. Use the [audited resolution endpoint](../API.md#resolve-a-flagged-hold) after verifying the case. Automated provider lookups, an indexed work queue and live crash drills remain open.
