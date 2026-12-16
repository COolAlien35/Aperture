import boto3
import pytest
from fastapi.testclient import TestClient
from moto import mock_aws

from gateway.auth.rbac import Role
from gateway.auth.key_management import lookup_id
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
