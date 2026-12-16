import asyncio
import os
from datetime import datetime, timezone

from fastapi import HTTPException, Request

from gateway.telemetry import operation, traceparent
from gateway.budget.ledger import Hold, get_price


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
        request.state.request_id,
        provider,
        model,
        month,
        limit,
        get_price(provider, model),
        request.state.key_id,
        traceparent=traceparent(),
    )
    usage_key = f"usage:{team}:{month}"
    table = os.getenv("DYNAMODB_TABLE", "aperture_data")
    try:
        with operation("gateway", "redis.preflight"):
            result = await redis.evalsha(
                sha, 2, usage_key, f"budget:limit:{team}", "CHECK", str(hold.dollars)
            )
        if result == 0:
            raise HTTPException(402, "Team budget exceeded")
        if result != 1:
            raise HTTPException(503, "Budget policy unavailable")
        with operation("gateway", "dynamodb.reserve"):
            await asyncio.to_thread(
                hold.reserve,
                request.app.state.dynamo,
                table,
                getattr(request.state, "key_limit", None),
            )
        with operation("gateway", "dynamodb.dispatch_intent"):
            await asyncio.to_thread(hold.mark_dispatch, request.app.state.dynamo, table)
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
