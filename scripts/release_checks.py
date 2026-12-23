"""Read-only main push checks for candidate selection and release retries."""

import re

from scripts.check_staging import REPOSITORY, github
from scripts.staging_contract import require

WORKFLOWS = {"CI": "ci.yml", "Security": "security.yml"}
JOBS = {
    "CI": {
        "Python services",
        "React dashboard",
        "Dashboard browser and clean demo",
        "Prometheus and Grafana",
        "Isolated settlement integration",
        "Workflow lint",
        "Terraform network",
        "Aperture CI gate",
    },
    "Security": {
        "Repository secret scan",
        "Dashboard dependency audit",
        "Python audit (requirements.lock)",
        "Python audit (requirements-test.lock)",
        "Publish CodeQL (python)",
        "Publish CodeQL (javascript-typescript)",
        "Dependency inventories",
        "Runtime image",
        "Aperture Security gate",
    },
}
FAULTS = {
    "Verify quarantine acknowledgements, replay and rebalance",
    "Verify Redis failure and restart with both gateways running",
    "Verify projection recovery, late pricing and consumer rollback",
    "Verify shared budgets across gateway replicas",
    "Verify UTC rollover during a live stream",
    "Verify gateway permissions, tenant boundaries, and revocation",
    "Verify provider failover and recovery probe fencing across gateway replicas",
    "Compare uncached, exact and semantic cache workloads",
    "Verify Kafka outage, bounded admission and relay crash recovery",
    "Verify DynamoDB outage, projection offsets and throttled admission",
    "Verify request admission across gateway replicas",
    "Verify SIGTERM admission, stream drain and uncertain billing",
    "Verify hosted SSE lifecycle and proxy forwarding",
    "Scan the integration-tested runtime image",
    "Remove disposable stack and volumes",
    "Save sanitized integration evidence",
}


def positive(value):
    return type(value) is int and value > 0


def successful(rows, names):
    for name in names:
        matches = [row for row in rows if row["name"] == name]
        require(
            len(matches) == 1
            and matches[0]["status"] == "completed"
            and matches[0]["conclusion"] == "success",
            f"missing or unsuccessful: {name}",
        )


def latest_runs(head, get=github):
    """Resolve by path, never by check display name or a caller-selected run ID."""
    require(re.fullmatch("[a-f0-9]{40}", head), "invalid source revision")
    result = {}
    for name, filename in WORKFLOWS.items():
        path = f"actions/workflows/{filename}"
        workflow = get(path)
        require(
            workflow["path"] == f".github/workflows/{filename}"
            and workflow["state"] == "active"
            and positive(workflow["id"]),
            "unexpected workflow",
        )
        runs = get(f"{path}/runs?branch=main&event=push&head_sha={head}&per_page=1")[
            "workflow_runs"
        ]
        require(len(runs) == 1, "latest main push missing")
        run = runs[0]
        run_id, attempt = run["id"], run["run_attempt"]
        require(
            positive(run_id)
            and positive(attempt)
            and run["workflow_id"] == workflow["id"]
            and run["path"] == workflow["path"]
            and run["repository"]["full_name"] == REPOSITORY
            and run["head_sha"] == head
            and run["head_branch"] == "main"
            and run["event"] == "push"
            and run["status"] == "completed"
            and run["conclusion"] == "success",
            "untrusted or unfinished run",
        )
        page = get(f"actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100")
        jobs = page["jobs"]
        require(
            len(jobs) == page["total_count"]
            and all(
                j["run_id"] == run_id
                and j["run_attempt"] == attempt
                and j["head_sha"] == head
                for j in jobs
            ),
            "incomplete or mixed run attempts",
        )
        successful(jobs, JOBS[name])
        if name == "CI":
            integration = next(
                j for j in jobs if j["name"] == "Isolated settlement integration"
            )
            steps = integration["steps"]
            if any(step["name"] == "Verify runtime integration" for step in steps):
                successful(
                    steps,
                    {"Verify runtime integration", "Save sanitized integration evidence"},
                )
            else:
                successful(steps, FAULTS)
        result[name] = {"workflow_id": workflow["id"], "id": run_id, "attempt": attempt}
    require(
        result["CI"]["id"] != result["Security"]["id"]
        and result["CI"]["workflow_id"] != result["Security"]["workflow_id"],
        "duplicate workflow identity",
    )
    return result


def bind_runs(candidate, expected):
    require(
        set(expected) == set(candidate["runs"]) == set(WORKFLOWS),
        "missing run references",
    )
    for name in WORKFLOWS:
        for key in ("workflow_id", "id", "attempt"):
            value = candidate["runs"][name][key]
            require(
                positive(value) and value == expected[name][key],
                "superseded run or attempt",
            )


def audit(get=github):
    branch = get("branches/main")
    require(
        branch["name"] == "main" and branch["protected"] is True,
        "main is not protected",
    )
    head = branch["commit"]["sha"]
    runs = latest_runs(head, get)
    after = get("branches/main")
    require(
        after["protected"] is True and after["commit"]["sha"] == head,
        "main changed during audit",
    )
    return {"sha": head, "runs": runs}


if __name__ == "__main__":
    import json
    import subprocess
    import sys

    try:
        print(json.dumps(audit(), sort_keys=True))
    except (
        OSError,
        subprocess.SubprocessError,
        KeyError,
        TypeError,
        ValueError,
    ) as error:
        reason = (
            str(error) if type(error) is ValueError else "cannot verify GitHub evidence"
        )
        print(f"BLOCKED {reason}", file=sys.stderr)
        sys.exit(1)
