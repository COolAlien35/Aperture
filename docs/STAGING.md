# Staging approval and deployment contract

P13 defines checks and handoffs for P14 and P15. Nothing here grants access,
publishes a container, applies Terraform or starts AWS resources. The full
CI integration job builds one Linux amd64 runtime image, checks the image ID
used by the gateway, relay and consumer, and uses that ID for runtime smoke,
inventory and vulnerability scanning. The independent Security workflow
also scans its own build. Publication still needs a protected handoff that
preserves and verifies the tested image bytes.

## Repository prerequisites

Run `make check-staging-settings` with a GitHub CLI session that can read the
repository. [The audit](../scripts/check_staging.py) makes GET requests only.
For direct invocation with
`.venv/bin/python -m scripts.check_staging`, exit 1 means a prerequisite is missing or unverified. Exit 2 means the API
could not be checked. Both block deployment. The initial audit on 17 December
2026 found main unprotected and no visible staging environment.

1. An administrator enables the [main ruleset](CI.md#administrator-verification)
   and verifies blocked merges. The read-only audit checks the protected flag,
   which alone cannot prove review or required-check enforcement.
2. Create `staging`, `staging-publish`, `staging-infra` and `release` before
   any credentialed job references them. Require an independent reviewer and prevent self-review.
   Disable administrator bypass. Allow the branch `main` only, with no tags,
   using custom deployment branch policies. Treat an unavailable bypass
   setting as unverified. Confirm the environment and reviewer list from
   an administrator session.
3. Record the approved account, region, cluster, ECR repository, platform,
   spending ceiling, expiry, cleanup owner and protected plan location.
   These settings come from reviewed infrastructure and environment
   configuration. A dispatch must not supply its own trusted target.

## Rehearsal

`make test-staging-contract` runs the [offline cases](../tests/test_staging_contract.py)
without Docker, credentials or network access. The same cases run under
`make test-python-ci`. Fixture accounts and region names are synthetic.
The [validator](../scripts/staging_contract.py) checks consistency between
observations. It cannot authenticate a caller or verify signatures by itself.
Any exception must stop the operation. Never deserialize a PR artifact into
the trusted context or accept a caller's approval flag as authorization.

## P14.02.3 staging operations

The [manual rehearsal](../.github/workflows/staging-rehearsal.yml) requires
the current protected main revision in COolAlien35/Aperture. It has read-only
repository access, no environment, no OIDC grant and no dispatch parameters.
It runs the same synthetic tests as branch CI. The [operation contracts](../scripts/staging_operations.py)
share the non-canceling `aperture-staging-mutations` lock and recheck the
revision and approval inside it. Only the test adapter exists today.

| Operation | Protected environment for eventual AWS use | Expected role name prefix | Rehearsed behavior |
|---|---|---|---|
| Build and publish | staging-publish | aperture-staging-publish- | Check tested image and evidence before requesting publisher identity. Verify matching tags without overwriting. Resolve the digest again after publication. |
| Apply | staging-infra | aperture-staging-infra- | Lock state, verify current version and reviewed bytes, reject deletes and replacements, require a clean strict scan, then verify dependencies. |
| Deploy | staging | aperture-staging-deploy- | Check the registered image and four task revisions. Wait for stability, compare actual release, then check JSON, SSE and persisted usage. Restore the predecessor on failure and fail the run. |
| Rollback | staging | aperture-staging-deploy- | Require a compatible known-good release and record operator, reason and time. Restore task revisions and dashboard together, then repeat smoke checks. |
| Cleanup | staging-infra | aperture-staging-infra- | Require separate approval, complete drain and archive, and exact disposable inventory with matching IDs and ownership. Reject mixed plans. Verify remaining resources. |

The trust generator uses [GitHub environment subjects](https://docs.github.com/en/actions/how-tos/secure-your-work/security-harden-deployments/oidc-in-aws)
with an exact repository, environment, account provider and STS audience.
Validate the actual subject format before enabling roles. No role or permission
policy has been installed. The execution identity must match the full reviewed
role ARN. Approval must name the operation. A shared role for apply and cleanup
requires separate operation approvals. The destroy confirmation format is
`DESTROY <account> <region> aperture-staging sha256:<plan-hash>`.

A future live adapter must independently read protected settings and GitHub
approvals, verify the caller and signatures, and derive changes from the same
locked Terraform plan bytes. Resolve untaggable children through verified
parents. Build the disposable inventory from the approved state and live IDs,
excluding shared and retained resources. Store the healthy predecessor and
dashboard bytes durably before service updates. Process loss requires an
external recovery path. Never infer a successful rollout from the rehearsal.
The initial deployment needs a separately approved baseline.

## P14.02.4 release validation

Run `make test-staging-contract` for [synthetic release cases](../tests/test_release_contract.py)
including a complete promotion, interrupted uploads, a completed retry and
rejections. The read-only `make check-release-runs` uses the authenticated
GitHub CLI. It stops on unprotected main, an API failure or a changed head.
Its JSON result identifies the commit and checks. It grants no approval.

### Before candidate selection

Use [latest_runs](../scripts/release_checks.py) as the adapter's run reader.
Resolve active workflow IDs by path. Query the newest main push for the exact
SHA without filtering for success. Require completed successful jobs from
that attempt, including both Python locks, both publishing CodeQL languages,
both final gates, the full integration fault suite, the integrated image scan,
cleanup and evidence upload.
A partial rerun missing required jobs needs a full rerun. The reader rejects
a truncated jobs response. Keep expected jobs and steps in sync with the
workflows using the drift test.

Build and deployment check the runs before retrieving a candidate. Record
`workflow_id`, `id` and `attempt` under both CI and Security. Recheck after
the build and before service updates. A superseding attempt invalidates the
recorded selection even when both attempts passed. Archive signed evidence
before short-lived CI artifacts expire. Successful upload steps alone cannot
prove the contents of a release bundle.

In the integration artifact, `runtime-image/` records the source revision,
image ID, service image IDs, CycloneDX inventory, vulnerability results and
checksums. The runner retains the actual image only for the duration of the
job. This evidence proves the CI integration built and tested an image.
The publishing job builds its own candidate once, runs the same integration
action and scan on that runner, and publishes those tested bytes.

The [Staging publication check](../.github/workflows/staging-publication-check.yml)
requires approval in `staging-publish` and uses GitHub read permissions.
It selects the latest successful main CI and Security attempts, verifies the
integration artifact against GitHub's archive digest, and independently checks
the runtime checksums, three tested service image IDs and vulnerability policy.
It checks the branch tip and run attempts again before printing the receipt.
Run the same read-only check locally with an authenticated GitHub CLI.

```sh
python3 -m scripts.publication_evidence "$(git rev-parse origin/main)"
```

The [Publish staging runtime workflow](../.github/workflows/staging-publish.yml)
runs only from protected main with approval in `staging-publish`. Configure
`STAGING_AWS_ACCOUNT`, `STAGING_AWS_REGION`, and
`STAGING_PUBLISH_ROLE_ARN` on that environment after reviewing the target.
The role needs exact environment OIDC trust, permission to inspect its own role,
and read and push access to the existing private `aperture/runtime` repository.
The job limits its session to those operations and requires immutable tags
and scan-on-push. GitHub-hosted runners attest and verify the OCI manifest,
test evidence checksums and CycloneDX SBOM before requesting AWS credentials.

The publisher rechecks main and the selected CI and Security attempts before
writing the commit tag. It preserves the manifest digest during transfer and
reads the tag back from ECR. An existing tag may be reused only if its digest
matches. The publication artifact contains signed evidence and the confirmed
digest. Image layers and AWS credentials stay out of GitHub artifacts. The
deployment workflow must separately verify the publication and bind the
dashboard, target account, and rollback evidence.

The [Verify staging deployment candidate workflow](../.github/workflows/staging-deployment-check.yml)
revalidates the latest successful publisher attempt and CI checks on protected
main. It verifies the signed evidence before obtaining a session scoped to
reading the ECR manifest and inspecting its own IAM role. Configure
`STAGING_AWS_ACCOUNT`, `STAGING_AWS_REGION`, and `STAGING_DEPLOY_ROLE_ARN` in
the protected `staging` environment. The AWS readback must match the signed OCI
manifest byte for byte under the immutable commit tag. The preflight makes
no ECS, S3 or Terraform changes.

After image-free infrastructure is ready, create the first workload plan
in the private administrator workspace using the verified ECR digest.
Run the local guard on that saved plan before approving its checksum.

```sh
python3 -m scripts.check_workload_plan "$PLAN_FILE" "$VERIFIED_IMAGE"
```

This guard permits the initial creation of four ECS task definitions and
services plus their scaling policies and alarms. It rejects drift, imports,
replacements and changes to shared infrastructure. Keep the plan and its JSON
private. The checksum is review input for the future apply step, alongside
the Terraform state version, dashboard checksum and workload smoke criteria.

### Before P18 publication

Apply the [phase and disposition checks](OFFLINE_BUNDLE.md#final-disposition-and-gate-review) to the final evidence copy.

The [validator](../scripts/release_contract.py) only computes a decision. A
trusted adapter must verify approvals, signatures, builder identity, target,
registry bytes, existing tags and assets independently. Never use the submitted
manifest itself as the source of these observations. Require the protected
`release` environment, an approved manual operation and current main under
the shared lock. The release environment has no staging AWS role.

Approve the SHA-256 of the exact UTF-8 `release.json` bytes separately.
Reject duplicate fields. Its top-level keys are `version` (stable vX.Y.Z),
`sha`, `image` (full registry digest reference), `runs`, `assets` and `gates`.
Each asset maps its logical name to a sha256-prefixed checksum. Include
manifest, config and dashboard bytes alongside the evidence below. Each
G0–G11 record requires approved=true, reviewer, ISO date, sha, image and
an evidence map matching the listed asset checksums. Verify the independent
reviews against the approved manifest hash.

| Gate | Required asset names |
|---|---|
| G0 | baseline |
| G1 | coverage, local |
| G2 | security, sbom |
| G3 | ledger |
| G4 | faults, ledger |
| G5 | cache |
| G6 | staging, restore |
| G7 | provenance, rollback |
| G8 | observability |
| G9 | benchmark, ledger |
| G10 | documentation, notes |
| G11 | disposition |

A missing tag permits creation only for the approved SHA. An existing tag
must resolve to it. Verify every existing asset byte for byte, including
`release.json`. A retry lists only missing uploads. Unexpected or altered
assets block publication. An empty pending list means no uploads are needed.
The returned decision expires when the lock is released. Revalidate under
the publication lock before any future write. No live publisher is installed.

## Credentialed workflow requirements for P14 and P15

Use a protected manual workflow at the reviewed main commit. Before obtaining
credentials, check the repository, event, protected ref, current main SHA,
target and actual environment approval. Recheck after waiting for a lock.
Serialize mutations with a shared staging concurrency group and
`cancel-in-progress: false`. Do not grant credentials to PRs. Grant OIDC only
to the job that needs it. Restrict role trust to the approved repository and
staging environment, and verify the caller account and region before writes.
Separate infrastructure, image publishing and deployment permissions. Keep
saved plans and state private. Log only sanitized identifiers and outcomes.

| Step | Independently obtained evidence and rejection rule |
|---|---|
| Candidate selection | Resolve the latest completed main push runs by workflow identity and revision. Verify both gates, matrix children and full fault evidence. Reject missing, canceled, skipped, stale or failing required checks. |
| Infrastructure | Bind the saved plan SHA-256 to the reviewed target, revision and approval time. Use UTC epoch seconds. The initial review window is one hour. Reject future approvals, expired plans and changed bytes. Verify the state version and lock before applying that exact plan. |
| Build and publication | Build once for Linux amd64. Run integration, smoke and the image vulnerability policy on that same image. Sign provenance and SBOM. Publish to the approved immutable ECR repository. A conflicting commit tag blocks the operation. A matching tag permits verification without overwriting it. |
| Digest verification | Fetch the exact single-platform manifest and config bytes. Hash the manifest for the registry reference. Hash the config for the local image ID. Verify the revision label, platform, scanned ID and integration ID. Independently verify signature, issuer, builder identity, subject and source. Check SBOM, provenance and dashboard bytes against trusted checksums. |
| Deployment | Register only digest-pinned task definitions. Capture the healthy predecessor, including dashboard checksum and task revisions. First establish a healthy baseline in P15 before testing replacement. Wait for service stability and run authenticated JSON and SSE smoke through persisted usage. |
| Failure | Restore the recorded healthy task revisions and dashboard after a failed rollout or smoke. Verify readiness and accounting again. Fail the deployment run even when recovery succeeds. Escalate an unsuccessful recovery. Never assume an infrastructure change can be reversed by a task rollback. |
| Cleanup | [Recheck the archive and inventory](OFFLINE_BUNDLE.md#offline-cleanup-rehearsal), confirm disabled hooks and revoked keys, and reconcile actual survivors against approved retention. Stop on any difference. |

The offline contract accepts a previously verified rollback image in the same
repository. It does not implement the first deployment, AWS identity checks,
Terraform locking, cryptographic verification, ECS operations or live smoke.
Those require the reviewed P14 implementation and P15 staging authorization.

## P14.02.1 infrastructure and release review

On 18 December 2026 the read-only audit still reported unprotected main
and a missing or inaccessible staging environment. Block AWS writes until
an administrator verifies both controls. Neither PR workflow grants OIDC.

### Infrastructure findings

The required Terraform job checks formatting, validates both roots without
a backend, runs mock plans and evaluates [Trivy reports](../scripts/check_iac.py).
Workflow lint runs separately. CI uses the same verified Trivy archive as
the image job and its embedded Terraform checks. Review both pins together.

[The first scan](https://github.com/COolAlien35/Aperture/actions/runs/50155170312/job/154663010930)
identified nine high or critical findings. CI now evaluates both roots with
`python3 scripts/check_iac.py "$RUNNER_TEMP"` and fails on every high or
critical result. Low and medium findings remain visible in job logs.

| Finding | Terraform control and live verification |
|---|---|
| AWS-0104, four task groups | AWS service traffic uses private VPC endpoints. Only the gateway can reach reviewed provider IPv4 ranges through NAT. Verify ECR pulls, log writes, secret retrieval, ledger calls, and provider reachability. |
| AWS-0053, public ALB | The ALB is internal and admits HTTPS from the CloudFront origin-facing prefix list. Verify the VPC origin, certificate hostname, and lack of direct public access. |
| AWS-0011, CloudFront | The edge uses a CloudFront-scoped WAF in `us-east-1` with AWS managed known-bad-input rules and a per-IP rate limit. Verify allowed JSON and streaming requests, the block response and WAF metrics. |
| AWS-0132, two S3 buckets | The persistent state and dashboard buckets use separate rotating customer-managed KMS keys. Verify backend state and lock access, dashboard upload, and distribution-only CloudFront decryption. |
| AWS-0179, MSK | Brokers use a dedicated rotating KMS key. Verify the applied key on the cluster. |

Include KMS grants, publisher access, endpoint costs and WAF in the review.
A successful scan is a prerequisite for a reviewed cloud plan.

### Trust and rollback review

* The bootstrap bucket restricts object access to the infrastructure role,
  denies state deletion and permits lock deletion separately. Verify bucket
  ownership, versioning, state serial and the exact backend account before use.
  Keep publisher and deployment roles away from state and saved plans.
* Require exact OIDC audience `sts.amazonaws.com` and subject
  `repo:COolAlien35/Aperture:environment:staging` for the proposed protected
  environment. That subject alone cannot distinguish jobs or branches.
  Enforce main-only protection and independent review. Isolate role assumption
  by protected workflow identity or separate protected environments before
  enabling credentials. Publisher writes only the runtime repository.
  Deployment passes only the approved task roles and updates staging services.
* ECR tags are immutable and task definitions use digests. Separate CI and
  Security builds leave the identity of the deployed image unproven. Require
  one tested and scanned config, signed SBOM and provenance tied to its
  manifest, and independent verification of the builder and revision.
* Use one non-canceling staging lock across apply, deployment, rollback and
  cleanup. Recheck target and approval inside the lock. Capture the healthy
  task revisions, image digest and dashboard checksum together before updating.
  The ECS circuit breaker cannot restore dashboard bytes or reverse state
  changes. Exercise these controls in P14.02.3–4 before any live rollout.
