import io
import json
from zipfile import ZipFile

import pytest

from scripts.deployment_candidate import check_files, check_registry
from scripts.publication_image import CONFIG_TYPE, MANIFEST_TYPE
from scripts.staging_contract import digest
from scripts.staging_operations import trust
from tests.test_publication_evidence import HEAD, runtime_zip


@pytest.fixture
def evidence():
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
            "mediaType": MANIFEST_TYPE,
            "config": {
                "digest": digest(config),
                "size": len(config),
                "mediaType": CONFIG_TYPE,
            },
            "layers": [{"digest": "sha256:" + "b" * 64}],
        }
    ).encode()
    runs = {"CI": {"id": 5, "attempt": 2}, "Security": {"id": 6, "attempt": 1}}
    with ZipFile(io.BytesIO(runtime_zip(image=digest(config)))) as archive:
        files = {name.split("/")[-1]: archive.read(name) for name in archive.namelist()}
    files.update(
        {
            "manifest.json": manifest,
            "config.json": config,
            "published-digest": f"{digest(manifest)}\n".encode(),
            "main-checks.json": json.dumps({"sha": HEAD, "runs": runs}).encode(),
            "cleanup.log": b"Project containers, networks and volumes removed\n",
        }
    )
    return files, runs


def test_published_candidate_binds_manifest_test_results_and_current_main(evidence):
    files, runs = evidence
    assert check_files(files, HEAD, runs) == digest(files["manifest.json"])
    with pytest.raises(ValueError, match="superseded"):
        check_files(files, HEAD, runs | {"CI": {"id": 5, "attempt": 3}})
    with pytest.raises(ValueError, match="manifest or config"):
        check_files(files | {"config.json": files["config.json"] + b" "}, HEAD, runs)
    with pytest.raises(ValueError, match="checksum mismatch"):
        check_files(files | {"image.cdx.json": b"{}"}, HEAD, runs)
    with pytest.raises(ValueError, match="published digest"):
        check_files(files | {"published-digest": b"sha256:wrong\n"}, HEAD, runs)


def test_registry_requires_exact_account_tag_and_manifest(evidence, tmp_path):
    files, _ = evidence
    manifest = files["manifest.json"]
    (tmp_path / "manifest.json").write_bytes(manifest)
    (tmp_path / "verified-digest").write_bytes(files["published-digest"])
    image = digest(manifest)
    account, region, run = "123456789012", "ap-south-1", "42"
    name = "aperture-staging-deploy-test"
    role = f"arn:aws:iam::{account}:role/{name}"
    entry = {
        "registryId": account,
        "repositoryName": "aperture/runtime",
        "imageId": {"imageTag": HEAD, "imageDigest": image},
        "imageManifestMediaType": MANIFEST_TYPE,
        "imageManifest": manifest.decode(),
    }
    replies = {
        "sts": {
            "Account": account,
            "Arn": f"arn:aws:sts::{account}:assumed-role/{name}/aperture-deployment-check-{run}",
        },
        "iam": {
            "Role": {"Arn": role, "AssumeRolePolicyDocument": trust(account, "deploy")}
        },
        "ecr": {"failures": [], "images": [entry]},
    }

    def lookup(service, *args):
        if service == "ecr":
            assert f"imageTag={HEAD}" in args
            assert account in args and region in args and "aperture/runtime" in args
        return replies[service]

    assert check_registry(HEAD, tmp_path, account, region, role, run, lookup).endswith(
        f"@{image}"
    )
    entry["imageManifest"] += " "
    with pytest.raises(ValueError, match="differs"):
        check_registry(HEAD, tmp_path, account, region, role, run, lookup)
    replies["sts"]["Account"] = "000000000000"
    with pytest.raises(ValueError, match="wrong AWS caller"):
        check_registry(HEAD, tmp_path, account, region, role, run, lookup)


def test_first_workload_plan_rejects_other_images_and_infrastructure_changes():
    from scripts.check_workload_plan import CREATES, TASKS, WORKLOADS, check_workloads

    image_digest = "sha256:" + "a" * 64
    image = (
        f"123456789012.dkr.ecr.ap-south-1.amazonaws.com/aperture/runtime@{image_digest}"
    )
    after = {
        address: {
            "family": f"aperture-staging-{name}",
            "container_definitions": json.dumps([{"name": name, "image": image}]),
        }
        for address, name in TASKS.items()
    }
    after.update(
        {
            address: {
                "name": name,
                "launch_type": "FARGATE",
                "network_configuration": [{"assign_public_ip": False}],
                "deployment_circuit_breaker": [{"enable": True, "rollback": True}],
                "desired_count": 2 if name == "gateway" else 1,
            }
            for address, name in WORKLOADS.items()
        }
    )
    document = {
        "terraform_version": "1.13.5",
        "applyable": True,
        "complete": True,
        "errored": False,
        "variables": {
            "staging": {
                "value": {"account_id": "123456789012", "region": "ap-south-1"}
            },
            "runtime": {"value": {"digest": image_digest}},
        },
        "resource_changes": [
            {
                "address": address,
                "mode": "managed",
                "change": {"actions": ["create"], "after": after.get(address, {})},
            }
            for address in sorted(CREATES)
        ],
    }
    check_workloads(document, image)
    first = document["resource_changes"][0]["change"]
    first["actions"] = ["delete", "create"]
    with pytest.raises(ValueError, match="unexpected change"):
        check_workloads(document, image)
    first["actions"] = ["create"]
    document["resource_changes"].append(
        {
            "address": "aws_msk_cluster.broker",
            "mode": "managed",
            "change": {"actions": ["update"]},
        }
    )
    with pytest.raises(ValueError, match="unexpected change"):
        check_workloads(document, image)
    document["resource_changes"].pop()
    after['aws_ecs_task_definition.service["gateway"]']["container_definitions"] = (
        json.dumps([{"name": "gateway", "image": "other-image:latest"}])
    )
    with pytest.raises(ValueError, match="does not pin"):
        check_workloads(document, image)
