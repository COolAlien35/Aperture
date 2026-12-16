"""Deterministic provider responses for the isolated Compose network."""

import json

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse

app = FastAPI()
calls = {"stream": 0, "json": 0}


@app.get("/calls")
async def counts():
    return calls


@app.post("/v1/messages")
async def messages(body: dict):
    stream = body.get("stream", False)
    calls["stream" if stream else "json"] += 1
    if body.get("model") != "claude-sonnet-4-6" or body.get("max_tokens") != 10:
        raise HTTPException(400, "Unexpected translated request")
    if not stream:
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

    return StreamingResponse(events(), media_type="text/event-stream")
