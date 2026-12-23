"""Restore a reviewed staging predecessor and prove its endpoint settles requests."""

import argparse
import fcntl
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

from scripts.staging_contract import digest, require
from scripts.staging_operations import Release, SERVICES
from scripts.staging_contract import Target


def aws(region, *args, timeout=60):
    result = subprocess.run(
        ["aws", *args, "--region", region, "--output", "json"],
        capture_output=True,
        check=True,
        timeout=timeout,
    )
    return json.loads(result.stdout) if result.stdout else None


def restore(review, directory, request, get=aws):
    account, region = review["account"], review["region"]
    require(
        re.fullmatch(r"[0-9]{12}", account)
        and re.fullmatch(r"[a-z]{2}-[a-z]+-[0-9]+", region)
        and type(review["reviewed_at"]) is int
        and 0 <= int(time.time()) - review["reviewed_at"] < 3600
        and review["reason"].strip(),
        "invalid or stale rollback approval",
    )
    role = review["role"]
    require(
        re.fullmatch(r"aperture-staging-deploy-[a-z0-9-]{1,40}", role),
        "invalid rollback role",
    )
    caller = get(region, "sts", "get-caller-identity")
    require(
        caller["Account"] == account
        and re.fullmatch(
            rf"arn:aws:sts::{account}:assumed-role/{role}/[A-Za-z0-9+=,.@_-]+",
            caller["Arn"],
        ),
        "unexpected rollback caller",
    )
    cluster = "aperture-staging"
    repository = "aperture/runtime"
    registry = f"{account}.dkr.ecr.{region}.amazonaws.com/{repository}"
    release = Release(
        review["image"], review["dashboard_digest"], tuple(map(tuple, review["tasks"]))
    )
    release.validate(Target(account, region, repository, cluster), registry)
    current = review["from_tasks"]
    require(set(current) == set(SERVICES), "missing current task baseline")
    bucket = review["dashboard_bucket"]
    distribution = review["distribution"]
    require(
        re.fullmatch(r"aperture-stage-dashboard-[a-z0-9-]+", bucket)
        and re.fullmatch(r"[A-Z0-9]+", distribution),
        "unexpected dashboard target",
    )
    edge = get(region, "cloudfront", "get-distribution", "--id", distribution)[
        "Distribution"
    ]
    require(
        edge["ARN"] == f"arn:aws:cloudfront::{account}:distribution/{distribution}"
        and edge["Status"] == "Deployed"
        and any(
            origin["DomainName"] == f"{bucket}.s3.{region}.amazonaws.com"
            for origin in edge["DistributionConfig"]["Origins"]["Items"]
        )
        and re.fullmatch(r"[a-z0-9]+\.cloudfront\.net", edge["DomainName"]),
        "dashboard distribution mismatch",
    )
    dashboard = directory / "index.html"
    get(
        region,
        "s3api",
        "get-object",
        "--bucket",
        bucket,
        "--key",
        "index.html",
        "--version-id",
        review["dashboard_version"],
        "--expected-bucket-owner",
        account,
        str(dashboard),
    )
    require(
        digest(dashboard.read_bytes()) == release.dashboard,
        "dashboard version checksum mismatch",
    )
    observed = get(
        region,
        "ecs",
        "describe-services",
        "--cluster",
        cluster,
        "--services",
        *SERVICES,
    )
    require(
        not observed["failures"] and len(observed["services"]) == len(SERVICES),
        "missing staging service",
    )
    services = {item["serviceName"]: item for item in observed["services"]}
    for service, revision, image in release.tasks:
        running = services[service]
        require(
            running["clusterArn"] == f"arn:aws:ecs:{region}:{account}:cluster/{cluster}"
            and running["status"] == "ACTIVE"
            and running["taskDefinition"] in (current[service], revision),
            "service changed since rollback review",
        )
        task = get(
            region, "ecs", "describe-task-definition", "--task-definition", revision
        )["taskDefinition"]
        require(
            task["taskDefinitionArn"] == revision
            and task["status"] == "ACTIVE"
            and len(task["containerDefinitions"]) == 1
            and task["containerDefinitions"][0]["name"] == service
            and task["containerDefinitions"][0]["image"] == image,
            "reviewed rollback revision is unavailable or mismatched",
        )

    for service, revision, _ in release.tasks:
        if services[service]["taskDefinition"] != revision:
            get(
                region,
                "ecs",
                "update-service",
                "--cluster",
                cluster,
                "--service",
                service,
                "--task-definition",
                revision,
            )
    get(
        region,
        "ecs",
        "wait",
        "services-stable",
        "--cluster",
        cluster,
        "--services",
        *SERVICES,
        timeout=660,
    )
    stable = get(
        region,
        "ecs",
        "describe-services",
        "--cluster",
        cluster,
        "--services",
        *SERVICES,
    )
    require(
        not stable["failures"]
        and {
            (item["serviceName"], item["taskDefinition"]) for item in stable["services"]
        }
        == {(service, revision) for service, revision, _ in release.tasks}
        and all(
            item["desiredCount"] > 0 and item["runningCount"] == item["desiredCount"]
            for item in stable["services"]
        ),
        "rollback tasks are not stable",
    )
    get(
        region,
        "s3api",
        "put-object",
        "--bucket",
        bucket,
        "--key",
        "index.html",
        "--expected-bucket-owner",
        account,
        "--body",
        str(dashboard),
        "--content-type",
        "text/html",
        "--cache-control",
        "no-cache",
    )
    request(f"https://{edge['DomainName']}", release.dashboard)


def smoke(origin, dashboard_digest, *, model, token):
    import httpx

    with httpx.Client(base_url=origin, timeout=25, trust_env=False) as client:
        page = client.get("/")
        page.raise_for_status()
        require(digest(page.content) == dashboard_digest, "dashboard release mismatch")
        client.get("/api/health/ready").raise_for_status()
        headers = {"Authorization": f"Bearer {token}", "Cache-Control": "no-store"}
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": "Reply with OK."}],
            "max_completion_tokens": 12,
        }
        report_path = "/api/v1/governance/dashboard"
        response = client.post(
            "/api/v1/chat/completions", headers=headers, json=payload
        )
        response.raise_for_status()
        require(response.json()["choices"], "empty JSON completion")
        plain_id = response.headers["x-request-id"]
        with client.stream(
            "POST",
            "/api/v1/chat/completions",
            headers=headers,
            json=payload | {"stream": True},
        ) as stream:
            stream.raise_for_status()
            stream_id = stream.headers["x-request-id"]
            require(
                stream.headers["content-type"].startswith("text/event-stream")
                and any(line == "data: [DONE]" for line in stream.iter_lines()),
                "stream did not finish",
            )
        ids = {plain_id, stream_id}
        require(
            len(ids) == 2 and "unknown" not in ids and "" not in ids,
            "invalid smoke identities",
        )
        for _ in range(30):
            report = client.get(report_path, headers=headers)
            report.raise_for_status()
            settled = {
                row["id"]
                for row in report.json()["requests"]
                if row.get("cost") is not None and row["cost"] != ""
            }
            if ids <= settled:
                return
            time.sleep(2)
        raise ValueError("smoke requests were not settled and reported")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("review", type=Path)
    parser.add_argument("approved_digest")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        review_file = args.review.resolve(strict=True)
        require(
            review_file.parent.stat().st_mode & 0o077 == 0
            and not review_file.is_relative_to(Path.cwd()),
            "use a private operator directory outside the repository",
        )
        require(
            not any(name.startswith("AWS_ENDPOINT_URL") for name in os.environ),
            "remove AWS runtime endpoint overrides",
        )
        raw = review_file.read_bytes()
        require(digest(raw) == args.approved_digest, "rollback approval hash mismatch")
        review = json.loads(raw)
        token = os.environ["APERTURE_STAGING_SMOKE_TOKEN"]
        model = review["smoke_model"]
        with (review_file.parent / "staging-operator.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with tempfile.TemporaryDirectory(dir=review_file.parent) as temp:
                restore(
                    review,
                    Path(temp),
                    lambda origin, checksum: smoke(
                        origin, checksum, model=model, token=token
                    ),
                )
        print(
            "Restored the reviewed staging task revisions and verified dashboard and settlement"
        )
    except Exception:
        parser.exit(
            1,
            "Rollback stopped. Check current ECS and dashboard versions before retrying.\n",
        )


if __name__ == "__main__":
    main()
