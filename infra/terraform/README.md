# Aperture staging foundation

This directory defines the first P14 staging resources. It is for validation
and mock plans only. Remote state, runtime dependencies and service deployment
are unfinished. Do not run a live apply from this checkout.

## Validation

The required Terraform network job verifies the Terraform 1.13.5 Linux archive,
runs backend-free initialization with the committed AWS 6.21.0 lock, validates
the configuration and runs plan-only tests against a mocked AWS provider.
No AWS credentials or OIDC grant are configured. The provider lock includes
Linux amd64 and macOS arm64. Regenerate it deliberately with
`terraform providers lock -platform=linux_amd64 -platform=darwin_arm64`
and review checksum changes with dependency updates.

On a machine with space for Terraform and its provider, the equivalent checks
from this directory are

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

Each zone has separate /24 subnets and route tables for the load balancer,
tasks and data services. The first two public subnets use the internet
gateway. Each task subnet routes outbound traffic through its own zone's NAT.
S3 and DynamoDB use gateway endpoints. Private task HTTPS egress permits
provider APIs, ECR, logs and Secrets Manager. The TCP 443 rule does not
filter destinations by hostname. Data subnets have no default internet
route. Tasks must keep public IP assignment off when services are added.

| Source | Destination | TCP | Purpose |
|---|---|---:|---|
| Internet | ALB | 443 | Regional ACM certificate, known host only |
| ALB | Gateway | 8000 | Private HTTP and readiness |
| Gateway and reconciliation | Cache | 6379 | TLS client connections |
| Relay and consumer | Broker | 9098 | MSK IAM listener |

The ALB returns 404 for other hosts. Its Fargate target group uses IP targets,
`/health/ready` and the [160-second drain and idle assumptions](../../docs/INTEGRATION.md#gateway-shutdown-p1203).
The SG rules permit connections. P14.01.2 and P14.01.5 must configure and
test encryption, client authentication, broker replication and reconnection.
No workload is attached to these subnets yet.

## Dashboard and identities

CloudFront serves the public application shell on its assigned HTTPS hostname.
The versioned S3 bucket blocks public access. Only this distribution receives
the bucket policy grant for signed object reads. No assets are shipped by
Terraform. The future deployment must verify the dashboard checksum, upload
the versioned build, then switch the entry document. Preserve its previous
version for rollback. The distribution strips the leading `/api` before
forwarding to the API hostname over HTTPS. The origin request policy forwards
authorization and query parameters and replaces the viewer host. Caching is
disabled. Configure the exact dashboard origin for gateway CORS when creating
tasks. Verify authentication, logout and cross-tenant isolation in staging.

Each service gets a separate task role and execution role scoped by account
and region in the ECS trust policy. Only gateway and reconciliation execution
roles can retrieve their respective injected secret ARNs. Terraform provisions
empty secret containers. Populate and rotate values separately. No secret
values belong in inputs, state or CI logs. Application roles remain without
data permissions until the table and broker ARNs exist. Bind minimal table,
index, topic and group permissions there. Scope log delivery and image pulls
when creating the task definitions. Never attach the deployment role to tasks.

## Approval and cost boundary

Two NAT gateways, public IPv4 allocation, the ALB, CloudFront, S3 storage,
Secrets Manager and traffic incur costs if deployed. Obtain a region-specific
estimate and explicit approval before provisioning. Bootstrap private,
encrypted, versioned and locked state separately. Review any existing DNS
records before import. Disable public routes and drain tasks before removal.
Preserve state, audit evidence, object versions and rollback artifacts until
retention is approved. The bucket refuses forced deletion. Deleted secrets
have a seven-day recovery window. Follow the [staging contract](../../docs/STAGING.md).
