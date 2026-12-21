"""Read-only tracker and evidence review. Never authorizes a release."""

import argparse
import json
from pathlib import Path
import re
import subprocess

from scripts.disposition import PHASES, tracker_review
from scripts.evidence_inventory import inventory
from scripts.release_contract import GATES
from scripts.staging_contract import require

BRANCHES = ("main", "team-a-integration", "team_b_integration", "team-c-integration")


def branch_review():
    """Compare the current checkout with already fetched remote references."""

    def git(*args):
        return subprocess.check_output(["git", *args], text=True).strip()

    head = git("rev-parse", "HEAD")
    rows = {}
    for name in BRANCHES:
        tip = git("rev-parse", "--verify", f"refs/remotes/origin/{name}^{{commit}}")
        outside, ahead = git(
            "rev-list", "--left-right", "--count", f"{tip}...{head}"
        ).split()
        rows[name] = dict(tip=tip, branch_only=int(outside), checkout_only=int(ahead))
    return dict(head=head, branches=rows)


def review(tracker, page, license_text, archives):
    pending = tracker_review(tracker, GATES)
    phases = [p for p in PHASES if p in pending]
    gates = [g for g in GATES if g in pending]
    rows = re.findall(r"^\| (G\d+) [^|]+\| ([^|]+)\| ([^|]+)\|$", page, re.M)
    require(
        len(rows) == len(GATES)
        and {g for g, _, _ in rows} == set(GATES)
        and all(e.strip() and followup.strip() for _, e, followup in rows),
        "incomplete or duplicate gate review",
    )
    tasks = {}
    for phase in (*PHASES, "P18"):
        entries = re.findall(rf"^ *- \[ \] ({phase}\.\d[^\n]*)", tracker, re.M)
        if entries:
            require(
                phase == "P18" or phase in phases,
                f"{phase} marked closed with unfinished work",
            )
            tasks[phase] = entries
    require(
        "- [x] **Close P18**" not in tracker or not (pending or tasks),
        "P18 marked closed with unfinished work",
    )
    revisions = {row.split()[0].split("/")[0] for row in archives}
    require(
        revisions and all(f"(evidence/p16/{rev}/)" in page for rev in revisions),
        "unlisted historical evidence",
    )
    return dict(
        scope="repository review only",
        open_phases=phases,
        open_gates=gates,
        open_tasks=tasks,
        license_text_present=bool(license_text.strip()),
        historical_archives=len(archives),
        accounting_archives=sum(row.endswith("accounting") for row in archives),
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--branches", action="store_true", help="include fetched origin branch tips"
    )
    options = parser.parse_args(argv)
    result = review(
        Path("docs/APERTURE_EXECUTION_TRACKER.md").read_text(),
        Path("docs/RELEASE_EVIDENCE.md").read_text(),
        Path("LICENSE").read_text(),
        inventory(),
    )
    if options.branches:
        result.update(branch_review())
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return int(
        bool(
            result["open_phases"]
            or result["open_gates"]
            or result["open_tasks"]
            or not result["license_text_present"]
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
