#!/usr/bin/env bash
# Run on an isolated Docker host. No ports, credentials or external services.
set -euo pipefail
image=${1:?expected an image ID}
container=$(docker run --detach --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges --tmpfs /tmp:rw,nosuid,nodev,noexec,size=32m "$image")
trap 'docker rm --force "$container" >/dev/null' EXIT

docker exec -i "$container" python - <<'PY'
import importlib.util
import os
import time
import urllib.request
from pathlib import Path

assert os.getuid() == os.getgid() == 10001
assert not os.access("/app", os.W_OK)
assert importlib.util.find_spec("pytest") is None
assert {p.name for p in Path("/app").iterdir()} == {"gateway", "consumer", "relay", "reconciliation"}
assert all(p.suffix in {".lua", ".py"} for p in Path("/app").rglob("*") if p.is_file())
import consumer.main
import relay.main
import reconciliation.main

for _ in range(30):
    try:
        with urllib.request.urlopen("http://127.0.0.1:8000/health/live", timeout=2) as response:
            assert response.status == 200
        break
    except OSError:
        time.sleep(1)
else:
    raise SystemExit("Gateway liveness probe failed")
PY

docker stop --time 20 "$container" >/dev/null
# Uvicorn may re-raise the handled SIGTERM after completing ASGI shutdown.
case "$(docker inspect --format '{{.State.ExitCode}}' "$container")" in
  0|143) ;;
  *) echo 'Unexpected gateway exit' >&2; exit 1 ;;
esac
docker logs "$container" 2>&1 | grep -F 'Application shutdown complete.'
