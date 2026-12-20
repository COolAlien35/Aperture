import asyncio
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from benchmarks.report import overhead
from gateway.routing import deadline


@pytest.mark.parametrize(
    "intervals", [[1, 2], [1, -2, 3], [True, 2, 3], [500000, 600000, 500000]]
)
def test_invalid_intervals(intervals):
    with pytest.raises(ValueError):
        overhead(dict(intervals_ns=intervals, elapsed_ms=1))


def test_overhead_excludes_provider_time():
    assert overhead(dict(intervals_ns=[200000, 4200000, 800000], elapsed_ms=6)) == 1


@pytest.mark.asyncio
async def test_fixture_request_isolation(monkeypatch):
    async def post():
        await asyncio.sleep(0.001)

    async def gateway(scope, receive, send):
        for _ in range(scope["calls"]):
            await asyncio.create_task(deadline.post())
        await send({"type": "http.response.start", "headers": []})

    monkeypatch.setattr(deadline, "post", post)
    monkeypatch.setitem(sys.modules, "gateway_app", SimpleNamespace(app=gateway))
    spec = importlib.util.spec_from_file_location(
        "timing_fixture", Path("benchmarks/timed_gateway.py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    async def run(count):
        headers = {}

        async def collect(message):
            headers.update(message["headers"])

        await module.app(
            dict(type="http", path="/v1/chat/completions", calls=count), None, collect
        )
        assert module.intervals.get() is None
        return headers

    first, second, stream, retry = await asyncio.gather(*(run(i) for i in [1, 1, 0, 2]))
    assert not stream and not retry
    for headers in [first, second]:
        parts = list(map(int, headers[b"x-fixture-intervals-ns"].split(b",")))
        assert len(parts) == 3 and min(parts) > 0


@pytest.fixture
def ledger_sample():
    return dict(
        elapsed_ms=20,
        intervals_ns=[6_000_000, 8_000_000, 6_000_000],
        ledger_ns=[
            ["check_outbox_age", 1_000_000],
            ["reserve", 3_000_000],
            ["mark_dispatch", 2_000_000],
            ["commit_settlement", 3_000_000],
            ["settle", 5_000_000],
        ],
    )


def test_nested_ledger_calls_count_once(ledger_sample):
    from benchmarks.report import ledger_parts

    parts = ledger_parts(ledger_sample)
    assert (
        parts["age"] + parts["reservation"] + parts["intent"] == parts["admission"] == 5
    )
    assert parts["commit"] + parts["evidence"] == parts["settlement"] == 5
    assert parts["other"] == 2
    assert parts["admission"] + parts["settlement"] + parts["other"] == overhead(
        ledger_sample
    )


@pytest.mark.parametrize(
    "index,value", [(0, True), (0, 3000000), (2, 4000000), (3, 0), (4, 7000000)]
)
def test_invalid_ledger_interval(ledger_sample, index, value):
    from benchmarks.report import ledger_parts

    ledger_sample["ledger_ns"][index][1] = value
    with pytest.raises(ValueError):
        ledger_parts(ledger_sample)


def test_missing_ledger_call(ledger_sample):
    from benchmarks.report import ledger_parts

    ledger_sample["ledger_ns"].pop()
    with pytest.raises(ValueError):
        ledger_parts(ledger_sample)


@pytest.fixture
def request_sample(ledger_sample):
    ledger_sample["request_ns"] = [
        ["auth", 10000, 200000, 20000],
        ["admission", 50000],
        ["breaker", 50000],
        ["preflight", 50000],
        ["reserve", 10000, 3001000, 20000],
        ["intent", 10000, 2001000, 20000],
        ["settle", 10000, 5001000, 20000],
    ]
    return ledger_sample


def test_request_components_cover_gateway_only(request_sample):
    from benchmarks.report import request_parts

    parts = request_parts(request_sample)
    assert parts["auth"] == 0.2
    assert parts["submit"] == 0.04 and parts["resume"] == 0.08
    assert parts["ledger"] == 10
    assert sum(parts.values()) == pytest.approx(overhead(request_sample))


@pytest.mark.parametrize(
    "i,j,value",
    [
        (0, 2, True),
        (1, 0, "breaker"),
        (3, 1, -1),
        (4, 2, 2999999),
        (5, 3, 2000000),
        (6, 1, 1000001),
    ],
)
def test_request_components_reject_invalid_spans(request_sample, i, j, value):
    from benchmarks.report import request_parts

    request_sample["request_ns"][i][j] = value
    with pytest.raises(ValueError):
        request_parts(request_sample)


@pytest.mark.asyncio
async def test_request_fixture_isolates_workers_and_redacts_commands(monkeypatch):
    import json
    from redis.asyncio import Redis
    from gateway.auth import key_management
    from gateway.budget import ledger
    from gateway.middleware import admission, budget
    from gateway.routing import shared

    async def execute(self, *args, **kwargs):
        await asyncio.sleep(0)

    async def gateway(scope, receive, send):
        await key_management.asyncio.to_thread(str, "private")
        redis = Redis()
        await redis.register_script(admission.SCRIPT)(keys=["private"])
        await redis.eval(shared.SCRIPT, 1, "private")
        await redis.evalsha(budget.BUDGET_SCRIPT_SHA, 1, "private")
        await send(
            {
                "type": "http.response.start",
                "headers": [(b"x-fixture-ledger-ns", b"ok")],
            }
        )

    for module in (key_management, budget, ledger):
        monkeypatch.setattr(module, "asyncio", asyncio)
    monkeypatch.setattr(Redis, "execute_command", execute)
    monkeypatch.setitem(sys.modules, "ledger_gateway", SimpleNamespace(app=gateway))
    spec = importlib.util.spec_from_file_location(
        "requests_fixture", Path("benchmarks/request_gateway.py")
    )
    fixture = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixture)

    async def run():
        async def collect(message):
            raw = dict(message["headers"])[b"x-fixture-request-ns"]
            assert b"private" not in raw
            assert [event[0] for event in json.loads(raw)] == [
                "auth",
                "admission",
                "breaker",
                "preflight",
            ]

        await fixture.app(dict(type="http", path="/v1/chat/completions"), None, collect)
        assert fixture.events.get() is None

    await asyncio.gather(run(), run())
