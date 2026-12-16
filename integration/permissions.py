"""Verify authorization through both real gateway replicas with synthetic keys."""

import asyncio
import os
import time
from urllib.parse import quote

import httpx

from contention import GATEWAYS, MOCK, chat, seed, snapshot
from gateway.auth.key_management import generate_virtual_key, lookup_id
from outages import fixture_scope, wait_audit
from probe import KAFKA_BROKER, chat_body
from scripts.verify_ledger import read_rows

TEAM = "permissions-alpha"
OTHER = "permissions-beta"
LIMIT = 2000
ROOT = "/v1/governance"
KEYS = ROOT + "/keys"
REQUESTS = ROOT + "/budget-requests"
CHAT = "/v1/chat/completions"


def auth(token):
    return {"Authorization": "Bearer " + token}


async def issue(http, gateway, admin, role):
    response = await http.post(gateway + KEYS, headers=auth(admin), json={"role": role})
    assert (
        response.status_code == 201 and response.headers["cache-control"] == "no-store"
    )
    key = response.json()
    assert lookup_id(key["token"]) == key["id"]
    return key["token"]


async def browser_boundaries(http, gateway, token):
    preflight = {
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "authorization",
    }
    origin = "https://dashboard.example.test"
    allowed = await http.options(
        gateway + CHAT, headers={**preflight, "Origin": origin}
    )
    assert (
        allowed.status_code == 200
        and allowed.headers["access-control-allow-origin"] == origin
    )
    assert "access-control-allow-credentials" not in allowed.headers
    denied = await http.options(
        gateway + CHAT, headers={**preflight, "Origin": "https://other.example.test"}
    )
    assert (
        denied.status_code == 400
        and "access-control-allow-origin" not in denied.headers
    )

    forwarded = {
        "X-Forwarded-For": "192.0.2.8",
        "X-Forwarded-Proto": "https",
        **auth(token),
    }
    request_view = (
        await http.get(gateway + "/integration-request", headers=forwarded)
    ).json()
    assert request_view["scheme"] == "http" and request_view["client"] != "192.0.2.8"
    slash = await http.get(gateway + KEYS + "/", headers=forwarded)
    assert slash.status_code == 404 and "location" not in slash.headers
    cookie_only = await http.get(gateway + KEYS, headers={"Cookie": "token=" + token})
    assert cookie_only.status_code == 401
    malformed = await http.post(
        gateway + KEYS, headers=auth(token), json={"role": token}
    )
    assert malformed.status_code == 422 and token not in malformed.text


async def verify():
    table, month = fixture_scope()
    first, peer = GATEWAYS
    (admin,) = seed(table, month, TEAM, LIMIT, None, key_count=1)
    (other_admin,) = seed(table, month, OTHER, LIMIT, None, key_count=1)
    async with httpx.AsyncClient(timeout=12) as http:
        developer = await issue(http, first, admin, "Developer")
        lead = await issue(http, first, admin, "Team Lead")
        expired = await issue(http, first, admin, "Developer")
        table.update_item(
            Key={"PK": "KEY#" + lookup_id(expired), "SK": "METADATA"},
            UpdateExpression="SET expires_at_epoch = :expiry",
            ExpressionAttributeValues={":expiry": int(time.time()) - 1},
        )
        credentials = (developer, lead, admin)
        await browser_boundaries(http, first, admin)
        before = (await http.get(MOCK + "/calls")).json()
        for token in (None, "invalid-format", generate_virtual_key(), expired):
            response = await http.post(
                first + CHAT, json=chat_body(), headers=auth(token) if token else {}
            )
            assert response.status_code == 401
        for position, token in enumerate(credentials):
            headers = auth(token)
            malformed = await http.post(first + CHAT, headers=headers, content=b"{")
            assert malformed.status_code == 400
            assert (
                await chat(http, first, token, upstream_url="http://mock:8080")
            ).status_code == 400
            assert (
                await http.get(first + ROOT + "/summary/" + OTHER, headers=headers)
            ).status_code == 403
            assert (
                await http.get(
                    first + REQUESTS, params={"team_id": OTHER}, headers=headers
                )
            ).status_code == 403
            foreign_key = first + KEYS + "/" + lookup_id(other_admin)
            assert (await http.delete(foreign_key, headers=headers)).status_code == (
                409 if position == 2 else 403
            )
            assert (await http.get(first + KEYS, headers=headers)).status_code == (
                200 if position == 2 else 403
            )
        assert (await chat(http, first, developer, model="gpt-4o")).status_code == 403
        assert (await http.get(MOCK + "/calls")).json() == before
        assert (
            snapshot(table, TEAM, month)
            == snapshot(table, OTHER, month)
            == (LIMIT, 0, 0)
        )
        for tenant in (TEAM, OTHER):
            assert not any(
                row["SK"].startswith("ATTEMPT#") for row in read_rows(table, tenant)
            )

        for token, model in zip(
            credentials, ("gpt-4o-mini", "gpt-4o", "claude-sonnet-4-6")
        ):
            response = await chat(http, peer, token, model=model)
            assert response.status_code == 200, (model, response.status_code)
        audit = await wait_audit(table, TEAM, month, LIMIT, 3)
        for position, token in enumerate(credentials):
            dashboard = await http.get(peer + ROOT + "/dashboard", headers=auth(token))
            assert dashboard.status_code == (403 if position == 0 else 200)
            if position > 0:
                assert (
                    dashboard.json()["team"] == TEAM
                    and len(dashboard.json()["requests"]) == 3
                )
        outside = await http.get(peer + ROOT + "/dashboard", headers=auth(other_admin))
        assert outside.json()["team"] == OTHER and outside.json()["requests"] == []

        proposal = await http.post(
            first + REQUESTS,
            headers=auth(developer),
            json={"requested_limit": 1, "reason": "fixture"},
        )
        assert proposal.status_code == 201
        path = (
            first
            + REQUESTS
            + "/"
            + TEAM
            + "/"
            + quote("REQUEST#" + proposal.json()["created_at"], safe="")
        )
        for token in (developer, lead):
            for decision in ("approve", "deny"):
                assert (
                    await http.post(path + "/" + decision, headers=auth(token), json={})
                ).status_code == 403
        assert (
            await http.post(path + "/approve", headers=auth(other_admin), json={})
        ).status_code == 403
        assert (
            await http.post(path + "/approve", headers=auth(admin), json={})
        ).status_code == 200
        proposal = await http.post(
            peer + REQUESTS,
            headers=auth(lead),
            json={"requested_limit": 2, "reason": "fixture"},
        )
        assert proposal.status_code == 201
        path = (
            peer
            + REQUESTS
            + "/"
            + TEAM
            + "/"
            + quote("REQUEST#" + proposal.json()["created_at"], safe="")
        )
        assert (await http.post(path + "/deny", headers=auth(admin), json={})).json()[
            "status"
        ] == "denied"
        listed = await http.get(first + KEYS, headers=auth(admin))
        assert lookup_id(other_admin) not in listed.text
        assert all(token not in listed.text for token in credentials)

        revoked = await http.delete(
            first + KEYS + "/" + lookup_id(developer), headers=auth(admin)
        )
        assert revoked.status_code == 200
        assert (
            await chat(http, peer, developer, model="gpt-4o-mini")
        ).status_code == 401
        assert (await http.get(MOCK + "/calls")).json() == {
            **before,
            "json": before["json"] + 3,
        }
        assert (
            sum(row["SK"].startswith("ATTEMPT#") for row in read_rows(table, TEAM)) == 3
        )
        print(
            f"Three roles, two tenants and two replicas verified. Settled nano-USD: {audit['settled_nano']}"
        )


if __name__ == "__main__":
    if (
        not __debug__
        or os.getenv("DYNAMODB_ENDPOINT") != "http://dynamo:8000"
        or KAFKA_BROKER != "kafka:9092"
    ):
        raise SystemExit("Requires the isolated integration stack")
    asyncio.run(verify())
