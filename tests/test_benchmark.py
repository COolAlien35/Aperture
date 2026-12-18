import asyncio
import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import httpx
import pytest
import yaml

from benchmarks import rehearse as bench
from benchmarks.report import report
from benchmarks.workload import distribution


def test_mock_boundary():
    compose = yaml.safe_load(Path("integration/compose.yml").read_text())
    assert compose["networks"] == {"default": {"internal": True}}
    for name in ("gateway", "mock", "probe"):
        service = compose["services"][name]
        assert not {"ports", "network_mode", "networks", "extra_hosts"} & service.keys()
    env = compose["services"]["probe"]["environment"]
    bench.isolated(env)
    for key in (
        "DYNAMODB_ENDPOINT",
        "KAFKA_BROKER",
        "REDIS_URL",
        "AWS_ENDPOINT_URL_S3",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "AWS_SESSION_TOKEN",
        "APERTURE_ENV",
    ):
        with pytest.raises(RuntimeError):
            bench.isolated(env | {key: "other"})


@pytest.mark.asyncio
async def test_generator_rejects_other_urls():
    for url in [
        "https://api.openai.com/v1/chat/completions",
        "http://gateway.evil.example:8000/",
        bench.GATEWAY + "?proxy=1",
        "http://mock:8080/response-gate",
    ]:
        with pytest.raises(RuntimeError):
            await bench.allow_fixture(httpx.Request("POST", url))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "ending,ok",
    [
        ("", False),
        ("data: [DONE]\n\n", True),
        ("data: [DONE]\n\ndata: [DONE]\n\n", False),
    ],
)
async def test_stream_consumes_through_terminal_event(monkeypatch, ending, ok):
    monkeypatch.setitem(sys.modules, "probe", SimpleNamespace(chat_body=lambda: {}))
    frame = json.dumps(
        {"choices": [{"delta": {"content": "fixture"}}], "usage": {"total_tokens": 13}}
    )
    transport = httpx.MockTransport(
        lambda req: httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            text="data: " + frame + "\n\n" + ending,
        )
    )
    async with httpx.AsyncClient(
        transport=transport, event_hooks={"request": [bench.allow_fixture]}
    ) as http:
        sample = await bench.complete(http, "fixture", True)
    assert sample["ok"] is ok
    assert sample["ttft_ms"] <= sample["elapsed_ms"]


@pytest.mark.asyncio
async def test_scheduler_and_invariants():
    async def one(index):
        await asyncio.sleep(0.025)
        return dict(ok=True, status=200, elapsed_ms=index + 1, ttft_ms=None)

    result = await bench.load(6, 2, 0, one)
    assert result["peak"] == 2 and result["latency_ms"] == distribution(
        range(1, 7)
    ) == dict(p50=3, p95=6, p99=6)
    ledger = dict(passed=True, settled_attempts=6, reserved_nano=0, settled_nano=246)
    bench.enforce(result, ledger)
    for change in [
        dict(passed=False),
        dict(settled_nano=245),
        dict(reserved_nano=1),
        dict(settled_attempts=5),
    ]:
        with pytest.raises(RuntimeError):
            bench.enforce(result, ledger | change)
    overloaded = await bench.load(6, 1, 500, one)
    assert overloaded["dropped"] > 0
    with pytest.raises(RuntimeError):
        bench.enforce(overloaded, ledger)


def test_incorrect_charge_fails_report_process():
    rows = [dict(version=1, profile="smoke")]
    for repeat in range(1, 4):
        for name, _, _, _, stream in bench.BASELINE:
            rows.append(
                dict(
                    case=name,
                    repeat=repeat,
                    scheduled=1,
                    cap=1,
                    target_rps=0,
                    peak=1,
                    seconds=0.01,
                    dropped=0,
                    errors=0,
                    successes=1,
                    dispatches=1,
                    samples=[
                        dict(
                            index=0,
                            ok=True,
                            status=200,
                            start_ms=0,
                            elapsed_ms=9,
                            ttft_ms=2 if stream else None,
                        )
                    ],
                    audit=dict(
                        attempts=1,
                        settled_attempts=1,
                        passed=True,
                        pending={},
                        issues={},
                        reserved_nano=0,
                        opening_settled_nano=0,
                        settled_nano=41,
                        limit_nano=270,
                    ),
                )
            )
    assert report(map(json.dumps, rows), "smoke")["baseline-sse"]["n"] == 3
    with pytest.raises(ValueError):
        report(map(json.dumps, rows[:-1]), "smoke")
    rows[-1]["audit"]["settled_nano"] = 42
    bad = subprocess.run(
        [sys.executable, "-m", "benchmarks.report", "smoke"],
        input="\n".join(map(json.dumps, rows)),
        text=True,
        capture_output=True,
    )
    assert bad.returncode != 0 and "ledger mismatch" in bad.stderr
