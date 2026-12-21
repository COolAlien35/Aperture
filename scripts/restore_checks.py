"""Read-only checks for a quiescent, isolated ledger backup rehearsal."""

from collections import Counter

from scripts.staging_contract import require
from scripts.verify_ledger import audit, read_rows


def verify_table(description, source_arn, backup_arn, target_arn):
    """Check a completed on-demand restore against independently provided ARNs."""
    summary = description["RestoreSummary"]
    require(
        target_arn != source_arn
        and backup_arn.startswith(source_arn + "/backup/")
        and description["TableArn"] == target_arn
        and summary["SourceTableArn"] == source_arn
        and summary["SourceBackupArn"] == backup_arn
        and summary["RestoreInProgress"] is False
        and description["TableStatus"] == "ACTIVE",
        "wrong or incomplete restore",
    )
    attrs = description["AttributeDefinitions"]
    require(
        len(attrs) == 4
        and {a["AttributeName"] for a in attrs if a["AttributeType"] == "S"}
        == {"PK", "SK", "GSI1PK", "GSI1SK"}
        and description["KeySchema"] == keys("")
        and not description.get("LocalSecondaryIndexes"),
        "unexpected ledger schema",
    )
    indexes = description["GlobalSecondaryIndexes"]
    require(
        len(indexes) == 1
        and indexes[0]["IndexName"] == "team_id-index"
        and indexes[0]["IndexStatus"] == "ACTIVE"
        and indexes[0]["KeySchema"] == keys("GSI1")
        and indexes[0]["Projection"]["ProjectionType"] == "ALL",
        "unexpected ledger index",
    )


def keys(prefix):
    return [
        {"AttributeName": prefix + name, "KeyType": kind}
        for name, kind in (("PK", "HASH"), ("SK", "RANGE"))
    ]


def recovery_window(
    journal, recovered, *, fault_ms, ready_ms, audited_ms, rto_ms, rpo_ms
):
    """Compare an ordered durable-write journal with the pre-replay snapshot."""
    require(
        all(
            type(v) is int and v >= 0
            for v in (fault_ms, ready_ms, audited_ms, rto_ms, rpo_ms)
        )
        and fault_ms <= ready_ms <= audited_ms,
        "invalid recovery timeline",
    )
    ids = [i for i, _ in journal]
    stamps = [t for _, t in journal]
    require(
        bool(ids)
        and all(isinstance(i, str) and i for i in ids)
        and len(ids) == len(set(ids))
        and all(type(t) is int and 0 <= t <= fault_ms for t in stamps)
        and stamps == sorted(stamps),
        "invalid durable journal",
    )
    found = set(recovered)
    require(
        len(found) == len(recovered) and found.issubset(ids),
        "unexpected recovered writes",
    )
    missing = [i for i in ids if i not in found]
    count = ids.index(missing[0]) if missing else len(ids)
    gap = fault_ms - stamps[count - 1] if count else None
    return dict(
        last_confirmed=ids[-1],
        frontier=ids[count - 1] if count else None,
        missing=missing,
        noncontiguous=len(found) != count,
        interruption_ms=ready_ms - fault_ms,
        drain_ms=audited_ms - ready_ms,
        through_audit_ms=audited_ms - fault_ms,
        point_gap_ms=gap,
        within_rto=ready_ms - fault_ms <= rto_ms,
        within_rpo=gap is not None and gap <= rpo_ms and len(found) == count,
    )


def verify_drain(table, team, month, limit, dispatches):
    """Reconcile one isolated team and month against the pre-fault journal."""
    require(bool(dispatches), "empty dispatch journal")
    rows = list(read_rows(table, team))
    result = audit(
        rows,
        team,
        month,
        limit,
        expected_attempts=len(dispatches),
        dispatch_journal=dispatches,
    )
    require(
        result["passed"] and result["settled_attempts"] == len(dispatches),
        "restore ledger mismatch",
    )
    records = {row["SK"]: row for row in rows if row["PK"] == "TEAM#" + team}
    require(
        records.get("OUTBOX_CAPACITY", {}).get("outstanding") == 0
        and not any(sk.startswith("OUTBOX_AGE#") for sk in records),
        "outbox not drained",
    )
    committed = Counter()
    for sk, row in records.items():
        if sk.startswith("ATTEMPT#") and row["month"] == month and row.get("track_key"):
            committed[row["key_id"]] += row["cost_nano"]
    for key, expected in committed.items():
        metadata = table.get_item(
            Key={"PK": "KEY#" + key, "SK": "METADATA"}, ConsistentRead=True
        ).get("Item", {})
        require(
            metadata.get("team_id") == team
            and metadata.get("committed_" + month) == expected,
            "restored key balance mismatch",
        )
    return result
