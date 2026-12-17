"""
Aperture Gateway — FastAPI application entrypoint.

This is the universal AI gateway that accepts OpenAI-compatible requests
and routes them to upstream LLM providers (Anthropic, OpenAI).

Request pipeline order:
1. request_id generation (here, before any middleware)
2. auth_middleware (Person B)
3. budget_check_middleware (Person B)
4. translator + router (Person A)
5. Reconciliation (Person B hook)
6. Kafka usage event (Person C, fire-and-forget)

See: PRD section 5.1, architecture diagram
"""

import asyncio
import uuid
import time
import logging
from urllib.parse import urlsplit

from fastapi import FastAPI, Request, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.datastructures import MutableHeaders
from fastapi.middleware.cors import CORSMiddleware
import redis.asyncio as redis
import os
import boto3
from botocore.config import Config
from contextlib import asynccontextmanager

from gateway.telemetry import operation, trace
from gateway.observability import ChatMetrics, router as ops_router
from gateway.auth.rbac import can_access_model
from gateway.cache import lookup
from gateway.middleware.admission import (
    REQUEST_SECONDS,
    AdmissionDenied,
    AdmissionLimits,
    ChatAdmission,
    read_chat_body,
    unavailable,
)
from gateway.middleware.auth import auth_middleware
from gateway.middleware.budget import BUDGET_SCRIPT_SHA, budget_check_middleware
from gateway.models import ChatCompletionRequest
from gateway.routing.translator import (
    translate_request_to_anthropic,
)
from gateway.routing.streaming import (
    call_anthropic_non_streaming,
    call_anthropic_streaming,
)
from gateway.routing.circuit_breaker import call_openai_fallback
from gateway.routing.openai_streaming import call_openai_streaming
from gateway.routing.shared import acquire, retry_after
from gateway.routes.governance import router as governance_router
from gateway.routes.dashboard import router as dashboard_router
from gateway.routes.keys import router as keys_router

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Initialize Redis connection pool
    redis_url = os.getenv("REDIS_URL", "redis://localhost:6379")
    app.state.redis = redis.from_url(redis_url, decode_responses=True)
    app.state.chat_limits = AdmissionLimits.from_env()
    app.state.chat_admission = ChatAdmission(app.state.redis, app.state.chat_limits)

    # Initialize DynamoDB client (Team C dependency)
    dynamodb_endpoint = os.getenv(
        "DYNAMODB_ENDPOINT", os.getenv("DYNAMODB_URL", "http://localhost:8001")
    )
    app.state.dynamo = boto3.client(
        "dynamodb",
        endpoint_url=dynamodb_endpoint,
        region_name="us-east-1",
        aws_access_key_id="DUMMYIDEXAMPLE",
        aws_secret_access_key="DUMMYEXAMPLEKEY",
        config=Config(
            connect_timeout=2, read_timeout=3, retries={"total_max_attempts": 2}
        ),
    )

    # Readiness and admission can load the script when Redis becomes reachable.
    app.state.budget_script_sha = BUDGET_SCRIPT_SHA

    app.state.active_requests = set()
    try:
        yield
    finally:
        # Uvicorn cancels over-deadline tasks before sending lifespan shutdown.
        # Give cancellation handlers a bounded chance to release leases.
        try:
            if app.state.active_requests:
                await asyncio.wait(tuple(app.state.active_requests), timeout=2)
        finally:
            try:
                async with asyncio.timeout(2):
                    await app.state.redis.aclose()
            finally:
                app.state.dynamo.close()
        logger.info("Gateway dependency pools closed")


app = FastAPI(
    title="Aperture AI Gateway",
    description="Enterprise AI Gateway & Spend Management Platform",
    version="0.1.0",
    lifespan=lifespan,
    redirect_slashes=False,
)


def dashboard_origins(setting: str) -> list[str]:
    origins = []
    for entry in setting.split(","):
        origin = entry.strip().rstrip("/")
        if not origin:
            continue
        parsed = urlsplit(origin)
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname
            or parsed.username is not None
            or parsed.path
            or parsed.query
            or parsed.fragment
            or "*" in origin
            or any(char.isspace() for char in origin)
        ):
            raise ValueError("DASHBOARD_ORIGINS requires explicit HTTP(S) origins")
        origins.append(origin)
    return origins


app.add_middleware(
    CORSMiddleware,
    allow_origins=dashboard_origins(
        os.getenv("DASHBOARD_ORIGINS", "http://localhost:3000,http://localhost:5173")
    ),
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID", "X-Latency-Ms", "Retry-After"],
)

app.include_router(governance_router)
app.include_router(dashboard_router)
app.include_router(keys_router)
app.include_router(ops_router)


@app.exception_handler(RequestValidationError)
async def invalid_request(_request: Request, _error: RequestValidationError):
    return JSONResponse({"detail": "Invalid request parameters"}, status_code=422)


# ──────────────────────────────────────────────
# Middleware: request_id generation
# Per design decision #8 — generated ONCE at request start,
# before auth or budget middleware, so retries/reconciliation
# share the same ID.
#
# B and C: read this from request.state.request_id
# ──────────────────────────────────────────────
class RequestMetadata:
    """Forward ASGI sends directly so streaming backpressure reaches the provider."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        application = scope.get("app")
        shared = getattr(application, "state", None)
        if getattr(shared, "draining", False) and scope["path"] != "/health/live":
            response = JSONResponse(
                {"status": "draining"},
                status_code=503,
                headers={"Retry-After": "3", "Cache-Control": "no-store"},
            )
            return await response(scope, receive, send)
        active = getattr(shared, "active_requests", None)
        task = asyncio.current_task()
        if active is not None:
            active.add(task)
        try:
            return await self.handle_http(scope, receive, send)
        finally:
            if active is not None:
                active.discard(task)

    async def handle_http(self, scope, receive, send):
        state = scope.setdefault("state", {})
        state["request_id"] = str(uuid.uuid4())
        state["start_time"] = time.time()
        started = time.monotonic()

        chat = scope["method"] == "POST" and scope["path"] == "/v1/chat/completions"
        metrics = ChatMetrics(started) if chat else None
        response_started = False

        async def send_with_metadata(message):
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = state["request_id"]
                headers["X-Latency-Ms"] = f"{(time.monotonic() - started) * 1000:.1f}"
                if metrics:
                    metrics.start(message["status"], headers)
            await send(message)
            if metrics and message["type"] == "http.response.body":
                metrics.sent(state)

        if not metrics:
            return await self.app(scope, receive, send_with_metadata)
        with operation(
            "gateway",
            "chat",
            kind=trace.SpanKind.SERVER,
            request_id=state["request_id"],
        ) as record:
            try:
                async with asyncio.timeout(REQUEST_SECONDS):
                    await self.app(scope, receive, send_with_metadata)
                record["status"] = metrics.status
                if metrics.status >= 400:
                    record["outcome"] = "error" if metrics.status >= 500 else "rejected"
                elif metrics.opened is not None:
                    record["outcome"] = state.get("stream_status", "partial")
            except TimeoutError:
                record["outcome"] = "timeout"
                if response_started:
                    raise
                response = AdmissionDenied(
                    504, "chat_timeout", "Chat request timed out"
                ).response()
                await response(scope, receive, send_with_metadata)
            finally:
                lease = state.pop("chat_lease", None)
                if lease is not None:
                    manager, keys, request_id = lease
                    await manager.release(keys, request_id)
                metrics.finish(state)


app.add_middleware(RequestMetadata)


# ──────────────────────────────────────────────
# Health check — for Docker healthchecks and manual testing
# ──────────────────────────────────────────────
@app.get("/health")
async def health():
    return {
        "status": "ok",
        "circuit_breaker": {"scope": "provider_model", "storage": "redis"},
    }


# ──────────────────────────────────────────────
# Models listing endpoint — OpenAI-compatible
# ──────────────────────────────────────────────
@app.get("/v1/models")
async def list_models():
    """
    OpenAI-compatible models discovery endpoint.
    Allows SDKs, Cursor, Continue, and dashboards to list available models.
    """
    from gateway.routing.translator import MODEL_MAP

    model_list = []
    seen = set()
    for alias in MODEL_MAP.keys():
        if alias not in seen:
            model_list.append(
                {
                    "id": alias,
                    "object": "model",
                    "created": 1700000000,
                    "owned_by": "aperture",
                }
            )
            seen.add(alias)
    for target in MODEL_MAP.values():
        if target not in seen:
            model_list.append(
                {
                    "id": target,
                    "object": "model",
                    "created": 1700000000,
                    "owned_by": "anthropic",
                }
            )
            seen.add(target)

    return {"object": "list", "data": model_list}


# ──────────────────────────────────────────────
# Main endpoint — OpenAI-compatible chat completions
# PRD 5.1: Universal API Endpoint
# ──────────────────────────────────────────────
@app.post("/v1/chat/completions")
async def chat_completions(request: Request):
    """
    OpenAI-compatible chat completions endpoint.

    Full pipeline:
    1. request_id already set by middleware above
    2. Auth middleware (Person B) — resolves identity
    3. Budget check middleware (Person B) — reserves estimated cost
    4. Circuit breaker check — route to Anthropic or OpenAI fallback
    5. Translate to provider format, call provider, translate response
    6. Reconciliation (Person B hook, in streaming.py finally block)
    7. Publish usage event to Kafka (Person C) — fire-and-forget
    """
    request = await auth_middleware(request)

    try:
        limits = getattr(request.app.state, "chat_limits", AdmissionLimits())
        body = await read_chat_body(request, limits.body_bytes)
        chat_request = ChatCompletionRequest(**body)
    except AdmissionDenied as exc:
        return exc.response()
    except (ValueError, TypeError):
        return JSONResponse(
            content={
                "error": {
                    "message": "Invalid chat completion request.",
                    "type": "invalid_request_error",
                    "code": "invalid_request",
                }
            },
            status_code=400,
        )

    original_model = chat_request.model
    is_streaming = chat_request.stream

    # ── Step 6: Translate to Anthropic format ──
    try:
        anthropic_payload = translate_request_to_anthropic(body)
    except ValueError as e:
        logger.warning("Translation error: %s", type(e).__name__)
        return JSONResponse(
            content={
                "error": {
                    "message": "Unsupported model. See /v1/models for available models.",
                    "type": "invalid_request_error",
                    "code": "invalid_model",
                }
            },
            status_code=400,
        )

    if not can_access_model(request.state.role, original_model):
        return JSONResponse(
            content={"error": {"message": "Model access denied", "code": "forbidden"}},
            status_code=403,
        )

    try:
        await admit_chat(request)
    except AdmissionDenied as exc:
        return exc.response()

    async with lookup(request, chat_request, anthropic_payload) as (hit, entry):
        if hit is not None:
            return hit
        response = await dispatch(
            request, body, anthropic_payload, original_model, is_streaming
        )
        if entry is not None:
            response.headers["X-Aperture-Cache"] = "miss"
            if (
                request.state.billing_route[0] == "anthropic"
                and getattr(request.state, "settlement_pending", True) is False
            ):
                entry.save(response)
        return response


async def admit_chat(request):
    admission = getattr(request.app.state, "chat_admission", None)
    if admission is None:
        raise unavailable()
    await admission.acquire(request)


async def dispatch(request, body, anthropic_payload, original_model, is_streaming):
    store = getattr(request.app.state, "redis", None)
    permit = await acquire(store, "anthropic", anthropic_payload["model"])
    use_fallback = permit is None
    limit = anthropic_payload["max_tokens"]
    if permit is None:
        from gateway.routing.translator import MODEL_MAP
        from gateway.routing.circuit_breaker import OPENAI_API_KEY

        if original_model not in MODEL_MAP or not OPENAI_API_KEY:
            if is_streaming:
                return JSONResponse(
                    content={
                        "error": {
                            "message": "Streaming provider unavailable",
                            "type": "server_error",
                            "code": "streaming_unavailable",
                        }
                    },
                    status_code=503,
                )
            raise HTTPException(503, "No compatible fallback available")
        permit = await acquire(store, "openai", original_model)
        if permit is None:
            raise HTTPException(503, "Providers temporarily unavailable")
        body = {name: value for name, value in body.items() if value is not None}
        if "max_completion_tokens" not in body:
            body["max_tokens"] = limit
        request.state.billing_route = ("openai", original_model, limit)
    else:
        request.state.billing_route = ("anthropic", anthropic_payload["model"], limit)
    try:
        request = await budget_check_middleware(request)
    except Exception:
        await permit.finish(0)
        raise

    request.state.provider_permit = permit
    try:
        if is_streaming:
            if use_fallback:
                return await call_openai_streaming(request, body)
            return await call_anthropic_streaming(
                request, anthropic_payload, original_model
            )
        if use_fallback:
            response = await call_openai_fallback(request, body)
        else:
            response = await call_anthropic_non_streaming(
                request, anthropic_payload, original_model
            )
        retry_hint = retry_after(
            response.headers.get("Retry-After"), response.status_code
        )
        if retry_hint:
            await permit.finish(response.status_code, retry_seconds=retry_hint)
        else:
            await permit.finish(response.status_code)
        return response
    except Exception:
        await permit.finish(500)
        logger.error("Provider dispatch failed")
        return JSONResponse(
            content={
                "error": {
                    "message": "Internal gateway error.",
                    "type": "server_error",
                    "code": "internal_error",
                }
            },
            status_code=500,
        )
