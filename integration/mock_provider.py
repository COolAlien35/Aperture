"""Deterministic provider responses for the isolated Compose network."""

import asyncio
import json

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse

app = FastAPI()
calls = {"stream": 0, "json": 0}
response_gate: asyncio.Event | None = None


@app.get("/calls")
async def counts():
    return calls


@app.put("/response-gate")
async def pause_responses():
    global response_gate
    if response_gate is not None:
        raise HTTPException(409, "Response gate already active")
    response_gate = asyncio.Event()
    return calls


@app.delete("/response-gate")
async def release_responses():
    global response_gate
    if response_gate is not None:
        response_gate.set()
        response_gate = None
    return calls


@app.post("/v1/messages")
async def messages(body: dict):
    stream = body.get("stream", False)
    calls["stream" if stream else "json"] += 1
    if body.get("model") != "claude-sonnet-4-6" or body.get("max_tokens") != 10:
        raise HTTPException(400, "Unexpected translated request")
    gate = response_gate
    if not stream:
        if gate is not None:
            await asyncio.wait_for(gate.wait(), timeout=30)
        return {
            "content": [{"type": "text", "text": "fixture"}],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 10, "output_tokens": 3},
        }

    async def events():
        for event in [
            {"type": "message_start", "message": {"usage": {"input_tokens": 10}}},
            {
                "type": "content_block_delta",
                "delta": {"type": "text_delta", "text": "fixture"},
            },
            {
                "type": "message_delta",
                "delta": {"stop_reason": "end_turn"},
                "usage": {"output_tokens": 3},
            },
            {"type": "message_stop"},
        ]:
            yield f"data: {json.dumps(event)}\n\n"
            if event["type"] == "message_start" and gate is not None:
                await asyncio.wait_for(gate.wait(), timeout=30)

    return StreamingResponse(events(), media_type="text/event-stream")
