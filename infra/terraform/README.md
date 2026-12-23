# Aperture staging foundation

This directory defines the first P14 staging resources. It is for validation
and mock plans only. The [state bootstrap](../bootstrap/README.md) is separate.
Live backend initialization, cloud clients and deployment are pending. Do not run a live apply from this checkout.

## Validation

The required Terraform network job verifies the Terraform 1.13.5 Linux archive,
compares the AWS 6.21.0 locks in both roots, initializes without a backend,
validates both configurations and runs plan-only tests with mocked AWS.
No AWS credentials or OIDC grant are configured. The provider lock includes
Linux amd64 and macOS arm64. Regenerate it deliberately with
`terraform providers lock -platform=linux_amd64 -platform=darwin_arm64`
and review checksum changes with dependency updates.

On a machine with space for Terraform and its provider, the equivalent checks
from this directory are below. Repeat them in `../bootstrap`.

```sh
terraform fmt -recursive -check -diff
terraform init -backend=false -input=false -lockfile=readonly
terraform validate
terraform test
```

The [fixtures](tests/network.tftest.hcl) contain invented values. Before
planning a real environment, obtain an approved account, spending ceiling,
owner, expiry, two available zones and a non-overlapping private /16 in
10.0.0.0/8. Confirm the Route 53 hosted zone controls the chosen API name
and that the regional ACM certificate is issued and covers that exact host.
Terraform checks the input format and account/region binding. It cannot prove
domain control through the mocked plans. Expiry blocks stale new plans.
It does not automatically tear down resources.

## Network and ingress

Each zone has separate /24 public, task and data subnets. NAT lives in the
public subnets. Fargate runs without public IPs. Only the gateway gets NAT
egress to the reviewed IPv4 ranges in `staging.provider_egress_cidrs`. Use
current provider-approved ranges and verify DNS resolution and HTTPS reachability
before a live upstream test. An empty set disables external provider access.
ECR API, ECR Docker, Logs and Secrets Manager use private interface endpoints.
S3 image layers and DynamoDB use gateway endpoints and AWS prefix lists. The
internal ALB runs in the data subnets and has no direct public ingress.

| Source | Destination | TCP | Purpose |
|---|---|---:|---|
| CloudFront VPC origin | Internal ALB | 443 | Regional ACM certificate and known origin host |
| ALB | Gateway | 8000 | Private HTTP and readiness |
| Gateway and reconciliation | Cache | 6379 | TLS client connections |
| Relay and consumer | Broker | 9098 | MSK IAM listener |

The ALB returns 404 for other hosts. Its Fargate target group uses IP targets,
`/health/ready` and the [160-second drain and idle assumptions](../../docs/INTEGRATION.md#gateway-shutdown-p1203).
The security groups permit these connections. Controlled fixtures exercise IAM
client authentication and reconnect handling. P15 must verify encryption,
replication and access from live tasks. No workloads are deployed.

## Dashboard and identities

CloudFront serves the public application shell on its assigned HTTPS hostname.
The versioned S3 bucket blocks public access and defaults to SSE-KMS. The
distribution has read-only access through signed S3 requests and a KMS policy
scoped to its ARN. The deployment role needs KMS permissions for its asset
upload and verification. CloudFront WAF applies an AWS managed rule group and
a 2,000-request limit per source IP per five minutes. No assets are shipped by
Terraform. The future deployment must verify the dashboard checksum, upload
the versioned build, then switch the entry document. Preserve its previous
version for rollback. The distribution strips the leading `/api` before
forwarding through the VPC origin over HTTPS. SDK clients use the CloudFront
host with base path `/api/v1`. The ACM-backed hostname is used by the origin. The origin request policy forwards
authorization and query parameters and replaces the viewer host. Caching is
disabled. The gateway CORS setting uses the exact CloudFront origin. Verify authentication, logout and cross-tenant isolation in staging.

Each service gets a separate task role and execution role scoped by account
and region in the ECS trust policy. Only the gateway execution
role can retrieve its four injected secrets. Terraform provisions
empty secret containers. Populate and rotate values separately. No secret
values belong in inputs, state or CI logs. Application roles now reference the
ledger, cache users, usage and quarantine topics and consumer group by ARN.
The normal relay role excludes the legacy migration scan. Each execution role can pull from the shared runtime repository and write
only to its service log group. ECR token retrieval requires a wildcard resource. Never attach the deployment role to tasks.

## Managed data and monitoring

### Ledger

The Standard table uses string PK/SK and the existing ALL projection on
GSI1PK/GSI1SK for the team index. Both use provisioned capacity. Supply
`capacity.available_reads` and `capacity.available_writes` from a reviewed
account inventory after deducting all existing allocations. Each must cover
the sum of its table and index inputs. The tests use 6 + 4 units per direction
as synthetic inputs only. Terraform does not discover free-tier eligibility
or consumption. Recheck the allowance before apply. Account for transactional
writes, projection amplification, scan cost and outbox index load during P15.

Server-side encryption and deletion protection are enabled. TTL is omitted
to preserve accounting and replay records. No paid PITR or additional backups
are enabled. Require a reviewed recovery plan and cost approval before storing
non-disposable data. P17 needs a separately authorized restore source.

### Valkey

The private Valkey 8 replication group uses two nodes in distinct zones,
TLS, encryption at rest and failover. No snapshots are scheduled. Admission
keys cannot be evicted to accommodate optional cache entries. Both share the
same memory ceiling, so disable optional caching under pressure. Rebuild
mirrors from the ledger after loss. The gateway uses explicit Lua and data
commands. Reconciliation can only read budget limit keys. Use separate
[short-lived IAM credentials](https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/auth-iam.html)
for those users. Terraform supplies APERTURE_CACHE_HOST, APERTURE_CACHE_GROUP
and APERTURE_CACHE_USER. Each connection signs a fresh token using the task
role and verifies the server certificate and hostname. Never inject REDIS_URL.

Set APERTURE_ENV=staging and AWS_DEFAULT_REGION for all tasks. The SDK
resolves credentials at runtime. The ledger must be aperture-staging-ledger.
Remove local endpoint overrides, static credentials, debug flags and seed
settings. Run the demo initializers only in local mode.

### Kafka

The staging choice is [MSK Provisioned 3.9.x](https://docs.aws.amazon.com/msk/latest/developerguide/supported-kafka-versions.html)
for explicit broker configuration. Budget for two kafka.m5.large brokers,
20 GiB each, traffic and logs even during idle periods. Compare against
serverless cluster hours, partitions, storage and metered throughput using
the approved region, quotas and workload before provisioning. This is a
provisional design. See the [Mumbai cost comparison](../../docs/STAGING_PLAN.md#cost-scenarios).

MSK uses private IAM listeners, encrypted broker traffic and service-managed
storage encryption. Two in-sync replicas are required for acknowledged
writes. Losing a broker can stop publication. Preserve the outbox while the
broker recovers. The relay can write only the usage topic and the consumer
can read that topic, manage its own group and write the DLQ. Neither has
topic administration rights. Set KAFKA_BROKER to the regional IAM bootstrap
list on port 9098 with SASL_SSL and OAUTHBEARER. The shared client renews
tokens on authentication when less than a minute of validity remains.

Auto-creation is disabled. The `topic_specification` output describes the
required three partitions, replication factor two, seven-day usage retention
and fourteen-day quarantine retention. An approved private initializer must
create and verify both topics before workers start. Never use the single
replica local defaults. Staging still needs IAM signing and refresh, replay,
rebalance and broker recovery tests.

### Monitoring

Broker logs have fourteen-day retention. Supply `alarm_topic_arn` for an
existing staging SNS topic in the approved account and region. Verify its
publish and encryption policies and use an approved isolated receiver.
Seven alarms cover table and index throttling, each cache node and
[offline Kafka partitions](https://docs.aws.amazon.com/msk/latest/developerguide/metrics-details.html).
Follow the [staging incident procedures](../../docs/ALERTS.md#staging-ledger)
and test both alarm and recovery delivery in P15.

## Fargate services

The required `runtime` input controls task creation. Explicit `null` is
for **initial bootstrap only**. It creates no tasks but still plans the
billable network, data services, registry and cluster. Changing an existing
deployment to null would remove its services. Never use that as rollback.
Before enabling workloads, populate secrets,
initialize topics and verify the signed Linux amd64 image and price catalog.
Supply a reviewed manifest digest and versioned integer nano-USD rates with
maximum input token counts. The mock test prices are synthetic.

| Service | Python module | vCPU | Memory MiB | Desired range |
|---|---|---:|---:|---:|
| Gateway | gateway.server | 1 | 2048 | 2–4 |
| Relay | relay.main | 0.25 | 512 | 1 |
| Consumer | consumer.main | 0.5 | 1024 | 1–3 |
| Reconciliation | reconciliation.main | 0.25 | 512 | 1 |

The gateway targets 60% CPU and 70% memory with 60-second scale-out and
300-second scale-in cooldowns. Consumer scaling uses the maximum one-minute
[MSK SumOffsetLag](https://docs.aws.amazon.com/msk/latest/developerguide/metrics-details.html)
for the usage topic and consumer group. Add one after two minutes at or
above 1,000 offsets and remove one after ten minutes at zero. Missing data
does not trigger scale-in. Cooldowns are 120 and 300 seconds respectively.
The consumer ceiling matches the three partitions. Terraform ignores desired
count changes after creation, so monitor singleton drift as well as the
[service floor alarms](../../docs/ALERTS.md#staging-tasks).

Each service uses both task subnets and zone rebalancing. Verify actual
placement during P15. Only the gateway attaches to the target group. The
container probes liveness and the ALB probes readiness, with 60 seconds
of startup grace. Workers rely on essential process exit and pipeline alarms.
Tasks receive 30 seconds to stop. CloudWatch retains logs for 14 days.
Budget for Container Insights and temporary overlap during rollout.

Rolling updates require 100% healthy capacity and allow up to 200% of
desired count. ECS can roll back a failed deployment only after a stable
baseline exists. Keep the previous task revisions and immutable images.
Confirm the running revision after stabilization and run authenticated
settlement smoke. Restore the previous reviewed digest and configuration
if smoke fails. Verify service health and ledger consistency, and keep
the failed rollout marked failed. Retire retained revisions separately
after rollback and retention approval.

## Approval and cost boundary

Use the [staging change plan](../../docs/STAGING_PLAN.md) for cost scenarios, resource limits, migration and teardown.

Two NAT gateways, public IPv4 allocation, the ALB, CloudFront, S3 storage,
Secrets Manager and traffic incur costs if deployed. Obtain a region-specific
estimate and explicit approval before provisioning. Bootstrap private,
encrypted, versioned and locked state separately. Review any existing DNS
records before import. Disable public routes and drain tasks before removal.
Preserve state, audit evidence, object versions and rollback artifacts until
retention is approved. The bucket refuses forced deletion. Deleted secrets
have a seven-day recovery window. Follow the [staging contract](../../docs/STAGING.md).
