from pathlib import Path

import yaml
from fastapi.testclient import TestClient

from integration.diagnostics import summarize
from integration.mock_provider import app


def test_integration_stack_has_no_published_ports_or_external_network():
    spec = yaml.safe_load(Path("integration/compose.yml").read_text())
    assert spec["networks"] == {"default": {"internal": True}}
    for service in spec["services"].values():
        assert not {"ports", "network_mode", "env_file", "networks"} & service.keys()
        assert (
            service["image"] == "aperture-integration:local"
            or "@sha256:" in service["image"]
        )


def test_integration_mock_responses():
    client = TestClient(app)
    body = {"model": "claude-sonnet-4-6", "max_tokens": 10}
    response = client.post("/v1/messages", json=body)
    assert response.json()["usage"] == {"input_tokens": 10, "output_tokens": 3}
    stream = client.post("/v1/messages", json={**body, "stream": True})
    assert stream.headers["content-type"].startswith("text/event-stream")
    assert stream.text.count("message_stop") == 1
    assert client.get("/calls").json() == {"json": 1, "stream": 1}


def test_compose_diagnostics_exclude_arbitrary_content():
    assert (
        summarize('gateway-1 | {"operation":"chat","outcome":"error","body":"private"}')
        == "gateway-1 chat error"
    )
    assert summarize("relay-1 | ValueError: private") == "relay-1 ValueError"
    assert summarize("gateway-1 | Authorization: Bearer private") is None
