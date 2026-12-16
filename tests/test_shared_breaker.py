import asyncio
import shutil
import subprocess
import time
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from redis.asyncio import Redis
from redis.exceptions import ConnectionError

from gateway.routing.shared import acquire


@pytest.fixture
def socket_path():
    if not shutil.which("redis-server"):
        pytest.skip("requires a local redis-server executable")
    directory = tempfile.TemporaryDirectory(prefix="cb-")
    tmp_path = Path(directory.name)
    path = tmp_path / "r.sock"
    server = subprocess.Popen([
        "redis-server", "--port", "0", "--unixsocket", str(path),
        "--save", "", "--appendonly", "no", "--dir", str(tmp_path),
    ], stdout=subprocess.DEVNULL)
    try:
        for _ in range(100):
            if path.exists():
                break
            time.sleep(0.01)
        yield str(path)
    finally:
        server.terminate()
        server.wait(timeout=5)
        directory.cleanup()


@pytest.mark.asyncio
async def test_one_probe_and_fenced_completion(socket_path):
    async with Redis(unix_socket_path=socket_path, decode_responses=True) as first, Redis(
        unix_socket_path=socket_path, decode_responses=True
    ) as second:
        stale = await acquire(first, "anthropic", "a")
        for _ in range(3):
            permit = await acquire(first, "anthropic", "a")
            await permit.finish(502)
        assert await acquire(second, "anthropic", "a") is None
        assert await acquire(second, "anthropic", "b")
        assert await acquire(second, "openai", "a")
        await first.hset(stale.key, "until_ms", 1)
        contenders = await asyncio.gather(*(
            acquire(client, "anthropic", "a") for client in [first, second] * 10
        ))
        winners = [p for p in contenders if p is not None]
        assert len(winners) == 1 and winners[0].probe
        await first.hset(stale.key, "until_ms", 1)
        new = await acquire(second, "anthropic", "a")
        await winners[0].finish(200)
        assert await acquire(first, "anthropic", "a") is None
        await new.finish(200)
        await stale.finish(500)
        assert not await first.exists(stale.key)
        assert not (await acquire(first, "anthropic", "a")).probe


@pytest.mark.asyncio
async def test_redis_outage_blocks_dispatch():
    store = AsyncMock()
    store.eval.side_effect = ConnectionError()
    with pytest.raises(HTTPException) as error:
        await acquire(store, "anthropic", "a")
    assert error.value.status_code == 503
