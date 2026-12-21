"""Synthetic staging rehearsal. No network, repository credentials or deployment."""

import json
from dataclasses import replace

import pytest

from scripts.check_staging import REPOSITORY, audit
from scripts.staging_contract import Target, check_candidate, check_plan, digest

TARGET = Target("123456789012", "ap-south-1", "aperture/runtime", "aperture-staging")
HEAD = "a" * 40
RUNS = {
    "CI": dict(workflow_id=10, id=11, attempt=1),
    "Security": dict(workflow_id=20, id=21, attempt=1),
}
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
        runs={name: run | ids for name, ids in RUNS.items()},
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


@pytest.fixture
def bundle(tmp_path, rehearsal):
    from scripts.evidence_bundle import REQUIRED

    _, _, _, candidate, files = rehearsal
    root = tmp_path / "review"
    root.mkdir()
    image = candidate["registry_ref"]
    info = dict(
        sha=HEAD,
        image=image,
        operator="fixture",
        environment="test",
        utc="2026-12-19T00:00:00Z",
        runs=RUNS,
    )
    (root / "capture.json").write_text(json.dumps(info))
    for name in REQUIRED:
        (root / name).write_bytes(files.get(name, name.encode()))
    return root, image


@pytest.fixture
def operations(rehearsal, bundle):
    from contextlib import nullcontext
    from unittest.mock import Mock
    from scripts.staging_operations import LOCK, ROLES, SERVICES, Release, trust

    def fixture(operation):
        context, target, head, candidate, files = rehearsal
        role, environment = ROLES[operation]
        context.update(environment=environment, operation=operation)
        if operation == "deploy":
            candidate["tag_digest"] = digest(files["manifest"])

        def release(image, revision, dashboard):
            return Release(
                image,
                digest(dashboard),
                tuple(
                    (
                        service,
                        f"arn:aws:ecs:{target.region}:{target.account}:task-definition:aperture-staging-{service}:{revision}",
                        image,
                    )
                    for service in SERVICES
                ),
            )

        old = release(candidate["rollback_ref"], 1, b"old")
        new = release(candidate["registry_ref"], 2, files["dashboard"])
        adapter = Mock()
        adapter.context.return_value = context
        adapter.lock.side_effect = lambda key: nullcontext() if key == LOCK else None
        adapter.main_sha.return_value = head
        adapter.latest_runs.return_value = RUNS
        adapter.trust_policy.return_value = trust(target.account, operation)
        name = f"aperture-staging-{role}-fixture"
        adapter.identity.return_value = dict(
            region=target.region,
            arn=f"arn:aws:sts::{target.account}:assumed-role/{name}/run",
        )
        adapter.reviewed_role.return_value = (
            f"arn:aws:iam::{target.account}:role/{name}"
        )
        adapter.build_and_test.return_value = adapter.candidate.return_value = (
            candidate,
            files,
        )
        adapter.resolve.return_value = new.image
        adapter.known_good.return_value = old
        adapter.compatible.return_value = True
        adapter.rollback_approval.return_value = dict(
            release=old, approved=True, actor="operator", reason="drill"
        )
        adapter.prepare.return_value = new
        adapter.current.side_effect = (
            [old, old, new, old] if operation == "deploy" else [old]
        )
        adapter.stable.return_value = adapter.smoke.return_value = True
        adapter.state_lock.return_value = nullcontext()
        adapter.state_version.return_value = "state-1"
        adapter.now.return_value = 101
        plan = b"fixture-plan"
        review = dict(
            approved=True,
            sha=head,
            target=target,
            operation=operation,
            state_version="state-1",
            reviewed_at=100,
            digest=digest(plan),
            owner="fixture",
            expiry="2027-01-01T00:00:00Z",
            confirmation=f"DESTROY {target.account} {target.region} aperture-staging {digest(plan)}",
        )
        if operation == "cleanup":
            from scripts.evidence_bundle import build

            root, image = bundle
            index = build(root, head, image, RUNS)
            adapter.now.return_value = 1797724801
            review.update(
                reviewed_at=1797724800,
                image=image,
                index_digest=digest(index),
                fault_hooks=["outage"],
                demo_keys=["key-1"],
                approved_removals=["id-1"],
                approved_retention={
                    "backup": dict(
                        owner="ops",
                        monthly_budget_usd_cents=200,
                        review_date="2027-01-01",
                    )
                },
            )
            adapter.cleanup_archive.return_value = root, index
            adapter.cleanup_readiness.return_value = dict(
                resources=["id-1", "backup"],
                fault_hooks={"outage": "disabled"},
                demo_keys={"key-1": "revoked"},
            )
            adapter.remaining_inventory.return_value = ["backup"]
        adapter.saved_plan.return_value = review, plan
        adapter.disposable_inventory.return_value = {"aws_lb.gateway": "id-1"}
        adapter.changes.return_value = {
            "aws_lb.gateway": (
                "delete" if operation == "cleanup" else "create",
                "id-1",
                dict(
                    Project="Aperture",
                    Environment="staging",
                    Owner="fixture",
                    ExpiryDate=review["expiry"],
                ),
            )
        }
        adapter.strict_scan.return_value = adapter.archived_and_drained.return_value = (
            True
        )
        adapter.verify_infrastructure.return_value = True
        return adapter

    return fixture


def execute(adapter, operation):
    from scripts.staging_operations import run

    return run(adapter, operation, TARGET, HEAD)


@pytest.mark.parametrize(
    "operation,role",
    [
        ("build", "publish"),
        ("apply", "infra"),
        ("cleanup", "infra"),
        ("deploy", "deploy"),
        ("rollback", "deploy"),
    ],
)
def test_operation_success(operations, operation, role):
    adapter = operations(operation)
    result = execute(adapter, operation)
    adapter.identity.assert_called_once_with(role)
    adapter.lock.assert_called_once_with("aperture-staging-mutations")
    if operation in ("apply", "cleanup"):
        adapter.execute_saved_plan.assert_called_once_with(b"fixture-plan")
        assert result == digest(b"fixture-plan")
    elif operation == "build":
        adapter.publish.assert_called_once()
        assert result == adapter.resolve.return_value
    else:
        assert (
            result
            == (
                adapter.prepare.return_value
                if operation == "deploy"
                else adapter.known_good.return_value
            ).image
        )
        assert [call.args[0] for call in adapter.smoke.call_args_list] == [
            "json",
            "sse",
            "persisted_usage",
        ]


@pytest.mark.parametrize(
    "operation", ["build", "apply", "deploy", "rollback", "cleanup"]
)
@pytest.mark.parametrize(
    "invalid", ["ref", "subject", "audience", "region", "role", "head", "approval"]
)
def test_recheck_inside_lock(operations, operation, invalid):
    adapter = operations(operation)
    claims = adapter.trust_policy.return_value["Statement"][0]["Condition"][
        "StringEquals"
    ]
    context = adapter.context.return_value
    if invalid == "ref":
        adapter.context.side_effect = [context, context | dict(ref="refs/tags/main")]
    elif invalid == "subject":
        claims["token.actions.githubusercontent.com:sub"] = (
            "repo:COolAlien35/Aperture:*"
        )
    elif invalid == "audience":
        claims["token.actions.githubusercontent.com:aud"] = "*"
    elif invalid == "region":
        adapter.identity.return_value["region"] = "us-east-1"
    elif invalid == "role":
        adapter.reviewed_role.return_value = "arn:aws:iam::123456789012:role/other"
    elif invalid == "head":
        adapter.main_sha.return_value = "b" * 40
    else:
        context["operation"] = "another"
    with pytest.raises(ValueError):
        execute(adapter, operation)
    adapter.publish.assert_not_called()
    adapter.execute_saved_plan.assert_not_called()
    adapter.update_services.assert_not_called()


@pytest.mark.parametrize(
    "problem", ["changed", "expired", "state", "operation", "scan", "delete"]
)
def test_apply_blocks_invalid_review(operations, problem):
    adapter = operations("apply")
    review, plan = adapter.saved_plan.return_value
    if problem == "changed":
        adapter.saved_plan.return_value = review, plan + b"changed"
    elif problem == "expired":
        adapter.now.side_effect = [101, 3700]
    elif problem == "state":
        adapter.state_version.side_effect = ["state-1", "state-2"]
    elif problem == "operation":
        review["operation"] = "cleanup"
    elif problem == "scan":
        adapter.strict_scan.return_value = False
    else:
        adapter.changes.return_value = {"ledger": ("replace", "id", {})}
    with pytest.raises(ValueError):
        execute(adapter, "apply")
    adapter.execute_saved_plan.assert_not_called()


@pytest.mark.parametrize(
    "problem", ["shared", "tags", "id", "confirmation", "active", "mixed"]
)
def test_destroy_rejections(operations, problem):
    adapter = operations("cleanup")
    changes = adapter.changes.return_value
    action, identity, tags = changes["aws_lb.gateway"]
    if problem == "shared":
        changes["aws_s3_bucket.state"] = (action, identity, tags)
    elif problem == "tags":
        tags["Environment"] = "prod"
    elif problem == "id":
        adapter.disposable_inventory.return_value["aws_lb.gateway"] = "other"
    elif problem == "confirmation":
        adapter.saved_plan.return_value[0]["confirmation"] = "yes"
    elif problem == "active":
        adapter.archived_and_drained.return_value = False
    else:
        changes["aws_lb.gateway"] = ("update", identity, tags)
    with pytest.raises(ValueError):
        execute(adapter, "cleanup")
    adapter.execute_saved_plan.assert_not_called()


@pytest.mark.parametrize("failure", ["smoke", "partial", "recovery"])
def test_failed_rollout_always_fails_and_attempts_restore(operations, failure):
    adapter = operations("deploy")
    old = adapter.known_good.return_value
    if failure == "partial":
        adapter.update_services.side_effect = [RuntimeError("partial"), None]
        adapter.current.side_effect = [old, old, old]
    else:
        adapter.smoke.side_effect = [True, False, failure != "recovery", True, True]
    with pytest.raises(
        (ValueError, RuntimeError),
        match={"smoke": "sse", "partial": "partial", "recovery": "escalate"}[failure],
    ):
        execute(adapter, "deploy")
    assert adapter.update_services.call_args.args == (old.tasks,)
    assert adapter.restore_dashboard.call_args.args == (old.dashboard,)


@pytest.mark.parametrize(
    "problem", ["dashboard", "image", "revision", "missing", "tag", "schema"]
)
def test_deploy_rejections(operations, problem):
    adapter = operations("deploy")
    release = adapter.prepare.return_value
    if problem == "dashboard":
        release = replace(release, dashboard=digest(b"wrong"))
    elif problem == "image":
        release = replace(release, image=REGISTRY + "@" + digest(b"wrong"))
    elif problem == "revision":
        service, arn, image = release.tasks[0]
        release = replace(
            release,
            tasks=((service, arn.replace(TARGET.account, "999999999999"), image),)
            + release.tasks[1:],
        )
    elif problem == "missing":
        release = replace(release, tasks=release.tasks[:-1])
    elif problem == "tag":
        adapter.resolve.return_value = "other"
    else:
        adapter.compatible.return_value = False
    adapter.prepare.return_value = release
    with pytest.raises(ValueError):
        execute(adapter, "deploy")
    adapter.update_services.assert_not_called()


def test_publish_retry_and_bad_build_before_identity(operations):
    adapter = operations("build")
    candidate, files = adapter.build_and_test.return_value
    candidate["tag_digest"] = digest(files["manifest"])
    execute(adapter, "build")
    adapter.publish.assert_not_called()
    adapter.identity.reset_mock()
    candidate["scanned_id"] = digest(b"different")
    with pytest.raises(ValueError, match="image identity"):
        execute(adapter, "build")
    adapter.identity.assert_not_called()


def test_rollback_audit_and_approval(operations):
    adapter = operations("rollback")
    approval = adapter.rollback_approval.return_value
    approval["reason"] = " "
    with pytest.raises(ValueError, match="unapproved"):
        execute(adapter, "rollback")
    adapter.update_services.assert_not_called()
    approval["reason"] = "drill"
    execute(adapter, "rollback")
    adapter.record_rollback.assert_called_once_with(
        adapter.known_good.return_value, "operator", 101, "drill"
    )


def test_rehearsal_has_no_cloud_grants():
    from pathlib import Path
    import yaml
    from scripts.staging_operations import LOCK

    path = Path(".github/workflows/staging-rehearsal.yml")
    workflow = yaml.load(path.read_text(), Loader=yaml.BaseLoader)
    assert set(workflow["on"]) == {"workflow_dispatch"}
    assert workflow["permissions"] == {"contents": "read"}
    assert workflow["concurrency"] == {"group": LOCK, "cancel-in-progress": "false"}
    (job,) = workflow["jobs"].values()
    assert "environment" not in job and "permissions" not in job
    assert "secrets." not in path.read_text()
    assert "make test-staging-contract" in job["steps"][-1]["run"]


@pytest.mark.parametrize(
    "operation,name",
    [("build", "staging-publish"), ("apply", "staging-infra"), ("deploy", "staging")],
)
def test_exact_environment_subject_and_issuer(operation, name):
    from scripts.staging_operations import trust

    (statement,) = trust(TARGET.account, operation)["Statement"]
    issuer = "token.actions.githubusercontent.com"
    assert statement["Principal"] == {
        "Federated": f"arn:aws:iam::{TARGET.account}:oidc-provider/{issuer}"
    }
    assert statement["Condition"] == {
        "StringEquals": {
            issuer + ":aud": "sts.amazonaws.com",
            issuer + ":sub": f"repo:COolAlien35/Aperture:environment:{name}",
        }
    }


@pytest.mark.parametrize("operation", ["build", "deploy"])
@pytest.mark.parametrize("phase", ["before", "during", "superseded"])
def test_required_runs_before_selection_and_before_writes(operations, operation, phase):
    adapter = operations(operation)
    newer = RUNS | {"CI": RUNS["CI"] | {"attempt": 2}}
    if phase == "before":
        adapter.latest_runs.side_effect = ValueError("failed gate")
    elif phase == "during":
        adapter.latest_runs.side_effect = [RUNS, newer]
    else:
        adapter.latest_runs.return_value = newer
    with pytest.raises(ValueError):
        execute(adapter, operation)
    if phase == "before":
        adapter.build_and_test.assert_not_called()
        adapter.candidate.assert_not_called()
        adapter.identity.assert_not_called()
    adapter.publish.assert_not_called()
    adapter.update_services.assert_not_called()


@pytest.mark.parametrize(
    "problem",
    [
        "changed_asset",
        "changed_index",
        "approval",
        "image",
        "rerun",
        "future",
        "fault",
        "missing_hook",
        "live_key",
        "unknown_key",
        "missing_keys",
        "unexpected",
        "duplicate",
        "retained_removal",
        "unauthorized",
        "expired",
        "invalid_budget",
    ],
)
def test_cleanup_preflight_rejections(operations, problem):
    adapter = operations("cleanup")
    review, _ = adapter.saved_plan.return_value
    observed = adapter.cleanup_readiness.return_value
    root, index = adapter.cleanup_archive.return_value
    if problem == "changed_asset":
        (root / "restore").write_bytes(b"changed evidence")
    elif problem == "changed_index":
        adapter.cleanup_archive.return_value = root, index + b" "
    elif problem == "approval":
        review["index_digest"] = digest(b"wrong")
    elif problem == "image":
        review["image"] = review["image"].replace(TARGET.account, "000000000000")
    elif problem == "rerun":
        adapter.latest_runs.return_value = RUNS | {"CI": RUNS["CI"] | {"attempt": 2}}
    elif problem == "future":
        review["reviewed_at"] = 100
        adapter.now.return_value = 101
    elif problem == "fault":
        observed["fault_hooks"]["outage"] = "active"
    elif problem == "missing_hook":
        observed["fault_hooks"].clear()
    elif problem == "live_key":
        observed["demo_keys"]["key-1"] = "active"
    elif problem == "unknown_key":
        observed["demo_keys"]["unknown"] = "revoked"
    elif problem == "missing_keys":
        del observed["demo_keys"]
    elif problem == "unexpected":
        observed["resources"].append("unreviewed")
    elif problem == "duplicate":
        observed["resources"].append("backup")
    elif problem == "retained_removal":
        review["approved_retention"]["id-1"] = review["approved_retention"]["backup"]
    elif problem == "unauthorized":
        review["approved_removals"] = []
    elif problem == "expired":
        review["approved_retention"]["backup"]["review_date"] = "2026-12-20"
    else:
        review["approved_retention"]["backup"]["monthly_budget_usd_cents"] = False
    with pytest.raises(ValueError):
        execute(adapter, "cleanup")
    adapter.execute_saved_plan.assert_not_called()
    adapter.remaining_inventory.assert_not_called()


@pytest.mark.parametrize(
    "remaining",
    [[], ["backup", "id-1"], ["backup", "unexpected"], ["backup", "backup"]],
)
def test_cleanup_inventory_drift_after_execution(operations, remaining):
    adapter = operations("cleanup")
    adapter.remaining_inventory.return_value = remaining
    with pytest.raises(ValueError, match="survivors|duplicate"):
        execute(adapter, "cleanup")
    adapter.execute_saved_plan.assert_called_once_with(b"fixture-plan")


def test_cleanup_all_removed(operations):
    adapter = operations("cleanup")
    review, _ = adapter.saved_plan.return_value
    review["approved_retention"] = {}
    adapter.cleanup_readiness.return_value["resources"] = ["id-1"]
    adapter.remaining_inventory.return_value = []
    assert execute(adapter, "cleanup") == review["digest"]
    adapter.remaining_inventory.assert_called_once_with(TARGET)
