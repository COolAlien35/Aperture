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
