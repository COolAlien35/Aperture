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
job. This is evidence for the build and test workflow. Signatures, verified
registry publication and deployment still require the protected adapter.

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

The receipt is input for the future ECR publisher. The workflow has no AWS
credentials or image publication step.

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
identified nine high or critical deployment blockers. The [branch baseline](../infra/trivy-baseline.json)
records severity, rule, resource, source filename and SHA-256 within each root.
The branch check rejects additions, changed source bytes and stale entries.
Remove resolved entries after reviewing the scan. Never refresh hashes automatically.
Low and medium findings remain visible in job logs.

| Finding | Required review before deployment |
|---|---|
| AWS-0104, four task groups | TCP 443 can reach any IPv4 destination through NAT. Evaluate private AWS endpoints for workers and restricted provider egress for the gateway. Test image pulls, logs and API reachability before removing routes. |
| AWS-0053, public ALB | Confirm the public API requirement and restrict direct origin access if only CloudFront should reach it. The listener uses TLS and a default rejection response. |
| AWS-0011, CloudFront | Evaluate WAF rules, rate limits, logging and cost. Application admission alone leaves the edge exposed. |
| AWS-0132, two S3 buckets | State uses SSE-S3 and dashboard storage relies on bucket defaults. Review customer-managed keys, backend access and CloudFront origin decryption before changing encryption. |
| AWS-0179, MSK | Terraform specifies transport encryption and relies on service defaults at rest. Verify the effective key and decide whether to require a dedicated key. |

For deployment run the same two scans from a trusted checkout and execute
`python3 scripts/check_iac.py "$RUNNER_TEMP"` without a baseline. It rejects
every high or critical finding. This remains a prerequisite for the future
apply workflow. A successful branch check never authorizes provisioning.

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
