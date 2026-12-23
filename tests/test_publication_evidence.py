import io
import json
from zipfile import ZipFile

import pytest

from scripts import publication_evidence as publication
from scripts import publication_image
from scripts.staging_contract import digest

HEAD = "a" * 40
IMAGE = "sha256:" + "b" * 64


def runtime_zip(*, image=IMAGE, service_image=None, corrupt=False):
    service_image = image if service_image is None else service_image
    inventory = {
        "bomFormat": "CycloneDX",
        "metadata": {
            "component": {
                "properties": [
                    {"name": "aquasecurity:trivy:ImageID", "value": image},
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
        "Metadata": {"ImageID": image},
        "Results": [{"Class": name} for name in ("os-pkgs", "lang-pkgs")],
    }
    files = {
        "revision": f"{HEAD}\n".encode(),
        "image.id": f"{image}\n".encode(),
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


def test_oci_export_binds_tested_config_and_every_layer(tmp_path):
    layout = tmp_path / "layout"
    blobs = layout / "blobs" / "sha256"
    blobs.mkdir(parents=True)

    def descriptor(data, media_type):
        encoded = data if isinstance(data, bytes) else json.dumps(data).encode()
        identity = digest(encoded)
        (blobs / identity[7:]).write_bytes(encoded)
        return {"digest": identity, "size": len(encoded), "mediaType": media_type}

    config = descriptor(
        {
            "os": "linux",
            "architecture": "amd64",
            "config": {"Labels": {"org.opencontainers.image.revision": HEAD}},
        },
        publication_image.CONFIG_TYPE,
    )
    layer = descriptor(b"layer", "application/vnd.oci.image.layer.v1.tar+gzip")
    manifest = descriptor(
        {
            "schemaVersion": 2,
            "mediaType": publication_image.MANIFEST_TYPE,
            "config": config,
            "layers": [layer],
        },
        publication_image.MANIFEST_TYPE,
    )
    manifest["annotations"] = {"org.opencontainers.image.ref.name": "runtime"}
    (layout / "index.json").write_text(
        json.dumps({"schemaVersion": 2, "manifests": [manifest]})
    )
    image = config["digest"]
    with ZipFile(io.BytesIO(runtime_zip(image=image))) as bundle:
        bundle.extractall(tmp_path)
    reports = tmp_path / "runtime-image"
    path = publication_image.candidate(layout, reports, HEAD)
    assert digest(path.read_bytes()) == manifest["digest"]

    with ZipFile(io.BytesIO(runtime_zip())) as bundle:
        bundle.extractall(tmp_path)
    with pytest.raises(ValueError, match="does not match the tested image"):
        publication_image.candidate(layout, reports, HEAD)

    with ZipFile(io.BytesIO(runtime_zip(image=image))) as bundle:
        bundle.extractall(tmp_path)
    (blobs / layer["digest"][7:]).write_bytes(b"other")
    with pytest.raises(ValueError, match="blob digest mismatch"):
        publication_image.candidate(layout, reports, HEAD)
