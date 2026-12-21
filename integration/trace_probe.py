"""Disposable OTLP/HTTP sink and verifier for the first JSON and SSE settlements."""

import json
import sys
import time
from collections import deque

import httpx
from fastapi import FastAPI, Request, Response
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
)
from prometheus_client.parser import text_string_to_metric_families

app = FastAPI()
received = deque(maxlen=256)
FIELDS = {"request_id", "attempt_id", "event_id", "outcome", "status", "reason"}
LOG_FIELDS = FIELDS | {"operation", "component", "trace_id", "span_id", "duration_ms"}


@app.post("/v1/traces")
async def ingest(request: Request):
    batch = ExportTraceServiceRequest.FromString(await request.body())
    for group in batch.resource_spans:
        service = next(
            a.value.string_value
            for a in group.resource.attributes
            if a.key == "service.name"
        )
        for scope in group.scope_spans:
            for span in scope.spans:
                safe = not span.events and all(
                    a.key in {"aperture." + key for key in FIELDS}
                    for a in span.attributes
                )
                received.append(
                    dict(
                        service=service,
                        name=span.name,
                        trace=span.trace_id.hex(),
                        id=span.span_id.hex(),
                        parent=span.parent_span_id.hex(),
                        safe=safe,
                    )
                )
    return Response(media_type="application/x-protobuf")


@app.get("/spans")
def spans():
    return list(received)


def read_logs(lines):
    logs = {}
    for line in lines:
        raw = line.partition("|")[2].strip()
        if not raw.startswith("{"):
            continue
        row = json.loads(raw)
        if "operation" not in row:
            continue
        if row.keys() - LOG_FIELDS or any(
            s in raw for s in ("integration fixture", "integration-only", "Bearer ")
        ):
            raise ValueError("Unexpected operation data")
        logs[row["trace_id"], row["span_id"]] = row
    return logs


def verify(batch, logs):
    roots = [
        s
        for s in batch
        if s["name"] == "chat"
        and logs.get((s["trace"], s["id"]), {}).get("status") == 200
    ]
    assert len(roots) == 2 and len({s["trace"] for s in roots}) == 2
    modes = set()
    deliveries = []
    for root in roots:
        assert not root["parent"] and root["service"] == "aperture-gateway"
        request = logs[root["trace"], root["id"]]["request_id"]
        chain = [s for s in batch if s["trace"] == root["trace"]]
        for span in chain:
            row = logs[span["trace"], span["id"]]
            assert span["safe"] and row["operation"] == span["name"]
            assert span["service"] == "aperture-" + row["component"]
            assert row["outcome"] == "success"
            assert row.get("request_id", request) == request

        def children(parent, name, service):
            return [
                s
                for s in chain
                if s["parent"] == parent["id"]
                and s["name"] == name
                and s["service"] == "aperture-" + service
            ]

        publications = children(root, "usage.publish", "relay")
        assert len(publications) == 1
        consumed = children(publications[0], "usage.consume", "consumer")
        deliveries.append(len(consumed))
        for message in consumed:
            assert len(children(message, "dynamodb.project", "consumer")) == 1
        names = {s["name"] for s in chain if s["service"] == "aperture-gateway"}
        assert {"dynamodb.reserve", "dynamodb.settle"} <= names
        modes.update(names & {"anthropic.json", "anthropic.stream"})
    assert sorted(deliveries) == [
        1,
        2,
    ]  # One Kafka record is replayed with its original headers.
    assert modes == {"anthropic.json", "anthropic.stream"}


def check_labels(body):
    allowed = {
        "provider": {"anthropic"},
        "mode": {"json", "stream"},
        "status": {"200", "402"},
        "outcome": {"success", "2xx"},
        "result": {"hit", "miss", "bypass", "disabled"},
    }
    seen = set()
    for family in text_string_to_metric_families(body):
        for sample in family.samples:
            seen.add(sample.name)
            for key, value in sample.labels.items():
                if key == "le" and sample.name.endswith("_bucket"):
                    float(value)
                else:
                    assert value in allowed.get(key, set())
    assert {
        "aperture_provider_calls_total",
        "aperture_requests_total",
        "aperture_streams_total",
    } <= seen


if __name__ == "__main__":
    logs = read_logs(sys.stdin)
    with httpx.Client(timeout=3) as client:
        for attempt in range(30):
            try:
                verify(
                    client.get("http://localhost:4318/spans").raise_for_status().json(),
                    logs,
                )
                break
            except AssertionError:
                if attempt == 29:
                    raise
                time.sleep(0.25)
        metrics = client.get(
            "http://gateway:8000/internal/metrics",
            headers={"Authorization": "Bearer integration-only-metrics-test-token"},
        )
        check_labels(metrics.raise_for_status().text)
    print(
        "JSON and SSE trace parents, sampled workers, operation logs and metric labels verified"
    )
