"""Bind a single-platform OCI image to the runtime integration receipts."""

import argparse
import hashlib
import json
import re
from pathlib import Path

from scripts.check_image import verify
from scripts.staging_contract import require

SHA256 = re.compile(r"sha256:[a-f0-9]{64}")
MANIFEST_TYPE = "application/vnd.oci.image.manifest.v1+json"
CONFIG_TYPE = "application/vnd.oci.image.config.v1+json"


def checked_blob(layout, descriptor):
    digest = descriptor["digest"]
    require(SHA256.fullmatch(digest), "invalid OCI digest")
    path = layout / "blobs" / "sha256" / digest.removeprefix("sha256:")
    require(
        type(descriptor["size"]) is int and path.stat().st_size == descriptor["size"],
        "OCI blob size mismatch",
    )
    with path.open("rb") as blob:
        actual = hashlib.file_digest(blob, "sha256").hexdigest()
    require(digest == f"sha256:{actual}", "OCI blob digest mismatch")
    return path


def candidate(layout, reports, head):
    require(re.fullmatch(r"[a-f0-9]{40}", head), "invalid source revision")
    require((reports / "revision").read_text() == f"{head}\n", "wrong tested revision")
    image = (reports / "image.id").read_text().strip()
    require(SHA256.fullmatch(image), "invalid tested image ID")
    require(
        (reports / "tested-services.txt").read_text().splitlines()
        == [f"{name} {image}" for name in ("gateway", "relay", "consumer")],
        "wrong integration image",
    )
    verify(
        image,
        json.loads((reports / "image.cdx.json").read_bytes()),
        json.loads((reports / "vulnerabilities.json").read_bytes()),
    )

    index = json.loads((layout / "index.json").read_bytes())
    require(index["schemaVersion"] == 2, "unsupported OCI index")
    manifests = index["manifests"]
    require(len(manifests) == 1, "expected a single OCI manifest")
    descriptor = manifests[0]
    require(
        descriptor["mediaType"] == MANIFEST_TYPE
        and descriptor["annotations"]["org.opencontainers.image.ref.name"] == "runtime",
        "unexpected OCI export",
    )
    manifest_path = checked_blob(layout, descriptor)
    manifest = json.loads(manifest_path.read_bytes())
    config = manifest["config"]
    require(
        manifest["schemaVersion"] == 2
        and manifest["mediaType"] == MANIFEST_TYPE
        and config["mediaType"] == CONFIG_TYPE
        and config["digest"] == image,
        "OCI config does not match the tested image",
    )
    metadata = json.loads(checked_blob(layout, config).read_bytes())
    require(
        metadata["os"] == "linux"
        and metadata["architecture"] == "amd64"
        and metadata["config"]["Labels"]["org.opencontainers.image.revision"] == head,
        "wrong OCI platform or source",
    )
    require(manifest["layers"], "OCI image is missing layers")
    for layer in manifest["layers"]:
        checked_blob(layout, layer)
    return manifest_path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("layout", type=Path)
    parser.add_argument("reports", type=Path)
    parser.add_argument("revision")
    parser.add_argument("manifest", type=Path)
    args = parser.parse_args()
    args.manifest.write_bytes(
        candidate(args.layout, args.reports, args.revision).read_bytes()
    )
