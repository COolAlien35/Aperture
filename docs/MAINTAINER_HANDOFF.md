# Aperture AWS v1 handoff for COolAlien35

**Start on `codex/p18-team-c-review`. Release is blocked.** You are taking
over coordination, implementation and evidence collection. The target is
an AWS-backed release. No pull request, merge, deployment or cleanup was
initiated for this handoff.

At [9cbb789](https://github.com/COolAlien35/Aperture/commit/9cbb789), the
branch was **79 commits ahead of main** (`99861dc`). [CI](https://github.com/COolAlien35/Aperture/actions/runs/50731631346)
and [Security](https://github.com/COolAlien35/Aperture/actions/runs/50731631381)
passed. Local verification covered 886 Python tests, five dashboard tests,
lint, type checks and the dashboard build. Those receipts apply to that
revision only. This handoff follows it on the same branch.

## First session

1. Start from a clean checkout of the cumulative branch. If you already have
   a clone, fetch origin and switch to this branch instead of cloning again.
2. Check the [execution tracker](APERTURE_EXECUTION_TRACKER.md) and run the
   commands below. Save the current SHA and the audit output for review.
3. Confirm who has GitHub administrator access. Start independent cache
   labeling and license review while the administrator prepares protections.
4. Review the cumulative changes before opening a PR. Soham requested a
   branch-only handoff. Coordinate the PR and reviewer notifications with
   him before proceeding. Do not push the branch directly to main.

```sh
git clone --branch codex/p18-team-c-review https://github.com/COolAlien35/Aperture.git
cd Aperture
git fetch origin
git status -sb
git rev-parse HEAD
git log --oneline origin/main..HEAD
git diff --stat origin/main...HEAD
make bootstrap
.venv/bin/python -m scripts.evidence_inventory
.venv/bin/python -m scripts.release_readiness --branches
```

Use `uv`, Python 3.11.15, Node 22.17.1 and `redis-server`. The inventory
should verify 20 historical archives, including 18 with accounting checks.
The readiness report intentionally exits 1 while work is open. Inspect
its JSON. Six prerequisite phases remain open and all twelve release
gates await independent sign-off. P18 covers final evidence and publication.

Run `make test-python-ci`, `npm --prefix dashboard ci`, `make test-frontend`
and `make test-staging-contract` for local checks. Keep Docker workloads
on GitHub Actions or a separate machine with sufficient disk space.
The [mock demo](../README.md#run-the-mock-demo) requires no provider keys.

## What to keep

- The tracker closes P00–P10 and P12. Hosted tests already exercise the
  gateway, ledger, consumer, dashboard, monitoring and shutdown. Repeat the
  applicable checks on the selected main candidate.
- Main and the Team A and B tips were ancestors of the reviewed branch.
  [Team C's seven separate commits](ATTRIBUTION.md#team-c-reconciliation)
  were reviewed. Keep the transactional consumer and authenticated dashboard.
  Importing the older dashboard would reintroduce simulated success on API
  failure. Dedicated summary, forecast and budget approval views remain
  product decisions, as do session attribution, cost per PR and coverage maps.
- Keep the production worker and scheduling defaults. [Hosted results](PERFORMANCE.md)
  missed the 50 ms gateway p95 target at ten concurrent requests. A single
  four-request result below target does not establish sustained capacity.
  Report stretch-target misses alongside actuals. Never waive accounting
  failures.

## Work to finish, in order

### 1. P11 and P18.01 · Confirm labels, authorship and licensing

These assignments are pending. No review requests have been sent.

| Person | Action | Evidence to retain |
|---|---|---|
| oki-dokii | Independently label all 46 pairs in a copy of the [blank worksheet](cache-review-v2.json). Fill in `reviewer` and every `reuse` decision before comparing with existing labels. | Dated response, corpus digest and disputed pair IDs |
| COolAlien35 | Review the proposed 0.94 threshold, 98% minimum observed precision, at least one semantic hit and zero isolation violations. Fill in `protocol_reviewer` and `accept_protocol`. You authored the corpus, so keep the independent labeling separate. | Recorded decision before the confirmatory run |
| COolAlien35 and contributors | Confirm [credit and ownership](ATTRIBUTION.md), missing PR links, diagram permissions and [dependency notices](DEPENDENCIES.md). At handoff, the root [LICENSE](../LICENSE) was blank after MIT terms were removed. Obtain owner-approved terms before distribution. | Reviewed terms, final notices and attribution used by the release |

Keep completed review files outside the checkout. Run the following command
with the actual path to the completed copy.

```sh
.venv/bin/python -m scripts.cache_review compare /path/to/completed-review.json
```

Resolve disagreements and version any changed corpus. A successful comparison
cannot authenticate a reviewer. Repeat the [cache evaluation](CACHE_EVALUATION.md)
after agreement. Finish P11 with representative avoided charges minus lookup,
embedding, audit, storage and infrastructure costs. The [cost model](CACHE_COST.md)
and 22.22% synthetic call reduction alone cannot establish net savings.

### 2. P13 · Put GitHub controls in place

At handoff, GitHub reported no active main rules, no main protection and
no deployment environments. The connected account had push access without
admin rights. The branch's [CODEOWNERS](../.github/CODEOWNERS) lists
COolAlien35, oki-dokii and xerlixx. GitHub found no syntax errors. Review
routing for a PR uses its base branch's file.

```sh
.venv/bin/python -m scripts.main_rules --proposal
.venv/bin/python -m scripts.main_rules
.venv/bin/python -m scripts.check_staging
```

These commands print a proposal or read settings. An administrator must
apply the reviewed controls. Confirm all six [required checks](CI.md#required-checks-and-administrator-handoff)
on a PR before enforcing them. Require independent code owner approval,
dismiss stale approvals, block deletion and force pushes, and review bypass
access. Create `staging`, `staging-publish`, `staging-infra` and `release`
with main-only deployment rules, independent reviewers and no self-approval.

Prove a failed check blocks merging, then push a correction and verify a
fresh review is required. Test docs-only and fork PRs, synchronization and
merge groups if enabled. Check permissions, pinned actions, cancellation,
coverage reports, scans and sanitized artifact retention. Exercise the
trusted scheduled/manual fault suite and intentional cleanup failure.
Record PR links, exact revisions, workflow attempts and merge outcomes.

### 3. P14 · Complete the live deployment path

The [Terraform topology](../infra/terraform/README.md) and [offline contracts](STAGING.md)
exist. The staging rehearsal uses fixtures. **Live adapters and protected
workflows still need implementation.** Assign an infrastructure operator
and agree on the AWS account, region, two zones, DNS and certificate inputs,
quota checks, spending ceiling, owner, expiry and teardown window first.

- Review the [cost and change plan](STAGING_PLAN.md). Bootstrap [private remote state](../infra/bootstrap/README.md)
  separately and verify encryption, locking, versioning and access.
- Implement protected OIDC roles and adapters for build, publish, plan,
  apply, deploy, rollback, cleanup and release. Follow the [operation contract](../scripts/staging_operations.py).
  Keep PR jobs credential-free. Serialize mutations under the shared lock.
- Verify the saved plan, state version, account, revision, tags and exact
  allowed resources. Obtain explicit approval before provisioning. Keep
  credentials, state, real prompts and unredacted evidence out of Git.

### 4. P15 · Select and prove one staging candidate

After review and integration, select the protected main tip. Run
`make check-release-runs` and confirm the reported SHA matches the candidate.
Follow [STAGING.md](STAGING.md). Record the successful CI and Security run IDs
and attempts, infrastructure revision, platform, immutable image digest,
dashboard checksum, SBOM and provenance. Deploy the same tested image.

Verify HTTPS, private connectivity, IAM, secrets and both gateway replicas.
Capture a healthy baseline before testing a failed rollout and rollback.
Run authenticated JSON and streaming smoke, tenant and role denials, managed
budget contention, Redis recovery, broker replay and dashboard checks.
Verify traces, alarm delivery and resolution, scaling, drain and ALB behavior.
Run real-provider smoke only with approved caps and credentials, separately
from synthetic load. Recheck the restored healthy candidate.

### 5. P16 and P17.01 · Measure and recover

- Follow [BENCHMARKS.md](BENCHMARKS.md) for authorized cloud measurements.
  Validate generator capacity, sustained throughput, concurrency, errors,
  cold starts, scaling efficiency, rolling deployment and failure recovery.
  Restore normal replica counts. Reconcile every workload against independent
  dispatch records using the [ledger audit](LEDGER_AUDIT.md). Record actual
  spend and the cache economics needed for P11.
- Follow the [recovery runbooks](INCIDENT_RUNBOOKS.md). Confirm a usable
  approved backup first. The Terraform configuration disables PITR. Restore
  into an isolated table, verify access and schema, identify missing writes,
  rebuild Redis and replay from verified Kafka checkpoints. Reconcile the
  **full** journal. Record interruption, recovery point gap and final drain
  against agreed objectives. Exercise all seven incidents. The local Moto,
  Redis and simulated broker drills do not establish live recovery results.

### 6. P18.01 → P17.02 → P18.02–03 · Archive, reconcile, sign and publish

1. **Archive before teardown.** Follow [OFFLINE_BUNDLE.md](OFFLINE_BUNDLE.md#pre-cleanup-candidate-index).
   Preserve the sanitized candidate evidence externally and have another
   reviewer retrieve and verify the checksums. Keep the original index
   unchanged. Hosted artifacts expire.
2. **Reconcile costs and resources.** With separate authorization, disable
   fault hooks, revoke demo keys, drain work and verify the reviewed removal
   list and ownership tags. Compare regional and global survivors with the
   approved retention list. Record each owner, budget, review date, pending
   deletion and delayed billing follow-up. Stop on an inventory mismatch.
3. **Obtain sign-off.** Add disposition to the final evidence copy. Recheck
   P00–P17 and every [G0–G11 gate](RELEASE_EVIDENCE.md#gate-review) against
   the same SHA, digest and workflow attempts. A changed candidate invalidates
   superseded evidence. Repeat affected checks before signing.
4. **Publish only after approval.** Tag the verified SHA explicitly, use
   existing verified artifacts, publish approved notes and changelog, then
   record the release links, disposition and maintenance owner in the tracker.

**Current stopping point:** the branch is ready for review. No approved
AWS spend, deployment, live recovery, teardown, release tag or publication
is established by this handoff.
