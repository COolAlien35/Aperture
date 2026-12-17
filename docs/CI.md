# Continuous integration

[CI](../.github/workflows/ci.yml) runs on pull requests to main, pushes to main
and codex branches, and manual dispatch. New runs cancel older runs for the same
ref or pull request. Each job has read-only repository access, a timeout and
pinned action revisions. The hosted integration and browser jobs use disposable Docker stacks and synthetic credentials.

| Check | Local command | What blocks success |
|---|---|---|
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

Weekly Dependabot checks cover Actions, npm and pip. For Python input changes,
regenerate the affected universal locks with the uv commands in the lock headers
and review the diff. Branch protection is a separate repository setting. Require
all four job names on main after verifying them on a pull request.

The [security checks](SECURITY_SCANS.md) run separately for repository history,
dependency audits, CodeQL analysis, CycloneDX inventories and the runtime image. Review and require those jobs as well.

Remaining gates include broker outages, concurrent admissions and managed-service integration.
