"""Validate CycloneDX inventories against the exact packages in each lock."""
import json
import re
import sys
from pathlib import Path

LOCKS = {
    "runtime": Path("requirements.lock"),
    "test": Path("requirements-test.lock"),
    "dashboard": Path("dashboard/package-lock.json"),
}


def packages(lock):
    if lock.suffix == ".json":
        items = json.loads(lock.read_text())["packages"]
        return {(item.get("name") or path.split("node_modules/")[-1], item["version"])
                for path, item in items.items() if path}
    result = set()
    for line in lock.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        pin = line.split(";", 1)[0].strip()
        match = re.fullmatch(r"([\w.-]+)==([^\s*]+)", pin)
        if not match:
            raise ValueError(f"Expected an exact package pin in {lock}")
        result.add(match.groups())
    return result


def verify(lock, components):
    expected = packages(lock)
    actual = {(item["name"], item["version"]) for item in components}
    if not expected or actual != expected:
        raise ValueError(f"{lock} inventory mismatch: {len(expected - actual)} missing, "
                         f"{len(actual - expected)} unexpected")
    return len(actual)


def main(directory):
    from cyclonedx.schema import SchemaVersion
    from cyclonedx.validation.json import JsonStrictValidator

    validator = JsonStrictValidator(SchemaVersion.V1_5)
    for name, lock in LOCKS.items():
        content = (directory / f"{name}.cdx.json").read_text()
        if validator.validate_str(content):
            raise ValueError(f"Invalid CycloneDX 1.5 JSON for {name}")
        count = verify(lock, json.loads(content)["components"])
        print(f"{name}: {count} distinct package versions verified")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
