import json
from unittest.mock import Mock

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from gateway import telemetry


def test_errors_do_not_export_exception_text_or_untrusted_ids(monkeypatch):
    sink = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(sink))
    monkeypatch.setattr(telemetry, "tracer", provider.get_tracer)
    output = Mock()
    monkeypatch.setattr(telemetry.logger, "info", output)
    with pytest.raises(RuntimeError):
        with telemetry.operation("consumer", "usage.consume", request_id="secret-key",
                                 event_id="private-prompt", kind=telemetry.trace.SpanKind.CONSUMER,
                                 parent="!" * 55):
            raise RuntimeError("secret-key")
    span, = sink.get_finished_spans()
    assert span.parent is None
    assert span.status.status_code == telemetry.trace.StatusCode.ERROR
    message = output.call_args.args[0]
    assert json.loads(message)["reason"] == "RuntimeError"
    for value in ("secret-key", "private-prompt"):
        assert value not in message + span.to_json()


def test_unsampled_parent_and_duplicate_header(monkeypatch):
    monkeypatch.setattr(telemetry, "tracer", TracerProvider().get_tracer)
    parent = "00-" + "1" * 32 + "-" + "2" * 16 + "-00"
    with telemetry.operation("relay", "usage.publish", kind=telemetry.trace.SpanKind.PRODUCER,
                             parent=parent):
        headers = telemetry.kafka_headers()
        assert telemetry.kafka_parent(headers).endswith("-00")
        assert telemetry.kafka_parent(headers + headers) is None
        assert telemetry.kafka_parent([("traceparent", None)]) is None
