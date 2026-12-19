import hashlib
import json
from pathlib import Path
import re


def test_dependency_review_matches_runtime_locks():
    text = Path("docs/DEPENDENCIES.md").read_text()
    python, dashboard = text.split("## Dashboard")
    pins = re.findall(
        r"^([\w.-]+)==([^\s;]+)", Path("requirements.lock").read_text(), re.M
    )
    assert re.findall(r"^\| (\S+) \| ([\d.\w+-]+) \|", python, re.M)[1:] == pins
    packages = json.loads(Path("dashboard/package-lock.json").read_text())["packages"]
    expected = [
        (path.removeprefix("node_modules/"), item["version"], item["license"])
        for path, item in packages.items()
        if path and not item.get("dev")
    ]
    assert re.findall(r"^\| (\S+) \| (\S+) \| ([^|]+) \|", dashboard, re.M) == expected
    for name in packages[""]["dependencies"]:
        path = f"notices/{name}.txt"
        assert f"({path})" in dashboard
        assert "Copyright" in (Path("docs") / path).read_text()


def test_archived_demo_receipts():
    root = Path("docs/evidence/p18/fa6c8f6")
    assert {p.name for p in root.iterdir() if p.name != ".DS_Store"} == {
        "browser.txt",
        "sdk.txt",
        "SHA256SUMS",
    }
    assert (root / "SHA256SUMS").read_text() == "".join(
        f"{hashlib.sha256((root / name).read_bytes()).hexdigest()}  {name}\n"
        for name in ("browser.txt", "sdk.txt")
    )
    lines = (root / "browser.txt").read_text().splitlines()
    results = [json.loads(line) for line in lines if line.startswith("{")]
    assert len(results) == 3
    for result in results:
        assert set(result) == {"name", "status", "duration_ms", "errors"}
        assert result["status"] == "passed" and not result["errors"]
    assert (
        "settled and appeared in the tenant dashboard" in (root / "sdk.txt").read_text()
    )
