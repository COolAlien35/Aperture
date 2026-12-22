"""Verify the runtime evidence from the latest successful protected-main run."""

import io
import json
import sys
from contextlib import redirect_stdout
from subprocess import SubprocessError, check_output
from zipfile import BadZipFile, ZipFile

from scripts.check_image import verify
from scripts.check_staging import REPOSITORY, github
from scripts.release_checks import audit, positive
from scripts.staging_contract import digest, require

FILES = (
    "revision",
    "image.id",
    "image.cdx.json",
    "vulnerabilities.json",
    "tested-services.txt",
)
LIMIT = 16 * 1024 * 1024


def runtime_evidence(archive, head):
    def read(image_bundle, name):
        path = f"runtime-image/{name}"
        matches = [item for item in image_bundle.infolist() if item.filename == path]
        require(
            len(matches) == 1 and matches[0].file_size <= LIMIT,
            "invalid runtime evidence entry",
        )
        return image_bundle.read(matches[0])

    with ZipFile(io.BytesIO(archive)) as bundle:
        files = {name: read(bundle, name) for name in FILES}
        expected = "".join(
            f"{digest(data).removeprefix('sha256:')}  {name}\n"
            for name, data in files.items()
        )
        require(
            read(bundle, "SHA256SUMS") == expected.encode(), "runtime checksums changed"
        )
    require(files["revision"] == f"{head}\n".encode(), "runtime revision mismatch")
    image_id = files["image.id"].decode().strip()
    services = [f"{name} {image_id}" for name in ("gateway", "relay", "consumer")]
    require(
        files["tested-services.txt"].decode().splitlines() == services,
        "tested service image mismatch",
    )
    with redirect_stdout(sys.stderr):
        verify(
            image_id,
            json.loads(files["image.cdx.json"]),
            json.loads(files["vulnerabilities.json"]),
        )
    return image_id


def download(artifact_id):
    return check_output(
        [
            "gh",
            "api",
            "--hostname",
            "github.com",
            "--method",
            "GET",
            f"repos/{REPOSITORY}/actions/artifacts/{artifact_id}/zip",
        ],
        timeout=60,
    )


def publication_evidence(head, get=github, fetch=download):
    runs = audit(get)
    require(runs["sha"] == head, "dispatch revision no longer current")
    ci = runs["runs"]["CI"]
    suffix = f"-attempt-{ci['attempt']}" if ci["attempt"] > 1 else ""
    name = f"aperture-integration-{head}{suffix}"
    page = get(f"actions/runs/{ci['id']}/artifacts?per_page=100")
    require(
        len(page["artifacts"]) == page["total_count"], "incomplete artifact inventory"
    )
    matches = [artifact for artifact in page["artifacts"] if artifact["name"] == name]
    require(len(matches) == 1, "expected one current integration artifact")
    artifact = matches[0]
    source = artifact["workflow_run"]
    require(
        artifact["expired"] is False
        and positive(artifact["id"])
        and positive(artifact["size_in_bytes"])
        and artifact["size_in_bytes"] <= LIMIT
        and source["id"] == ci["id"]
        and source["head_sha"] == head
        and source["head_branch"] == "main"
        and positive(source["repository_id"])
        and source["head_repository_id"] == source["repository_id"],
        "wrong or unavailable integration artifact",
    )
    archive = fetch(artifact["id"])
    require(
        len(archive) == artifact["size_in_bytes"]
        and digest(archive) == artifact["digest"],
        "integration artifact bytes changed",
    )
    image = runtime_evidence(archive, head)
    require(audit(get) == runs, "main or verified run attempts changed")
    return {
        **runs,
        "artifact_id": artifact["id"],
        "artifact_digest": artifact["digest"],
        "image_id": image,
    }


if __name__ == "__main__":
    try:
        require(len(sys.argv) == 2, "expected the protected main revision")
        print(json.dumps(publication_evidence(sys.argv[1]), sort_keys=True))
    except (
        OSError,
        SubprocessError,
        KeyError,
        TypeError,
        ValueError,
        BadZipFile,
    ) as error:
        reason = (
            str(error)
            if type(error) is ValueError
            else "cannot verify runtime evidence"
        )
        print(f"BLOCKED {reason}", file=sys.stderr)
        sys.exit(1)
