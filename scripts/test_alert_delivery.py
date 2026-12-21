"""Exercise every Aperture rule through a disposable loopback Alertmanager."""

import json
import re
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from subprocess import Popen
from urllib.error import URLError
from urllib.request import Request, urlopen

import yaml

ROUTES = {"critical": "on-call", "warning": "operations"}
BASE = "http://127.0.0.1:19093"


def fixtures():
    doc = Path("docs/ALERTS.md").read_text()
    anchors = {
        "docs/ALERTS.md#" + title.lower().replace(" ", "-")
        for title in re.findall(r"^## (.+)$", doc, re.M)
    }
    groups = yaml.safe_load(Path("monitoring/alerts.yml").read_text())["groups"]
    alerts = {}
    for group in groups:
        for rule in group["rules"]:
            if "alert" not in rule:
                continue
            name = rule["alert"]
            assert name not in alerts
            assert rule["annotations"]["runbook"] in anchors, name
            assert rule["labels"]["severity"] in ROUTES, name
            alerts[name] = {
                "labels": dict(rule["labels"], alertname=name),
                "annotations": rule["annotations"],
            }
    assert {a["labels"]["severity"] for a in alerts.values()} == set(ROUTES)
    return alerts


def validate(path, body, alerts, status):
    assert body["status"] == status and len(body["alerts"]) == 1
    item = body["alerts"][0]
    name = item["labels"]["alertname"]
    expected = alerts[name]
    receiver = ROUTES[expected["labels"]["severity"]]
    assert path == "/" + receiver and body["receiver"] == receiver, name
    assert item["status"] == status and item["labels"] == expected["labels"], name
    assert item["annotations"] == expected["annotations"], name
    return name


class Receiver(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        self.connection.settimeout(3)
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.delivery = (self.path, body)
        self.send_response(204)
        self.end_headers()


def exercise(server, alerts):
    start = datetime.now(timezone.utc) - timedelta(seconds=5)
    for status in ("firing", "resolved"):
        end = datetime.now(timezone.utc)
        if status == "firing":
            end += timedelta(minutes=5)
        payload = [
            dict(a, startsAt=start.isoformat(), endsAt=end.isoformat())
            for a in alerts.values()
        ]
        request = Request(
            BASE + "/api/v2/alerts",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urlopen(request, timeout=5) as response:
            assert response.status == 200
        pending = set(alerts)
        deadline = time.monotonic() + 25
        while pending and time.monotonic() < deadline:
            server.delivery = None
            server.handle_request()
            if server.delivery:
                name = validate(*server.delivery, alerts, status)
                pending.remove(name)
                print(status, name, ROUTES[alerts[name]["labels"]["severity"]])
        if pending:
            raise TimeoutError(f"Missing {status} notifications: {sorted(pending)}")


def main(binary):
    if not __debug__:
        raise RuntimeError("Verification requires assertions")
    with (
        HTTPServer(("127.0.0.1", 19094), Receiver) as server,
        tempfile.TemporaryDirectory() as storage,
    ):
        server.timeout = 1
        with Popen(
            [
                binary,
                "--config.file=monitoring/alertmanager.test.yml",
                "--web.listen-address=127.0.0.1:19093",
                "--cluster.listen-address=",
                "--storage.path=" + storage,
            ]
        ) as process:
            try:
                for _ in range(60):
                    if process.poll() is not None:
                        raise RuntimeError("Alertmanager exited before readiness")
                    try:
                        with urlopen(BASE + "/-/ready", timeout=1):
                            break
                    except URLError:
                        time.sleep(0.25)
                else:
                    raise TimeoutError("Alertmanager readiness")
                exercise(server, fixtures())
            finally:
                process.terminate()


if __name__ == "__main__":
    main(sys.argv[1])
