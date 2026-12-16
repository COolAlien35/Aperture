"""Per-process chat metrics and dependency probes. Never label by caller input."""

import asyncio
import hmac
import os
import time

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import Counter, Gauge, Histogram, generate_latest
from prometheus_client.exposition import CONTENT_TYPE_LATEST

from gateway.budget.ledger import get_price
from gateway.metrics import registry
from gateway.middleware.budget import BUDGET_SCRIPT
from gateway.routing import streaming
from gateway.routing.translator import MODEL_MAP

router = APIRouter()
requests = Counter(
    "aperture_requests", "Chat requests by HTTP status", ["status"], registry=registry
)
cache = Counter("aperture_cache", "Chat cache results", ["result"], registry=registry)
active = Gauge("aperture_active_streams", "Open SSE responses", registry=registry)
streams = Counter("aperture_streams", "Stream outcomes", ["outcome"], registry=registry)


def duration(name, description):
    return Histogram(
        "aperture_" + name + "_seconds",
        description,
        registry=registry,
        buckets=(
            0.005,
            0.01,
            0.025,
            0.05,
            0.1,
            0.25,
            0.5,
            1,
            2,
            5,
            10,
            30,
            60,
            120,
            300,
        ),
    )


headers_latency = duration("response_start", "Chat arrival to response headers")
total = duration("request", "Chat lifetime including cleanup")
first_text = duration("first_text", "Chat arrival to first delivered text delta")
stream_time = duration("stream", "SSE response start through cleanup")


class ChatMetrics:
    def __init__(self, started):
        self.started = started
        self.status = 500
        self.opened = None
        self.text_sent = False

    def start(self, status, headers):
        self.status = status
        now = time.monotonic()
        headers_latency.observe(now - self.started)
        result = headers.get("X-Aperture-Cache")
        if result in ("hit", "miss"):
            cache.labels(result).inc()
        if headers.get("content-type", "").split(";")[0] == "text/event-stream":
            self.opened = now
            active.inc()

    def sent(self, state):
        if self.opened is not None and not self.text_sent and state.get("sending_text"):
            first_text.observe(time.monotonic() - self.started)
            self.text_sent = True

    def finish(self, state):
        now = time.monotonic()
        requests.labels(str(self.status)).inc()
        total.observe(now - self.started)
        if self.opened is not None:
            active.dec()
            stream_time.observe(now - self.opened)
            streams.labels(state.get("stream_status", "partial")).inc()


def authorize(request: Request):
    token = os.getenv("APERTURE_OPS_TOKEN", "")
    supplied = request.headers.get("authorization", "")
    if len(token) < 32 or not hmac.compare_digest(
        supplied.encode(), ("Bearer " + token).encode()
    ):
        raise HTTPException(404)


@router.get(
    "/internal/metrics", dependencies=[Depends(authorize)], include_in_schema=False
)
def metrics():
    return Response(
        generate_latest(registry),
        headers={"Content-Type": CONTENT_TYPE_LATEST, "Cache-Control": "no-store"},
    )


def configured():
    if streaming.ANTHROPIC_API_KEY.strip():
        for model in set(MODEL_MAP.values()):
            try:
                get_price("anthropic", model)
                return True
            except HTTPException:
                continue
    return False


async def table_available(state):
    # A timed-out boto3 call keeps running in its thread. Share that call until
    # it actually finishes, even when the probing HTTP client disconnects.
    task = getattr(state, "table_probe", None)
    if task is None or task.done():

        async def describe():
            try:
                result = await asyncio.to_thread(
                    state.dynamo.describe_table,
                    TableName=os.getenv("DYNAMODB_TABLE", "aperture_data"),
                )
                return result["Table"]["TableStatus"] in ("ACTIVE", "UPDATING")
            except Exception:
                return False

        task = state.table_probe = asyncio.create_task(describe())
    return await asyncio.shield(task)


async def dependencies(state):
    async def redis_ready():
        sha = state.budget_script_sha
        if not sha or not await state.redis.ping():
            return False
        if (await state.redis.script_exists(sha))[0]:
            return True
        return await state.redis.script_load(BUDGET_SCRIPT) == sha

    async def check(probe):
        try:
            return await asyncio.wait_for(probe, timeout=1)
        except Exception:
            return False

    redis_ok, table_ok = await asyncio.gather(
        check(redis_ready()), check(table_available(state))
    )
    return {"redis": redis_ok, "dynamodb": table_ok, "primary_config": configured()}


@router.get("/health/live")
async def live():
    return {"status": "ok"}


@router.get("/health/ready")
async def ready(request: Request):
    ok = all((await dependencies(request.app.state)).values())
    return JSONResponse(
        {"status": "ready" if ok else "unavailable"},
        200 if ok else 503,
        headers={"Cache-Control": "no-store"},
    )


@router.get(
    "/internal/dependencies", dependencies=[Depends(authorize)], include_in_schema=False
)
async def details(request: Request):
    return JSONResponse(
        await dependencies(request.app.state), headers={"Cache-Control": "no-store"}
    )
