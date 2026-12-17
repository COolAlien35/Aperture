"""Exercise team and key limits with two independent gateway containers."""

import asyncio
import json
import os
from datetime import datetime, timezone

import httpx
import redis

from gateway.auth.key_management import generate_virtual_key, lookup_id
from gateway.budget.ledger import OUTBOX_CAPACITY
from probe import KAFKA_BROKER, chat_body
from scripts.init_dynamodb import TABLE_NAME, get_dynamodb_client
from scripts.verify_ledger import audit, read_rows

GATEWAYS = ("http://gateway:8000", "http://gateway-peer:8000")
MOCK = "http://mock:8080"
HOLD = 270
CHARGE = 41


def seed(table, month, team, team_cap, key_cap, *, key_count=2):
    table.put_item(
        Item={"PK": "TEAM#" + team, "SK": "BUDGET#" + month, "available_nano": team_cap}
    )
    tokens = [generate_virtual_key() for _ in range(key_count)]
    for token in tokens:
        item = {
            "PK": "KEY#" + lookup_id(token),
            "SK": "METADATA",
            "team_id": team,
            "role": "Admin",
            "status": "active",
        }
        if key_cap is not None:
            item["monthly_limit_nano"] = key_cap
        table.put_item(Item=item)
    with redis.from_url(os.environ["REDIS_URL"]) as cache:
        cache.set("budget:limit:" + team, "1")
    return tokens


def snapshot(table, team, month):
    row = table.get_item(
        Key={"PK": "TEAM#" + team, "SK": "BUDGET#" + month}, ConsistentRead=True
    )["Item"]
    return tuple(
        int(row.get(name + "_nano", 0)) for name in ("available", "reserved", "settled")
    )


async def chat(http, gateway, token, **overrides):
    return await http.post(
        gateway + "/v1/chat/completions",
        headers={"Authorization": "Bearer " + token},
        json={**chat_body(), **overrides},
    )


async def wait_for_dispatch(http, expected, pending):
    async with asyncio.timeout(12):
        while True:
            response = await http.get(MOCK + "/calls")
            response.raise_for_status()
            calls = response.json()["json"]
            assert calls <= expected, (
                "More requests reached the provider than the caps permit"
            )
            assert not any(task.done() for task in pending), (
                "A winning request completed before release"
            )
            if calls == expected:
                return
            await asyncio.sleep(0.1)


async def verify_case(http, table, month, team, team_cap, key_cap):
    first, second = seed(table, month, team, team_cap, key_cap)
    response = await http.put(MOCK + "/response-gate")
    response.raise_for_status()
    starting_calls = response.json()["json"]
    admitted = [
        asyncio.create_task(chat(http, GATEWAYS[0], first)),
        asyncio.create_task(chat(http, GATEWAYS[1], second)),
    ]
    try:
        await wait_for_dispatch(http, starting_calls + 2, admitted)
        before = snapshot(table, team, month)
        assert before == (team_cap - 2 * HOLD, 2 * HOLD, 0), before
        held = {
            row["attempt"]: row
            for row in read_rows(table, team)
            if row.get("state") == "held"
        }
        assert {row["key_id"] for row in held.values()} == {
            lookup_id(first),
            lookup_id(second),
        }
        assert len(held) == 2

        # Cross the workers so shared team and per-key state both have to be current.
        blocked = await asyncio.gather(
            chat(http, GATEWAYS[1], first),
            chat(http, GATEWAYS[0], second),
        )
        for rejected in blocked:
            assert rejected.status_code == 402, (team, rejected.status_code)
            assert rejected.json()["detail"] == (
                "Key budget or authorization changed"
                if key_cap
                else "Monthly budget unavailable or exhausted"
            )
        assert (await http.get(MOCK + "/calls")).json()["json"] == starting_calls + 2
        assert snapshot(table, team, month) == before
    finally:
        release = await http.delete(MOCK + "/response-gate")
        release.raise_for_status()
        winners = await asyncio.gather(*admitted)

    for winner in winners:
        winner.raise_for_status()
        assert winner.json()["usage"]["total_tokens"] == 13
    replicas = [winner.headers["x-integration-replica"] for winner in winners]
    assert len(set(replicas)) == 2, replicas
    request_ids = {winner.headers["x-request-id"] for winner in winners}
    assert request_ids == {row["request_id"] for row in held.values()}
    assert request_ids.isdisjoint(held)
    assert snapshot(table, team, month) == (team_cap - 2 * CHARGE, 0, 2 * CHARGE)
    for token in (first, second):
        item = table.get_item(
            Key={"PK": "KEY#" + lookup_id(token), "SK": "METADATA"}, ConsistentRead=True
        )["Item"]
        assert item["committed_" + month] == CHARGE

    async with asyncio.timeout(35):
        while True:
            result = audit(
                read_rows(table, team), team, month, team_cap, expected_attempts=2
            )
            if result["passed"]:
                break
            await asyncio.sleep(0.5)
    assert result["settled_nano"] == 2 * CHARGE
    print(
        json.dumps(
            {
                "case": team,
                "admitted": 2,
                "rejected": 2,
                "replicas": replicas,
                "provider_calls": 2,
                "reserved_before_release": before[1],
                "audit": result,
            },
            sort_keys=True,
        ),
        flush=True,
    )


async def verify_rejected_cases(http, table, month):
    before = (await http.get(MOCK + "/calls")).json()
    with redis.from_url(os.environ["REDIS_URL"]) as cache:
        for name, value, expected in (
            ("zero", "0", 402),
            ("negative", "-1", 503),
        ):
            team = "invalid-limit-" + name
            token, _ = seed(table, month, team, HOLD, None)
            key = "budget:limit:" + team
            cache.set(key, value)
            response = await chat(http, GATEWAYS[0], token)
            assert response.status_code == expected, (team, response.status_code)
            assert snapshot(table, team, month) == (HOLD, 0, 0)
            assert not any(
                row["SK"].startswith("ATTEMPT#") for row in read_rows(table, team)
            )

    team = "oversized-request"
    token, _ = seed(table, month, team, HOLD, None)
    response = await chat(http, GATEWAYS[1], token, max_completion_tokens=4097)
    assert response.status_code == 400, response.status_code
    assert snapshot(table, team, month) == (HOLD, 0, 0)
    assert not any(row["SK"].startswith("ATTEMPT#") for row in read_rows(table, team))

    for team in (
        "reservation-conflict",
        "reservation-lost-ack",
        "dispatch-intent-lost-ack",
    ):
        token, _ = seed(table, month, team, HOLD, None)
        response = await chat(http, GATEWAYS[1], token)
        assert response.status_code == 503, (team, response.status_code)
        assert response.json()["detail"] == "Budget reservation unconfirmed"
        rows = list(read_rows(table, team))
        attempts = [row for row in rows if row["SK"].startswith("ATTEMPT#")]
        assert not any(row["SK"].startswith(("OUTBOX#", "USAGE#")) for row in rows)
        if team == "reservation-conflict":
            assert attempts == []
            assert snapshot(table, team, month) == (HOLD, 0, 0)
        else:
            assert len(attempts) == 1
            assert attempts[0]["state"] == "held"
            assert attempts[0]["recovery_owner"]
            assert ("dispatch_intent_at" in attempts[0]) == (
                team == "dispatch-intent-lost-ack"
            )
            assert snapshot(table, team, month) == (0, HOLD, 0)
            result = audit(rows, team, month, HOLD, expected_attempts=1)
            assert result["pending"] == {"held": 1} and result["issues"] == {}
            (capacity,) = (row for row in rows if row["SK"] == OUTBOX_CAPACITY)
            assert capacity["outstanding"] == 1
            print(
                json.dumps(
                    {
                        "case": team,
                        "audit": result,
                        "recovery_owner": attempts[0]["recovery_owner"],
                    }
                )
            )
    assert (await http.get(MOCK + "/calls")).json() == before
    print(
        "Invalid limits, oversized request, conflict and lost acknowledgement made no provider calls"
    )


async def main():
    table = get_dynamodb_client().Table(TABLE_NAME)
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    async with httpx.AsyncClient(timeout=35) as http:
        for run in (1, 2):
            await verify_case(
                http, table, month, f"race-team-cap-{run}", 2 * HOLD, None
            )
            await verify_case(http, table, month, f"race-key-cap-{run}", 4 * HOLD, HOLD)
        await verify_rejected_cases(http, table, month)


if __name__ == "__main__":
    if (
        not __debug__
        or os.environ.get("DYNAMODB_ENDPOINT") != "http://dynamo:8000"
        or KAFKA_BROKER != "kafka:9092"
    ):
        raise SystemExit(
            "Requires the isolated integration stack with assertions enabled"
        )
    asyncio.run(main())
