"""Evaluate Trivy config reports. Only branch CI may compare against known debt."""

import argparse
import hashlib
import json
from pathlib import Path

ROOTS = ("bootstrap", "terraform")


def findings(report):
    checks = [
        item
        for result in report["Results"]
        if result["Type"] == "terraform"
        for item in result.get("Misconfigurations", [])
    ]
    if not checks:
        raise ValueError("No Terraform checks evaluated")
    for item in checks:
        if item["Status"] == "PASS":
            continue
        if item["Status"] != "FAIL" or item["Severity"] not in {
            "LOW",
            "MEDIUM",
            "HIGH",
            "CRITICAL",
        }:
            raise ValueError("Unexpected Trivy result")
        yield item["Severity"], item["ID"], item["CauseMetadata"]["Resource"]


def check(root, report, baseline):
    blocked = False
    known = {
        (severity, code, resource): (source, checksum)
        for severity, code, resource, source, checksum in baseline
    }
    for severity, code, resource in findings(report):
        print(root, severity, code, resource)
        if severity in {"HIGH", "CRITICAL"}:
            previous = known.pop((severity, code, resource), None)
            if previous:
                source, checksum = previous
                data = (Path("infra") / root / source).read_bytes()
                if hashlib.sha256(data).hexdigest() == checksum:
                    print("Known deployment blocker", code, resource)
                    continue
            blocked = True
    if known:
        print("Review stale baseline entries", sorted(known))
    return not blocked and not known


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("reports", type=Path)
    parser.add_argument("--branch-baseline", type=Path)
    args = parser.parse_args()
    baseline = (
        json.loads(args.branch_baseline.read_text()) if args.branch_baseline else {}
    )
    outcomes = [
        check(
            root,
            json.loads((args.reports / f"{root}.json").read_text()),
            baseline.get(root, []),
        )
        for root in ROOTS
    ]
    return int(not all(outcomes))


if __name__ == "__main__":
    raise SystemExit(main())
