"""Deterministic provider responses for the isolated Compose network."""

import asyncio
import json

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

app = FastAPI()
calls = {"stream": 0, "json": 0}
response_gate: asyncio.Event | None = None
stream_state = {"active": 0, "unfinished": 0, "fallback_calls": 0}
journal = []


@app.get("/attempts")
async def dispatch_journal():
    return journal


def completed_charge(entry):
    # This tariff belongs to the mock provider. It does not read gateway prices or the ledger.
    entry.update(input_tokens=10, output_tokens=3, cost_nano=10 * 2 + 3 * 7)


@app.get("/calls")
async def counts():
    return calls


@app.get("/stream-state")
async def stream_lifecycle():
    return stream_state


@app.post("/fallback")
async def unexpected_fallback():
    stream_state["fallback_calls"] += 1
    raise HTTPException(503, "Unexpected fallback during hosted stream check")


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
async def messages(body: dict, request: Request):
    stream = body.get("stream", False)
    calls["stream" if stream else "json"] += 1
    if (
        body.get("model") not in {"claude-sonnet-4-6", "claude-haiku-4"}
        or body.get("max_tokens") != 10
    ):
        raise HTTPException(400, "Unexpected translated request")
    entry = {
        "attempt_id": request.headers.get("X-Integration-Attempt-ID"),
        "provider": "anthropic",
        "model": body["model"],
    }
    journal.append(entry)
    mode = next(iter(body.get("messages", [])), {}).get("content")
    if mode == "p09-invalid":
        return JSONResponse({"error": {"type": "invalid_request_error", "message": "Fixture rejected request"}}, 400)
    if mode == "p09-limited":
        return JSONResponse({"error": {"type": "rate_limit_error", "message": "Fixture rate limit"}}, 429,
                            headers={"Retry-After": "45"})
    gate = response_gate
    if not stream:
        if gate is not None:
            await asyncio.wait_for(gate.wait(), timeout=30)
        completed_charge(entry)
        return {
            "content": [{"type": "text", "text": "fixture"}],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 10, "output_tokens": 3},
        }

    async def events():
        stream_state["active"] += 1
        completed = False
        try:
            if mode == "p03-before" and gate is not None:
                await gate.wait()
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
                kind = event["type"]
                if mode == "p03-malformed" and kind == "message_delta":
                    yield "data: {invalid\n\n"
                    return
                if mode == "p03-eof" and kind == "message_stop":
                    return
                frame = f"data: {json.dumps(event)}\n\n"
                if mode == "p03-split":
                    yield frame[:9]
                    await asyncio.sleep(0.02)
                    frame = frame[9:]
                if kind == "message_stop":
                    completed_charge(entry)
                yield frame
                if kind == "content_block_delta":
                    if mode == "p03-idle":
                        await asyncio.Event().wait()
                    elif (
                        mode in ("p03-after", "p03-split", "p03-stall")
                        and gate is not None
                    ):
                        await gate.wait()
                elif (
                    kind == "message_start"
                    and gate is not None
                    and not (isinstance(mode, str) and mode.startswith("p03-"))
                ):
                    await asyncio.wait_for(gate.wait(), timeout=30)
            completed = True
        finally:
            stream_state["active"] -= 1
            if not completed:
                stream_state["unfinished"] += 1

    return StreamingResponse(events(), media_type="text/event-stream")


@app.post("/v1/chat/completions")
async def openai_completion(body: dict, request: Request):
    if body.get("model") != "gpt-4o" or (
        body.get("max_completion_tokens") or body.get("max_tokens")
    ) != 10:
        raise HTTPException(400, "Unexpected OpenAI fallback payload")
    entry = {
        "attempt_id": request.headers.get("X-Integration-Attempt-ID"),
        "provider": "openai",
        "model": body["model"],
    }
    journal.append(entry)
    usage = {"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13}
    identity = dict(id="chatcmpl-hosted-fixture", created=1, model=body["model"])
    if not body.get("stream"):
        entry.update(input_tokens=10, output_tokens=3, cost_nano=36)
        return {
            **identity, "object": "chat.completion", "usage": usage,
            "choices": [{"index": 0, "message": {"role": "assistant", "content": "fallback"},
                         "finish_reason": "length"}],
        }
    if body.get("stream_options") != {"include_usage": True}:
        raise HTTPException(400, "OpenAI fallback must request stream usage")

    async def events():
        for delta, finish in [({"role": "assistant"}, None), ({"content": "fallback"}, None), ({}, "length")]:
            frame = dict(identity, object="chat.completion.chunk",
                         choices=[dict(index=0, delta=delta, finish_reason=finish)])
            yield f"data: {json.dumps(frame)}\n\n"
        yield f"data: {json.dumps(dict(identity, object='chat.completion.chunk', choices=[], usage=usage))}\n\n"
        entry.update(input_tokens=10, output_tokens=3, cost_nano=36)
        yield "data: [DONE]\n\n"

    return StreamingResponse(events(), media_type="text/event-stream")
