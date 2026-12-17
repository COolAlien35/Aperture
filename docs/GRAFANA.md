# Aperture monitoring dashboards

These dashboards use the Prometheus scrape jobs in the [alert runbook](ALERTS.md).
Use one environment per Prometheus data source. The queries aggregate workers
within that environment. No credentials belong in the JSON.

| Dashboard | What to inspect |
|---|---|
| [Gateway health](../monitoring/grafana/dashboards/gateway.json) | Reachable workers, requests by HTTP status, active streams, cache hits and misses, first text, duration and stream outcomes |
| [Provider performance](../monitoring/grafana/dashboards/providers.json) | Call volume, HTTP outcomes, throttling, timeouts, retries and latency by provider and mode |
| [Billing and reporting](../monitoring/grafana/dashboards/pipeline.json) | Snapshot health, unresolved holds, missing evidence, pending outbox records, oldest work consumer offsets, quarantine age and retained offsets, and settled spend |
| [Infrastructure](../monitoring/grafana/dashboards/infrastructure.json) | Per-node CPU busy ratio, memory use and network traffic excluding loopback |

## Installation

Create or select a read-only Prometheus data source in Grafana. Confirm the jobs
are named `aperture-gateway` and `aperture-pipeline`. Use either installation method.

- **Manual import** — Import each linked JSON file into the same Grafana folder.
  Select the intended source in the Prometheus dropdown. The Aperture dashboard
  link menu carries the time range and source across views.
- **File provisioning** — Place [aperture.yml](../monitoring/grafana/aperture.yml)
  in Grafana's dashboard provisioning directory. Mount the four JSON files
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

## Operating objectives

These initial targets require validation on the release candidate.

- Over a rolling day, at least 99% of settled events should reach projection
  within 120 seconds. Compare the [reporting delay](adr/013-operational-metrics.md)
  with the settled event inventory. Count missing projections older than
  120 seconds as misses. Report clock errors separately. A zero-event day
  has no measured compliance. Kafka lag is an offset count, not elapsed time.
- Reconcile each tenant and UTC month daily and after replay or recovery.
  Require zero duplicate charges, zero unexplained nano-USD difference and
  no missing usage rows after drain. Investigate holds at five minutes.
  Keep missing provider evidence pending until an operator verifies it.
  Follow the [incident procedures](ALERTS.md) for a breach.

The spend panel sums current UTC month team budget settlements including
opening balances. It excludes reservations and cloud infrastructure charges.
Use the ledger for exact values. The periodic scan is neither atomic nor a
billing export. Quarantine offset spans can include gaps.

For infrastructure, configure a private Prometheus job named `aperture-nodes`
with one Linux node exporter target per monitored host. Enable CPU, meminfo
and netdev collectors. Avoid duplicate interfaces when interpreting totals.
These panels measure hosts, not ECS task counts or managed-service charges.
Validate those separately during staging.

## Verification

After `make bootstrap`, run `make test-unit` and `make test-dashboards test-alerts`
with promtool on PATH or pass `PROMTOOL=/path/to/promtool`. The query suite
extracts PromQL directly from the dashboard files and exercises healthy,
partial-failure and stale snapshots without a running Grafana or Prometheus server.

[Hosted rendering](https://github.com/COolAlien35/Aperture/actions/runs/50086086757/job/154419819816)
verified 81 PromQL cases and 37 panel titles across four dashboards. CI
backfills six synthetic samples per series in a temporary Prometheus database,
provisions Grafana on loopback and checks panel headings, chart canvases and
empty states in Chromium. The `grafana-rendering` artifact retains the four
synthetic screenshots for seven days.

On the staging machine, load all four views and select the staging source.
Send controlled mock requests with streaming, cache hits and simulated throttling.
Compare visible series and units to Prometheus, check navigation and verify that
stopping the isolated snapshot job produces gaps after two minutes. Restore the
job and confirm recovery. Save redacted screenshots with the revision and time
range. Live staging evidence remains pending.
