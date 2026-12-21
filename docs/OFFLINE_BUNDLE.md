# Offline evidence handoff

## Historical reference

The 19 December rehearsal used the immutable [18dfece snapshot](https://github.com/COolAlien35/Aperture/commit/18dfece2e00777454bcf688c250eb2b1de074e9b). Its archive contains five reports and 83 evidence files, including seven checksum manifests. It combines several earlier revisions. Use it for comparison only. Links in reports may require the full repository.

Rebuild in a checkout containing that commit. Git reads committed files and excludes local credentials and untracked outputs.

```sh
mkdir -p .reports/p18
git archive --format=zip --prefix=historical-18dfece/ \
  -o .reports/p18/historical-18dfece.zip 18dfece2e00777454bcf688c250eb2b1de074e9b \
  docs/evidence docs/PERFORMANCE.md docs/BENCHMARKS.md docs/ATTRIBUTION.md \
  docs/RELEASE_EVIDENCE.md docs/INCIDENT_RUNBOOKS.md
shasum -a 256 .reports/p18/historical-18dfece.zip
```

The local ZIP digest was `337a404634f223446edd04d5d8f2a45c6c33a99c91d3b4b72090f94a04120ae6`. ZIP encoding can vary by toolchain. Verify each internal SHA256SUMS from its directory and follow the [inventory procedure](RELEASE_EVIDENCE.md). Historical checks cannot establish current workflow status.

## Pre-cleanup candidate index

Use Python 3.11 or newer. Work in private storage outside the repository. Have an operator review and redact inputs first. Never include raw Terraform state, secrets, prompts, customer data or credentials. The indexer hashes opaque files and cannot identify sensitive content or establish that the reports are truthful.

1. Select the reviewed main commit and exact ECR image reference ending in `@sha256:<64 lowercase hex digits>`. Obtain the CI and Security run identities independently from [latest_runs](../scripts/release_checks.py) for that SHA. Store a trusted JSON object with keys `sha` and `runs` outside the evidence directory. The latter maps `CI` and `Security` to their integer `workflow_id`, `id` and `attempt`. Refresh this record before verification. Offline checks cannot detect a rerun without updated observations.
2. Freeze the evidence directory while indexing. Include only regular files named exactly as listed below, without extensions except for capture.json. Where multiple reports belong together, retain them as a single reviewed archive with internal checksums.
3. Create `capture.json` from the capture operator's records. Include the six fields below. Use the full commit SHA, immutable image reference, staging identifier, operator handle and UTC capture time. The values here are placeholders.

```json
{
  "sha": "<40 lowercase hex digits>",
  "image": "<ECR repository>@sha256:<digest>",
  "runs": {
    "CI": {"workflow_id": 10, "id": 11, "attempt": 1},
    "Security": {"workflow_id": 20, "id": 21, "attempt": 1}
  },
  "environment": "staging",
  "operator": "reviewer",
  "utc": "2026-12-19T00:00:00Z"
}
```

| Files | What the reviewer checks |
|---|---|
| manifest, config, dashboard | Original image manifest and config bytes, matching revision and linux/amd64 platform, reviewed dashboard build |
| baseline, coverage, local | Branch review, CI links, JUnit and coverage reports, sanitized demo |
| security, sbom, provenance | Findings review, dependency inventory and verified attestations |
| ledger, faults, cache, benchmark | Independent audit, fault timeline, labeled evaluation, raw samples, workload, environment and results |
| staging, restore, rollback, observability | Deployment and recovery records, rollback checks, alert and trace evidence |
| documentation, notes | Reviewed source references and draft notes |

Supply independently reviewed values for the shell variables. Use a fresh index path outside the evidence directory. The first command refuses to overwrite an existing file.

```sh
python3 -m scripts.evidence_bundle prepare "$BUNDLE" "$INDEX" \
  --sha "$SHA" --image "$IMAGE" --runs "$CHECKS"
python3 -m scripts.evidence_bundle verify "$BUNDLE" "$INDEX" \
  --sha "$SHA" --image "$IMAGE" --runs "$CHECKS" --expected "$EXPECTED"
```

Record the printed sha256-prefixed digest separately in an approved review channel. An independent reviewer must retrieve the stored copy and use that separately retained digest as EXPECTED. Verify access, report contents, signatures and retention before cleanup. A changed attempt, candidate or asset requires fresh evidence review.

Keep the pre-cleanup snapshot intact. Add disposition to a separate final copy after P17 cleanup or approved retention. The offline index deliberately lacks gate approvals and release authority. Use the [release contract](STAGING.md) under the shared lock for current workflow, registry, provenance and reviewer checks. No command above deploys, uploads, tags or authorizes teardown.

## Final disposition and gate review

Run `python3 -m scripts.disposition` at the repository root to list open P00–P17 closures and G0–G11 checkboxes. It exits nonzero for open prerequisites, duplicate rows or missing rows. P18 closure itself follows publication. The tracker is a planning aid. The [release decision](../scripts/release_contract.py) separately requires independent review of all 18 preceding phases and all 12 gates for the approved manifest digest.

For the final copy, preserve every indexed file byte for byte and add one UTF-8 JSON file named `disposition`. The following values are synthetic. Use actual candidate identifiers, scoped resource IDs and reviewed cost records. Include global services and items pending deletion in the inventory. Redact secrets before assembly.

```json
{
  "sha": "<candidate commit>",
  "image": "<immutable image reference>",
  "account": "<target account>",
  "region": "<target region>",
  "index_digest": "<separately retained pre-cleanup index digest>",
  "started_utc": "2026-12-20T10:00:00Z",
  "finished_utc": "2026-12-20T11:00:00Z",
  "removed": ["fixture-service"],
  "retained": {
    "fixture-backup": {
      "owner": "example-team",
      "monthly_budget_usd_cents": 200,
      "review_date": "2027-01-10"
    }
  },
  "posted_cost_usd_cents": 100,
  "billing_owner": "example-team",
  "billing_review": "2026-12-27"
}
```

Record monetary amounts in whole USD cents. Each retained ID needs an approved monthly budget, a named owner and a future review date. After full teardown use an empty retained object. Keep the posted charges, billing owner and future billing check even if the final inventory is empty. Reconcile delayed charges before closing the billing follow-up. If a review date passes before publication, refresh the evidence and approvals.

### Independent observations

The following adapter methods are offline contracts exercised with fixtures. The credentialed integration and team reviews remain open. Their inputs must come from independently verified records under the staging lock.

| Method | Required observation |
|---|---|
| `verified_phase_closures(approved_hash)` | Exact P00 through P17 mapping with each phase independently confirmed for the approved candidate |
| `verified_archive(approved_hash)` | Original index bytes after independent retrieval and [bundle verification](#pre-cleanup-candidate-index) |
| `disposition_observations(approved_hash, target)` | Separately retained index_digest, before and after ID lists, approved_removals list, approved_retention mapping and posted_cost_usd_cents from billing |

The approved removals and observed survivors must form an exact, disjoint partition of the original scoped inventory. Compare retained policies to the approved list. Stop on unknown resources or missing evidence and reconcile under the [cleanup plan](STAGING_PLAN.md#recovery-and-cleanup). The archive capture must precede or coincide with cleanup start, and G11 review must be dated on or after completion. A changed pre-cleanup asset or workflow attempt invalidates the candidate comparison.

## Offline cleanup rehearsal

Run these tests from the repository root with the test dependencies installed.

```sh
.venv/bin/python -m pytest -q tests/test_staging_contract.py tests/test_evidence_bundle.py tests/test_release_contract.py
```

The [staging contract](../scripts/staging_operations.py) exercises the cleanup
decision with a simulated adapter under the staging and state locks. The
reviewed plan supplies the image, pre-cleanup index digest, fault hook IDs,
demo key IDs, approved removals and retention policies. Use identifiers only.
Never include key material. The adapter supplies separate observations.

| Observation | Check |
|---|---|
| `cleanup_archive(target)` | Retrieve the sanitized directory and original index bytes. Rebuild the index against the candidate SHA, target registry image and latest workflow attempts. Match both bytes and reviewed digest. Reject future captures. |
| `cleanup_readiness(target)` | Match the complete fault hook and demo key maps to reviewed IDs. Every hook must be disabled and every key revoked. Empty sets require explicit empty inventories. |
| `disposable_inventory(target)` | Match the reviewed removals and saved plan by address and resource ID. Require the observed resource list to equal removals plus approved retention, without overlaps or duplicates. |
| `archived_and_drained()` | Independently confirm evidence preservation and completed drain. Keep the existing state, approval, ownership tag and plan checks. |
| `remaining_inventory(target)` | After simulated execution and infrastructure verification, match the IDs exactly to the retention list. Include global resources and pending deletions. |

Each retained ID needs an owner, nonnegative integer monthly budget in cents
and a future review date. Even complete removal requires a later billing
review in the final disposition. A mismatch after execution means cleanup
is incomplete. Preserve the observations, inventory survivors and obtain a
fresh review before any further action. Never retry deletion automatically.

These tests neither collect cloud inventory nor disable hooks, revoke keys
or remove resources. The live adapter, independent approvals, actual resource
inventory and delayed billing evidence remain outstanding.
