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
        if name == "codeql":
            assert job["permissions"] == {
                "contents": "read",
                "actions": "read",
                "security-events": "write",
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
                env={"RESULTS": json.dumps(results)},
            ).returncode
            == 0
        )

    good = {name: {"result": "success"} for name in gate["needs"]}
    assert passes(good)
    assert not passes({})
    for name in good:
        assert not passes({key: value for key, value in good.items() if key != name})
        for status in ("failure", "cancelled", "skipped", None):
            assert not passes({**good, name: {"result": status}})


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
