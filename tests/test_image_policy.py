import pytest

from scripts.check_image import verify


@pytest.fixture
def reports():
    image = "sha256:" + "a" * 64
    packages = ["fastapi", "uvicorn", "aiokafka", "boto3", "redis"]
    inventory = {"bomFormat": "CycloneDX", "components": [
        {"name": name, "purl": "pkg:pypi/" + name} for name in packages
    ] + [{"name": "libc6", "purl": "pkg:deb/debian/libc6"}]}
    report = {"Metadata": {"ImageID": image},
              "Results": [{"Class": "os-pkgs"}, {"Class": "lang-pkgs"}]}
    return image, inventory, report


def test_complete_runtime_reports(reports):
    verify(*reports)


@pytest.mark.parametrize("severity", ["HIGH", "CRITICAL"])
def test_block_even_without_a_fix(reports, severity):
    reports[2]["Results"][0]["Vulnerabilities"] = [
        {"Severity": severity, "PkgName": "fixture", "VulnerabilityID": "sample"}]
    with pytest.raises(SystemExit, match="blocking"):
        verify(*reports)


def test_require_scan_of_same_image(reports):
    reports[2]["Metadata"]["ImageID"] = "sha256:" + "b" * 64
    with pytest.raises(ValueError, match="image ID"):
        verify(*reports)


def test_missing_package_scan(reports):
    reports[2]["Results"].pop()
    with pytest.raises(ValueError, match="Incomplete"):
        verify(*reports)


def test_exclude_test_tooling(reports):
    reports[1]["components"].append({"name": "pytest", "purl": "pkg:pypi/pytest"})
    with pytest.raises(ValueError, match="Test tooling"):
        verify(*reports)
