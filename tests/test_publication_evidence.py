import io
import json
from zipfile import ZipFile

import pytest

from scripts import publication_evidence as publication
from scripts.staging_contract import digest

HEAD = "a" * 40
IMAGE = "sha256:" + "b" * 64


def runtime_zip(*, service_image=IMAGE, corrupt=False):
    inventory = {
        "bomFormat": "CycloneDX",
        "metadata": {
            "component": {
                "properties": [
                    {"name": "aquasecurity:trivy:ImageID", "value": IMAGE},
                ]
            }
        },
        "components": [
            {"name": name, "purl": f"pkg:pypi/{name}"}
            for name in ("fastapi", "uvicorn", "aiokafka", "boto3", "redis")
        ]
        + [{"name": "alpine", "purl": "pkg:apk/alpine"}],
    }
    report = {
        "Metadata": {"ImageID": IMAGE},
        "Results": [{"Class": name} for name in ("os-pkgs", "lang-pkgs")],
    }
    files = {
        "revision": f"{HEAD}\n".encode(),
        "image.id": f"{IMAGE}\n".encode(),
        "image.cdx.json": json.dumps(inventory).encode(),
        "vulnerabilities.json": json.dumps(report).encode(),
        "tested-services.txt": "".join(
            f"{service} {service_image}\n"
            for service in ("gateway", "relay", "consumer")
        ).encode(),
    }
    checksums = "".join(f"{digest(data)[7:]}  {name}\n" for name, data in files.items())
    if corrupt:
        files["image.id"] = b"altered\n"
    stream = io.BytesIO()
    with ZipFile(stream, "w") as bundle:
        for name, data in files.items():
            bundle.writestr(f"runtime-image/{name}", data)
        bundle.writestr("runtime-image/SHA256SUMS", checksums)
    return stream.getvalue()


def test_runtime_evidence_requires_checksums_and_tested_image():
    assert publication.runtime_evidence(runtime_zip(), HEAD) == IMAGE
    with pytest.raises(ValueError, match="checksums"):
        publication.runtime_evidence(runtime_zip(corrupt=True), HEAD)
    with pytest.raises(ValueError, match="service image"):
        publication.runtime_evidence(
            runtime_zip(service_image="sha256:" + "c" * 64), HEAD
        )
    with pytest.raises(ValueError, match="revision"):
        publication.runtime_evidence(runtime_zip(), "c" * 40)


def test_publication_binds_archive_to_current_attempt(monkeypatch):
    archive = runtime_zip()
    result = {"sha": HEAD, "runs": {"CI": {"id": 77, "attempt": 2}}}
    monkeypatch.setattr(publication, "audit", lambda get: result)
    artifact = {
        "id": 42,
        "name": f"aperture-integration-{HEAD}-attempt-2",
        "expired": False,
        "size_in_bytes": len(archive),
        "digest": digest(archive),
        "workflow_run": {
            "id": 77,
            "head_sha": HEAD,
            "head_branch": "main",
            "repository_id": 4,
            "head_repository_id": 4,
        },
    }

    def get(path):
        assert path == "actions/runs/77/artifacts?per_page=100"
        return {"total_count": 1, "artifacts": [artifact]}

    def fetch(artifact_id):
        assert artifact_id == 42
        return archive

    assert publication.publication_evidence(HEAD, get, fetch)["image_id"] == IMAGE
    with pytest.raises(ValueError, match="artifact bytes"):
        publication.publication_evidence(HEAD, get, lambda _: archive[:-1])
    artifact["name"] = f"aperture-integration-{HEAD}"
    with pytest.raises(ValueError, match="current integration artifact"):
        publication.publication_evidence(HEAD, get, fetch)
