# Staging cost and change plan

**Draft for review, 18 December 2026.** Mumbai (`ap-south-1`) matches the
mock tests. No target, budget, expiry, change window or teardown owner has
been approved. No AWS plan was generated. The [nine scan findings and GitHub
controls](STAGING.md#p14021-infrastructure-and-release-review) block deployment.

## Cost scenarios

Run `python3 -m scripts.staging_cost` from the repository root. These are
USD on-demand planning subtotals before credits, tax and discounts. Four hours
means four billable hours for every service, including setup and teardown.
Extend the window for provisioning delays. Monthly units are prorated over
730 hours. Totals use unrounded amounts. Min and max vary only ECS task
counts. Neither is a spending limit.

| USD | 4h min | 4h max | 730h min | 730h max |
|---|---:|---:|---:|---:|
| MSK brokers | 1.77 | 1.77 | 322.66 | 322.66 |
| MSK disks | 0.02 | 0.02 | 4.56 | 4.56 |
| Valkey | 0.26 | 0.26 | 47.89 | 47.89 |
| NAT gateways | 0.45 | 0.45 | 81.76 | 81.76 |
| NAT GB | 0.02 | 0.02 | 4.09 | 4.09 |
| Public IPv4 | 0.08 | 0.08 | 14.60 | 14.60 |
| ALB | 0.10 | 0.10 | 17.45 | 17.45 |
| ALB capacity | 0.03 | 0.03 | 5.84 | 5.84 |
| Ledger RCU | 0.01 | 0.01 | 1.08 | 1.08 |
| Ledger WCU | 0.03 | 0.03 | 5.40 | 5.40 |
| Secrets | 0.01 | 0.01 | 1.60 | 1.60 |
| Alarms | 0.01 | 0.01 | 1.30 | 1.30 |
| Metrics | 0.03 | 0.03 | 6.00 | 6.00 |
| Log GB | 0.13 | 0.13 | 24.46 | 24.46 |
| S3 GB | 0.00 | 0.00 | 0.12 | 0.12 |
| Fargate | 0.62 | 1.24 | 113.60 | 227.19 |
| Subtotal | 3.57 | 4.20 | 652.40 | 766.00 |

Rates come from AWS public Mumbai offer files, retrieved 18 December 2026.
The links track current prices. The [model](../scripts/staging_cost.py)
preserves the inputs for this estimate.

* [Fargate](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonECS/current/ap-south-1/index.json)
  Linux x86 runs 2–4 gateways, 1–3 consumers and two singleton workers.
  The steady fleet spans 3–6 vCPU and 6–12 GiB. Rolling deployments can exceed it.
* [MSK](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonMSK/current/ap-south-1/index.json)
  uses two kafka.m5.large brokers with 20 GB each. Serverless would cost
  $583.71 for 730 hours with six partitions before storage and throughput
  (730 × ($0.79 + 6 × $0.0016), plus $0.114 per GB-month, $0.11 per GB in
  and $0.056 per GB out). Recheck feature support and quotas before switching.
  [Valkey](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonElastiCache/current/ap-south-1/index.json)
  uses two cache.t4g.small nodes.
* Two [zonal NAT gateways](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonEC2/current/ap-south-1/index.csv)
  process 0.1 GB/hour combined. Allow four [IPv4 addresses](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonVPC/current/ap-south-1/index.json)
  across NAT and [ALB](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AWSELB/current/ap-south-1/index.json)
  and one average load balancer capacity unit.
* [DynamoDB](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonDynamoDB/current/ap-south-1/index.json)
  uses 6 read and 6 write units on the table plus 4 each on the index.
  Charge all units at paid rates. Measure transactional consumption, retries,
  outbox writes and index amplification before approving capacity. Reject a
  plan exceeding the approved available allocation.
* Allow four [secrets](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AWSSecretsManager/current/ap-south-1/index.json),
  13 explicit standard [alarms](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonCloudWatch/current/ap-south-1/index.json),
  20 custom metrics, 0.05 GB/hour standard log ingestion and 5 GB
  [S3 Standard](https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonS3/current/ap-south-1/index.json).

**Before approval**, save an [AWS Pricing Calculator](https://calculator.aws/)
estimate for the selected region and measured traffic. Add CloudFront requests,
functions and delivery GB, inter-zone and internet transfer, DNS, SNS,
Container Insights, traces, scaling alarms, log retention and queries,
ECR storage and scans, DynamoDB storage and backups, object versions, API
calls, any WAF or key changes, support and taxes. Price external model tokens
separately using the approved catalog and retry limits. Include retained
storage beyond the window. Attach both scenarios, the calculator export,
owner, expiry in UTC, a spend ceiling and a cutoff time allowing teardown.
Confirm budget and forecast notifications reach the owner, check quotas and
schedule an independent cleanup reminder. Stop load on the earlier of the
cutoff or the agreed cost threshold. Billing alerts can lag.

## Resource boundary

Approve only addresses in the reviewed [staging root](../infra/terraform)
and its saved plan for one account, region and two distinct zones. Require
`Project=Aperture`, `Environment=staging`, named `Owner` and future RFC 3339
`ExpiryDate` on every taggable staging resource. Inventory untaggable children
by parent ID and state address. Reject unexpected creations, replacements,
cross-account references or shared-resource deletions. Tags alone do not
authorize deletion.

| Scope | Allowed changes after approval |
|---|---|
| Network | One VPC, six subnets, route tables and associations, internet gateway, two NAT gateways and EIPs, S3 and DynamoDB gateway endpoints, seven service groups and reviewed rules |
| Edge | One ALB, HTTPS listener, host rule, target group, dedicated DNS alias, private versioned dashboard bucket, CloudFront distribution, access control and path function |
| Data | One protected ledger and team index, two-node Valkey group with ACL users, two-broker MSK cluster and configuration, usage and DLQ topics via a private operator |
| Runtime | One immutable ECR repo, ECS cluster, four task families and services, scaling for gateway and consumer, scoped execution and task roles and policies, four empty secret containers, log groups and alarms |

Keep the existing hosted zone, certificate, alert topic, identity provider,
deployment roles and [persistent state root](../infra/bootstrap/README.md)
outside cleanup. Bootstrap uses Purpose=terraform-state and separate retention.
Do not create shared dependencies implicitly.

## Review and migration order

1. Verify independent approval, MFA, target caller, quotas, available zones,
   unused CIDR and hostname, certificate, protected environment and role trust.
   Resolve scan blockers and run the strict check. Record the reviewed main
   SHA and lockfile checksums. Abort on drift.
2. Establish or verify the protected backend separately. For existing state,
   freeze writers, back up privately, follow the bootstrap migration procedure
   and compare lineage, serial and addresses. Stop on any mismatch.
3. In the protected runner, review a locked saved plan with explicit
   `runtime=null` for a **new** environment only. Verify the network, data,
   registry, identities, monitoring and edge inventory above. This step already
   incurs costs. Bind approval to the plan digest, account, region, state
   version and commit. Replan after an hour or any change. Never publish the
   plan or state. Apply only the approved file under the shared staging lock.
4. Verify private access and alarm delivery. Populate secrets out of band.
   Create and inspect both topics from the private operator using the broker
   outputs. Check the ledger schema and capacities. Start empty with disposable
   tenants. Never copy local fixtures. Existing data requires a separately
   reviewed backup, compatibility test, reconciliation and restore drill.
5. Verify the signed image, SBOM, dashboard digest and price catalog. Review
   a second saved plan enabling all workloads. Check readiness, authenticated
   JSON and SSE, persisted settlement, projection lag and dashboard isolation
   before admitting load. Record healthy task revisions and dashboard versions.

## Recovery and cleanup

* On rollout failure, stop traffic, preserve diagnostics and restore the last
  healthy task revisions and matching dashboard bytes under the lock. Verify
  accounting and smoke again. Mark the rollout failed. If no healthy revision
  exists, isolate the environment and investigate. Never revert to null or
  restore state to undo application writes. After partial infrastructure
  changes, reconcile actual resources and review a fresh corrective plan.
* At expiry stop new requests and load, drain streams and relay, verify outbox
  and consumer lag, and reconcile unsettled attempts. Preserve sanitized
  evidence, offsets, DLQ disposition and approved backups. Escalate unresolved
  accounting before deleting data. Freeze deployments and scaling.
* Review a separate destroy plan against the exact state and ownership list.
  Protect shared resources and retained data. Ledger deletion protection
  requires a separate approved change before disposal. Keep rollback images
  and dashboard versions until retention release. Inventory bucket versions
  and delete markers and repository digests before any approved removal.
  Never force emptying. Replan after preparatory changes.
* Execute the reviewed cleanup in dependency order with Terraform. Verify
  DNS withdrawal, distribution disablement, drained tasks, removed load
  balancer, brokers, cache, NAT gateways, released addresses and detached
  interfaces. On partial failure inventory survivors and replan under lock.
* Record account, region, timestamps, removed IDs, pending secret recoveries,
  retained resources, ongoing costs, next review and owner. Check regional
  inventories and global CloudFront, then recheck billing after usage posts.
  Keep state history and approved evidence. Never claim zero cost from an
  empty staging state alone.
