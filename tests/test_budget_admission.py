from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
import json

import pytest
from fastapi import HTTPException
from redis.exceptions import NoScriptError, TimeoutError

from gateway.middleware.budget import budget_check_middleware


@pytest.fixture(autouse=True)
def prices(monkeypatch):
    monkeypatch.setenv("APERTURE_PRICES", '{"openai":{"gpt-4":{"version":"synthetic","input_nano":2,"output_nano":7,"max_input_tokens":100}}}')


@pytest.mark.asyncio
@pytest.mark.parametrize("result,status", [(0, 402), (-1, 503), (None, 503), (TimeoutError(), 503)])
async def test_dispatch_requires_confirmed_reservation(result, status):
    store = AsyncMock()
    if isinstance(result, Exception):
        store.evalsha.side_effect = result
    else:
        store.evalsha.return_value = result
    request = SimpleNamespace(
        state=SimpleNamespace(team_id="tenant", request_id="attempt", key_id="key", billing_route=("openai", "gpt-4", 12)),
        app=SimpleNamespace(state=SimpleNamespace(redis=store, budget_script_sha="sha", dynamo=MagicMock())),
        json=AsyncMock(return_value={"model": "gpt-4", "max_completion_tokens": 12}),
    )
    with pytest.raises(HTTPException) as error:
        await budget_check_middleware(request)
    assert error.value.status_code == status
    assert not getattr(request.state, "reserved", False)
    args = store.evalsha.await_args.args
    assert args[1] == 3
    assert args[3] == "budget:limit:tenant"


@pytest.mark.asyncio
@pytest.mark.parametrize("available,status", [(284, None), (0, 402), (None, 503)])
async def test_missing_script_and_mirror_recover_from_durable_budget(available, status):
    store = AsyncMock()
    store.evalsha.side_effect = [NoScriptError(), -2]
    dynamo = MagicMock()
    dynamo.get_item.return_value = (
        {"Item": {"available_nano": {"N": str(available)}}}
        if available is not None else {}
    )
    request = SimpleNamespace(
        state=SimpleNamespace(
            team_id="tenant", request_id="attempt", key_id="key",
            billing_route=("openai", "gpt-4", 12),
        ),
        app=SimpleNamespace(state=SimpleNamespace(redis=store, budget_script_sha="sha", dynamo=dynamo)),
    )
    if status is None:
        await budget_check_middleware(request)
        assert request.state.reserved
        dynamo.transact_write_items.assert_called_once()
        dynamo.update_item.assert_called_once()
    else:
        with pytest.raises(HTTPException) as error:
            await budget_check_middleware(request)
        assert error.value.status_code == status
        dynamo.transact_write_items.assert_not_called()
        dynamo.update_item.assert_not_called()
    store.script_load.assert_awaited_once()
    assert store.evalsha.await_args_list[0] == store.evalsha.await_args_list[1]
    assert dynamo.get_item.call_args.kwargs["ConsistentRead"] is True
    if available is None:
        store.set.assert_not_awaited()
    else:
        assert store.set.await_args.args[0].startswith("budget:recovered:tenant:")


@pytest.mark.asyncio
async def test_admission_records_the_exact_redis_key_used_for_the_hold():
    store = AsyncMock()
    store.evalsha.return_value = 1
    request = SimpleNamespace(
        state=SimpleNamespace(team_id="tenant", request_id="attempt", key_id="key", billing_route=("openai", "gpt-4", 12)),
        app=SimpleNamespace(state=SimpleNamespace(redis=store, budget_script_sha="sha", dynamo=MagicMock())),
        json=AsyncMock(return_value={"model": "gpt-4", "max_tokens": 8}),
    )
    await budget_check_middleware(request)
    assert request.state.reservation_usage_key == store.evalsha.await_args.args[2]
    assert request.state.reservation_usage_key.startswith("usage:tenant:")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "price",
    [
        None,
        {"version": "test", "input_nano": 0, "output_nano": 7, "max_input_tokens": 100},
        {"version": "test", "input_nano": 2, "output_nano": "7", "max_input_tokens": 100},
        {"version": "test", "input_nano": 2, "output_nano": 7},
        {"version": "", "input_nano": 2, "output_nano": 7, "max_input_tokens": 100},
    ],
)
async def test_unusable_price_cannot_create_a_hold(monkeypatch, price):
    catalog = {"openai": {"gpt-4": price}} if price is not None else {"openai": {}}
    monkeypatch.setenv("APERTURE_PRICES", json.dumps(catalog))
    store = AsyncMock()
    dynamo = MagicMock()
    request = SimpleNamespace(
        state=SimpleNamespace(
            team_id="tenant", request_id="attempt", key_id="key",
            billing_route=("openai", "gpt-4", 12),
        ),
        app=SimpleNamespace(
            state=SimpleNamespace(redis=store, budget_script_sha="sha", dynamo=dynamo)
        ),
    )
    with pytest.raises(HTTPException) as error:
        await budget_check_middleware(request)
    assert error.value.status_code == 503
    store.evalsha.assert_not_awaited()
    dynamo.transact_write_items.assert_not_called()
    assert not getattr(request.state, "reserved", False)


@pytest.mark.asyncio
async def test_reservation_timeout_before_commit_does_not_record_dispatch_intent():
    store = AsyncMock()
    store.evalsha.return_value = 1
    dynamo = MagicMock()
    dynamo.transact_write_items.side_effect = TimeoutError("Request did not reach DynamoDB")
    request = SimpleNamespace(
        state=SimpleNamespace(
            team_id="tenant", request_id="attempt", key_id="key",
            billing_route=("openai", "gpt-4", 12),
        ),
        app=SimpleNamespace(
            state=SimpleNamespace(redis=store, budget_script_sha="sha", dynamo=dynamo)
        ),
    )

    with pytest.raises(HTTPException) as error:
        await budget_check_middleware(request)

    assert error.value.status_code == 503
    dynamo.update_item.assert_not_called()
    assert not getattr(request.state, "reserved", False)


@pytest.mark.asyncio
async def test_cancellation_during_reservation_skips_dispatch_intent(monkeypatch):
    import asyncio
    from threading import Event
    from gateway.middleware import budget

    entered, release, done = Event(), Event(), Event()
    original = asyncio.to_thread

    def pause_reserve(**kwargs):
        entered.set()
        assert release.wait(timeout=5)

    async def track_worker(fn, *args, **kwargs):
        def run():
            try:
                return fn(*args, **kwargs)
            finally:
                done.set()
        return await original(run)

    store = AsyncMock()
    store.evalsha.return_value = 1
    dynamo = MagicMock()
    dynamo.transact_write_items.side_effect = pause_reserve
    request = SimpleNamespace(
        state=SimpleNamespace(team_id="tenant", request_id="attempt", key_id="key",
                              billing_route=("openai", "gpt-4", 12)),
        app=SimpleNamespace(state=SimpleNamespace(redis=store, budget_script_sha="sha", dynamo=dynamo)),
    )
    monkeypatch.setattr(budget.asyncio, "to_thread", track_worker)
    task = asyncio.create_task(budget_check_middleware(request))
    try:
        assert await original(entered.wait, 3)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        release.set()
    assert await original(done.wait, 3)
    dynamo.update_item.assert_not_called()
    assert not getattr(request.state, "reserved", False)
