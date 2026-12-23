"""Resolve and verify a published staging image without modifying AWS."""

import argparse
import io
import json
import re
import subprocess
from pathlib import Path
from zipfile import ZipFile

from scripts.check_image import verify
from scripts.check_staging import REPOSITORY, github
from scripts.publication_evidence import FILES, download
from scripts.publication_image import CONFIG_TYPE, MANIFEST_TYPE, SHA256
from scripts.release_checks import audit, positive, successful
from scripts.staging_contract import digest, require
from scripts.staging_operations import trust

WORKFLOW = ".github/workflows/staging-publish.yml"
PREDICATE_PROVENANCE = "https://slsa.dev/provenance/v1"
PREDICATE_SBOM = "https://cyclonedx.org/bom"
LIMIT = 32 * 1024 * 1024
ENTRIES = set(FILES) | {
    "SHA256SUMS",
    "manifest.json",
    "config.json",
    "cleanup.log",
    "main-checks.json",
    "published-digest",
    "provenance.sigstore.json",
    "sbom.sigstore.json",
}


def publication_run(head, get=github):
    prefix = "actions/workflows/staging-publish.yml"
    workflow = get(prefix)
    require(
        workflow["path"] == WORKFLOW
        and workflow["state"] == "active"
        and positive(workflow["id"]),
        "wrong publisher workflow",
    )
    runs = get(
        f"{prefix}/runs?branch=main&event=workflow_dispatch&head_sha={head}&per_page=1"
    )["workflow_runs"]
    require(len(runs) == 1, "publication missing for current main")
    run = runs[0]
    run_id, attempt = run["id"], run["run_attempt"]
    require(
        positive(run_id)
        and positive(attempt)
        and run["status"] == "completed"
        and run["conclusion"] == "success"
        and run["path"] == WORKFLOW
        and run["workflow_id"] == workflow["id"]
        and run["repository"]["full_name"]
        == run["head_repository"]["full_name"]
        == REPOSITORY
        and run["head_sha"] == head
        and run["head_branch"] == "main"
        and run["event"] == "workflow_dispatch",
        "untrusted or unfinished publication",
    )
    page = get(f"actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100")
    jobs = page["jobs"]
    require(
        page["total_count"] == len(jobs) == 1
        and all(
            job["run_id"] == run_id
            and job["run_attempt"] == attempt
            and job["head_sha"] == head
            for job in jobs
        ),
        "unexpected publisher jobs",
    )
    successful(jobs, {"publish"})
    successful(
        jobs[0]["steps"],
        {
            "Independently verify signed evidence",
            "Publish and verify the immutable ECR image",
            "Save sanitized publication evidence",
        },
    )
    return run_id, attempt


def publication_files(head, run_id, attempt, get=github, fetch=download):
    page = get(f"actions/runs/{run_id}/artifacts?per_page=100")
    require(
        page["total_count"] == len(page["artifacts"]),
        "incomplete publication artifacts",
    )
    matches = [
        asset
        for asset in page["artifacts"]
        if asset["name"] == f"staging-runtime-{head}-{attempt}"
    ]
    require(len(matches) == 1, "missing publication artifact")
    asset = matches[0]
    source = asset["workflow_run"]
    require(
        asset["expired"] is False
        and positive(asset["id"])
        and positive(asset["size_in_bytes"])
        and asset["size_in_bytes"] <= LIMIT
        and source["id"] == run_id
        and source["head_sha"] == head
        and source["head_branch"] == "main"
        and positive(source["repository_id"])
        and source["head_repository_id"] == source["repository_id"],
        "unexpected publication artifact origin",
    )
    archive = fetch(asset["id"])
    require(
        len(archive) == asset["size_in_bytes"] and digest(archive) == asset["digest"],
        "publication archive changed",
    )
    with ZipFile(io.BytesIO(archive)) as bundle:
        entries = bundle.infolist()
        require(
            {entry.filename for entry in entries} == ENTRIES
            and len(entries) == len(ENTRIES)
            and sum(entry.file_size for entry in entries) <= LIMIT,
            "unexpected publication archive entries",
        )
        return {entry.filename: bundle.read(entry) for entry in entries}


def check_files(files, head, expected_runs):
    require(files["revision"] == f"{head}\n".encode(), "wrong publication revision")
    image_id = files["image.id"].decode().strip()
    require(
        SHA256.fullmatch(image_id)
        and files["tested-services.txt"].decode().splitlines()
        == [f"{name} {image_id}" for name in ("gateway", "relay", "consumer")],
        "published config was not integration tested",
    )
    checksums = sorted(files["SHA256SUMS"].decode().splitlines())
    require(
        checksums == sorted(f"{digest(files[name])[7:]}  {name}" for name in FILES),
        "publication evidence checksum mismatch",
    )
    checks = json.loads(files["main-checks.json"])
    require(
        checks["sha"] == head and checks["runs"] == expected_runs,
        "superseded main checks",
    )
    require(
        files["cleanup.log"] == b"Project containers, networks and volumes removed\n",
        "missing integration cleanup receipt",
    )
    manifest = json.loads(files["manifest.json"])
    config = manifest["config"]
    require(
        manifest["schemaVersion"] == 2
        and manifest["mediaType"] == MANIFEST_TYPE
        and manifest["layers"]
        and config["mediaType"] == CONFIG_TYPE
        and config["digest"] == digest(files["config.json"]) == image_id
        and config["size"] == len(files["config.json"]),
        "published manifest or config mismatch",
    )
    metadata = json.loads(files["config.json"])
    require(
        metadata["os"] == "linux"
        and metadata["architecture"] == "amd64"
        and metadata["config"]["Labels"]["org.opencontainers.image.revision"] == head,
        "wrong published platform or source",
    )
    registry_digest = digest(files["manifest.json"])
    require(
        files["published-digest"] == f"{registry_digest}\n".encode(),
        "published digest differs from the signed manifest",
    )
    verify(
        image_id,
        json.loads(files["image.cdx.json"]),
        json.loads(files["vulnerabilities.json"]),
    )
    return registry_digest


def verify_attestations(directory, head):
    for name, bundle, predicate in (
        ("manifest.json", "provenance.sigstore.json", PREDICATE_PROVENANCE),
        ("main-checks.json", "provenance.sigstore.json", PREDICATE_PROVENANCE),
        ("SHA256SUMS", "provenance.sigstore.json", PREDICATE_PROVENANCE),
        ("manifest.json", "sbom.sigstore.json", PREDICATE_SBOM),
    ):
        output = subprocess.check_output(
            [
                "gh",
                "attestation",
                "verify",
                str(directory / name),
                "--bundle",
                str(directory / bundle),
                "--predicate-type",
                predicate,
                "--repo",
                REPOSITORY,
                "--deny-self-hosted-runners",
                "--signer-workflow",
                f"{REPOSITORY}/{WORKFLOW}",
                "--signer-digest",
                head,
                "--source-digest",
                head,
                "--source-ref",
                "refs/heads/main",
                "--format",
                "json",
            ],
            timeout=60,
        )
        verified = json.loads(output)
        require(verified, "no verified publication signatures")
        if predicate == PREDICATE_SBOM:
            sbom = json.loads((directory / "image.cdx.json").read_bytes())
            require(
                any(
                    row["verificationResult"]["statement"]["predicate"] == sbom
                    for row in verified
                ),
                "signed SBOM differs from scanned inventory",
            )


def resolve(head, directory, get=github, fetch=download):
    require(re.fullmatch(r"[a-f0-9]{40}", head), "invalid source revision")
    checks = audit(get)
    require(checks["sha"] == head, "deployment revision is stale")
    run = publication_run(head, get)
    files = publication_files(head, *run, get=get, fetch=fetch)
    image = check_files(files, head, checks["runs"])
    directory.mkdir(mode=0o700)
    for name, data in files.items():
        (directory / name).write_bytes(data)
    verify_attestations(directory, head)
    require(
        publication_run(head, get) == run and audit(get) == checks,
        "main or publication changed during verification",
    )
    (directory / "verified-digest").write_text(f"{image}\n")


def aws(*args):
    return json.loads(
        subprocess.check_output(["aws", *args, "--output", "json"], timeout=30)
    )


def check_registry(head, directory, account, region, role, run_id, get=aws):
    require(re.fullmatch(r"[a-f0-9]{40}", head), "invalid source revision")
    require(re.fullmatch(r"[0-9]{12}", account), "invalid AWS account")
    require(re.fullmatch(r"[a-z]{2}-[a-z]+-[0-9]+", region), "invalid AWS region")
    require(re.fullmatch(r"[0-9]+", run_id), "invalid GitHub run")
    role_match = re.fullmatch(
        rf"arn:aws:iam::{account}:role/(aperture-staging-deploy-[a-z0-9-]{{1,40}})",
        role,
    )
    require(role_match, "unexpected deployment role")
    name = role_match[1]
    caller = get("sts", "get-caller-identity", "--region", region)
    require(
        caller["Account"] == account
        and caller["Arn"]
        == f"arn:aws:sts::{account}:assumed-role/{name}/aperture-deployment-check-{run_id}",
        "wrong AWS caller",
    )
    identity = get("iam", "get-role", "--role-name", name, "--region", region)["Role"]
    require(
        identity["Arn"] == role
        and identity["AssumeRolePolicyDocument"] == trust(account, "deploy"),
        "unexpected deployment trust",
    )
    return verify_registry_manifest(head, directory, account, region, get)


def verify_registry_manifest(head, directory, account, region, get=aws):
    manifest = (directory / "manifest.json").read_bytes()
    image = (directory / "verified-digest").read_text().strip()
    require(
        SHA256.fullmatch(image) and image == digest(manifest),
        "candidate digest changed",
    )
    repository = "aperture/runtime"
    response = get(
        "ecr",
        "batch-get-image",
        "--region",
        region,
        "--registry-id",
        account,
        "--repository-name",
        repository,
        "--image-ids",
        f"imageTag={head}",
        "--accepted-media-types",
        MANIFEST_TYPE,
    )
    require(
        not response["failures"] and len(response["images"]) == 1,
        "image tag missing from staging ECR",
    )
    observed = response["images"][0]
    require(
        observed["registryId"] == account
        and observed["repositoryName"] == repository
        and observed["imageId"] == {"imageDigest": image, "imageTag": head}
        and observed["imageManifestMediaType"] == MANIFEST_TYPE
        and observed["imageManifest"].encode() == manifest,
        "ECR image differs from verified publication",
    )
    return f"{account}.dkr.ecr.{region}.amazonaws.com/{repository}@{image}"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision")
    parser.add_argument("directory", type=Path)
    parser.add_argument(
        "--registry", nargs=4, metavar=("ACCOUNT", "REGION", "ROLE", "RUN_ID")
    )
    args = parser.parse_args()
    if args.registry:
        check_registry(args.revision, args.directory, *args.registry)
        print("Staging ECR commit tag matches the signed manifest")
    else:
        resolve(args.revision, args.directory)
