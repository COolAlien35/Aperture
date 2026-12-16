# Settlement delivery and replay

Run `python -m relay.main` alongside `python -m consumer.main`. Both workers need the same DYNAMODB_ENDPOINT, DYNAMODB_TABLE, AWS region, Kafka broker and topic. Use KAFKA_BROKER and KAFKA_USAGE_TOPIC to override the defaults. The relay needs DynamoDB Scan and UpdateItem permissions and Kafka publish access.

The gateway writes a settlement outbox row within the ledger transaction. For ledger-backed requests the relay is the sole publisher. Incomplete attempts stay held for reconciliation. The relay scans pages of 100 items and conditionally leases each pending row for 60 seconds. It waits up to 30 seconds for Kafka acknowledgement and marks the row sent only while it owns the lease. It polls again five seconds after finishing a pass.

A worker failure after acknowledgement can cause redelivery. The tenant and request marker protects the reporting transaction against identical replay. Reporting uses the reservation month and integer nano-USD cost. Multiple attempts per request still require a new identity scheme. The full-table scan is suitable for small test environments. An indexed pending queue and retry alarms remain necessary for scale.

## Upgrade and recovery

Before starting the relay on existing data, inspect pending rows from the previous ledger version. They lack key_id and held_nano. Recover the safe key identifier from trusted records and the hold from the matching attempt. Check whether the old direct producer already delivered the event. Reconcile existing reporting markers before enabling replay. Missing fields leave rows pending. Conflicting reporting digests stop the consumer and require investigation.

The emulator tests simulate an unavailable broker and loss of lease ownership after delivery. Live Kafka acknowledgement, process termination and recovery remain separate-machine checks.
