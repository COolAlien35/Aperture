"""Offline checks for reviewed release evidence. No cloud or GitHub mutations."""

import re
from datetime import date, datetime
from pathlib import Path

from scripts.staging_contract import require

PHASES = tuple(f"P{i:02}" for i in range(18))


def identities(values):
    require(
        isinstance(values, list)
        and all(isinstance(v, str) and v.strip() == v and v for v in values)
        and len(set(values)) == len(values),
        "invalid or duplicate resource identity",
    )
    return set(values)


def check_retention(retained, today):
    require(isinstance(retained, dict), "invalid retention policy")
    identities(list(retained))
    for policy in retained.values():
        require(
            isinstance(policy, dict)
            and set(policy) == {"owner", "monthly_budget_usd_cents", "review_date"}
            and isinstance(policy["owner"], str)
            and policy["owner"].strip()
            and type(policy["monthly_budget_usd_cents"]) is int
            and policy["monthly_budget_usd_cents"] >= 0
            and date.fromisoformat(policy["review_date"]) > today,
            "invalid retention policy",
        )


def check_disposition(record, observed, target, head, image, today, captured, reviewed):
    """Compare a signed report with independent inventory and retention approvals."""
    require(
        set(record)
        == {
            "sha",
            "image",
            "account",
            "region",
            "index_digest",
            "started_utc",
            "finished_utc",
            "removed",
            "retained",
            "billing_owner",
            "billing_review",
            "posted_cost_usd_cents",
        },
        "invalid disposition fields",
    )
    require(
        record["sha"] == head
        and record["image"] == image
        and record["account"] == target.account
        and record["region"] == target.region
        and record["index_digest"] == observed["index_digest"]
        and re.fullmatch(r"sha256:[0-9a-f]{64}", record["index_digest"]),
        "wrong disposition scope",
    )
    started, finished = [
        datetime.strptime(record[key], "%Y-%m-%dT%H:%M:%SZ")
        for key in ("started_utc", "finished_utc")
    ]
    require(
        datetime.strptime(captured, "%Y-%m-%dT%H:%M:%SZ") <= started <= finished
        and finished.date() <= date.fromisoformat(reviewed) <= today,
        "invalid disposition timeline",
    )
    before = identities(observed["before"])
    after = identities(observed["after"])
    removed = identities(record["removed"])
    retained = record["retained"]
    require(
        before
        and removed == identities(observed["approved_removals"])
        and isinstance(retained, dict)
        and set(retained) == after
        and not removed & after
        and removed | after == before,
        "resource inventory mismatch",
    )
    require(retained == observed["approved_retention"], "unapproved retention")
    check_retention(retained, today)
    check_retention(observed["approved_retention"], today)
    cost = record["posted_cost_usd_cents"]
    require(
        type(cost) is int
        and cost >= 0
        and type(observed["posted_cost_usd_cents"]) is int
        and cost == observed["posted_cost_usd_cents"]
        and isinstance(record["billing_owner"], str)
        and record["billing_owner"].strip()
        and date.fromisoformat(record["billing_review"]) > today,
        "invalid billing evidence",
    )


def tracker_review(text, gates):
    """Report closure checkboxes only. These cannot substitute for signed evidence."""
    rows = re.findall(r"^- \[([ x])\] (?:\*\*Close (P\d\d)\*\*|(G\d+) )", text, re.M)
    status = {phase or gate: mark == "x" for mark, phase, gate in rows}
    require(
        len(rows) == len(status) and set(status) == set(PHASES) | {"P18"} | set(gates),
        "missing or duplicate tracker rows",
    )
    return [key for key in (*PHASES, *gates) if not status[key]]


if __name__ == "__main__":
    from scripts.release_contract import GATES

    pending = tracker_review(
        Path("docs/APERTURE_EXECUTION_TRACKER.md").read_text(), GATES
    )
    print("Open prerequisites:", ", ".join(pending) or "none recorded")
    print("Tracker review only. Independent approvals required.")
    raise SystemExit(int(bool(pending)))
