from fastapi import Request, HTTPException
import logging
import os

from gateway.auth.key_management import get_key_metadata
from gateway.auth.rbac import Role

logger = logging.getLogger(__name__)


async def auth_middleware(request: Request) -> Request:
    """
    Authenticate the incoming request using virtual API keys.
    """
    auth_header = request.headers.get("Authorization")
    if not auth_header or not auth_header.startswith("Bearer "):
        raise HTTPException(
            status_code=401, detail="Missing or invalid Authorization header"
        )

    key_id = auth_header.removeprefix("Bearer ")

    # Use the real clients initialized in lifespan
    redis_client = getattr(request.app.state, "redis", None)
    dynamo_client = getattr(request.app.state, "dynamo", None)

    if dynamo_client is None:
        raise HTTPException(status_code=503, detail="DynamoDB client not initialized")

    try:
        metadata = await get_key_metadata(
            redis_client,
            dynamo_client,
            os.getenv("DYNAMODB_TABLE", "aperture_data"),
            key_id,
        )
    except Exception:
        logger.error("Virtual-key lookup unavailable")
        raise HTTPException(
            status_code=503, detail="Internal server error during authentication"
        ) from None

    if not metadata:
        raise HTTPException(status_code=401, detail="Invalid or revoked API key")

    role = Role.from_storage(metadata.get("role"))
    if role is None or not metadata.get("team_id"):
        raise HTTPException(status_code=403, detail="Invalid key permissions")

    request.state.key_limit = metadata.get("monthly_limit_nano")
    request.state.key_id = metadata["key_id"]
    request.state.team_id = metadata["team_id"]
    request.state.role = role.value

    return request
