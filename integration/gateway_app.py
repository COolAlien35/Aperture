"""Test-only Uvicorn entry point. The production image has no endpoint override."""

from gateway.main import app
from gateway.routing import streaming

streaming.ANTHROPIC_API_URL = "http://mock:8080/v1/messages"

__all__ = ["app"]
