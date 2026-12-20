"""Change CPython scheduling only during isolated, homogeneous bursts."""

import sys
from starlette.datastructures import MutableHeaders
from starlette.responses import Response
from request_gateway import app as upstream

baseline = sys.getswitchinterval()
intervals = {"default": baseline, "1ms": 0.001, "2ms": 0.002}
active = 0


async def app(scope, receive, send):
    global active
    if scope["type"] != "http" or scope["path"] != "/v1/chat/completions":
        return await upstream(scope, receive, send)
    name = (
        dict(scope["headers"]).get(b"x-fixture-switch", b"").decode("ascii", "replace")
    )
    if name not in intervals:
        return await Response(status_code=400)(scope, receive, send)
    target = intervals[name]
    if active and sys.getswitchinterval() != target:
        return await Response(status_code=409)(scope, receive, send)
    # No await between checking and updating the single Uvicorn loop's counter.
    if not active:
        sys.setswitchinterval(target)
    active += 1

    async def emit(message):
        if message["type"] == "http.response.start":
            MutableHeaders(scope=message)["X-Fixture-Switch-Us"] = str(
                round(sys.getswitchinterval() * 1e6)
            )
        await send(message)

    try:
        await upstream(scope, receive, emit)
    finally:
        active -= 1
        if not active:
            sys.setswitchinterval(baseline)
