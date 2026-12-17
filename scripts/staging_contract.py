"""Offline consistency checks for reviewed inputs. No AWS or GitHub mutations."""

import hashlib
import json
import re
from dataclasses import dataclass

from scripts.check_staging import REPOSITORY


@dataclass(frozen=True)
class Target:
    account: str
    region: str
    repository: str
    cluster: str
    platform: str = "linux/amd64"


def digest(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def check_context(context, target, head, *, environment="staging"):
    require(context["repository"] == REPOSITORY, "wrong repository")
    require(context["event"] == "workflow_dispatch", "manual dispatch required")
    require(
        context["ref"] == "refs/heads/main" and context["protected"] is True,
        "untrusted ref",
    )
    require(
        context["environment"] == environment and context["approved"] is True,
        "approval required",
    )
    require(
        re.fullmatch("[0-9a-f]{40}", head) and context["sha"] == head, "stale revision"
    )
    require(context["target"] == target, "wrong deployment target")
    require(
        re.fullmatch("[0-9]{12}", target.account)
        and re.fullmatch("[a-z]{2}-[a-z]+-[0-9]+", target.region)
        and re.fullmatch("[a-z0-9_-]+(?:/[a-z0-9_-]+)*", target.repository)
        and re.fullmatch("[a-zA-Z0-9_-]+", target.cluster)
        and target.platform == "linux/amd64",
        "invalid target",
    )
    return f"{target.account}.dkr.ecr.{target.region}.amazonaws.com/{target.repository}"


def check_plan(review, target, head, plan, now):
    require(review["target"] == target and review["sha"] == head, "plan scope changed")
    require(review["approved"] is True, "plan not approved")
    require(type(now) is int and type(review["reviewed_at"]) is int, "invalid clock")
    require(0 <= now - review["reviewed_at"] < 3600, "stale plan")
    require(plan and digest(plan) == review["digest"], "plan bytes changed")


def check_image(context, target, head, candidate, files, *, environment):
    """Use trusted observations from the orchestrator, never assertions from a PR."""
    registry = check_context(context, target, head, environment=environment)
    require(candidate["sha"] == head, "wrong candidate")
    for name in ("CI", "Security"):
        run = candidate["runs"][name]
        require(
            run["sha"] == head
            and run["conclusion"] == "success"
            and run["event"] == "push"
            and run["branch"] == "main"
            and run["repository"] == REPOSITORY,
            "missing or stale checks",
        )
    require(candidate["platform"] == target.platform, "wrong platform")
    manifest = files["manifest"]
    image = digest(manifest)
    require(
        candidate["registry_ref"] == f"{registry}@{image}", "registry digest mismatch"
    )
    require(candidate["tag_digest"] in (None, image), "conflicting immutable tag")
    descriptor = json.loads(manifest)
    require(
        descriptor["schemaVersion"] == 2 and descriptor["layers"],
        "invalid image manifest",
    )
    config = descriptor["config"]["digest"]
    require(digest(files["config"]) == config, "config bytes changed")
    metadata = json.loads(files["config"])
    require(
        metadata["os"] + "/" + metadata["architecture"] == target.platform
        and metadata["config"]["Labels"]["org.opencontainers.image.revision"] == head,
        "wrong image build",
    )
    require(
        re.fullmatch("sha256:[0-9a-f]{64}", config)
        and config == candidate["integration_id"] == candidate["scanned_id"],
        "image identity mismatch",
    )
    for name in ("sbom", "provenance", "dashboard"):
        require(
            files[name] and digest(files[name]) == candidate["checksums"][name],
            "artifact mismatch",
        )
    require(
        candidate["verified_subject"] == image and candidate["verified_source"] == head,
        "attestation mismatch",
    )
    return candidate["registry_ref"]


def check_candidate(context, target, head, candidate, files):
    registry = check_context(context, target, head)
    check_image(context, target, head, candidate, files, environment="staging")
    rollback = candidate["rollback_ref"]
    require(
        rollback.startswith(registry + "@")
        and re.fullmatch("sha256:[0-9a-f]{64}", rollback.split("@", 1)[1])
        and rollback != candidate["registry_ref"]
        and candidate["rollback_healthy"] is True,
        "verified rollback required",
    )
    return candidate["registry_ref"]
