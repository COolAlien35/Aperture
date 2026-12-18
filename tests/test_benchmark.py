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
    for name in ("gateway", "gateway-peer", "cache-gateway", "mock", "probe"):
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


@pytest.mark.asyncio
async def test_scenario_boundary():
    from benchmarks.scenarios import fixture_only, GATE, HOSTS, CHAT

    for origin in HOSTS:
        await fixture_only(httpx.Request("POST", origin + CHAT))
    await fixture_only(httpx.Request("DELETE", GATE))
    for method, url in (
        ("GET", GATE),
        ("POST", "https://api.openai.com" + CHAT),
        ("DELETE", HOSTS[0] + CHAT),
        ("POST", HOSTS[1] + CHAT + "?url=external"),
    ):
        with pytest.raises(ValueError):
            await fixture_only(httpx.Request(method, url))


def test_synchronized_race_rejects_excess_admissions():
    from benchmarks.scenario_report import check_race

    rows = [
        dict(status=200 if i < 2 else 402, target=i % 2, replica=str(i % 2))
        for i in range(10)
    ]
    check_race(rows, (0, 540, 0), 2)
    with pytest.raises(ValueError):
        check_race(rows, (0, 540, 0), 3)
    with pytest.raises(ValueError):
        check_race(rows, (270, 270, 0), 2)
    rows[3]["status"] = 200
    with pytest.raises(ValueError):
        check_race(rows, (0, 540, 0), 2)


@pytest.mark.parametrize("failure", ["skipped", "wrong", "lost", "empty"])
def test_rollout_requires_surviving_peer(failure):
    from benchmarks.scenario_report import verify_continuity

    def pair(a, b):
        return [dict(replica=r, target=i, status=200) for i, r in enumerate([a, b])]

    stages = dict(before=pair("A", "B"), middle=pair("C", "B"), after=pair("C", "D"))
    stages["replace-0"] = [dict(replica="B", target=1, status=200)]
    stages["replace-1"] = [dict(replica="C", target=0, status=200)]
    verify_continuity(stages)
    if failure == "skipped":
        stages["after"] = pair("C", "B")
    elif failure == "wrong":
        stages["middle"] = pair("C", "D")
    elif failure == "lost":
        stages["replace-1"][0]["status"] = 503
    else:
        stages["replace-0"] = []
    with pytest.raises(ValueError):
        verify_continuity(stages)


@pytest.mark.parametrize(
    "failure", ["incorrect", "false_hit", "missing", "held", "duplicate"]
)
def test_matched_corpus_rejects_corrupt_evidence(failure):
    from benchmarks.scenario_report import cache_results

    rows = {}
    for n in range(1, 4):
        for mode, calls in [("off", 72), ("exact", 60), ("semantic", 50)]:
            team = f"p16-cache-{n}-{mode}"
            tenants = {}
            for key, total in [(team, calls - 2), (team + "-other", 2)]:
                tenants[key] = dict(
                    passed=True,
                    issues={},
                    pending={},
                    attempts=total,
                    settled_attempts=total,
                    limit_nano=200000,
                    reserved_nano=0,
                    opening_settled_nano=0,
                    settled_nano=41 * total,
                )
            rows[n, mode] = dict(
                tenants=tenants,
                requests=72,
                samples_ms=[2.0] * 72,
                provider_calls=calls,
                false_hits=0,
                external_embedding_calls=0,
                exact_hits=0 if mode == "off" else 12,
                semantic_hits=10 if mode == "semantic" else 0,
                settled_nano=41 * calls,
            )
    assert cache_results(rows)["semantic"]["reduction_pct"] == 30.56
    row = rows[1, "semantic"]
    if failure == "false_hit":
        row["false_hits"] = 1
    elif failure == "incorrect":
        row["settled_nano"] += 1
    elif failure == "missing":
        row["samples_ms"].pop()
    elif failure == "held":
        row["tenants"]["p16-cache-1-semantic"]["reserved_nano"] = 270
    else:
        row["tenants"]["p16-cache-1-semantic"]["issues"] = {"duplicate_usage": 1}
    with pytest.raises(ValueError):
        cache_results(rows)


def test_archived_scenarios_reproduce_report():
    from benchmarks.scenario_report import summarize

    evidence = Path("docs/evidence/p16/e86c53f")
    assert summarize(evidence) == json.loads((evidence / "scenarios.json").read_text())
