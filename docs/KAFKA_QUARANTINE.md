# Kafka usage quarantine and replay

Install the usage topic and its quarantine topic before starting the
consumer. Run `python -m scripts.init_kafka` for a disposable local broker.
The default usage topic is `aperture.usage-events` and the default quarantine
topic appends `.dlq`. Set `KAFKA_USAGE_TOPIC` and `KAFKA_DLQ_TOPIC` consistently
when using custom topics. Provision topics explicitly and disable broker
auto-creation in deployed environments.

Use delete retention with seven days for usage and fourteen days for
quarantine. Use broker append time for the quarantine topic. Choose
replication and minimum in-sync replicas for the environment so
`acks=all` gives the required durability. The local broker uses one replica.
The usage partition key remains the producer's tenant key. The quarantine
key is the original topic, partition and offset. An acknowledgement lost
before the consumer commits can leave multiple quarantine envelopes with
that same key. Treat the coordinates as one investigation.

## What commits

- Valid and previously projected events advance the partition after durable
  projection or an identical immutable digest.
- Malformed bodies and tombstones, invalid schemas, unsupported explicit
  versions and confirmed immutable identity conflicts advance only after
  the broker acknowledges a metadata-only quarantine envelope.
- A temporary DynamoDB error gets up to three projection attempts with
  short backoff. Exhaustion and unclassified storage failures leave the
  source offset pending. They require recovery rather than loss of the event.
- Quarantine publication gets up to three attempts on timeouts and
  retryable broker errors. A permanent error or exhausted attempts leaves
  the original offset uncommitted. The worker exits and resumes from
  committed offsets when restarted. A revoked batch also resumes from
  committed offsets.

Quarantine contains the source topic, partition, offset and timestamp,
quarantine time, failure reason and SHA-256 of the original value where
available. It omits the value, Kafka key, headers, credentials, tenant ID
and validation error text. Restrict access to both topics.

## Operator replay

Use an operator Kafka principal with read and describe access to the
quarantine and usage topics and write access to the usage topic. The
replay tool joins no consumer group and commits no offsets. Use a separate
consumer principal with the reporting group permission, usage read
permission and quarantine write permission. The alert collector uses
read-only topic and consumer group access.

For an authenticated broker use `KAFKA_SECURITY_PROTOCOL=SASL_SSL`,
`KAFKA_SASL_USERNAME` and `KAFKA_SASL_PASSWORD`, with the credentials
injected into the process environment. The default mechanism is
`SCRAM-SHA-512`. Use `KAFKA_SASL_MECHANISM` for a configured alternative,
or `SSL` for TLS without SASL. Set `KAFKA_SSL_CAFILE` when the broker uses
a private CA. The disposable local fixture uses plaintext.

1. Look up the quarantine partition and offset through a restricted
   broker client. Confirm the source and reason with billing operations.
2. Restore the compatible schema before replaying a version mismatch.
3. Run `python -m consumer.replay DLQ_PARTITION DLQ_OFFSET`. The command
   refuses unavailable offsets, digest mismatches, immutable conflicts
   and records at least six days old. It validates and republishes the
   original bytes, key and partition without changing the event identity.
4. Verify the reporting consumer commits the new offset. Reconcile
   projection and spend against the authoritative ledger.

For malformed, expired or conflicting records, use the authoritative
ledger and audited incident workflow to establish what happened.
The replay tool only publishes a validated original record. Retain the
quarantine coordinates with the incident so reviewed records can be
distinguished in alerts until Kafka retention deletes their envelopes.
