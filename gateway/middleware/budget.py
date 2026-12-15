from datetime import datetime, timezone

from fastapi import HTTPException, Request
from redis.exceptions import RedisError

from gateway.budget.cost_estimation import estimate_cost


async def budget_check_middleware(request: Request) -> Request:
    """Allow dispatch only after Redis confirms a reservation for the tenant."""
    redis_client = getattr(request.app.state, "redis", None)
    script_sha = getattr(request.app.state, "budget_script_sha", None)
    team_id = getattr(request.state, "team_id", None)
    if redis_client is None or not script_sha or not team_id:
        raise HTTPException(status_code=503, detail="Budget admission unavailable")

    body = await request.json()
    max_tokens = body.get("max_tokens") or body.get("max_completion_tokens")
    estimated_cost = estimate_cost(
        body["model"], prompt_tokens=50, requested_max_tokens=max_tokens
    )
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    usage_key = f"usage:{team_id}:{month}"
    try:
        result = await redis_client.evalsha(
            script_sha, 2, usage_key, f"budget:limit:{team_id}",
            "RESERVE", str(estimated_cost),
        )
    except RedisError:
        raise HTTPException(status_code=503, detail="Budget admission unavailable") from None

    if result == 0:
        raise HTTPException(status_code=402, detail="Team budget exceeded")
    if result != 1:
        raise HTTPException(status_code=503, detail="Budget policy unavailable")

    request.state.reservation_usage_key = usage_key
    request.state.reserved = True
    request.state.estimated_cost = estimated_cost
    return request
