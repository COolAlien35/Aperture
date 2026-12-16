# Settlement delivery and replay

Run `python -m relay.main` alongside `python -m consumer.main`. Both workers need the same DYNAMODB_ENDPOINT, DYNAMODB_TABLE, AWS region, Kafka broker and topic. Use KAFKA_BROKER and KAFKA_USAGE_TOPIC to override the defaults. The relay needs DynamoDB scan, update and delete access for the outbox and capacity transaction, as well as Kafka publish access. The gateway needs Query access on the ledger table.

The gateway writes a settlement outbox row within the ledger transaction. For ledger-backed requests the relay is the sole publisher. Incomplete attempts stay held for reconciliation. The relay scans pages of 100 items and conditionally leases each pending row for 60 seconds. It waits up to 30 seconds for Kafka acknowledgement and marks the row sent only while it owns the lease. It polls again five seconds after finishing a pass.

A worker failure after acknowledgement can cause redelivery. The tenant and request marker protects the reporting transaction against identical replay. Reporting uses the reservation month and integer nano-USD cost. Multiple attempts per request still require a new identity scheme. The full-table scan is suitable for small test environments. An indexed pending queue and retry alarms remain necessary for scale.

## Bounded admission

Set `APERTURE_OUTBOX_MAX_PENDING` and `APERTURE_OUTBOX_MAX_AGE_SECONDS`
consistently on every gateway replica. Defaults are 256 outstanding attempts
and 900 seconds per tenant across all UTC months. Admission reserves one
slot in the same DynamoDB transaction as the financial hold. An unresolved
attempt retains its slot until settlement and publication. Settlement adds
an ordered age entry, and admission reads the oldest entry consistently
before attempting a new hold. When the count or age limit is reached, chat
returns 503 before a provider call. The relay clears the age entry and
releases the slot atomically with the sent mark after broker acknowledgement.
The consumer separately commits its offset after the reporting transaction.

The count bounds the number of pending delivery records and their reserved
slots per tenant. Size the overall storage budget using the tenant count,
record size and the retention policy for sent history. The age query adds
one consistent read per paid attempt. Budget the DynamoDB reads and
transactional writes when configuring free-tier staging capacity.

## Upgrade and recovery

Before starting the relay on existing data, inspect pending rows from the previous ledger version. They lack key_id and held_nano. Recover the safe key identifier from trusted records and the hold from the matching attempt. Check whether the old direct producer already delivered the event. Reconcile existing reporting markers before enabling replay. Missing fields leave rows pending. Conflicting reporting digests stop the consumer and require investigation.

Drain legacy pending rows before enabling the new limits. Deploy the updated
relay and reconciliation worker before gateway replicas so every newly
tracked outbox entry has a compatible publisher and settlement worker.
Legacy holds and outbox entries continue through their original settlement
and sent-mark paths. For rollback, route paid traffic through the old
gateway only after accounting for any new tracked holds. Keep the updated
relay and reconciliation worker running until the tracked backlog drains.

During a broker outage, watch pending age and the tenant's outstanding
count. Resume the broker and relay, verify consumer lag drains and reconcile
the independent ledger audit. For slots occupied by uncertain holds, follow
the [hold recovery runbook](005-hold-recovery.md).
