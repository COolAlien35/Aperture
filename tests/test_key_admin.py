import boto3
import pytest
from datetime import datetime, timezone
from urllib.parse import quote
from fastapi.testclient import TestClient
from moto import mock_aws

from gateway.auth.rbac import Role
from gateway.auth.key_management import generate_virtual_key, lookup_id
from gateway.main import app
from scripts.virtual_key import issue

URL = "/v1/governance/keys"


@pytest.fixture
def keys(monkeypatch):
    with mock_aws():
        db = boto3.resource("dynamodb", region_name="us-east-1")
        schema = lambda pk, sk: [{"AttributeName": pk, "KeyType": "HASH"},
                                 {"AttributeName": sk, "KeyType": "RANGE"}]
        table = db.create_table(
            TableName="keys", BillingMode="PAY_PER_REQUEST", KeySchema=schema("PK", "SK"),
            AttributeDefinitions=[{"AttributeName": k, "AttributeType": "S"}
                                  for k in ("PK", "SK", "GSI1PK", "GSI1SK")],
            GlobalSecondaryIndexes=[{"IndexName": "team_id-index", "Projection": {"ProjectionType": "ALL"},
                                     "KeySchema": schema("GSI1PK", "GSI1SK")}])
        monkeypatch.setenv("DYNAMODB_TABLE", "keys")
        monkeypatch.setattr(app.state, "dynamo", boto3.client("dynamodb", region_name="us-east-1"), raising=False)
        yield table, TestClient(app)


def headers(token):
    return {"Authorization": "Bearer " + token}


def test_admin_lifecycle(keys):
    table, api = keys
    admin = issue(table, "alpha", Role.ADMIN)
    auth = headers(admin)
    created = api.post(URL, headers=auth, json={"role": "Developer"})
    assert created.status_code == 201, created.text
    assert created.headers["cache-control"] == "no-store"
    token = created.json()["token"]
    target = URL + "/" + lookup_id(token)
    listed = api.get(URL, headers=auth)
    assert len(listed.json()) == 2
    assert token not in listed.text and admin not in listed.text
    change = {"expected_role": "Developer", "role": "Team Lead"}
    assert api.patch(target, headers=auth, json=change).status_code == 200
    assert api.patch(target, headers=auth, json=change).status_code == 409
    assert api.delete(target, headers=auth).status_code == 200
    assert api.get(URL, headers=headers(token)).status_code == 401
    assert api.delete(target, headers=auth).status_code == 409
    records = table.scan()["Items"]
    assert token not in repr(records)
    audits = [r for r in records if r["SK"].startswith("KEY_AUDIT#")]
    assert sorted(r["action"] for r in audits) == ["issue", "revoke", "role"]
    assert all(r["actor_id"] == lookup_id(admin) for r in audits)


def test_admin_boundaries(keys):
    table, api = keys
    admin = issue(table, "alpha", Role.ADMIN)
    other = issue(table, "beta", Role.ADMIN)
    for role in (Role.DEVELOPER, Role.TEAM_LEAD):
        auth = headers(issue(table, "alpha", role))
        assert api.get(URL, headers=auth).status_code == 403
        assert api.post(URL, headers=auth, json={"role": "Admin"}).status_code == 403
    for token in (admin, other):
        target = URL + "/" + lookup_id(token)
        assert api.delete(target, headers=headers(admin)).status_code == 409
        assert api.patch(target, headers=headers(admin), json={
            "expected_role": "Admin", "role": "Developer"}).status_code == 409
    assert lookup_id(other) not in api.get(URL, headers=headers(admin)).text
    assert api.get(URL, headers=headers(other)).status_code == 200
    assert not any(r["SK"].startswith("KEY_AUDIT#") for r in table.scan()["Items"])


def test_legacy_credential_replacement_and_forward_rotation(keys):
    table, api = keys
    legacy = generate_virtual_key()
    table.put_item(Item={
        "PK": "KEY#" + legacy, "SK": "METADATA",
        "key_id": legacy, "team_id": "alpha", "role": "admin", "is_active": True,
        "GSI1PK": "alpha", "GSI1SK": "METADATA",
    })
    assert api.get(URL, headers=headers(legacy)).status_code == 401
    admin = issue(table, "alpha", Role.ADMIN)
    created = api.post(URL, headers=headers(admin), json={"role": "Admin"})
    assert created.status_code == 201 and created.headers["cache-control"] == "no-store"
    replacement = created.json()["token"]
    assert api.get(URL, headers=headers(replacement)).status_code == 200
    assert api.delete(URL + "/" + lookup_id(admin), headers=headers(replacement)).status_code == 200
    assert api.get(URL, headers=headers(admin)).status_code == 401
    current = api.get(URL, headers=headers(replacement))
    assert current.status_code == 200
    assert all(token not in current.text for token in (legacy, admin, replacement))
    rows = [row for row in table.scan()["Items"] if row.get("key_id") != legacy]
    assert admin not in repr(rows) and replacement not in repr(rows)


def test_nonlocal_seed_is_rejected_before_table_access(monkeypatch):
    from unittest.mock import MagicMock
    from scripts import init_dynamodb

    client = MagicMock()
    monkeypatch.setattr(init_dynamodb, "DYNAMODB_ENDPOINT", "https://dynamodb.us-east-1.amazonaws.com")
    with pytest.raises(ValueError, match="local DynamoDB"):
        init_dynamodb.seed_test_data(client)
    assert not client.mock_calls


@pytest.mark.parametrize("expiry,expected", [(1, 401), (4_102_444_800, 200), ("invalid", 401)])
def test_key_expiry_is_enforced(keys, expiry, expected):
    table, api = keys
    token = issue(table, "alpha", Role.ADMIN)
    table.update_item(
        Key={"PK": "KEY#" + lookup_id(token), "SK": "METADATA"},
        UpdateExpression="SET expires_at_epoch = :expiry",
        ExpressionAttributeValues={":expiry": expiry},
    )
    assert api.get(URL, headers=headers(token)).status_code == expected


@pytest.mark.parametrize("decision", ["approve", "deny"])
@pytest.mark.parametrize("revoked_during_write", [False, True])
def test_budget_decisions_recheck_admin(
    keys, monkeypatch, decision, revoked_during_write
):
    from scripts.virtual_key import revoke

    table, api = keys
    admin = issue(table, "alpha", Role.ADMIN)
    lead = issue(table, "alpha", Role.TEAM_LEAD)
    budget = {"PK": "TEAM#alpha", "SK": datetime.now(timezone.utc).strftime("BUDGET#%Y-%m")}
    table.put_item(Item={**budget, "available_nano": 10})
    root = "/v1/governance/budget-requests"
    request = api.post(root, headers=headers(lead), json={"requested_limit": 1, "reason": "fixture"})
    assert request.status_code == 201
    sk = "REQUEST#" + request.json()["created_at"]
    path = root + "/alpha/" + quote(sk, safe="") + "/" + decision
    assert api.post(path, headers=headers(lead), json={}).status_code == 403
    if revoked_during_write:
        transact = api.app.state.dynamo.transact_write_items

        def revoke_first(**kwargs):
            revoke(table, "alpha", lookup_id(admin))
            return transact(**kwargs)

        monkeypatch.setattr(api.app.state.dynamo, "transact_write_items", revoke_first)
    response = api.post(path, headers=headers(admin), json={})
    expected_status = "pending" if revoked_during_write else {
        "approve": "approved", "deny": "denied",
    }[decision]
    assert response.status_code == (409 if revoked_during_write else 200), response.text
    assert table.get_item(Key={"PK": "TEAM#alpha", "SK": sk})["Item"]["status"] == expected_status
    assert table.get_item(Key=budget)["Item"]["available_nano"] == (
        1_000_000_000 if expected_status == "approved" else 10
    )


def test_monthly_key_limit_survives_changes_and_retries(keys):
    from datetime import datetime, timezone
    from dataclasses import replace
    from fastapi import HTTPException
    from gateway.budget.ledger import Hold, Price

    table, api = keys
    auth = headers(issue(table, "alpha", Role.ADMIN))
    token = issue(table, "alpha", Role.DEVELOPER)
    identifier = lookup_id(token)
    url = URL + "/" + identifier + "/limit"
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    client = api.app.state.dynamo
    price = Price(version="synthetic", input_nano=2, output_nano=7, max_input_tokens=100)
    hold = Hold("alpha", "first", "mock", "text", month, 10, price, identifier)
    budget = hold.key("BUDGET#" + month)
    table.put_item(Item={**budget, "available_nano": 2000})
    table.put_item(Item={**hold.key("ATTEMPT#legacy"), "month": month, "key_id": identifier,
                         "state": "settled", "cost_nano": 10})

    def limit(previous, new):
        return api.put(url, headers=auth, json={"expected_limit_nano": previous, "limit_nano": new})

    assert limit(None, "9").status_code == 409
    assert limit(None, "280").status_code == 200
    hold.reserve(client, "keys", 280)
    assert limit("280", "279").status_code == 409
    assert limit("280", "300").status_code == 200
    assert limit("280", "500").status_code == 409
    with pytest.raises(HTTPException):
        replace(hold, attempt="other").reserve(client, "keys", 300)
    assert table.get_item(Key=budget)["Item"]["reserved_nano"] == 270
    hold.settle(client, "keys", 10, 3)
    assert limit("300", None).status_code == 200
    assert limit(None, "50").status_code == 409
    assert limit(None, "51").status_code == 200
    assert table.get_item(Key={"PK": "KEY#" + identifier, "SK": "METADATA"})["Item"]["committed_" + month] == 51
