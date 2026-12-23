"""Apply an independently reviewed Terraform plan from the private operator workspace."""

import argparse
import fcntl
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from scripts.check_workload_plan import check_workloads
from scripts.release_checks import audit
from scripts.staging_contract import digest, require

KEY = "staging/terraform.tfstate"
ROOT = Path("infra/terraform")
PROVIDER = "registry.terraform.io/hashicorp/aws"


def command(*args, **kwargs):
    return subprocess.run(
        args, check=True, capture_output=True, timeout=60, **kwargs
    ).stdout


def terraform(*args):
    return command("terraform", f"-chdir={ROOT}", *args)


def inspect_plan(document, review):
    require(
        document["terraform_version"] == "1.13.5"
        and document["applyable"] is True
        and document["complete"] is True
        and document["errored"] is False
        and not document.get("resource_drift")
        and not document.get("deferred_changes"),
        "incomplete, drifted or incompatible plan",
    )
    target = document["variables"]["staging"]["value"]
    for name in ("account_id", "region", "owner", "expiry"):
        require(target[name] == review[name], "approved target does not match plan")
    operation = review["operation"]
    if operation == "workloads":
        check_workloads(document, review["image"])
    if operation == "bootstrap":
        require(
            document["variables"]["runtime"]["value"] is None,
            "bootstrap must exclude workloads",
        )

    observed = {}
    for row in document["resource_changes"]:
        change = row["change"]
        actions = change["actions"]
        if actions == ["no-op"] or (row["mode"] == "data" and actions == ["read"]):
            continue
        address = row["address"]
        require(
            row["mode"] == "managed"
            and row["provider_name"] == PROVIDER
            and address not in observed
            and not row.get("previous_address")
            and not change.get("importing"),
            "unexpected resource move, import or provider",
        )
        if operation == "cleanup":
            require(actions == ["delete"], "cleanup must contain only deletes")
            old = change["before"]
            tags = old.get("tags_all") or old.get("tags") or {}
            if "tags_all" in old or "tags" in old:
                require(
                    tags.get("Project") == "Aperture"
                    and tags.get("Environment") == "staging"
                    and tags.get("Owner") == review["owner"]
                    and tags.get("ExpiryDate") == review["expiry"],
                    "resource ownership mismatch",
                )
            require(old.get("id"), "missing cleanup resource identity")
            observed[address] = old["id"]
        else:
            require(
                actions in (["create"], ["update"])
                and (operation != "bootstrap" or actions == ["create"]),
                "destructive or unexpected infrastructure change",
            )
            if operation == "maintenance":
                before, after = change["before"], change["after"]
                require(
                    address == "aws_dynamodb_table.ledger"
                    and actions == ["update"]
                    and document["variables"]["retire_ledger"]["value"] is True
                    and before["deletion_protection_enabled"] is True
                    and after["deletion_protection_enabled"] is False
                    and all(
                        value == before.get(key)
                        for key, value in after.items()
                        if key != "deletion_protection_enabled"
                    ),
                    "maintenance is limited to retiring ledger deletion protection",
                )
            observed[address] = actions[0]
    require(
        observed and observed == review["changes"],
        "plan changes differ from approved inventory",
    )


def check_backend(root, review):
    directory = root / ".terraform"
    backend = json.loads((directory / "terraform.tfstate").read_bytes())["backend"]
    config = backend["config"]
    require(
        backend["type"] == "s3"
        and config["bucket"] == review["bucket"]
        and config["key"] == KEY
        and config["region"] == review["region"]
        and config["allowed_account_ids"] == [review["account_id"]]
        and config["encrypt"] is True
        and config["use_lockfile"] is True
        and config["kms_key_id"] == review["kms_key_id"]
        and all(
            config.get(key) in (None, False, "", [], {})
            for key in (
                "endpoint",
                "endpoints",
                "access_key",
                "secret_key",
                "token",
                "assume_role",
                "assume_role_with_web_identity",
                "profile",
                "skip_credentials_validation",
                "skip_requesting_account_id",
                "skip_region_validation",
                "skip_s3_checksum",
            )
        )
        and terraform("workspace", "show").strip() == b"default",
        "unexpected staging backend or workspace",
    )


def cloud(review, *args):
    return json.loads(
        command("aws", *args, "--region", review["region"], "--output", "json")
    )


def state_version(review):
    account, bucket = review["account_id"], review["bucket"]
    listing = cloud(
        review,
        "s3api",
        "list-objects-v2",
        "--bucket",
        bucket,
        "--expected-bucket-owner",
        account,
        "--prefix",
        KEY,
    )
    if not any(row["Key"] == KEY for row in listing.get("Contents", [])):
        return "absent"
    result = cloud(
        review,
        "s3api",
        "head-object",
        "--bucket",
        bucket,
        "--key",
        KEY,
        "--expected-bucket-owner",
        account,
    )
    version = result.get("VersionId")
    require(
        version
        and version != "null"
        and result.get("ServerSideEncryption") == "aws:kms"
        and result.get("SSEKMSKeyId") == review["kms_key_id"],
        "state is not versioned under the reviewed key",
    )
    return version


def verify_context(review):
    now = int(time.time())
    require(
        type(review["reviewed_at"]) is int and 0 <= now - review["reviewed_at"] < 3600,
        "plan approval expired or comes from the future",
    )
    require(
        command("git", "rev-parse", "HEAD").decode().strip() == review["sha"]
        and not command("git", "status", "--porcelain")
        and audit()["sha"] == review["sha"],
        "checkout is dirty or differs from protected main",
    )
    account = review["account_id"]
    role = review["role_name"]
    require(
        re.fullmatch(r"[0-9]{12}", account)
        and re.fullmatch(r"aperture-staging-infra-[a-z0-9-]{1,40}", role)
        and re.fullmatch(r"[a-z]{2}-[a-z]+-[0-9]+", review["region"])
        and re.fullmatch(
            rf"aperture-staging-state-{account}-[a-z0-9]{{8,16}}", review["bucket"]
        ),
        "invalid staging scope",
    )
    identity = cloud(review, "sts", "get-caller-identity")
    require(
        identity["Account"] == account
        and re.fullmatch(
            rf"arn:aws:sts::{account}:assumed-role/{role}/[A-Za-z0-9+=,.@_-]+",
            identity["Arn"],
        ),
        "unexpected AWS infrastructure caller",
    )


def apply(
    plan,
    review_file,
    approved_sha,
    candidate_path=None,
    cleanup_path=None,
):
    raw = review_file.read_bytes()
    require(digest(raw) == approved_sha, "review digest was not independently approved")
    review = json.loads(raw)
    require(
        review["operation"] in {"bootstrap", "workloads", "cleanup", "maintenance"},
        "unknown operation",
    )
    require(
        not any(
            name.startswith(("TF_CLI_ARGS", "AWS_ENDPOINT_URL")) for name in os.environ
        )
        and not any(name in os.environ for name in ("TF_DATA_DIR", "TF_WORKSPACE")),
        "remove Terraform and AWS runtime endpoint overrides",
    )
    with tempfile.TemporaryDirectory(dir=review_file.parent) as temp:
        private_plan = Path(temp) / "reviewed.tfplan"
        shutil.copyfile(plan, private_plan)
        private_plan.chmod(0o400)
        require(
            digest(private_plan.read_bytes()) == review["plan_digest"],
            "saved plan changed",
        )
        verify_context(review)
        check_backend(ROOT, review)
        document = json.loads(terraform("show", "-json", str(private_plan)))
        inspect_plan(document, review)
        if review["operation"] == "workloads":
            require(
                candidate_path is not None, "current signed publication is required"
            )
            from scripts.deployment_candidate import resolve, verify_registry_manifest

            resolve(review["sha"], candidate_path)
            expected = verify_registry_manifest(
                review["sha"], candidate_path, review["account_id"], review["region"]
            )
            require(
                review["image"] == expected,
                "workload plan differs from signed publication",
            )
        if review["operation"] == "cleanup":
            require(
                review["confirmation"]
                == f"DESTROY {review['account_id']} {review['region']} aperture-staging {review['plan_digest']}",
                "cleanup confirmation does not bind the reviewed plan",
            )
            require(cleanup_path is not None, "cleanup evidence is required")
            evidence = cleanup_path.read_bytes()
            require(
                digest(evidence) == review["cleanup_digest"],
                "cleanup evidence hash mismatch",
            )
            observed = json.loads(evidence)
            require(
                observed["fault_hooks_disabled"] is True
                and observed["demo_keys_revoked"] is True
                and observed["drained"] is True
                and observed["archive_verified"] is True
                and observed["inventory"] == review["changes"],
                "incomplete cleanup evidence",
            )
        else:
            version = json.loads(command("trivy", "--version", "--format", "json"))
            require(version["Version"] == "0.77.0", "use the pinned Trivy release")
            # Regenerate strict scans on the clean checkout before the private apply.
            for root in ("bootstrap", "terraform"):
                command(
                    "trivy",
                    "config",
                    "--skip-check-update",
                    "--cache-dir",
                    str(Path(temp) / "trivy-cache"),
                    "--misconfig-scanners",
                    "terraform",
                    "--ignorefile",
                    "/dev/null",
                    "--include-non-failures",
                    "--format",
                    "json",
                    "--output",
                    str(Path(temp) / f"{root}.json"),
                    f"infra/{root}",
                )
            command("python3", "-m", "scripts.check_iac", temp)
        require(
            state_version(review) == review["state_version"],
            "reviewed state version changed",
        )
        verify_context(review)
        require(
            digest(private_plan.read_bytes()) == review["plan_digest"],
            "saved plan changed before apply",
        )
        with (review_file.parent / "terraform-apply.log").open("ab") as log:
            subprocess.run(
                [
                    "terraform",
                    f"-chdir={ROOT}",
                    "apply",
                    "-input=false",
                    "-no-color",
                    "-lock-timeout=0s",
                    str(private_plan),
                ],
                stdout=log,
                stderr=subprocess.STDOUT,
                check=True,
            )
        after = state_version(review)
        require(after != "absent", "state is missing after apply")
        if review["operation"] == "cleanup":
            remaining = terraform("state", "list").decode().splitlines()
            require(
                not any(not address.startswith("data.") for address in remaining),
                "managed state survivors remain",
            )
        return after


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("review", type=Path)
    parser.add_argument("approval_digest")
    parser.add_argument("--cleanup-evidence", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    review = args.review.resolve(strict=True)
    require(
        review.parent.stat().st_mode & 0o077 == 0, "use a private operator directory"
    )
    require(
        not review.is_relative_to(Path.cwd()),
        "keep operator files outside the repository",
    )
    try:
        with (review.parent / "staging-operator.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with tempfile.TemporaryDirectory(dir=review.parent) as temp:
                version = apply(
                    args.plan.resolve(strict=True),
                    review,
                    args.approval_digest,
                    Path(temp) / "candidate",
                    args.cleanup_evidence,
                )
        print(f"Terraform completed. S3 state version: {version}")
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        parser.exit(
            1,
            "Staging operation stopped. Review private logs and actual AWS inventory before retrying.\n",
        )


if __name__ == "__main__":
    main()
