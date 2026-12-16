"""Tenant-scoped virtual-key administration with transactional audit records."""

import asyncio
import os
import re
from datetime import datetime, timezone
from typing import Annotated

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from gateway.auth.key_management import generate_virtual_key, lookup_id
from gateway.auth.rbac import Role
from gateway.budget.ledger import encode
from gateway.middleware.auth import auth_middleware

IDENTIFIER = r"^v1-[0-9a-f]{64}$"
KeyId = Annotated[str, Path(pattern=IDENTIFIER)]


class Grant(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Role


class Change(Grant):
    expected_role: Role


NanoAmount = Annotated[str, Field(pattern=r"^(0|[1-9][0-9]{0,17})$")]


class LimitChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    limit_nano: NanoAmount | None
    expected_limit_nano: NanoAmount | None


async def admin(request: Request, response: Response):
    await auth_middleware(request)
    if request.state.role != Role.ADMIN:
        raise HTTPException(403, "Administrator access required")
    response.headers["Cache-Control"] = "no-store"
    return request


router = APIRouter(prefix="/v1/governance/keys", dependencies=[Depends(admin)])


def table_name():
    return os.getenv("DYNAMODB_TABLE", "aperture_data")


def list_team_keys(client, team, actor):
    pages = client.get_paginator("query").paginate(
        TableName=table_name(),
        IndexName="team_id-index",
        KeyConditionExpression="GSI1PK = :team AND GSI1SK = :meta",
        ExpressionAttributeValues=encode({":team": team, ":meta": "METADATA"}),
    )
    keys = []
    for page in pages:
        for row in page["Items"]:
            identifier = row.get("key_id", {}).get("S", "")
            if not re.fullmatch(IDENTIFIER, identifier) or row.get("team_id") != {
                "S": team
            }:
                continue
            role = Role.from_storage(row.get("role", {}).get("S"))
            active = row.get("status") == {"S": "active"} and row.get("is_active") != {
                "BOOL": False
            }
            if role:
                keys.append(
                    {
                        "id": identifier,
                        "role": role.value,
                        "active": active,
                        "limit_nano": row.get("monthly_limit_nano", {}).get("N"),
                        "current": identifier == actor,
                    }
                )
    return keys


@router.get("")
async def list_keys(request: Request):
    try:
        return await asyncio.to_thread(
            list_team_keys,
            request.app.state.dynamo,
            request.state.team_id,
            request.state.key_id,
        )
    except (ClientError, BotoCoreError):
        raise HTTPException(503, "Key list unavailable") from None


def legacy_charges(client, table, team, identifier, month):
    """Account for pre-upgrade attempts once when first enabling a cap."""
    pages = client.get_paginator("query").paginate(
        TableName=table,
        ConsistentRead=True,
        KeyConditionExpression="PK = :pk AND begins_with(SK, :prefix)",
        FilterExpression="key_id = :key AND #month = :month AND attribute_not_exists(track_key)",
        ExpressionAttributeNames={"#month": "month"},
        ExpressionAttributeValues=encode(
            {
                ":pk": "TEAM#" + team,
                ":prefix": "ATTEMPT#",
                ":key": identifier,
                ":month": month,
            }
        ),
    )
    total = 0
    for page in pages:
        for row in page["Items"]:
            if row["state"]["S"] != "settled":
                raise HTTPException(
                    409, "Resolve legacy holds before setting a key limit"
                )
            total += int(row["cost_nano"]["N"])
    return total


async def mutate(request, identifier, action, role=None, expected=None, limits=None):
    state = request.state
    if identifier == state.key_id:
        raise HTTPException(409, "Use another administrator key to change this key")
    table = table_name()
    team = state.team_id
    actor_check = {
        "ConditionCheck": {
            "TableName": table,
            "Key": encode({"PK": "KEY#" + state.key_id, "SK": "METADATA"}),
            "ConditionExpression": (
                "team_id = :team AND #role IN (:admin, :legacy) AND #status = :active "
                "AND (attribute_not_exists(is_active) OR is_active = :yes)"
            ),
            "ExpressionAttributeNames": {"#role": "role", "#status": "status"},
            "ExpressionAttributeValues": encode(
                {
                    ":team": team,
                    ":admin": "Admin",
                    ":legacy": "admin",
                    ":active": "active",
                    ":yes": True,
                }
            ),
        }
    }
    key = {"PK": "KEY#" + identifier, "SK": "METADATA"}
    if action == "issue":
        write = {
            "Put": {
                "TableName": table,
                "ConditionExpression": "attribute_not_exists(PK)",
                "Item": encode(
                    {
                        **key,
                        "key_id": identifier,
                        "team_id": team,
                        "role": role.value,
                        "status": "active",
                        "GSI1PK": team,
                        "GSI1SK": "METADATA",
                    }
                ),
            }
        }
    else:
        names = {"#status": "status"}
        values = {":team": team, ":active": "active", ":yes": True}
        condition = "team_id = :team AND #status = :active AND (attribute_not_exists(is_active) OR is_active = :yes)"
        if limits is not None:
            if limits.expected_limit_nano is None:
                condition += " AND attribute_not_exists(monthly_limit_nano)"
            else:
                condition += " AND monthly_limit_nano = :previous"
                values[":previous"] = int(limits.expected_limit_nano)
            if limits.limit_nano is None:
                update = "REMOVE monthly_limit_nano"
            else:
                month = datetime.now(timezone.utc).strftime("%Y-%m")
                names["#used"] = "committed_" + month
                amount = int(limits.limit_nano)
                values[":limit"] = amount
                update = "SET monthly_limit_nano = :limit"
                if limits.expected_limit_nano is None:
                    client = request.app.state.dynamo
                    try:
                        record = await asyncio.to_thread(
                            client.get_item,
                            TableName=table,
                            Key=encode(key),
                            ConsistentRead=True,
                        )
                        item = record.get("Item", {})
                        if item.get("team_id") != {"S": team}:
                            raise HTTPException(409, "Key unavailable")
                        if item.get("imported_month") != {"S": month}:
                            previous = await asyncio.to_thread(
                                legacy_charges, client, table, team, identifier, month
                            )
                            values.update({":legacy_cost": previous, ":month": month})
                            amount -= previous
                            update += ", imported_month = :month ADD #used :legacy_cost"
                            condition += " AND (attribute_not_exists(imported_month) OR imported_month <> :month)"
                    except (ClientError, BotoCoreError):
                        raise HTTPException(503, "Key history unavailable") from None
                if amount < 0:
                    raise HTTPException(409, "Limit below prior charges")
                values[":ceiling"] = amount
                condition += " AND (attribute_not_exists(#used) OR #used <= :ceiling)"
        elif action == "revoke":
            update = "SET #status = :revoked, is_active = :off"
            values.update({":revoked": "revoked", ":off": False})
        else:
            update = "SET #role = :new"
            names["#role"] = "role"
            condition += " AND #role IN (:old, :legacy)"
            values.update(
                {
                    ":new": role.value,
                    ":old": expected.value,
                    ":legacy": expected.name.lower(),
                }
            )
        write = {
            "Update": {
                "TableName": table,
                "Key": encode(key),
                "ConditionExpression": condition,
                "UpdateExpression": update,
                "ExpressionAttributeNames": names,
                "ExpressionAttributeValues": encode(values),
            }
        }
    audit = {
        "Put": {
            "TableName": table,
            "ConditionExpression": "attribute_not_exists(PK)",
            "Item": encode(
                {
                    "PK": "TEAM#" + team,
                    "SK": "KEY_AUDIT#" + state.request_id,
                    "actor_id": state.key_id,
                    "target_id": identifier,
                    "action": action,
                    **(limits.model_dump() if limits else {}),
                    "new_role": role.value if role else None,
                    "previous_role": expected.value if expected else None,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                }
            ),
        }
    }
    try:
        await asyncio.to_thread(
            request.app.state.dynamo.transact_write_items,
            TransactItems=[actor_check, write, audit],
        )
    except (ClientError, BotoCoreError) as exc:
        if isinstance(exc, ClientError) and any(
            reason.get("Code") == "ConditionalCheckFailed"
            for reason in exc.response.get("CancellationReasons", [])
        ):
            raise HTTPException(409, "Key unavailable or changed") from None
        raise HTTPException(503, "Key change unconfirmed") from None


@router.post("", status_code=201)
async def create_key(body: Grant, request: Request):
    token = generate_virtual_key()
    identifier = lookup_id(token)
    await mutate(request, identifier, "issue", body.role)
    return {"id": identifier, "token": token, "role": body.role.value}


@router.patch("/{identifier}")
async def change_role(identifier: KeyId, body: Change, request: Request):
    await mutate(request, identifier, "role", body.role, body.expected_role)
    return {"id": identifier, "role": body.role.value}


@router.delete("/{identifier}")
async def revoke_key(identifier: KeyId, request: Request):
    await mutate(request, identifier, "revoke")
    return {"id": identifier, "active": False}


@router.put("/{identifier}/limit")
async def change_limit(identifier: KeyId, body: LimitChange, request: Request):
    await mutate(request, identifier, "limit", limits=body)
    return {"id": identifier, "limit_nano": body.limit_nano}
