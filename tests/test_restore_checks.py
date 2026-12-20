import pytest

from scripts.restore_checks import recovery_window, verify_table, keys

SOURCE = "arn:aws:dynamodb:us-east-1:123456789012:table/ledger"
BACKUP = SOURCE + "/backup/fixture"
TARGET = SOURCE + "-restored"


@pytest.mark.parametrize(
    "problem",
    [
        "source",
        "backup",
        "target",
        "same",
        "busy",
        "index",
        "keys",
        "type",
        "projection",
    ],
)
def test_invalid_restore(problem):
    summary = dict(
        SourceTableArn=SOURCE, SourceBackupArn=BACKUP, RestoreInProgress=False
    )
    index = dict(
        IndexName="team_id-index",
        IndexStatus="ACTIVE",
        KeySchema=keys("GSI1"),
        Projection=dict(ProjectionType="ALL"),
    )
    attrs = [
        dict(AttributeName=name, AttributeType="S")
        for name in ("PK", "SK", "GSI1PK", "GSI1SK")
    ]
    table = dict(
        TableArn=TARGET,
        RestoreSummary=summary,
        TableStatus="ACTIVE",
        KeySchema=keys(""),
        AttributeDefinitions=attrs,
        GlobalSecondaryIndexes=[index],
    )
    verify_table(table, SOURCE, BACKUP, TARGET)
    if problem == "source":
        summary["SourceTableArn"] = TARGET
    elif problem == "backup":
        summary["SourceBackupArn"] = BACKUP + "-old"
    elif problem == "target":
        table["TableArn"] = TARGET + "-other"
    elif problem == "same":
        table["TableArn"] = SOURCE
    elif problem == "busy":
        summary["RestoreInProgress"] = True
    elif problem == "index":
        index["IndexStatus"] = "CREATING"
    elif problem == "keys":
        table["KeySchema"] = keys("wrong")
    elif problem == "type":
        attrs[0]["AttributeType"] = "N"
    elif problem == "projection":
        index["Projection"]["ProjectionType"] = "KEYS_ONLY"
    with pytest.raises(ValueError):
        verify_table(table, SOURCE, BACKUP, SOURCE if problem == "same" else TARGET)


def window(ids, **changes):
    args = dict(
        journal=[("a", 10), ("b", 20), ("c", 30)],
        fault_ms=35,
        ready_ms=45,
        audited_ms=65,
        rto_ms=10,
        rpo_ms=5,
    )
    return recovery_window(recovered=ids, **(args | changes))


def test_recovery_boundaries():
    result = window(["b", "a", "c"])
    assert result["within_rto"] and result["within_rpo"]
    assert (
        result["interruption_ms"],
        result["drain_ms"],
        result["through_audit_ms"],
    ) == (10, 20, 30)
    assert not window(["a", "b", "c"], rto_ms=9)["within_rto"]
    gap = window(["c", "a"], rpo_ms=100)
    assert gap["noncontiguous"] and gap["frontier"] == "a"
    assert gap["missing"] == ["b"] and not gap["within_rpo"]
    assert window([])["point_gap_ms"] is None and not window([])["within_rpo"]


@pytest.mark.parametrize(
    "ids,changes",
    [
        (["d"], {}),
        (["a", "a"], {}),
        ([], {"journal": []}),
        ([], {"journal": [("a", 1), ("a", 2)]}),
        ([], {"journal": [("a", 2), ("b", 1)]}),
        ([], {"ready_ms": 66}),
        ([], {"fault_ms": 29}),
        ([], {"rpo_ms": True}),
    ],
)
def test_malformed_recovery_evidence(ids, changes):
    with pytest.raises(ValueError):
        window(ids, **changes)
