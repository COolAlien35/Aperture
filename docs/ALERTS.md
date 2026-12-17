# Aperture incident runbook

These are initial operating thresholds for a single environment. Tune them against
observed traffic, consumer throughput and the cost of scanning the ledger. They
are independent of benchmark acceptance criteria.

Load [alerts.yml](../monitoring/alerts.yml) in Prometheus via `rule_files`.
Use one environment per evaluator because the rules aggregate across replicas.
Configure two scrape jobs with a scrape interval of 30 seconds or less.

- `aperture-gateway` scrapes each gateway worker at `/internal/metrics` over
  private HTTPS. Use a bearer credentials file with the [operator token](adr/013-operational-metrics.md).
- `aperture-pipeline` scrapes one node exporter serving the
  [pipeline textfile](adr/014-pipeline-metrics.md). Run the snapshot once per
  minute only after checking scan capacity. If the interval changes, adjust
  the 120 second freshness window and rerun the fixtures.

Run `make test-alerts` with promtool on PATH or set `PROMTOOL` to its path.
The tests inject time series without reaching external services. Configure
Alertmanager separately to page the on-call operator for critical alerts and
send warnings to the operations queue. Resolve each runbook path relative to
the deployed repository revision. Record UTC onset, revision, impact, trace IDs,
actions and recovery time. Exclude request content and credentials.

## Gateway

**ApertureGatewayScrapesLost** fires after two minutes with no successful gateway
scrapes, including missing targets. Check target discovery, TLS, token rotation
and Prometheus reachability. Check `/health/live` and `/health/ready` separately.
Scrape visibility alone cannot prove that dispatch works.

**ApertureChatErrors** fires when the five-minute estimate reaches five 5xx
responses and exceeds 1% of chat requests for three minutes. Compare recent
deployments and provider outcomes. Check authenticated `/internal/dependencies`.
For Redis failures verify reachability and script presence. Restore Redis before
restarting affected workers to reload Lua. For DynamoDB inspect table availability,
permissions and throttling. Preserve admission checks. Roll back a correlated
regression using the last verified revision. Confirm healthy probes and successful
mock traffic before closing.

## Streaming

**ApertureSlowFirstText** fires after five minutes with estimated p95 above
five seconds and at least 20 first-text observations per five-minute window.
**ApertureStreamFailures** fires after three minutes with at least five estimated
stream errors per five minutes. HTTP 200 can precede a stream error. Check both
signals because failed streams may produce no text. Compare provider headers,
429s, connection retries, ASGI send stalls and proxy buffering. Verify a mock
stream reaches first content and terminates once. Avoid replaying requests with
uncertain provider charges.

## Collector

**AperturePipelineTelemetryLost** fires after two minutes without a complete
successful snapshot aged 0 to 120 seconds. Check node exporter target health,
job exit status, file permissions, scheduler overlap and clock skew. Inspect
`aperture_ledger_snapshot_ok` and `aperture_kafka_snapshot_ok` independently.
Restore the failing source and verify two advancing timestamps. Stale snapshots
suppress backlog alerts. Check fresh counts before declaring recovery.

## Relay

**ApertureOutboxStalled** fires when the oldest pending record exceeds 120 seconds
for three minutes. Check relay health, lease expiry, broker acknowledgements and
DynamoDB update failures. Restore delivery and allow the [relay](adr/004-settlement-relay.md)
to retry. Never delete pending rows or manually mark them sent. Confirm oldest age
and pending count drain, then verify reporting.

## Reservations

**ApertureHoldsOverdue** fires after two minutes with at least one hold aged
300 seconds or more. Compare the missing-evidence count with recovery worker
results. Follow [hold recovery](adr/005-hold-recovery.md) for saved counts and
[reviewed resolution](adr/006-admin-resolution.md) for uncertain charges.
Never release funds on age alone. Verify overdue counts clear and run the
[ledger audit](LEDGER_AUDIT.md) on a quiescent workload. Escalate discrepancies
to billing operations with the independent allocation and evidence.

## Consumer

**ApertureConsumerBehind** fires after five minutes above 1,000 total offsets.
Check max partition lag, projection exceptions, commit failures, rebalances and
DynamoDB throttling. Restore the blocked dependency and verify lag drains.
**ApertureOffsetsInvalid** fires after one minute with any commit outside
retention bounds. Preserve offsets and source records, stop affected processing
if replay risks data loss, and reconcile missing events against the durable ledger.
Avoid arbitrary offset resets. Confirm committed positions and audit projected
spend before closing.

## Hosted notification drill

The Prometheus and Grafana CI job checks alert expressions and hold times with
promtool. A second check runs a checksum-pinned Alertmanager on loopback with
[isolated receivers](../monitoring/alertmanager.test.yml). It injects synthetic
alerts from each rule into the v2 alerts API, waits for firing webhooks, then
ends the same alerts and waits for resolution. It verifies labels, annotations,
runbook paths, status and receiver. No paging credentials are required.

[Hosted evidence](https://github.com/COolAlien35/Aperture/actions/runs/50083398628/job/154409897104)
shows six critical and four warning alerts delivered and resolved at the
on-call and operations test endpoints respectively. This checks routing
separately from rule evaluation. The staging drill must cover the connection
from the deployed evaluator through to an authorized test recipient.

For a missing delivery, inspect the failed rule name, route matchers,
receiver path and `send_resolved` setting. Keep both test ports (19093 and
19094) free on the runner. Never use the loopback configuration in staging.
Reverting this CI step has no effect on deployed alarm configuration.

## Staging drill

On an isolated mock stack with a test notification receiver, record the revision,
verify normal snapshots, then pause the snapshot scheduler for five minutes.
Expect the collector alert to fire after the freshness window and hold period.
Resume the scheduler even if notification fails. Confirm delivery and resolution,
record timestamps and retain redacted evidence. This drill is pending.

Direct alerts for load balancer health, task restarts, Redis faults, DynamoDB
throttling, audit discrepancies, DLQ depth and cloud spend require additional
metric sources or deployment configuration. Configure them before release.
## Quarantine

`ApertureQuarantineOldRecords` fires when the oldest retained quarantine
envelope exceeds fifteen minutes for two minutes on a fresh snapshot.
Check the source position and failure category, then follow the
[quarantine and replay runbook](KAFKA_QUARANTINE.md). Retained envelopes
remain visible after a successful replay until broker retention deletes
them. Use the incident record to track which coordinates were reviewed.

## Staging ledger

CloudWatch alarms on any read or write throttle event in one minute,
separately for the table and the team index. Check consumed units and the
affected partition keys without exporting tenant identifiers. Pause synthetic
traffic and reduce reconciliation or relay concurrency before changing capacity.
Check the total approved read and write allowances including the index.
Confirm outbox drain and reconcile held attempts after recovery.

## Staging cache

Each Valkey node alarms at 80% memory usage for three consecutive minutes.
Check both nodes, replica lag, expiring cache volume and failed writes.
Disable optional cache traffic first. Preserve admission keys and holds.
Do not flush the replication group or enable eviction to clear the alarm.
Verify reconnect, script loading and budget admission after recovery.

## Staging broker

One offline partition in any minute triggers the cluster alarm. Inspect
partition leaders, in-sync replicas and broker logs. A single broker loss
can also block new writes with both replicas required even when leaders are
available. Check the relay backlog and oldest pending age. Stop load before
the admission cap, restore replication and verify delivery and offsets.
Do not lower minimum ISR or force an unclean election to resume writes.

All seven staging alarms send alarm and recovery transitions to an approved
same-account SNS topic. P15 must verify the topic policy, confirmed test
subscription and actual delivery. Missing cache or broker data warrants a
telemetry check. Missing throttle series alone cannot establish ledger health.

## Staging tasks

Each ECS service alarms when the minimum running task count is below its
floor for three consecutive one-minute periods. Missing data counts as a
breach. The gateway floor is two. Relay, consumer and reconciliation each
require one. Check Container Insights telemetry and ECS service events
before attributing the alert to a task crash. Review stopped task reasons,
health checks, subnet capacity, image pulls and secret access. Do not print
task environment values.

During a rollout, confirm the circuit breaker restored the last stable
revision. Verify the running digest, readiness in both zones, admitted
requests, persisted usage, consumer lag and hold recovery. Stop the rollout
and escalate if the original revision cannot recover. Running task counts
alone do not show that workers are making progress. Check relay, consumer
and reservation alerts as well.
