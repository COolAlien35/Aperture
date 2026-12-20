import asyncio
import hashlib
import os
from uuid import uuid4
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from threading import Event

from fastapi import HTTPException, Request
from redis.exceptions import NoScriptError

from gateway.telemetry import operation, traceparent
from gateway.budget.ledger import Hold, encode, get_price
from gateway.budget.policy import BudgetPolicyConflict, monthly_amounts

BUDGET_SCRIPT = (
    Path(__file__).resolve().parents[1] / "redis_scripts" / "budget_script.lua"
).read_text()
BUDGET_SCRIPT_SHA = hashlib.sha1(
    BUDGET_SCRIPT.encode(), usedforsecurity=False
).hexdigest()
RECOVERED_BUDGET_SECONDS = 60


async def recover_budget(redis, client, table, hold, cache_key):
    """Rebuild an advisory balance for this month from a consistent ledger read."""
    response = await asyncio.to_thread(
        client.get_item,
        TableName=table,
        Key=encode(hold.key("BUDGET#" + hold.month)),
        ConsistentRead=True,
    )
    try:
        available = monthly_amounts(response.get("Item", {}))["available_nano"]
    except BudgetPolicyConflict:
        raise HTTPException(503, "Budget policy unavailable") from None
    await redis.set(
        cache_key, str(Decimal(available).scaleb(-9)), ex=RECOVERED_BUDGET_SECONDS
    )
    return available >= hold.amount


async def budget_check_middleware(request: Request) -> Request:
    """Redis screens requests. Only DynamoDB can authorize dispatch."""
    redis = getattr(request.app.state, "redis", None)
    sha = getattr(request.app.state, "budget_script_sha", None)
    team = getattr(request.state, "team_id", None)
    if redis is None or not sha or not team:
        raise HTTPException(503, "Budget admission unavailable")

    provider, model, limit = request.state.billing_route
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    hold = Hold(
        team,
        str(uuid4()),
        provider,
        model,
        month,
        limit,
        get_price(provider, model),
        request.state.key_id,
        traceparent=traceparent(),
        authorized_role=getattr(request.state, "role", None),
        request_id=request.state.request_id,
    )
    usage_key = f"usage:{team}:{month}"
    recovered_key = f"budget:recovered:{team}:{month}"
    table = os.getenv("DYNAMODB_TABLE", "aperture_data")
    try:
        with operation("gateway", "redis.preflight"):
            arguments = (
                sha,
                3,
                usage_key,
                f"budget:limit:{team}",
                recovered_key,
                "CHECK",
                str(hold.dollars),
            )
            try:
                result = await redis.evalsha(*arguments)
            except NoScriptError:
                await redis.script_load(BUDGET_SCRIPT)
                result = await redis.evalsha(*arguments)
            if result == -2:
                result = int(
                    await recover_budget(
                        redis, request.app.state.dynamo, table, hold, recovered_key
                    )
                )
        if result == 0:
            raise HTTPException(402, "Team budget exceeded")
        if result != 1:
            raise HTTPException(503, "Budget policy unavailable")
        client = request.app.state.dynamo
        key_limit = getattr(request.state, "key_limit", None)
        cancelled = Event()

        def reserve_and_mark():
            # Keep both writes on one worker, with distinct acknowledgements.
            with operation("gateway", "dynamodb.reserve"):
                hold.reserve(client, table, key_limit)
            if cancelled.is_set():
                return
            with operation("gateway", "dynamodb.dispatch_intent"):
                hold.mark_dispatch(client, table)

        try:
            await asyncio.to_thread(reserve_and_mark)
        except asyncio.CancelledError:
            # Cancelling the await cannot interrupt an in-flight DynamoDB call.
            cancelled.set()
            raise
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(503, "Budget reservation unconfirmed") from None

    request.state.budget_hold = hold
    request.state.budget_table = table
    request.state.reservation_usage_key = usage_key
    request.state.reserved = True
    request.state.estimated_cost = hold.dollars
    return request
