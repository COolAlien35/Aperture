"""Tenant-scoped virtual-key administration with transactional audit records."""
import asyncio
import os
import re
from datetime import datetime, timezone
from typing import Annotated

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response
from pydantic import BaseModel, ConfigDict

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
        TableName=table_name(), IndexName="team_id-index",
        KeyConditionExpression="GSI1PK = :team AND GSI1SK = :meta",
        ExpressionAttributeValues=encode({":team": team, ":meta": "METADATA"}),
    )
    keys = []
    for page in pages:
        for row in page["Items"]:
            identifier = row.get("key_id", {}).get("S", "")
            if not re.fullmatch(IDENTIFIER, identifier) or row.get("team_id") != {"S": team}:
                continue
            role = Role.from_storage(row.get("role", {}).get("S"))
            active = row.get("status") == {"S": "active"} and row.get("is_active") != {"BOOL": False}
            if role:
                keys.append({"id": identifier, "role": role.value, "active": active,
                             "current": identifier == actor})
    return keys


@router.get("")
async def list_keys(request: Request):
    try:
        return await asyncio.to_thread(list_team_keys, request.app.state.dynamo,
                                       request.state.team_id, request.state.key_id)
    except (ClientError, BotoCoreError):
        raise HTTPException(503, "Key list unavailable") from None


async def mutate(request, identifier, action, role=None, expected=None):
    state = request.state
    if identifier == state.key_id:
        raise HTTPException(409, "Use another administrator key to change this key")
    table = table_name()
    team = state.team_id
    actor_check = {"ConditionCheck": {
        "TableName": table, "Key": encode({"PK": "KEY#" + state.key_id, "SK": "METADATA"}),
        "ConditionExpression": (
            "team_id = :team AND #role IN (:admin, :legacy) AND #status = :active "
            "AND (attribute_not_exists(is_active) OR is_active = :yes)"
        ),
        "ExpressionAttributeNames": {"#role": "role", "#status": "status"},
        "ExpressionAttributeValues": encode({":team": team, ":admin": "Admin", ":legacy": "admin",
                                             ":active": "active", ":yes": True}),
    }}
    key = {"PK": "KEY#" + identifier, "SK": "METADATA"}
    if action == "issue":
        write = {"Put": {
            "TableName": table, "ConditionExpression": "attribute_not_exists(PK)",
            "Item": encode({**key, "key_id": identifier, "team_id": team, "role": role.value,
                            "status": "active", "GSI1PK": team, "GSI1SK": "METADATA"}),
        }}
    else:
        names = {"#status": "status"}
        values = {":team": team, ":active": "active", ":yes": True}
        condition = "team_id = :team AND #status = :active AND (attribute_not_exists(is_active) OR is_active = :yes)"
        if action == "revoke":
            update = "SET #status = :revoked, is_active = :off"
            values.update({":revoked": "revoked", ":off": False})
        else:
            update = "SET #role = :new"
            names["#role"] = "role"
            condition += " AND #role IN (:old, :legacy)"
            values.update({":new": role.value, ":old": expected.value, ":legacy": expected.name.lower()})
        write = {"Update": {
            "TableName": table, "Key": encode(key), "ConditionExpression": condition,
            "UpdateExpression": update, "ExpressionAttributeNames": names,
            "ExpressionAttributeValues": encode(values),
        }}
    audit = {"Put": {
        "TableName": table, "ConditionExpression": "attribute_not_exists(PK)",
        "Item": encode({"PK": "TEAM#" + team, "SK": "KEY_AUDIT#" + state.request_id,
                        "actor_id": state.key_id, "target_id": identifier, "action": action,
                        "new_role": role.value if role else None,
                        "previous_role": expected.value if expected else None,
                        "created_at": datetime.now(timezone.utc).isoformat()}),
    }}
    try:
        await asyncio.to_thread(request.app.state.dynamo.transact_write_items,
                                TransactItems=[actor_check, write, audit])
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
