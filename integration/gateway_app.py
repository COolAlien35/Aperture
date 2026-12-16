"""Test-only Uvicorn entry point. The production image has no endpoint override."""

from socket import gethostname

from gateway.main import app
from gateway.routing import streaming

streaming.ANTHROPIC_API_URL = "http://mock:8080/v1/messages"


@app.middleware("http")
async def report_replica(request, call_next):
    response = await call_next(request)
    response.headers["X-Integration-Replica"] = gethostname()
    return response


__all__ = ["app"]
