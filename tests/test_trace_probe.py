import json

import pytest
from fastapi.testclient import TestClient
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
)

from integration import trace_probe as probe


def test_sink_drops_sensitive_attributes_and_flags_span(monkeypatch):
    monkeypatch.setattr(probe, "received", [])
    batch = ExportTraceServiceRequest()
    group = batch.resource_spans.add()
    group.resource.attributes.add(
        key="service.name"
    ).value.string_value = "aperture-gateway"
    span = group.scope_spans.add().spans.add(
        name="chat", trace_id=b"a" * 16, span_id=b"b" * 8
    )
    span.attributes.add(key="prompt").value.string_value = "private"
    client = TestClient(probe.app)
    response = client.post("/v1/traces", content=batch.SerializeToString())
    assert response.status_code == 200 and response.content == b""
    result = client.get("/spans")
    assert "private" not in result.text
    assert result.json()[0]["safe"] is False


def test_forbidden_log_fields_and_metric_labels():
    with pytest.raises(ValueError):
        probe.read_logs(['gateway | {"operation":"chat","prompt":"private"}'])
    body = """aperture_provider_calls_total{provider="anthropic"} 2
aperture_requests_total{status="200"} 2
aperture_streams_total{outcome="success"} 1
"""
    probe.check_labels(body)
    with pytest.raises(AssertionError):
        probe.check_labels(body + 'aperture_calls{tenant="private"} 1\n')


def test_replay_must_descend_from_original_publication():
    batch = []
    lines = []
    for trace, mode, count in (("a", "json", 2), ("b", "stream", 1)):

        def add(name, parent="", service="gateway"):
            ident = str(len(batch))
            batch.append(
                dict(
                    name=name,
                    trace=trace,
                    id=ident,
                    parent=parent,
                    safe=True,
                    service="aperture-" + service,
                )
            )
            lines.append(
                service
                + " | "
                + json.dumps(
                    dict(
                        trace_id=trace,
                        span_id=ident,
                        component=service,
                        operation=name,
                        request_id=trace,
                        outcome="success",
                        status=200,
                    )
                )
            )
            return ident

        root = add("chat")
        add("anthropic." + mode, root)
        add("dynamodb.reserve", root)
        add("dynamodb.settle", root)
        publication = add("usage.publish", root, "relay")
        for _ in range(count):
            delivery = add("usage.consume", publication, "consumer")
            add("dynamodb.project", delivery, "consumer")

    logs = probe.read_logs(lines)
    probe.verify(batch, logs)
    batch[-2]["parent"] = root
    with pytest.raises(AssertionError):
        probe.verify(batch, logs)
