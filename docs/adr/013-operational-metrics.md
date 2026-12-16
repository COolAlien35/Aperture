# 013 · Gateway metrics and reporting delay

Use GET /health/live for process checks. The legacy /health response remains available.
GET /health/ready returns 200 when Redis responds and holds the admission script,
DynamoDB reports the configured table active or updating, and at least one mapped
Anthropic model has valid pricing and a configured provider key. Otherwise it returns 503.
Each dependency has a one-second wait. Concurrent checks share an outstanding DynamoDB
call. Grant DescribeTable to the gateway. These probes do not test write permissions,
provider reachability, key validity or Kafka. If Redis loses the script, restart the
gateway after restoring Redis to reload it.

Set APERTURE_OPS_TOKEN to an independent random secret of at least 32 characters.
Use private HTTPS with an Authorization bearer header for GET /internal/dependencies
and GET /internal/metrics. Missing, short or mismatched credentials return 404.
The former reports individual probe booleans and the latter exposes Prometheus text.
Scrape each gateway process independently. Use one worker per scrape target.
Counters reset on restart. Only HTTP status, cache result and stream outcome are labels.

Example queries for chat request rate, budget rejections and p95 time to first text

```promql
sum by (status) (rate(aperture_requests_total[5m]))
sum(rate(aperture_requests_total{status="402"}[5m]))
histogram_quantile(0.95, sum by (le) (rate(aperture_first_text_seconds_bucket[5m])))
```

Response start measures arrival to headers. First text includes the first successful
ASGI send of nonempty content, excluding role-only frames. Request and stream
histograms include cleanup, starting at arrival and SSE headers respectively.
Use aperture_streams_total to detect partial or failed streams even under HTTP 200.
The active gauge tracks open streams through cleanup. Cache counts cover explicit hits and misses.

The consumer records projected_at immediately before preparing the successful write.
Reporting lag measures elapsed milliseconds from the event timestamp (settlement for
relay events) to that point. Replays preserve the original row. Legacy, ambiguous or
future timestamps show a dash. Clock skew can affect this value. It excludes transaction
latency and index propagation. A stalled consumer produces no new samples, so backlog
and oldest pending event age still require independent monitoring.
