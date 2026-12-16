"""Fail a CodeQL job on high or critical SARIF results without logging snippets."""
import json
import sys
from pathlib import Path


def blocking_rules(run):
    tool = run["tool"]
    rules = {}
    for component in [tool["driver"], *tool.get("extensions", [])]:
        for rule in component.get("rules", []):
            rules[rule["id"]] = rule
    blocked = set()
    for result in run["results"]:
        rule_id = result["ruleId"]
        rule = rules[rule_id]
        severity = rule.get("properties", {}).get("security-severity")
        level = result.get("level", rule.get("defaultConfiguration", {}).get("level"))
        if (severity is not None and float(severity) >= 7) or level == "error":
            blocked.add(rule_id)
    return blocked


def check(directory):
    runs = [run for path in directory.rglob("*.sarif")
            for run in json.loads(path.read_text())["runs"]]
    if not runs:
        raise ValueError("No CodeQL SARIF runs produced")
    blocked = set().union(*(blocking_rules(run) for run in runs))
    if blocked:
        raise SystemExit("Blocking CodeQL rules: " + ", ".join(sorted(blocked)))
    print(f"Verified {len(runs)} SARIF runs with no blocking findings")


if __name__ == "__main__":
    check(Path(sys.argv[1]))
