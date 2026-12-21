"""Staging orchestration contracts. Only a simulated adapter is shipped."""

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone

from scripts.check_staging import REPOSITORY
from scripts.disposition import check_retention, identities
from scripts.evidence_bundle import build as build_index
from scripts.release_checks import bind_runs
from scripts.staging_contract import (
    check_candidate,
    check_context,
    check_image,
    check_plan,
    digest,
    require,
)

LOCK = "aperture-staging-mutations"
SERVICES = ("gateway", "relay", "consumer", "reconciliation")
ROLES = {
    "build": ("publish", "staging-publish"),
    "apply": ("infra", "staging-infra"),
    "cleanup": ("infra", "staging-infra"),
    "deploy": ("deploy", "staging"),
    "rollback": ("deploy", "staging"),
}
ISSUER = "token.actions.githubusercontent.com"


def trust(account, operation):
    """Expected role trust. Reject extra principals, statements and wildcard matches."""
    require(re.fullmatch(r"[0-9]{12}", account), "invalid account")
    environment = ROLES[operation][1]
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {
                    "Federated": f"arn:aws:iam::{account}:oidc-provider/{ISSUER}"
                },
                "Action": "sts:AssumeRoleWithWebIdentity",
                "Condition": {
                    "StringEquals": {
                        f"{ISSUER}:aud": "sts.amazonaws.com",
                        f"{ISSUER}:sub": f"repo:{REPOSITORY}:environment:{environment}",
                    }
                },
            }
        ],
    }


@dataclass(frozen=True)
class Release:
    image: str
    dashboard: str
    # Service, full task revision ARN, independently observed container image.
    tasks: tuple[tuple[str, str, str], ...]

    def validate(self, target, registry):
        require(
            re.fullmatch(re.escape(registry) + r"@sha256:[a-f0-9]{64}", self.image),
            "image outside staging",
        )
        require(
            re.fullmatch(r"sha256:[a-f0-9]{64}", self.dashboard), "invalid dashboard"
        )
        require(
            sorted(task[0] for task in self.tasks) == sorted(SERVICES),
            "incomplete task set",
        )
        for service, revision, image in self.tasks:
            prefix = f"arn:aws:ecs:{target.region}:{target.account}:task-definition:aperture-staging-{service}:"
            require(
                re.fullmatch(re.escape(prefix) + r"[1-9][0-9]*", revision)
                and image == self.image,
                "task identity mismatch",
            )


def run(adapter, operation, target, head):
    """All observations come from the trusted adapter, never dispatch parameters."""
    role, environment = ROLES[operation]
    require(
        target.cluster == "aperture-staging"
        and target.repository == "aperture/runtime",
        "unexpected staging resources",
    )
    check_context(adapter.context(), target, head, environment=environment)
    with adapter.lock(LOCK):
        context = adapter.context()
        registry = check_context(context, target, head, environment=environment)
        require(context["operation"] == operation, "approval for another operation")
        require(adapter.main_sha() == head, "main advanced")
        expected = trust(target.account, operation)
        require(adapter.trust_policy(role) == expected, "unexpected role trust")
        if operation in ("build", "deploy"):
            current_runs = adapter.latest_runs(head)
        if operation == "build":
            candidate, files = adapter.build_and_test(head)
            bind_runs(candidate, current_runs)
            ref = check_image(
                context, target, head, candidate, files, environment=environment
            )
            require(adapter.main_sha() == head, "main advanced during build")
        session = adapter.identity(role)
        require(
            session["region"] == target.region
            and re.fullmatch(
                rf"arn:aws:sts::{target.account}:assumed-role/aperture-staging-{role}-[a-z0-9-]{{1,40}}/[A-Za-z0-9+=,.@_-]+",
                session["arn"],
            ),
            "wrong caller",
        )
        role_name = session["arn"].split("/")[1]
        require(
            adapter.reviewed_role(role)
            == f"arn:aws:iam::{target.account}:role/{role_name}",
            "role mismatch",
        )
        if operation in ("apply", "cleanup"):
            return infrastructure(adapter, operation, target, head)
        if operation == "build":
            require(
                adapter.latest_runs(head) == current_runs
                and adapter.main_sha() == head,
                "checks changed before publication",
            )
            if candidate["tag_digest"] is None:
                adapter.publish(head, ref, files)
            require(adapter.resolve(head) == ref, "published digest mismatch")
            return ref

        previous = adapter.known_good()
        previous.validate(target, registry)
        require(adapter.compatible(previous) is True, "incompatible rollback")
        if operation == "rollback":
            approval = adapter.rollback_approval()
            require(
                approval["release"] == previous
                and approval["approved"] is True
                and approval["actor"].strip()
                and approval["reason"].strip(),
                "unapproved rollback",
            )
            require(adapter.main_sha() == head, "stale rollback")
            adapter.record_rollback(
                previous, approval["actor"], adapter.now(), approval["reason"]
            )
            activate(adapter, previous)
            return previous.image

        candidate, files = adapter.candidate()
        bind_runs(candidate, current_runs)
        ref = check_candidate(context, target, head, candidate, files)
        require(
            adapter.resolve(head) == ref
            and candidate["tag_digest"] == digest(files["manifest"]),
            "unpublished candidate",
        )
        require(
            previous.image == candidate["rollback_ref"]
            and adapter.current() == previous,
            "predecessor changed",
        )
        release = adapter.prepare(ref, files)
        release.validate(target, registry)
        require(
            release.image == ref and release.dashboard == digest(files["dashboard"]),
            "rendered release mismatch",
        )
        require(
            adapter.latest_runs(head) == current_runs
            and adapter.main_sha() == head
            and adapter.current() == previous,
            "stale deployment",
        )
        try:
            activate(adapter, release)
        except Exception:
            try:
                activate(adapter, previous)
            except Exception as recovery:
                raise RuntimeError(
                    "rollback failed, escalate immediately"
                ) from recovery
            raise
        return ref


def activate(adapter, release):
    adapter.update_services(release.tasks)
    adapter.restore_dashboard(release.dashboard)
    require(
        adapter.stable() is True and adapter.current() == release, "release unstable"
    )
    for probe in ("json", "sse", "persisted_usage"):
        require(adapter.smoke(probe) is True, f"{probe} smoke failed")


def cleanup_preflight(adapter, target, head, review, inventory):
    """Validate independent observations before executing the reviewed cleanup."""
    now = datetime.fromtimestamp(adapter.now(), timezone.utc)
    image = review["image"]
    registry = (
        f"{target.account}.dkr.ecr.{target.region}.amazonaws.com/{target.repository}"
    )
    require(image.startswith(registry + "@"), "wrong cleanup image scope")
    root, index = adapter.cleanup_archive(target)
    require(
        digest(index) == review["index_digest"]
        and build_index(root, head, image, adapter.latest_runs(head)) == index,
        "cleanup archive mismatch",
    )
    captured = datetime.strptime(
        json.loads(index)["capture"]["utc"], "%Y-%m-%dT%H:%M:%SZ"
    ).replace(tzinfo=timezone.utc)
    require(captured <= now, "future cleanup archive")
    observed = adapter.cleanup_readiness(target)
    for field, state in (("fault_hooks", "disabled"), ("demo_keys", "revoked")):
        expected = identities(review[field])
        actual = observed.get(field)
        require(
            isinstance(actual, dict)
            and set(actual) == expected
            and all(value == state for value in actual.values()),
            f"unsafe {field}",
        )
    removed = identities(list(inventory.values()))
    retained = review["approved_retention"]
    check_retention(retained, now.date())
    survivors = set(retained)
    require(
        removed == identities(review["approved_removals"])
        and not removed & survivors
        and identities(observed["resources"]) == removed | survivors,
        "cleanup inventory mismatch",
    )
    require(adapter.archived_and_drained() is True, "cleanup not ready")
    return survivors


def infrastructure(adapter, operation, target, head):
    with adapter.state_lock():
        review, plan = adapter.saved_plan()
        check_plan(review, target, head, plan, adapter.now())
        require(review["operation"] == operation, "plan operation mismatch")
        require(
            review["state_version"]
            and review["state_version"] == adapter.state_version(),
            "stale state",
        )
        require(adapter.main_sha() == head, "stale infrastructure revision")
        if operation == "cleanup":
            require(
                review["confirmation"]
                == f"DESTROY {target.account} {target.region} aperture-staging {digest(plan)}",
                "destroy confirmation required",
            )
            inventory = adapter.disposable_inventory(target)
            changes = adapter.changes(plan)
            require(
                inventory and set(changes) == set(inventory), "unsafe destroy scope"
            )
            for address, (action, resource_id, tags) in changes.items():
                require(
                    action == "delete"
                    and resource_id
                    and resource_id == inventory[address],
                    "unexpected destroy action or identity",
                )
                require(
                    tags.get("Project") == "Aperture"
                    and tags.get("Environment") == "staging"
                    and tags.get("Owner") == review["owner"]
                    and tags.get("ExpiryDate") == review["expiry"]
                    and review["owner"]
                    and review["expiry"],
                    "ownership mismatch",
                )
            survivors = cleanup_preflight(adapter, target, head, review, inventory)
        else:
            require(
                all(
                    action in {"create", "update"}
                    for action, _, _ in adapter.changes(plan).values()
                ),
                "destructive apply",
            )
            require(adapter.strict_scan() is True, "unresolved infrastructure findings")
        check_plan(review, target, head, plan, adapter.now())
        require(
            adapter.main_sha() == head
            and adapter.state_version() == review["state_version"],
            "plan superseded",
        )
        adapter.execute_saved_plan(plan)
        require(
            adapter.verify_infrastructure(operation) is True,
            "infrastructure verification failed",
        )
        if operation == "cleanup":
            require(
                identities(adapter.remaining_inventory(target)) == survivors,
                "unexpected cleanup survivors",
            )
        return digest(plan)
