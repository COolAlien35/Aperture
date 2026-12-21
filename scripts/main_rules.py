"""Read-only comparison of effective main rules against the CI runbook."""

import argparse
import json
import subprocess
import sys

from scripts.check_staging import github

# App identity observed on the repository's CI and Security check runs.
ACTIONS = 15368
CHECKS = (
    "Aperture CI gate",
    "Aperture Security gate",
    "Python audit (requirements.lock)",
    "Python audit (requirements-test.lock)",
    "CodeQL (python)",
    "CodeQL (javascript-typescript)",
)


def proposal():
    return dict(
        name="Aperture main review",
        target="branch",
        enforcement="active",
        bypass_actors=[],
        conditions=dict(ref_name=dict(include=["refs/heads/main"], exclude=[])),
        rules=[
            dict(type="deletion"),
            dict(type="non_fast_forward"),
            dict(
                type="pull_request",
                parameters=dict(
                    required_approving_review_count=1,
                    dismiss_stale_reviews_on_push=True,
                    require_code_owner_review=True,
                    require_last_push_approval=False,
                    required_review_thread_resolution=False,
                ),
            ),
            dict(
                type="required_status_checks",
                parameters=dict(
                    strict_required_status_checks_policy=True,
                    required_status_checks=[
                        dict(context=name, integration_id=ACTIONS) for name in CHECKS
                    ],
                ),
            ),
        ],
    )


def blockers(rules):
    """Check the strict, up-to-date branch option. Queue policies need separate review."""
    problems = []
    for rule in proposal()["rules"]:
        kind = rule["type"]
        matches = [
            entry.get("parameters", {}) for entry in rules if entry["type"] == kind
        ]
        if kind == "required_status_checks":
            if not any(
                p.get("strict_required_status_checks_policy") is True for p in matches
            ):
                problems.append("require up-to-date main checks")
            bound = {
                check["context"]
                for p in matches
                for check in p.get("required_status_checks", [])
                if check.get("integration_id") == ACTIONS
            }
            problems.extend(
                f"missing GitHub Actions check {name}"
                for name in CHECKS
                if name not in bound
            )
        elif kind == "pull_request":
            if not any(
                type(p.get("required_approving_review_count")) is int
                and p["required_approving_review_count"] >= 1
                for p in matches
            ):
                problems.append("require a pull request and an approval")
            for key, value in rule["parameters"].items():
                if value is True and not any(p.get(key) is True for p in matches):
                    problems.append(f"missing {key}")
        elif not matches:
            problems.append(f"missing {kind} protection")
    return problems


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--proposal",
        action="store_true",
        help="print proposed rules without contacting GitHub",
    )
    if parser.parse_args(argv).proposal:
        print(json.dumps(proposal(), indent=2))
        return 0
    try:
        issues = blockers(github("rules/branches/main"))
    except (
        OSError,
        subprocess.SubprocessError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
    ):
        print("Unable to verify main rules.", file=sys.stderr)
        return 2
    print(
        json.dumps(
            dict(
                blockers=issues,
                manual_review=[
                    "bypass actors",
                    "independent owners",
                    "blocked and corrected PRs",
                ],
            ),
            indent=2,
        )
    )
    return int(bool(issues))


if __name__ == "__main__":
    raise SystemExit(main())
