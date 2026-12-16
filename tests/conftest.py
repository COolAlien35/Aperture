import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import pytest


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
