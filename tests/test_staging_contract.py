"""Synthetic staging rehearsal. No network, repository credentials or deployment."""

import json
from dataclasses import replace

import pytest

from scripts.check_staging import REPOSITORY, audit
from scripts.staging_contract import Target, check_candidate, check_plan, digest

TARGET = Target("123456789012", "ap-south-1", "aperture/runtime", "aperture-staging")
HEAD = "a" * 40
REGISTRY = "123456789012.dkr.ecr.ap-south-1.amazonaws.com/aperture/runtime"


def test_environment_requires_main_only_and_independent_review():
    rule = {
        "type": "required_reviewers",
        "prevent_self_review": True,
        "reviewers": [{"type": "Team"}],
    }
    settings = {
        "name": "staging",
        "can_admins_bypass": False,
        "protection_rules": [rule],
        "deployment_branch_policy": {
            "custom_branch_policies": True,
            "protected_branches": False,
        },
    }
    policy = {"total_count": 1, "branch_policies": [{"type": "branch", "name": "main"}]}
    replies = {
        "branches/main": {"name": "main", "protected": True},
        "environments?per_page=100": {"environments": [{"name": "staging"}]},
        "environments/staging": settings,
        "environments/staging/deployment-branch-policies?per_page=100": policy,
    }
    assert not audit(replies.__getitem__)
    for obj, key, value in [
        (rule, "prevent_self_review", False),
        (rule, "reviewers", []),
        (settings, "can_admins_bypass", True),
        (settings, "deployment_branch_policy", None),
        (policy, "total_count", 2),
        (policy, "branch_policies", [{"type": "tag", "name": "main"}]),
        (policy, "branch_policies", [{"type": "branch", "name": "*"}]),
        (replies["branches/main"], "protected", False),
        (replies["environments?per_page=100"], "environments", []),
    ]:
        previous = obj[key]
        obj[key] = value
        assert audit(replies.__getitem__)
        obj[key] = previous


def test_review_binds_plan_target_time_and_revision():
    plan = b"synthetic saved plan"
    review = dict(
        target=TARGET, sha=HEAD, approved=True, reviewed_at=100, digest=digest(plan)
    )
    check_plan(review, TARGET, HEAD, plan, 101)
    for change in [
        dict(approved=False),
        dict(sha="b" * 40),
        dict(target=replace(TARGET, region="us-east-1")),
        dict(reviewed_at=102),
        dict(reviewed_at=101 - 3600),
        dict(digest=digest(b"other")),
    ]:
        with pytest.raises(ValueError):
            check_plan(review | change, TARGET, HEAD, plan, 101)


@pytest.fixture
def rehearsal():
    context = dict(
        repository=REPOSITORY,
        event="workflow_dispatch",
        ref="refs/heads/main",
        protected=True,
        environment="staging",
        approved=True,
        sha=HEAD,
        target=TARGET,
    )
    config = json.dumps(
        {
            "os": "linux",
            "architecture": "amd64",
            "config": {"Labels": {"org.opencontainers.image.revision": HEAD}},
        }
    ).encode()
    manifest = json.dumps(
        {
            "schemaVersion": 2,
            "config": {"digest": digest(config)},
            "layers": [{"digest": digest(b"fixture")}],
        }
    ).encode()
    files = dict(
        manifest=manifest,
        config=config,
        sbom=b"inventory",
        provenance=b"attestation",
        dashboard=b"dashboard",
    )
    run = dict(
        repository=REPOSITORY,
        sha=HEAD,
        conclusion="success",
        event="push",
        branch="main",
    )
    candidate = dict(
        sha=HEAD,
        runs={"CI": run.copy(), "Security": run.copy()},
        platform="linux/amd64",
        registry_ref=REGISTRY + "@" + digest(manifest),
        tag_digest=None,
        integration_id=digest(config),
        scanned_id=digest(config),
        checksums={name: digest(data) for name, data in files.items()},
        verified_subject=digest(manifest),
        verified_source=HEAD,
        rollback_ref=REGISTRY + "@" + digest(b"previous"),
        rollback_healthy=True,
    )
    return context, TARGET, HEAD, candidate, files


def test_immutable_candidate_and_matching_retry(rehearsal):
    candidate = rehearsal[3]
    assert check_candidate(*rehearsal) == candidate["registry_ref"]
    candidate["tag_digest"] = digest(rehearsal[4]["manifest"])
    assert check_candidate(*rehearsal) == candidate["registry_ref"]


@pytest.mark.parametrize(
    "change",
    [
        dict(repository="other/Aperture"),
        dict(ref="refs/tags/main"),
        dict(event="pull_request"),
        dict(protected=False),
        dict(approved=False),
        dict(environment="production"),
        dict(sha="b" * 40),
        dict(target=replace(TARGET, account="999999999999")),
        dict(target=replace(TARGET, cluster="prod")),
    ],
)
def test_untrusted_request(rehearsal, change):
    rehearsal[0].update(change)
    with pytest.raises(ValueError):
        check_candidate(*rehearsal)


@pytest.mark.parametrize(
    "change",
    [
        dict(registry_ref=REGISTRY + ":latest"),
        dict(registry_ref=REGISTRY + "@" + digest(b"other")),
        dict(scanned_id=digest(b"other")),
        dict(integration_id=digest(b"other")),
        dict(verified_source="b" * 40),
        dict(verified_subject=digest(b"other")),
        dict(platform="linux/arm64"),
        dict(tag_digest=digest(b"conflict")),
        dict(rollback_ref=REGISTRY + ":previous"),
        dict(rollback_healthy=False),
    ],
)
def test_candidate_mismatch(rehearsal, change):
    rehearsal[3].update(change)
    with pytest.raises(ValueError):
        check_candidate(*rehearsal)


@pytest.mark.parametrize(
    "name", ["manifest", "config", "sbom", "provenance", "dashboard"]
)
def test_changed_evidence(rehearsal, name):
    rehearsal[4][name] += b"changed"
    with pytest.raises(ValueError):
        check_candidate(*rehearsal)


@pytest.mark.parametrize("workflow", ["CI", "Security"])
def test_stale_failed_and_missing_checks(rehearsal, workflow):
    runs = rehearsal[3]["runs"]
    for change in [
        dict(sha="b" * 40),
        dict(conclusion="skipped"),
        dict(conclusion="failure"),
        dict(event="pull_request"),
        dict(branch="feature"),
    ]:
        original = runs[workflow]
        runs[workflow] = original | change
        with pytest.raises(ValueError):
            check_candidate(*rehearsal)
        runs[workflow] = original
    del runs[workflow]
    with pytest.raises(KeyError):
        check_candidate(*rehearsal)
