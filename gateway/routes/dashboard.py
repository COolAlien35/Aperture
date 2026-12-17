"""Read the tenant ledger and a bounded page of its usage projection."""

import asyncio
import json
import os
import secrets
from datetime import datetime, timezone
from decimal import Decimal

from boto3.dynamodb.types import TypeDeserializer
from fastapi import APIRouter, HTTPException, Query, Request, Response

from gateway.middleware.auth import auth_middleware

router = APIRouter(prefix="/v1/governance")


def decode(item):
    serializer = TypeDeserializer()
    return {name: serializer.deserialize(value) for name, value in item.items()}


@router.get("/dashboard")
async def dashboard(
    request: Request,
    response: Response,
    month: str | None = Query(None, pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$"),
    cursor: str | None = Query(None, pattern=r"^[a-f0-9]{32}$"),
    model: str | None = Query(None, max_length=128),
):
    await auth_middleware(request)
    state = request.state
    if state.role not in ("Team Lead", "Admin"):
        raise HTTPException(403, "Team lead or administrator access required")
    response.headers["Cache-Control"] = "no-store"
    team = state.team_id
    month = month or datetime.now(timezone.utc).strftime("%Y-%m")
    table = os.getenv("DYNAMODB_TABLE", "aperture_data")
    client = request.app.state.dynamo
    values = {":team": {"S": team}, ":prefix": {"S": "USAGE#" + month + "-"}}
    options = dict(
        TableName=table,
        IndexName="team_id-index",
        Limit=25,
        ScanIndexForward=False,
        KeyConditionExpression="GSI1PK = :team AND begins_with(GSI1SK, :prefix)",
        ExpressionAttributeValues=values,
    )
    if model:
        options.update(
            FilterExpression="#model = :model",
            ExpressionAttributeNames={"#model": "model"},
        )
        values[":model"] = {"S": model}
    scope = [team, state.key_id, month, model or None]
    try:
        if cursor:
            saved = await request.app.state.redis.get("dashboard:cursor:" + cursor)
            if not saved or json.loads(saved)["scope"] != scope:
                raise HTTPException(400, "Expired or invalid page")
            options["ExclusiveStartKey"] = json.loads(saved)["key"]
        ledger, page = await asyncio.gather(
            asyncio.to_thread(
                client.get_item,
                TableName=table,
                ConsistentRead=True,
                Key={"PK": {"S": "TEAM#" + team}, "SK": {"S": "BUDGET#" + month}},
            ),
            asyncio.to_thread(client.query, **options),
        )
        next_page = None
        if page.get("LastEvaluatedKey"):
            next_page = secrets.token_hex(16)
            await request.app.state.redis.setex(
                "dashboard:cursor:" + next_page,
                600,
                json.dumps({"scope": scope, "key": page["LastEvaluatedKey"]}),
            )
        budget = None
        if "Item" in ledger:
            row = decode(ledger["Item"])
            budget = {
                name: str(row.get(name + "_nano", 0))
                for name in ("available", "reserved", "settled")
            }
        requests = []
        for item in page["Items"]:
            row = decode(item)
            if row.get("team_id") != team:
                continue
            amount = row.get("actual_cost_usd")
            requests.append(
                {
                    "id": row["request_id"],
                    **(
                        {"attempt_id": row["attempt_id"]} if "attempt_id" in row else {}
                    ),
                    "model": row["model"],
                    "time": row["timestamp"],
                    "reporting_lag_ms": row.get("reporting_lag_ms"),
                    "status": row["status"],
                    "tokens": int(row["total_tokens"]),
                    "cost": str(int(amount * Decimal(10**9)))
                    if amount is not None
                    else None,
                }
            )
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, "Dashboard data unavailable") from None
    return {
        "team": team,
        "role": state.role,
        "month": month,
        "budget": budget,
        "requests": requests,
        "next": next_page,
        "read_at": datetime.now(timezone.utc).isoformat(),
    }
