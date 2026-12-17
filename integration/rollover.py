"""Verify an in-flight stream settles against the month of its durable hold."""

import asyncio
import json
import os

import boto3
import httpx
from botocore.exceptions import ClientError

from contention import CHARGE, HOLD, MOCK, chat, seed, snapshot, wait_for_dispatch
from gateway.auth.key_management import lookup_id
from gateway.budget.ledger import encode
from gateway.budget.policy import resize_write
from probe import KAFKA_BROKER, chat_body
from scripts.budget_policy import change_budget
from scripts.init_dynamodb import TABLE_NAME, get_dynamodb_client
from scripts.verify_ledger import audit, read_rows

GATEWAY = "http://gateway:8000"
TEAM = "utc-rollover"
OLD_MONTH, NEW_MONTH = "2025-12", "2026-01"


async def set_clock(http, instant=None):
    params = {"instant": instant} if instant is not None else {}
    (await http.put(f"{GATEWAY}/integration-clock", params=params)).raise_for_status()


async def verify(http, table):
    token, _ = seed(table, OLD_MONTH, TEAM, HOLD, HOLD)
    table.put_item(
        Item={
            "PK": f"TEAM#{TEAM}",
            "SK": f"BUDGET#{NEW_MONTH}",
            "available_nano": HOLD,
        }
    )
    await set_clock(http, "2025-12-31T23:59:59Z")
    gate = await http.put(MOCK + "/response-gate")
    gate.raise_for_status()
    next_request = None
    try:
        async with http.stream(
            "POST",
            GATEWAY + "/v1/chat/completions",
            headers={"Authorization": f"Bearer {token}"},
            json={**chat_body(), "stream": True},
        ) as stream:
            stream.raise_for_status()
            lines = stream.aiter_lines()
            first = await anext(lines)
            assert json.loads(first.removeprefix("data: "))["choices"][0]["delta"] == {
                "role": "assistant"
            }
            assert snapshot(table, TEAM, OLD_MONTH) == (0, HOLD, 0)
            assert snapshot(table, TEAM, NEW_MONTH) == (HOLD, 0, 0)

            await set_clock(http, "2026-01-01T00:00:01Z")
            next_request = asyncio.create_task(chat(http, GATEWAY, token))
            await wait_for_dispatch(http, gate.json()["json"] + 1, [next_request])
            assert snapshot(table, TEAM, OLD_MONTH) == (0, HOLD, 0)
            assert snapshot(table, TEAM, NEW_MONTH) == (0, HOLD, 0)
            (await http.delete(MOCK + "/response-gate")).raise_for_status()
            chunks = [line async for line in lines if line.startswith("data: ")]
            assert chunks[-1] == "data: [DONE]"
            assert json.loads(chunks[-2][6:])["usage"]["total_tokens"] == 13

        response = await next_request
        response.raise_for_status()
        request_ids = {
            OLD_MONTH: stream.headers["x-request-id"],
            NEW_MONTH: response.headers["x-request-id"],
        }
    finally:
        (await http.delete(MOCK + "/response-gate")).raise_for_status()
        if next_request is not None:
            await asyncio.gather(next_request, return_exceptions=True)
        await set_clock(http)

    key = table.get_item(
        Key={"PK": "KEY#" + lookup_id(token), "SK": "METADATA"}, ConsistentRead=True
    )["Item"]
    for month, request_id in request_ids.items():
        assert key["committed_" + month] == CHARGE
        assert snapshot(table, TEAM, month) == (HOLD - CHARGE, 0, CHARGE)
        async with asyncio.timeout(30):
            while True:
                rows = list(read_rows(table, TEAM))
                result = audit(rows, TEAM, month, HOLD, expected_attempts=1)
                if result["passed"]:
                    break
                await asyncio.sleep(0.5)
        attempt, = [
            row for row in rows
            if row["SK"].startswith("ATTEMPT#") and row.get("request_id") == request_id
        ]
        assert attempt["attempt"] != request_id
        assert attempt["month"] == month
        assert result["settled_nano"] == CHARGE
        print(json.dumps({"case": "utc-rollover", "audit": result}), flush=True)


async def main():
    table = get_dynamodb_client().Table(TABLE_NAME)
    async with httpx.AsyncClient(timeout=35) as http:
        await verify(http, table)
    verify_policy(table)


def verify_policy(table):
    client = boto3.client("dynamodb", endpoint_url=os.environ["DYNAMODB_ENDPOINT"])
    team = "legacy-migration"
    key = encode({"PK": f"TEAM#{team}", "SK": f"BUDGET#{NEW_MONTH}"})
    args = client, TABLE_NAME, team, NEW_MONTH
    migration = {
        "opening_spend": CHARGE,
        "evidence_ref": "synthetic-cutover",
        "apply": True,
    }
    assert change_budget(*args, 600, **migration) == "initialized"
    current = client.get_item(TableName=TABLE_NAME, Key=key, ConsistentRead=True)[
        "Item"
    ]
    stale = resize_write(TABLE_NAME, key, current, 500)["Update"]
    assert change_budget(*args, 700, expected_limit=600, apply=True) == "resized"
    try:
        client.update_item(**stale)
    except ClientError as error:
        assert error.response["Error"]["Code"] == "ConditionalCheckFailedException"
    else:
        raise AssertionError("A stale budget change overwrote the current balance")
    assert change_budget(*args, 600, **migration) == "already initialized"
    assert change_budget(*args, 600, expected_limit=700, apply=True) == "resized"
    assert snapshot(table, team, NEW_MONTH) == (559, 0, CHARGE)
    print(
        "Legacy migration, stale update rejection, replay and rollback preserve opening spend"
    )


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
