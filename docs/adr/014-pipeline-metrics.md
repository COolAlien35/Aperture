# 014 · Provider and pipeline monitoring

## Gateway

Scrape the [authenticated gateway metrics](013-operational-metrics.md). Each upstream
call contributes one HTTP outcome and one duration sample including connection retries.
JSON timing ends after the response body arrives. Streaming timing ends at response
headers. A 2xx response can still fail during decoding or streaming. Check
`aperture_streams_total` for final stream outcomes. Additional connection attempts
increment `aperture_provider_retries_total`.

Example queries for provider throttling and p95 latency by response mode

```promql
sum by (provider) (rate(aperture_provider_calls_total{outcome="429"}[5m]))
histogram_quantile(0.95, sum by (le, provider, mode) (rate(aperture_provider_response_seconds_bucket[5m])))
```

## Independent pipeline snapshot

Run one scheduled job per environment with a Prometheus node exporter textfile
directory. Example from the repository root with the locked environment active

```sh
python -m scripts.pipeline_metrics /var/lib/node_exporter/textfile_collector/aperture.prom
```

Use the consumer's KAFKA_BROKER, KAFKA_USAGE_TOPIC and KAFKA_GROUP_ID plus
DYNAMODB_ENDPOINT, DYNAMODB_TABLE and AWS region and credentials. Use read-only
table scan and Kafka metadata and group offset access. The job does not subscribe,
commit offsets or update reservations. It supports the current plaintext Kafka
configuration. Check broker transport settings before staging.

Each invocation scans the entire DynamoDB table once in pages of 100 evaluated
items. Filters reduce returned rows but still consume read capacity. Measure cost
before scheduling, avoid overlapping runs and move to a sparse index as the table
grows. Results are approximate across pages during concurrent writes.

- `aperture_outbox_pending` includes leased pending events. Check
  `aperture_outbox_oldest_seconds` for stalled publication and inspect relay errors.
- `aperture_holds` includes in-flight calls. `aperture_holds_overdue` counts held
  attempts at least 300 seconds old. Check `aperture_holds_oldest_seconds` and
  `aperture_holds_missing_evidence` against [recovery](005-hold-recovery.md).
  Age alone never authorizes releasing money.
- `aperture_consumer_lag_offsets` sums end minus committed offsets across partitions.
  `aperture_consumer_max_partition_lag_offsets` shows the largest gap. Missing or
  out-of-range commits use the earliest retained offset. Investigate nonzero
  `aperture_consumer_invalid_offsets` for retention or truncation. Offset gaps can
  include deleted records.

Output is replaced atomically. Source failures exit 1, omit affected gauges and set
`aperture_ledger_snapshot_ok` or `aperture_kafka_snapshot_ok` to zero. Check for
missing snapshots and alert when `time() - aperture_pipeline_snapshot_timestamp_seconds`
exceeds twice the configured interval. A failed job can leave an older file in place.

On the separate machine, pause the relay and then the consumer independently with
mock traffic. Compare ages and lag against the ledger and broker group offsets,
verify no rebalance during collection, resume workers and confirm backlog drains.
Repeat when upgrading aiokafka because the reader uses its internal metadata refresh.
