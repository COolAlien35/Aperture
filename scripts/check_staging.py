"""Read-only staging prerequisites. Never request a token, publish or deploy."""

import json
import subprocess
import sys

REPOSITORY = "COolAlien35/Aperture"


def blockers(branch, environment, name="staging"):
    problems = []
    if branch.get("name") != "main" or branch.get("protected") is not True:
        problems.append("main must have active protection")
    if not environment or environment.get("name") != name:
        return problems + [f"{name} environment missing or inaccessible"]
    if environment.get("can_admins_bypass") is not False:
        problems.append(
            "disable administrator bypass or verify it through the administrator API"
        )
    rules = environment.get("protection_rules", [])
    if not any(
        rule["type"] == "required_reviewers"
        and rule.get("prevent_self_review") is True
        and rule.get("reviewers")
        for rule in rules
    ):
        problems.append("require independent staging review")
    policy = environment.get("deployment_branch_policy") or {}
    if (
        policy.get("custom_branch_policies") is not True
        or policy.get("protected_branches") is not False
    ):
        problems.append("restrict staging to an explicit branch allowlist")
    return problems


def audit(get, name="staging"):
    branch = get("branches/main")
    environments = get("environments?per_page=100")["environments"]
    env = (
        get(f"environments/{name}")
        if any(e["name"] == name for e in environments)
        else None
    )
    problems = blockers(branch, env, name)
    if env and (env.get("deployment_branch_policy") or {}).get(
        "custom_branch_policies"
    ):
        rules = get(f"environments/{name}/deployment-branch-policies?per_page=100")
        targets = [(p["type"], p["name"]) for p in rules["branch_policies"]]
        if rules["total_count"] != 1 or targets != [("branch", "main")]:
            problems.append("allow only the main branch and no tags")
    return problems


def github(path):
    response = subprocess.run(
        [
            "gh",
            "api",
            "--hostname",
            "github.com",
            "--method",
            "GET",
            f"repos/{REPOSITORY}/{path}",
        ],
        capture_output=True,
        check=True,
        timeout=25,
    )
    return json.loads(response.stdout)


def main():
    try:
        issues = [
            f"{name}: {issue}"
            for name in ("staging", "staging-publish", "staging-infra", "release")
            for issue in audit(github, name)
        ]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        print(
            "Could not verify staging settings. Check GitHub read access.",
            file=sys.stderr,
        )
        return 2
    for issue in issues:
        print("BLOCKED", issue)
    if not issues:
        print(
            "Staging settings verified. Candidate and approval checks remain separate."
        )
    return int(bool(issues))


if __name__ == "__main__":
    sys.exit(main())
