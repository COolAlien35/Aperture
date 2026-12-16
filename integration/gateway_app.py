"""Test-only Uvicorn entry point. The production image has no endpoint override."""

from socket import gethostname

from botocore.exceptions import ClientError, ReadTimeoutError

from gateway.budget.ledger import Hold
from gateway.main import app
from gateway.routing import streaming

streaming.ANTHROPIC_API_URL = "http://mock:8080/v1/messages"
reserve = Hold.reserve


def reserve_with_fixture_fault(hold, client, table, key_limit=None):
    # Only the disposable test entry point injects failures. The timeout
    # case commits a real hold before simulating a lost acknowledgement.
    if hold.team == "reservation-conflict":
        raise ClientError(
            {
                "Error": {"Code": "TransactionCanceledException"},
                "CancellationReasons": [{"Code": "TransactionConflict"}],
            },
            "TransactWriteItems",
        )
    reserve(hold, client, table, key_limit)
    if hold.team == "reservation-lost-ack":
        raise ReadTimeoutError(endpoint_url="http://dynamo:8000")


Hold.reserve = reserve_with_fixture_fault


@app.middleware("http")
async def report_replica(request, call_next):
    response = await call_next(request)
    response.headers["X-Integration-Replica"] = gethostname()
    return response


__all__ = ["app"]
