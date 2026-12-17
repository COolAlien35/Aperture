"""Check the actual branch gate programs and the jobs that feed them."""

import json
import re
import subprocess
from pathlib import Path

import pytest
import yaml


@pytest.fixture(params=["ci", "security"])
def workflow(request):
    path = Path(".github/workflows") / (request.param + ".yml")
    # BaseLoader preserves GitHub's 'on' key as a string.
    return yaml.load(path.read_text(), Loader=yaml.BaseLoader)


def test_reporting_and_permissions(workflow):
    triggers = workflow["on"]
    assert triggers["pull_request"] == {"branches": ["main"]}
    assert triggers["merge_group"] == {"types": ["checks_requested"]}
    assert "pull_request_target" not in triggers
    assert workflow["permissions"] == {"contents": "read"}
    assert workflow["defaults"]["run"]["shell"] == "bash"
    assert "github.run_id" in workflow["concurrency"]["group"]
    for name, job in workflow["jobs"].items():
        assert 0 < int(job["timeout-minutes"]) <= 30
        assert "continue-on-error" not in job
        if name == "required":
            assert job["permissions"] == {}
            continue
        if name in ("codeql", "publish"):
            assert job["permissions"] == {
                "contents": "read",
                "actions": "read",
                "security-events": "write" if name == "publish" else "read",
            }
        else:
            assert "permissions" not in job
        for step in job["steps"]:
            assert "continue-on-error" not in step
            if "uses" in step:
                assert re.fullmatch(r"[\w./-]+@[a-f0-9]{40}", step["uses"])
                if step["uses"].startswith("actions/checkout@"):
                    assert step["with"]["persist-credentials"] == "false"
                if step["uses"].startswith("actions/upload-artifact@"):
                    assert 0 < int(step["with"]["retention-days"]) <= 14


def test_gate_accepts_only_complete_success(workflow):
    jobs = workflow["jobs"]
    gate = jobs["required"]
    assert gate["if"] == "always()"
    assert set(gate["needs"]) == set(jobs) - {"required"}
    (step,) = gate["steps"]
    assert step["env"]["RESULTS"] == "${{ toJSON(needs) }}"

    def passes(results):
        return (
            subprocess.run(
                ["bash", "-eo", "pipefail", "-c", step["run"]],
                env={"RESULTS": json.dumps(results), "PUBLISH": publish},
            ).returncode
            == 0
        )

    for publish in ("true", "false") if "publish" in jobs else ("false",):
        inactive = "codeql" if publish == "true" else "publish"
        good = {
            name: {"result": "skipped" if name == inactive else "success"}
            for name in gate["needs"]
        }
        assert passes(good)
        assert not passes({})
        for name in good:
            assert not passes(
                {key: value for key, value in good.items() if key != name}
            )
            for status in ("success", "failure", "cancelled", "skipped", None):
                if status != good[name]["result"]:
                    assert not passes({**good, name: {"result": status}})


def test_codeql_publication_boundary():
    jobs = yaml.load(
        Path(".github/workflows/security.yml").read_text(), Loader=yaml.BaseLoader
    )["jobs"]
    condition = jobs["publish"]["if"]
    assert condition == (
        "github.ref == 'refs/heads/main' && (github.event_name == 'push' || "
        "github.event_name == 'schedule' || github.event_name == 'workflow_dispatch')"
    )
    assert jobs["codeql"]["if"] == "${{ !(" + condition + ") }}"
    assert jobs["required"]["steps"][0]["env"]["PUBLISH"] == "${{ " + condition + " }}"
    assert jobs["codeql"]["steps"] == jobs["publish"]["steps"]
    assert jobs["codeql"]["strategy"] == jobs["publish"]["strategy"]
    analyze = next(
        step
        for step in jobs["codeql"]["steps"]
        if "codeql-action/analyze" in step.get("uses", "")
    )
    assert (
        analyze["with"]["upload"]
        == "${{ github.job == 'publish' && 'always' || 'never' }}"
    )


def test_fault_drill_preserves_smoke_and_cleanup():
    config = yaml.load(
        Path(".github/workflows/ci.yml").read_text(), Loader=yaml.BaseLoader
    )
    assert config["on"]["schedule"]
    job = config["jobs"]["integration"]
    assert job["env"]["FULL_FAULTS"] == (
        "${{ github.event_name != 'pull_request' && "
        "(github.event_name != 'workflow_dispatch' || github.ref == 'refs/heads/main') }}"
    )
    steps = job["steps"]
    drill = next(
        i for i, step in enumerate(steps) if "exercise_cleanup" in step.get("if", "")
    )
    assert "exit 1" in steps[drill]["run"]
    assert all("if" not in step for step in steps[:drill])
    assert "trace_probe" in steps[drill - 1]["run"]
    assert len(steps[drill + 1 : -3]) >= 13
    assert all(
        step["if"] == "env.FULL_FAULTS == 'true'" for step in steps[drill + 1 : -3]
    )
    assert all(step["if"] == "always()" for step in steps[-3:])
    assert "docker compose down --volumes" in steps[-2]["run"]
    assert steps[-1]["with"]["if-no-files-found"] == "error"


def test_security_matrix_coverage():
    jobs = yaml.safe_load(Path(".github/workflows/security.yml").read_text())["jobs"]
    for name, dimension, children in (
        ("python", "lock", ["requirements.lock", "requirements-test.lock"]),
        ("codeql", "language", ["python", "javascript-typescript"]),
    ):
        assert jobs[name]["strategy"] == {
            "fail-fast": False,
            "matrix": {dimension: children},
        }


@pytest.mark.parametrize(
    "fault", ["none", "down", "inventory", "container", "network", "volume"]
)
def test_cleanup_surfaces_failures(tmp_path, fault):
    """Run the workflow's shell against a stub. No daemon or host resources."""
    config = yaml.load(
        Path(".github/workflows/ci.yml").read_text(), Loader=yaml.BaseLoader
    )
    cleanup = config["jobs"]["integration"]["steps"][-2]["run"]
    evidence = tmp_path / ".reports/integration"
    evidence.mkdir(parents=True)
    stub = """
    docker() {
        if [[ "$1" == compose ]]; then
            [[ "$FAULT" != down ]]
            return
        fi
        [[ "$FAULT" != inventory ]] || return 2
        [[ "$*" == *"label=com.docker.compose.project=fixture"* ]] || return 3
        if [[ "$1" == "$FAULT" ]]; then echo leftover; fi
    }
    """
    result = subprocess.run(
        ["bash", "-eo", "pipefail", "-c", stub + cleanup],
        env={"COMPOSE_PROJECT_NAME": "fixture", "FAULT": fault},
        cwd=tmp_path,
    )
    assert (result.returncode == 0) == (fault == "none")
    assert (evidence / "cleanup.log").exists() == (fault == "none")
