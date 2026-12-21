# Dependency and secret checks

The [Security workflow](../.github/workflows/security.yml) runs on pull requests
to main and pushes to main or codex branches. Once merged to the default branch,
it also runs Mondays at 04:17 UTC and supports manual dispatch. Jobs use read-only repository access by default. Only the main-branch CodeQL publishing jobs receive
permission to write security events. The results become merge requirements only after maintainers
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

## CodeQL

Separate Python and JavaScript/TypeScript jobs run the extended security query
suite without building the application. PRs, merge groups and feature branches
run the read-only matrix with upload disabled. Main pushes, schedules and
manual runs on main select the publishing matrix instead. Both use the same
steps and language list. The Security gate independently checks the event
and ref and permits exactly the inactive matrix to be skipped. The local SARIF check in each job fails on missing runs,
a security severity of 7.0 or higher, or an error-level result. Review other
findings in GitHub Security. Check that default setup is disabled if GitHub
reports a conflict with this advanced workflow. Avoid enabling both modes.

## Software bills of materials

The dependency inventory job uploads a 14-day artifact named
`aperture-sbom-<commit>` with three CycloneDX 1.5 JSON files and SHA-256 checksums.
Use the workflow revision to identify the source. Preserve the artifact separately
for release evidence before expiry.

| File | Source |
|---|---|
| `runtime.cdx.json` | Universal Python runtime lock |
| `test.cdx.json` | Universal Python test lock, including tooling |
| `dashboard.cdx.json` | Dashboard npm lock including dev and optional packages |

For a local run use Node 22.17.1 and install `cyclonedx-bom==7.2.1` in a separate
Python 3.11 environment. Pass its interpreter to
`make sbom SBOM_PYTHON=/path/to/venv/bin/python`. Verify the output with
`cd .reports/sbom && shasum -a 256 -c SHA256SUMS`. The validator checks the
CycloneDX schema and exact package name/version sets, including platform-specific
pins. Python inventories include all lock entries regardless of host platform.
These are pre-build inventories. The runtime job below inspects the built image separately.

## Runtime image

The Runtime image job in [Security](../.github/workflows/security.yml) runs on
GitHub's Linux amd64 runner. It validates Compose syntax, builds a shared image
for the gateway and Python workers, and runs the [smoke test](../scripts/smoke_image.sh)
without credentials, published ports or external networking. The production
command starts one Uvicorn process. Hot reload and the read-only gateway source
mount are specific to development Compose.

The build uses a digest-pinned Python Alpine base from the public ECR mirror, a separate dependency stage and
binary wheels from the runtime lock except aiokafka, which compiles in the builder.
The runtime updates Alpine packages and removes pip, setuptools and wheel. Only service Python files and Lua scripts
are copied into the application directory. UID and GID 10001 run the application.
The smoke test checks worker imports, liveness and SIGTERM shutdown with a
read-only root filesystem, a small temporary filesystem and no Linux capabilities.
It does not exercise dispatch, streaming drain or worker connections.

Trivy inventories and scans the tested image. The job requires operating system
and Python packages and blocks HIGH and CRITICAL findings, including those
without a published fix. Review base digest updates and rebuild on a fresh
runner. Never lower the threshold to make an image pass.

Download the 14-day artifact named `aperture-image-<commit>` and verify
`sha256sum -c SHA256SUMS` from its directory. It contains the revision, Docker
image ID, CycloneDX inventory and JSON scan report. A failed build may only
produce partial evidence. The local image ID identifies the image configuration.
Registry manifest digests and publication provenance require a separate release
workflow. This job neither publishes images nor deploys infrastructure.
