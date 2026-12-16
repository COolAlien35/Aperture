"""Verify the scanned image identity, expected inventory and vulnerability gate."""

import json
import re
import sys
from pathlib import Path


def verify(image, inventory, report):
    if (
        not re.fullmatch(r"sha256:[0-9a-f]{64}", image)
        or report["Metadata"]["ImageID"] != image
    ):
        raise ValueError("Scan does not match the tested image ID")
    properties = inventory["metadata"]["component"]["properties"]
    if not any(
        p["name"] == "aquasecurity:trivy:ImageID" and p["value"] == image
        for p in properties
    ):
        raise ValueError("Inventory does not match the tested image ID")
    if inventory["bomFormat"] != "CycloneDX":
        raise ValueError("Expected a CycloneDX image inventory")
    components = inventory["components"]
    packages = {
        c["name"].lower()
        for c in components
        if c.get("purl", "").startswith("pkg:pypi/")
    }
    if not {"fastapi", "uvicorn", "aiokafka", "boto3", "redis"} <= packages:
        raise ValueError("Missing service dependencies in image inventory")
    if packages & {
        "moto",
        "pytest",
        "pytest-asyncio",
        "ruff",
        "mypy",
        "pip",
        "setuptools",
        "wheel",
    }:
        raise ValueError("Test or build tooling found in runtime")
    if not any(c.get("purl", "").startswith("pkg:apk/") for c in components):
        raise ValueError("Missing Alpine inventory")
    results = report["Results"]
    if not {"os-pkgs", "lang-pkgs"} <= {r["Class"] for r in results}:
        raise ValueError("Incomplete operating system or language package scan")
    blocked = set()
    for result in results:
        for finding in result.get("Vulnerabilities", []):
            if finding["Severity"] in {"HIGH", "CRITICAL"}:
                blocked.add(
                    (
                        finding["PkgName"],
                        finding["VulnerabilityID"],
                        finding["Severity"],
                    )
                )
    print(f"Checked {len(components)} components and {len(results)} scan targets")
    for package, advisory, severity in sorted(blocked):
        print(severity, package, advisory)
    if blocked:
        raise SystemExit(f"{len(blocked)} blocking image findings")


if __name__ == "__main__":
    directory = Path(sys.argv[1])
    verify(
        (directory / "image.id").read_text().strip(),
        json.loads((directory / "image.cdx.json").read_text()),
        json.loads((directory / "vulnerabilities.json").read_text()),
    )
