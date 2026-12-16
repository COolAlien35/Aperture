# Dependency and secret checks

The [Security workflow](../.github/workflows/security.yml) runs on pull requests
to main and pushes to main or codex branches. Once merged to the default branch,
it also runs Mondays at 04:17 UTC and supports manual dispatch. Jobs use read-only
repository access. The results become merge requirements only after maintainers
enable the job checks in branch protection.

## Running locally

Use a full checkout. Run from the repository root with these tools on PATH,
or specify executable paths through the Make variables GITLEAKS and PIP_AUDIT.

| Command | Coverage and failure policy |
|---|---|
| `make scan-secrets` | Gitleaks 8.28.0 default rules and the Aperture virtual-key rule. Scans commits reachable from fetched refs. Any unsuppressed finding or scanner failure blocks the job. |
| `make audit-python` | pip-audit 2.10.0 checks pinned runtime and test dependencies applicable to the current platform and Python version. Any known advisory or collection failure blocks the job. |
| `make audit-frontend` | npm audits the dashboard lock including dev dependencies. High and critical findings block the job. Review lower severities during dependency updates. |

The Python locks include transitive dependencies. The auditor uses the exact
versions without installing the application or resolving unpinned inputs. CI runs
both locks independently on Linux with Python 3.11. Local results can differ with
platform markers. Dependency audits need registry access. An outage warrants a
rerun after connectivity returns.

The history scan excludes uncommitted edits. To check staged changes before
committing, use `gitleaks git --staged --redact=100 --ignore-gitleaks-allow`.
Avoid verbose output and do not attach secret-bearing logs or raw scanner reports.
The self-test generates a synthetic virtual key in memory and verifies that a
one-way lookup identifier does not trigger the custom rule.

## Triage and exceptions

1. Treat potential credentials as exposed until the owner verifies otherwise.
   Revoke or rotate affected credentials, check access logs and coordinate any
   history cleanup separately. Share only the rule, commit and location in tickets.
2. For advisories, review affected versions and usage. Apply the smallest compatible
   update, regenerate the relevant lock, and rerun the audits and regression suites.
   Keep the finding blocking if no approved fix is available.
3. No vulnerability exceptions are configured. A proposed temporary exception
   needs an advisory ID, package and version, rationale, compensating controls,
   named owner, review approval and expiry date before a policy change.
4. The three entries in [the fingerprint list](../.gitleaksignore) identify the same
   historical Team C mock token in two README examples and one coverage view.
   The value occurs in the mock dataset and lacks the gateway key format. Each
   exception is tied to a commit, file, rule and line. New occurrences still fail.
   Review fingerprint or scanner configuration changes separately from findings.

This workflow does not cover container images, SBOM generation or CodeQL.
