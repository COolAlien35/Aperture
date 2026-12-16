import asyncio
import os
from datetime import datetime, timezone
from decimal import Decimal
from gateway.budget.ledger import encode
from gateway.budget.policy import BudgetPolicyConflict, monthly_amounts, usd_to_nano
from gateway.budget.resolution import Resolution, resolve
from fastapi import APIRouter, Request, HTTPException, Path
from typing import Annotated, List, Optional
import logging

from gateway.models.governance import (
    BudgetRequestCreate,
    BudgetApprovalDecision,
    BudgetRequestItem,
)
from gateway.budget.governance import (
    create_budget_request,
    list_budget_requests,
    approve_budget_request,
    deny_budget_request,
)
from gateway.middleware.auth import auth_middleware
from gateway.auth.rbac import Role

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/governance", tags=["Governance"])
BudgetRequestKey = Annotated[str, Path(pattern=r"^REQUEST#[^/]+$", max_length=128)]


# Dependency to ensure auth
async def require_auth(request: Request) -> Request:
    return await auth_middleware(request)


def authenticated_team(request: Request, requested_team: Optional[str]) -> str:
    team = request.state.team_id
    if not team or (requested_team is not None and requested_team != team):
        raise HTTPException(status_code=403, detail="Team access denied")
    return team


def require_admin_or_lead(request: Request):
    role = getattr(request.state, "role", "").lower()
    if role not in ["admin", "team lead"]:
        raise HTTPException(
            status_code=403,
            detail="Forbidden: Only Admin or Team Lead can perform this action",
        )


def require_admin(request: Request):
    if request.state.role != Role.ADMIN:
        raise HTTPException(403, "Administrator access required")


@router.post("/budget-requests", response_model=BudgetRequestItem, status_code=201)
async def submit_budget_request(body: BudgetRequestCreate, request: Request):
    """Developer submits a request to raise their team's budget limit."""
    request = await require_auth(request)
    team_id = request.state.team_id
    requester_id = request.state.key_id

    if not body.reason or not body.reason.strip():
        raise HTTPException(
            status_code=400, detail="A reason is required for a budget request"
        )

    dynamo_client = getattr(request.app.state, "dynamo", None)
    if not dynamo_client:
        raise HTTPException(status_code=503, detail="Budget requests unavailable")

    try:
        requested_nano = usd_to_nano(str(body.requested_limit))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    table = os.getenv("DYNAMODB_TABLE", "aperture_data")
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    try:
        row = await asyncio.to_thread(
            dynamo_client.get_item,
            TableName=table,
            Key=encode({"PK": f"TEAM#{team_id}", "SK": f"BUDGET#{month}"}),
            ConsistentRead=True,
        )
        limit_nano = sum(monthly_amounts(row.get("Item", {})).values())
    except BudgetPolicyConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception:
        raise HTTPException(
            status_code=503, detail="Monthly budget unavailable"
        ) from None
    current_limit = float(Decimal(limit_nano).scaleb(-9))
    if requested_nano <= limit_nano:
        raise HTTPException(
            status_code=400,
            detail=f"Requested limit must be greater than current limit ({current_limit})",
        )

    try:
        item = await create_budget_request(
            dynamo_client,
            table,
            team_id,
            requester_id,
            current_limit,
            body.requested_limit,
            body.reason,
        )
        return item
    except Exception:
        logger.error("Budget request creation unavailable")
        raise HTTPException(503, "Budget request creation unavailable") from None


@router.get("/budget-requests", response_model=List[BudgetRequestItem])
async def get_budget_requests(
    request: Request, status: Optional[str] = None, team_id: Optional[str] = None
):
    """List pending budget requests."""
    request = await require_auth(request)
    team_id = authenticated_team(request, team_id)
    require_admin_or_lead(request)

    dynamo_client = getattr(request.app.state, "dynamo", None)
    try:
        items = await list_budget_requests(
            dynamo_client, os.getenv("DYNAMODB_TABLE", "aperture_data"), status, team_id
        )
        return items
    except Exception:
        logger.error("Budget request list unavailable")
        raise HTTPException(503, "Budget request list unavailable") from None


@router.post(
    "/budget-requests/{team_id}/{timestamp_sk}/approve",
    response_model=BudgetRequestItem,
)
async def approve_request(
    team_id: str,
    timestamp_sk: BudgetRequestKey,
    body: BudgetApprovalDecision,
    request: Request,
):
    """Admin approves a budget request, atomically increasing the monthly ledger limit."""
    request = await require_auth(request)
    team_id = authenticated_team(request, team_id)
    require_admin(request)

    dynamo_client = getattr(request.app.state, "dynamo", None)
    redis_client = getattr(request.app.state, "redis", None)
    approver_id = request.state.key_id

    try:
        item = await approve_budget_request(
            dynamo_client,
            redis_client,
            os.getenv("DYNAMODB_TABLE", "aperture_data"),
            team_id,
            timestamp_sk,
            approver_id,
            body.decision_reason,
            enforce_actor=True,
        )
        return item
    except BudgetPolicyConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError:
        raise HTTPException(
            status_code=404, detail="Budget request unavailable"
        ) from None
    except Exception:
        logger.error("Budget approval unavailable")
        raise HTTPException(503, "Budget approval unavailable") from None


@router.post(
    "/budget-requests/{team_id}/{timestamp_sk}/deny", response_model=BudgetRequestItem
)
async def deny_request(
    team_id: str,
    timestamp_sk: BudgetRequestKey,
    body: BudgetApprovalDecision,
    request: Request,
):
    """Admin denies a budget request."""
    request = await require_auth(request)
    team_id = authenticated_team(request, team_id)
    require_admin(request)

    dynamo_client = getattr(request.app.state, "dynamo", None)
    approver_id = request.state.key_id

    try:
        item = await deny_budget_request(
            dynamo_client,
            os.getenv("DYNAMODB_TABLE", "aperture_data"),
            team_id,
            timestamp_sk,
            approver_id,
            body.decision_reason,
            enforce_actor=True,
        )
        return item
    except BudgetPolicyConflict as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError:
        raise HTTPException(
            status_code=404, detail="Budget request unavailable"
        ) from None
    except Exception:
        logger.error("Budget denial unavailable")
        raise HTTPException(503, "Budget denial unavailable") from None


from gateway.models.forecasting import ForecastResponse
from gateway.budget.forecasting import calculate_forecast


@router.get("/forecast/{team_id}", response_model=ForecastResponse)
async def get_forecast(team_id: str, request: Request):
    """Predictive overage forecasting for a team's budget."""
    request = await require_auth(request)
    team_id = authenticated_team(request, team_id)
    require_admin_or_lead(request)

    redis_client = getattr(request.app.state, "redis", None)

    current_limit = 50.0
    current_spend = 0.0

    if redis_client:
        try:
            dynamic = await redis_client.get(f"budget:limit:{team_id}")
            if dynamic:
                current_limit = float(dynamic)

            # Fetch current month spend
            from datetime import datetime, timezone

            current_month = datetime.now(timezone.utc).strftime("%Y-%m")
            usage_key = f"usage:{team_id}:{current_month}"
            spend = await redis_client.get(usage_key)
            if spend:
                current_spend = float(spend)
        except Exception:
            logger.warning("Forecast cache unavailable")

    # For Phase 2 implementation, if we don't have a real 7d spend,
    # we simulate a realistic burn rate based on current spend for demo purposes.
    # In production, Person C's DynamoDB aggregates would be queried here.
    trailing_7d_spend = current_spend * 0.4 if current_spend > 0 else 10.5

    return await calculate_forecast(
        team_id=team_id,
        current_spend=current_spend,
        trailing_7d_spend=trailing_7d_spend,
        budget_limit=current_limit,
    )


from gateway.models.summary import SpendSummaryResponse
from gateway.budget.summary import generate_spend_summary


@router.get("/summary/{team_id}", response_model=SpendSummaryResponse)
async def get_spend_summary(team_id: str, request: Request):
    """Generates a plain-language spend summary for the dashboard."""
    request = await require_auth(request)
    team_id = authenticated_team(request, team_id)
    require_admin_or_lead(request)

    redis_client = getattr(request.app.state, "redis", None)

    current_spend = 0.0
    previous_spend = 0.0

    # In a full implementation, we'd query DynamoDB aggregates here for previous month
    # For Phase 2, we fetch current from Redis and mock a realistic previous spend for demo
    if redis_client:
        try:
            from datetime import datetime, timezone

            now = datetime.now(timezone.utc)
            current_month = now.strftime("%Y-%m")

            spend = await redis_client.get(f"usage:{team_id}:{current_month}")
            if spend:
                current_spend = float(spend)
        except Exception:
            pass

    # Mock data for demonstration purposes as specified in Phase 2
    previous_spend = current_spend * 0.85 if current_spend > 0 else 1076.00
    if current_spend == 0:
        current_spend = 1240.00

    return generate_spend_summary(
        team_id=team_id,
        period="2026-09",
        total_spend=current_spend,
        previous_period_spend=previous_spend,
        top_model_by_spend="claude-3-sonnet-20240229",
        top_model_spend_pct=60.0,
        top_spender_by_key_or_user="sk-gw-alice",
        top_spender_spend_pct=42.5,
    )


@router.post("/holds/{attempt_id}/resolve")
async def resolve_hold(attempt_id: str, body: Resolution, request: Request):
    request = await require_auth(request)
    require_admin(request)
    team = authenticated_team(request, None)
    try:
        return await asyncio.to_thread(
            resolve,
            request.app.state.dynamo,
            os.getenv("DYNAMODB_TABLE", "aperture_data"),
            team,
            attempt_id,
            request.state.key_id,
            body,
            enforce_actor=True,
        )
    except HTTPException:
        raise
    except Exception:
        logger.error("Hold resolution could not be confirmed")
        raise HTTPException(503, "Resolution unconfirmed") from None
