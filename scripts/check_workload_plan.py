"""Validate a private Terraform plan for the first staging workload activation."""

import argparse
import json
import re
import subprocess
from pathlib import Path

from scripts.staging_contract import digest, require
from scripts.staging_operations import SERVICES

TASKS = {f'aws_ecs_task_definition.service["{name}"]': name for name in SERVICES}
WORKLOADS = {f'aws_ecs_service.service["{name}"]': name for name in SERVICES}
CREATES = (
    set(TASKS)
    | set(WORKLOADS)
    | {
        f'aws_appautoscaling_target.service["{name}"]'
        for name in ("gateway", "consumer")
    }
    | {f'aws_appautoscaling_policy.gateway["{name}"]' for name in ("CPU", "Memory")}
    | {
        f'{kind}.consumer["{name}"]'
        for kind in ("aws_appautoscaling_policy", "aws_cloudwatch_metric_alarm")
        for name in ("backlog", "drained")
    }
    | {f'aws_cloudwatch_metric_alarm.task_floor["{name}"]' for name in SERVICES}
)


def check_workloads(document, image):
    match = re.fullmatch(
        r"([0-9]{12})\.dkr\.ecr\.([a-z]{2}-[a-z]+-[0-9]+)\.amazonaws\.com/"
        r"aperture/runtime@(sha256:[a-f0-9]{64})",
        image,
    )
    require(match, "expected reviewed staging ECR image reference")
    account, region, image_digest = match.groups()
    require(
        document["terraform_version"] == "1.13.5"
        and document["applyable"] is True
        and document["complete"] is True
        and document["errored"] is False
        and not document.get("resource_drift")
        and not document.get("deferred_changes"),
        "plan is incomplete, stale or incompatible",
    )
    inputs = document["variables"]
    target = inputs["staging"]["value"]
    require(
        target["account_id"] == account
        and target["region"] == region
        and inputs["runtime"]["value"]["digest"] == image_digest,
        "plan targets a different account, region or image",
    )
    changes = {}
    for resource in document["resource_changes"]:
        change = resource["change"]
        actions = change["actions"]
        if actions == ["no-op"] or (resource["mode"] == "data" and actions == ["read"]):
            continue
        address = resource["address"]
        require(
            address in CREATES
            and address not in changes
            and resource["mode"] == "managed"
            and actions == ["create"]
            and not resource.get("previous_address")
            and not change.get("importing"),
            "unexpected change in workload activation plan",
        )
        changes[address] = change["after"]
    require(set(changes) == CREATES, "expected all first-deployment resources")
    for address, name in TASKS.items():
        task = changes[address]
        containers = json.loads(task["container_definitions"])
        require(
            task["family"] == f"aperture-staging-{name}"
            and len(containers) == 1
            and containers[0]["name"] == name
            and containers[0]["image"] == image,
            "task definition does not pin the verified image",
        )
    for address, name in WORKLOADS.items():
        service = changes[address]
        require(
            service["name"] == name
            and service["launch_type"] == "FARGATE"
            and service["network_configuration"][0]["assign_public_ip"] is False
            and service["deployment_circuit_breaker"]
            == [{"enable": True, "rollback": True}]
            and (name != "gateway" or service["desired_count"] >= 2),
            "incorrect first-deployment service settings",
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("verified_image")
    args = parser.parse_args()
    plan = args.plan.resolve(strict=True)
    before = digest(plan.read_bytes())
    try:
        output = subprocess.run(
            ["terraform", "-chdir=infra/terraform", "show", "-json", str(plan)],
            capture_output=True,
            check=True,
            timeout=60,
        ).stdout
        check_workloads(json.loads(output), args.verified_image)
        require(digest(plan.read_bytes()) == before, "saved plan changed during review")
    except (KeyError, TypeError, ValueError, subprocess.SubprocessError):
        parser.exit(
            1, "Staging workload plan rejected. Inspect the private plan locally.\n"
        )
    print(before)
