# Staging approval and deployment contract

P13 defines checks and handoffs for P14 and P15. Nothing here grants access,
publishes a container, applies Terraform or starts AWS resources. The current
CI and Security workflows build separately. Their results alone cannot prove
that one image was both tested and scanned.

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
2. Create the GitHub environment named `staging` explicitly before any job
   references it. Require an independent reviewer and prevent self-review.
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

The offline contract accepts a previously verified rollback image in the same
repository. It does not implement the first deployment, AWS identity checks,
Terraform locking, cryptographic verification, ECS operations or live smoke.
Those require the reviewed P14 implementation and P15 staging authorization.
