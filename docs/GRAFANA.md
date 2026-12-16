# Aperture monitoring dashboards

These dashboards use the Prometheus scrape jobs in the [alert runbook](ALERTS.md).
Use one environment per Prometheus data source. The queries aggregate workers
within that environment. No credentials belong in the JSON.

| Dashboard | What to inspect |
|---|---|
| [Gateway health](../monitoring/grafana/dashboards/gateway.json) | Reachable workers, requests by HTTP status, active streams, cache hits and misses, first text, duration and stream outcomes |
| [Provider performance](../monitoring/grafana/dashboards/providers.json) | Call volume, HTTP outcomes, throttling, timeouts, retries and latency by provider and mode |
| [Billing and reporting](../monitoring/grafana/dashboards/pipeline.json) | Snapshot health, unresolved holds, missing evidence, pending outbox records, oldest work and consumer offsets |

## Installation

Create or select a read-only Prometheus data source in Grafana. Confirm the jobs
are named `aperture-gateway` and `aperture-pipeline`. Use either installation method.

- **Manual import** — Import each linked JSON file into the same Grafana folder.
  Select the intended source in the Prometheus dropdown. The Aperture dashboard
  link menu carries the time range and source across views.
- **File provisioning** — Place [aperture.yml](../monitoring/grafana/aperture.yml)
  in Grafana's dashboard provisioning directory. Mount the three JSON files
  read-only under `/var/lib/grafana/dashboards/aperture` and restart Grafana.
  Changes belong in source control. Removing a file leaves its dashboard in place.

Limit folder access to operators. Dashboard IDs are stable across updates.
The initial view covers three hours in UTC and refreshes every 30 seconds.

## Interpretation

Rates and histogram quantiles use five-minute windows. Histogram buckets are
aggregated before computing p50, p95 and p99. First text excludes streams that
never delivered text. Gateway lifetime includes provider wait and cleanup.
Provider latency ends at stream headers or JSON body receipt. It includes retries.
Check [measurement definitions](adr/013-operational-metrics.md) before comparing panels.

Counters without observations may show no data until a matching event and two
scrapes. A missing retry series alone cannot establish that a provider is healthy.
For the billing dashboard, check snapshot age and collection status first. Samples
from the future or older than 120 seconds are suppressed except in the age panel.
A failed Kafka probe hides offset data while fresh ledger data remains visible.
Use the [pipeline collector](adr/014-pipeline-metrics.md) once per minute after
reviewing scan capacity. These operational counts do not measure spend or prove
that the ledger reconciles. Use the [ledger audit](LEDGER_AUDIT.md) for that.

## Verification

After `make bootstrap`, run `make test-unit` and `make test-dashboards test-alerts`
with promtool on PATH or pass `PROMTOOL=/path/to/promtool`. The query suite
extracts PromQL directly from the dashboard files and exercises healthy,
partial-failure and stale snapshots without a running Grafana or Prometheus server.

On the staging machine, load all three views and select the staging source.
Send controlled mock requests with streaming, cache hits and simulated throttling.
Compare visible series and units to Prometheus, check navigation and verify that
stopping the isolated snapshot job produces gaps after two minutes. Restore the
job and confirm recovery. Save redacted screenshots with the revision and time
range. Grafana rendering and live staging evidence remain pending.
