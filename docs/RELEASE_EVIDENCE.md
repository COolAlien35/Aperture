# Release evidence inventory · 21 December 2026

**Pre-release review only.** No candidate SHA or image digest has been approved. Each result below belongs to its own revision. A green historical run cannot sign off another revision.

## Release readiness audit

**Release blocked.** The 21 December review covered [c86186d](https://github.com/COolAlien35/Aperture/commit/c86186d).
[CI](https://github.com/COolAlien35/Aperture/actions/runs/50726700911) and
[Security](https://github.com/COolAlien35/Aperture/actions/runs/50726700898)
passed on the feature branch. The tracker closes 12 of the 18 prerequisite
phases. P11 and P13–P17 remain open. All 12 gates still require sign-off.

| Work remaining | Evidence needed |
|---|---|
| Repository and team review | Review the [Team C comparison](ATTRIBUTION.md#team-c-reconciliation), confirm attribution, choose project license terms and check final notices. Independently review the cache corpus and agree its quality threshold before confirmatory testing. |
| GitHub administration | The read-only check found unprotected main, no matching branch rules and no environments. CODEOWNERS parsed without errors. Assign independent reviewers, enforce required checks, demonstrate a blocked merge and protect staging, staging-publish, staging-infra and release. The connected account has push access without admin rights. |
| Implementation and candidate review | Complete credentialed build, provisioning, deployment, rollback and release integrations. The staging workflow currently rehearses contracts with fixtures. Review the cumulative changes on main and bind checks to the chosen SHA and immutable artifacts. |
| Authorized staging and recovery | Approve account, region, spend, quotas and cleanup window. Bootstrap state, deploy, verify rollback, telemetry and provider smoke, measure cloud performance and net savings, then restore and reconcile in isolation. |
| Final disposition and release | Preserve and independently verify the external evidence bundle before cleanup. Verify resource removal or approved retention and delayed billing. Obtain phase and gate reviews before tagging or publication. |

Run `python3 -m scripts.release_readiness` from the repository root for a
JSON report. It rechecks archive contents, compares the gate table with the
release contract and lists open tracker items. It exits nonzero on open work,
blank license text or inconsistent evidence. After fetching origin, add
`--branches` to compare the four tips with HEAD. Branch differences alone
do not indicate missing behavior. Use `python3 -m scripts.check_staging` to
refresh GitHub environment checks separately. These commands cannot grant
approval or verify license rights.

## Verify the archived evidence

Run `python3 -m scripts.evidence_inventory` from the repository root with the matching benchmark configuration. The command requires all twenty checksum manifests, verifies expected files and recomputes reports. The eighteen later archives additionally verify the run reference and reconcile sanitized ledger evidence. This checks consistency within a trusted checkout. It cannot authenticate a replaced checkout.

| Revision | Archived evidence | Scope |
|---|---|---|
| [a129ecf](evidence/p16/a129ecf/) | Matrix | Original workloads and fault receipts, reports only |
| [e86c53f](evidence/p16/e86c53f/) | Matrix | Expanded comparisons and continuity, reports only |
| [89c3a35](evidence/p16/89c3a35/) | [Smoke and matrix](https://github.com/COolAlien35/Aperture/actions/runs/50443871826/attempts/1) | Accounting and replay |
| [f4d3cfc](evidence/p16/f4d3cfc/) | [Smoke and matrix](https://github.com/COolAlien35/Aperture/actions/runs/50452592432/attempts/1) | Accounting plus JSON timing |
| [ba018de](evidence/p16/ba018de/) | [Smoke and matrix](https://github.com/COolAlien35/Aperture/actions/runs/50501443851/attempts/1) | Provider setup follow-up and accounting |
| [45489a6](evidence/p16/45489a6/) | [Smoke and matrix](https://github.com/COolAlien35/Aperture/actions/runs/50595149505/attempts/1) | Ledger timing baseline |
| [3b3aaf7](evidence/p16/3b3aaf7/) | [Smoke and matrix](https://github.com/COolAlien35/Aperture/actions/runs/50595772808/attempts/1) | Single-worker experiment, reverted |
| [bea1a33](evidence/p16/bea1a33/) | [Smoke and matrix](https://github.com/COolAlien35/Aperture/actions/runs/50598301943/attempts/1) | Authentication, Redis, scheduling and ledger timing |
| [250fdfa](evidence/p16/250fdfa/) | [Paired tenant bursts](https://github.com/COolAlien35/Aperture/actions/runs/50600590767/attempts/1) | Shared and independent budgets, separate post-snapshot accounting |
| [63d0544](evidence/p16/63d0544/) | [Dedicated worker pools](https://github.com/COolAlien35/Aperture/actions/runs/50603427556/attempts/1) | Balanced pool limits, 294 settlements across 42 tenants |
| [16e8c53](evidence/p16/16e8c53/) | [Ledger transport](https://github.com/COolAlien35/Aperture/actions/runs/50626328006/attempts/1) | Five HTTP exchanges per request, 196 settlements |
| [7dc4dc4](evidence/p16/7dc4dc4/) | [Reservation HTTP timing](https://github.com/COolAlien35/Aperture/actions/runs/50629789570/attempts/1) | Connection setup, sending and response headers, 196 settlements |
| [ec662c8](evidence/p16/ec662c8/) | [Reservation CPU timing](https://github.com/COolAlien35/Aperture/actions/runs/50632799798/attempts/1) | Worker CPU and elapsed time, 196 settlements |
| [5331106](evidence/p16/5331106/) | [Thread switch intervals](https://github.com/COolAlien35/Aperture/actions/runs/50635702045/attempts/1) | Three scheduling settings, 294 settlements |

At [43ece25](https://github.com/COolAlien35/Aperture/commit/43ece25), [CI](https://github.com/COolAlien35/Aperture/actions/runs/50454296396) and [Security](https://github.com/COolAlien35/Aperture/actions/runs/50454296387) passed. CI included the clean mock demo and offline drills. Hosted reports can expire. These links do not establish durable retention.

## Gate review

| Gate | Review material | Still required for sign-off |
|---|---|---|
| G0 Baseline | [Integration review](BASELINE.md#p00-integration-review) | Confirm attribution and ownership |
| G1 Local | [SDK and browser demo](DEMO.md) | Repeat on selected candidate and retain sanitized results |
| G2 Security | [Scan policy](SECURITY_SCANS.md) | Candidate findings review and deployed controls |
| G3 Financial | [Audit method](LEDGER_AUDIT.md) | Reconcile staging and restore, explain all holds |
| G4 Delivery | [Quarantine](KAFKA_QUARANTINE.md) and archived fault receipts | Verify live replay and drain timeline |
| G5 Cache | [Evaluation](CACHE_EVALUATION.md) | Approve quality threshold and isolation evidence |
| G6 Cloud | [Staging contract](STAGING.md) | Authorized deployment, HTTPS, replicas and recovery |
| G7 Delivery pipeline | [CI](CI.md) | Enforced checks, provenance, digest, OIDC and rollback |
| G8 Observability | [Alerts](ALERTS.md) and [runbooks](INCIDENT_RUNBOOKS.md) | Verify staging telemetry, notifications and drain |
| G9 Performance | [Results](PERFORMANCE.md) | Matched AWS scale tests and review of missed targets |
| G10 Documentation | [README](../README.md) and [architecture](ARCHITECTURE.md) | Contributor review, licensing and approved release notes |
| G11 Cost | [Staging estimate](STAGING_PLAN.md) | Approved spend, actual costs and verified cleanup or retention |

JSON gateway p95 fell from 268.205 to 140.344 ms across two hosted runs and still exceeded 50 ms. The subsequent ledger baseline measured 116.199 ms and the single-worker experiment measured 116.307 ms. The [request profile](PERFORMANCE.md#request-time-breakdown) measured 148.629 ms. Cache reduction reached 22.22% against 40%. The 204-request gateway workload does not demonstrate production capacity.

## Branch and attribution review

See the [contributor review and sanitized demo receipts](ATTRIBUTION.md) and [runtime license inventory](DEPENDENCIES.md).

At c86186d, main (99861dc), Team A (74ee8fa) and Team B (9b3fe02) were ancestors. The checkout was 77 commits ahead of main. [Team C](https://github.com/COolAlien35/Aperture/tree/cfaa96be46f8cc1d68fb5af06e7222f1c2f0fb55) has seven commits outside that history. Review the [transactional consumer changes](adr/002-consumer-projection.md) and compare the dashboard and schema against the [baseline](BASELINE.md). Preserve original authorship. The branch search did not identify contributor PRs for these team heads. Confirm PR links with maintainers. The [license file](../LICENSE) was empty at the time of the audit. Record approval of the project license terms before distribution.

## Candidate handoff

Follow the [offline bundle procedure](OFFLINE_BUNDLE.md) to prepare and independently verify the pre-cleanup index.

1. Choose a reviewed commit and immutable image digest. Record both alongside the workflow run and attempt, operator, UTC timestamp and environment in the external bundle.
2. Collect candidate CI and coverage, security and provenance, demo, benchmark inputs and raw results, ledger audit, drill timeline, staging, rollback and restore evidence. Remove credentials and private payloads before archiving. Record each file's SHA-256 and have an independent reviewer verify access and checksums before teardown.
3. Reserve a cleanup entry for the final scoped inventory, costs, retained owners and billing follow-up. Collect G0–G11 decisions and signatures outside the candidate tree. If the candidate changes, repeat affected checks and invalidate superseded evidence. Follow the [tracker](APERTURE_EXECUTION_TRACKER.md) before any tag or publication.
