import json
from collections import Counter
from decimal import Decimal

import pytest

from benchmarks.accounting import reconcile
from benchmarks.snapshot import project, scan


@pytest.fixture
def raw():
    team = "fixture"
    pk = "TEAM#fixture"
    key = "private-key"
    month = "2026-12"
    charge = dict(
        input_tokens=10,
        output_tokens=3,
        cost_nano=41,
        provider="mock",
        model="fixture-model",
    )
    linkage = dict(request_id="private-request", key_id=key)
    event = dict(
        team_id=team,
        attempt_id="private-attempt",
        event_id="private-attempt#settled",
        **linkage,
    )
    rows = [
        dict(
            PK=pk,
            SK="BUDGET#" + month,
            available_nano=229,
            reserved_nano=0,
            settled_nano=41,
        ),
        dict(
            PK=pk,
            SK="ATTEMPT#private-attempt",
            attempt="private-attempt",
            team=team,
            month=month,
            state="settled",
            held_nano=270,
            dispatch_intent_at="time",
            **linkage,
            **charge,
        ),
        dict(
            PK=pk,
            SK="OUTBOX#private-attempt",
            month=month,
            state="sent",
            deliveries=1,
            **event,
            **charge,
        ),
        dict(PK=pk, SK="OUTBOX_CAPACITY", outstanding=0),
        dict(PK=pk, SK="PROCESSED#private-attempt"),
        dict(
            PK=pk,
            SK="SPEND#" + month,
            total_requests=1,
            total_tokens=13,
            total_spend_usd=Decimal("0.000000041"),
        ),
        dict(
            PK="KEY#" + key, SK="METADATA", team_id=team, **{"committed_" + month: 41}
        ),
        dict(
            PK="KEY#" + key,
            SK="USAGE#time",
            reservation_month=month,
            pricing_status="priced",
            prompt_tokens=10,
            completion_tokens=3,
            actual_cost_usd=Decimal("0.000000041"),
            **event,
        ),
    ]
    return rows, [dict(attempt_id="private-attempt", **charge)]


def check(data):
    return reconcile(data, {"fixture": (1, 270)}, Counter(), 0)


def test_private_fields_and_reconciliation(raw):
    raw[0][1]["prompt"] = "private-text"
    data = project(*raw)
    assert "private-" not in json.dumps(data)
    assert check(data)["settled_nano"] == 41


@pytest.mark.parametrize(
    "section",
    [
        "attempts",
        "markers",
        "usage",
        "dispatches",
        "outbox",
        "capacity",
        "keys",
        "spend",
        "budgets",
    ],
)
def test_missing_and_duplicate_records(raw, section):
    data = project(*raw)
    data[section] *= 2
    with pytest.raises(ValueError):
        check(data)
    data[section].clear()
    with pytest.raises(ValueError):
        check(data)


@pytest.mark.parametrize(
    "section,index",
    [
        ("outbox", -1),
        ("capacity", 1),
        ("usage", -1),
        ("keys", -1),
        ("budgets", 2),
        ("dispatches", -1),
        ("attempts", 5),
        ("spend", 3),
        ("spend", 5),
        ("markers", 1),
    ],
)
def test_tampering(raw, section, index):
    data = project(*raw)
    data[section][0][index] = 0 if section == "outbox" else 999
    with pytest.raises(ValueError):
        check(data)


@pytest.mark.parametrize(
    "change",
    [
        dict(state="pending"),
        dict(GSI1PK="old"),
        dict(lease_token="lease"),
        dict(event_id="wrong"),
    ],
)
def test_reject_incomplete_delivery(raw, change):
    raw[0][2].update(change)
    with pytest.raises(ValueError):
        project(*raw)


def test_scan_requires_all_pages():
    class Table:
        def scan(self, **kwargs):
            assert kwargs["ConsistentRead"]
            if "ExclusiveStartKey" not in kwargs:
                return {"Items": [], "LastEvaluatedKey": {"PK": "second"}}
            assert kwargs["ExclusiveStartKey"] == {"PK": "second"}
            return {"Items": ["done"]}

    assert list(scan(Table())) == ["done"]


@pytest.mark.parametrize("name", ["a129ecf", "e86c53f"])
def test_older_archives_only_prove_reports(name):
    from pathlib import Path
    from benchmarks.archive import EARLY, EXPANDED, validate

    root = Path("docs/evidence/p16") / name
    assert (
        validate(root, "matrix", EARLY if name == "a129ecf" else EXPANDED)["scope"]
        == "reports only"
    )


@pytest.mark.parametrize(
    "problem", ["missing", "extra", "changed", "duplicate", "unsafe", "link"]
)
def test_checksum_inventory(tmp_path, problem):
    import hashlib
    from benchmarks.archive import checksums

    artifact = tmp_path / "samples.jsonl"
    artifact.write_bytes(b"original")
    manifest = tmp_path / "SHA256SUMS"
    line = hashlib.sha256(artifact.read_bytes()).hexdigest() + "  samples.jsonl\n"
    manifest.write_text(line)
    checksums(tmp_path, {artifact.name})
    if problem == "missing":
        artifact.unlink()
    elif problem == "extra":
        (tmp_path / "extra").write_text("unexpected")
    elif problem == "changed":
        artifact.write_bytes(b"changed")
    elif problem == "duplicate":
        manifest.write_text(line * 2)
    elif problem == "unsafe":
        manifest.write_text(line.replace("samples.jsonl", "../samples.jsonl"))
    else:
        artifact.unlink()
        artifact.symlink_to(manifest)
    with pytest.raises(ValueError):
        checksums(tmp_path, {artifact.name})
