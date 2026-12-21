# Continuous integration

[CI](../.github/workflows/ci.yml) runs on pull requests to main, pushes to main
and codex branches, merge queue checks, manual dispatch and a Wednesday 03:43 UTC schedule after merge. Only superseded
PR and codex branch pushes are canceled. Each main push, queue entry and
manual run has a separate concurrency group. Each job has read-only repository access, a timeout and
pinned action revisions. The hosted integration and browser jobs use disposable Docker stacks and synthetic credentials.

| Check | Local command | What blocks success |
|---|---|---|
| Terraform network | [Infrastructure checks](../infra/terraform/README.md) | Invalid formatting, validation errors, failed mock plans or dashboard path regressions |
| Workflow lint | actionlint v1.7.12 | Workflow syntax, expressions and embedded shell checks |
| Python services | `make bootstrap && make test-python-ci` | Ruff lint and formatting, mypy errors, missing Redis executable, pytest errors including empty collection, or coverage below either floor |
| React dashboard | `npm --prefix dashboard ci && make test-frontend` | Lockfile install, lint, strict TypeScript errors, Node tests or Vite build failure |
| Dashboard browser and clean demo | [Demo runbook](DEMO.md) | Clean Compose startup, authenticated SDK settlement, Chromium workflow or cleanup failure |
| Prometheus and Grafana | `make test-alerts test-dashboards` | Invalid alert rules, mismatched alert fixtures or dashboard query failures |
| Isolated settlement integration | [Hosted Compose stack](INTEGRATION.md) | Redis outage behavior, readiness, provider count, billing, trace, replay, worker restart, offset or audit mismatches |

Use the Python version in `.python-version`, Node 22.17.1 and promtool 3.5.0.
The monitoring targets use the Python environment from bootstrap or a virtual
environment with the locked PyYAML version. Set `PROMTOOL` for a custom location.
The CI runner checks the Linux archive SHA-256 before extracting promtool.

Ruff checks syntax and Pyflakes rules and enforces formatting in gateway,
consumer, relay and reconciliation. Scripts and tests currently enforce syntax,
undefined-name and selected correctness rules. The Python suite includes
`tests/`, `test_gateway.py` and `test_reconciliation.py`. It starts disposable
Redis instances with Unix sockets and uses Moto for DynamoDB. Concurrent
reservation tests serialize only Moto's transaction handler because its in-memory
table copy can race with writes. They check conditional admission and balances.
Actual DynamoDB concurrency still needs separate infrastructure testing.

Run `make typecheck-python` to check all four Python service trees with mypy.
The checker examines unannotated bodies, although untyped parameters can still
carry dynamic values. The [configuration](../mypy.ini) limits missing import
exceptions to boto3, botocore and aiokafka because these packages lack inline
type declarations. The ledger and breaker use local protocols for client methods.

Run `npm --prefix dashboard run typecheck` for strict TypeScript checks on all
React source files. The compiler emits no files. Vite produces the bundle.
Response types describe the expected API contract and do not validate JSON at runtime.

Coverage combines statements and branches. The initial floors are 80% across the
four services and 90% across the combined gateway budget, auth and middleware
packages plus consumer projection. The latter is a subset of the overall report.
Review changes to both scopes alongside the tests. The thresholds do not certify
individual transitions or replace integration evidence.

Python writes JUnit and coverage XML to `.reports/`. CI retains available reports,
the frontend log and build output for seven days. Check the failed step first
when installation or lint prevents report creation.

Weekly Dependabot checks cover Actions, Docker, npm and pip. For Python input
changes, regenerate the affected universal locks with the uv commands in the
lock headers and review the diff.

## Integration scope

Pull requests and non-main manual runs execute the isolated settlement and
trace smoke checks. Main and codex pushes, merge groups, scheduled runs and
main manual runs also execute the full [fault matrix](INTEGRATION.md).
The normal browser, frontend, Python, monitoring and lint jobs still run
on documentation changes. These jobs never deploy or request cloud tokens.

## Required checks and administrator handoff

At the follow-up check GitHub still reported no active rules on main and no classic
protection. The connected account has push access without administration.
The two gate jobs report check results. An administrator must enforce them.

| Required GitHub Actions check | Dependencies |
|---|---|
| Aperture CI gate | Python services, React dashboard, Dashboard browser and clean demo, Prometheus and Grafana, Isolated settlement integration, Workflow lint, Terraform network |
| Aperture Security gate | Repository secret scan, Python audit, Dashboard dependency audit, CodeQL, Dependency inventories, Runtime image |

Both gates run after dependency failures without checkout or token permissions.
They require the exact job set and success from every active job. Security permits a skipped result
only for the inactive CodeQL matrix selected by event and ref. Both workflows
use Bash with pipefail and have no path exclusions. The security gate sees
matrix results aggregated by job. Require the four child contexts below
individually as well. The [policy tests](../tests/test_workflow_policy.py)
exercise both gate programs, the expected matrix entries, timeouts, action
pins, token permissions and report retention.

- `Python audit (requirements.lock)`
- `Python audit (requirements-test.lock)`
- `CodeQL (python)`
- `CodeQL (javascript-typescript)`

### Administrator verification

1. Review the [ownership file](../.github/CODEOWNERS) with the repository
   owner. The proposed file lists COolAlien35, oki-dokii and xerlixx on each
   existing path. All three had write access at review. GitHub
   uses the base branch file for review requests.
2. After the workflows are on main, confirm the six context names above
   on a PR targeting main. Bind them to GitHub Actions in an active main
   ruleset. Require an up-to-date branch or a tested merge queue. Require
   a PR, code owner review, at least one independent approval and dismissal
   of stale reviews. Block force pushes and deletion. Verify bypass access.
3. Use a disposable PR to confirm a failed workflow blocks merging. Push a
   correction and check that the old approval is dismissed. Require a new
   independent approval and passing results on the new SHA. Record the PR,
   revision, check URLs and GitHub merge state in the execution tracker.
   Repeat with a docs-only change and a fork. Verify merge group checks if
   a queue is enabled. Do not use an administrator bypass for these tests.

See [security checks](SECURITY_SCANS.md) for scanner policies. Only the
main publishing matrix requests security event writes. The four child
contexts above apply to PRs and merge groups. On trusted main runs look for
`Publish CodeQL (python)` and `Publish CodeQL (javascript-typescript)` instead
of the two read-only CodeQL contexts. No deployment or cloud credentials
are provisioned by these workflows.

### Read-only main rules check

Run `python3 -m scripts.main_rules --proposal` to print a draft for the
strict up-to-date branch option. It names the six checks above and binds
them to GitHub Actions app ID 15368, observed on the repository's check
runs. Review all contexts on a PR and agree on independent owners before
enabling enforcement. No settings are changed by the command.

Run `python3 -m scripts.main_rules` to compare active ruleset rules on main
with the proposal. Exit 1 reports missing protections and exit 2 reports
an unavailable check. Classic protection, merge queue alternatives,
bypass actors, actual reviewer independence and blocked-merge behavior
still require separate inspection. Run `python3 -m scripts.check_staging`
for the four environment checks. Neither command requests deployment access.
