"""Backend initialization is disabled in CI, so check its static contract too."""

import re
import subprocess
from pathlib import Path

import yaml


def test_staging_backend_matches_bootstrap_object_and_enables_locking():
    backend = Path("infra/terraform/backend.tf").read_text()
    bootstrap = Path("infra/bootstrap/main.tf").read_text()
    assert 'backend "s3"' in backend
    for key in ("use_lockfile", "encrypt"):
        assert re.search(rf"^\s*{key}\s*=\s*true\s*$", backend, re.M)
    assert re.search(r'^\s*key\s*=\s*"staging/terraform\.tfstate"$', backend, re.M)
    assert '"${local.bucket_arn}/staging/terraform.tfstate"' in bootstrap
    assert '"${local.state_arn}.tflock"' in bootstrap
    assert 'allowed_account_ids = ["${var.state.account_id}"]' in bootstrap
    assert "prevent_destroy = true" in bootstrap


def test_private_state_inputs_are_ignored():
    paths = [
        "infra/bootstrap/terraform.tfstate",
        "infra/terraform/terraform.tfstate.backup",
        "infra/terraform/private.tfbackend",
        "infra/terraform/saved.tfplan",
        "infra/terraform/staging.auto.tfvars.json",
        "infra/terraform/.terraform/terraform.tfstate",
    ]
    ignored = subprocess.check_output(
        ["git", "check-ignore", "--no-index", *paths], text=True
    )
    assert set(ignored.splitlines()) == set(paths)


def test_ci_uses_backend_free_mock_plans_in_both_roots():
    job = yaml.safe_load(Path(".github/workflows/ci.yml").read_text())["jobs"][
        "terraform"
    ]
    program = "\n".join(step.get("run", "") for step in job["steps"])
    assert "for root in infra/bootstrap infra/terraform" in program
    assert "init -backend=false -input=false -lockfile=readonly" in program
    for root in ("infra/bootstrap", "infra/terraform"):
        for suite in Path(root, "tests").glob("*.tftest.hcl"):
            source = suite.read_text()
            assert 'mock_provider "aws"' in source
            assert (
                len(re.findall(r'^run "', source, re.M))
                == len(re.findall(r"^  command = plan$", source, re.M))
                > 0
            )
