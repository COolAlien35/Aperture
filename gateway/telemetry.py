"""Allowlisted operation records and W3C trace context for durable work."""

import json
import logging
import os
import re
import time
from contextlib import contextmanager
from functools import lru_cache

from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

logger = logging.getLogger("aperture.operations")
logger.setLevel(logging.INFO)
logger.propagate = False
if not logger.handlers:
    logger.addHandler(logging.StreamHandler())
propagator = TraceContextTextMapPropagator()


@lru_cache
def tracer(component):
    try:
        ratio = float(os.getenv("APERTURE_TRACE_SAMPLE_RATIO", "0.1"))
        if not 0 <= ratio <= 1:
            raise ValueError
    except ValueError:
        ratio = 0.0
        logging.warning("Invalid trace sampling ratio, disabling root sampling")
    provider = TracerProvider(
        resource=Resource({"service.name": "aperture-" + component}),
        sampler=ParentBased(TraceIdRatioBased(ratio)),
    )
    if os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"):
        try:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
                OTLPSpanExporter,
            )

            provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
        except Exception:
            logging.warning("Trace exporter initialization failed")
    return provider.get_tracer("aperture")


def traceparent():
    carrier: dict[str, str] = {}
    propagator.inject(carrier)
    return carrier.get("traceparent")


def kafka_headers():
    value = traceparent()
    return [("traceparent", value.encode("ascii"))] if value else []


def kafka_parent(headers):
    values = [v for k, v in headers or () if k == "traceparent"]
    if len(values) == 1 and isinstance(values[0], bytes) and len(values[0]) == 55:
        return values[0].decode("ascii", errors="replace")
    return None


@contextmanager
def operation(
    component,
    name,
    *,
    kind=trace.SpanKind.INTERNAL,
    parent=None,
    request_id=None,
    event_id=None,
):
    context = None
    if kind in (
        trace.SpanKind.SERVER,
        trace.SpanKind.PRODUCER,
        trace.SpanKind.CONSUMER,
    ):
        # Public requests always start a new trace. Only resume a durable internal parent.
        carrier = (
            {"traceparent": parent}
            if isinstance(parent, str) and len(parent) == 55
            else {}
        )
        context = propagator.extract(carrier, context=Context())
    started = time.monotonic()
    with tracer(component).start_as_current_span(
        name,
        kind=kind,
        context=context,
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        ids = span.get_span_context()
        record = dict(
            component=component,
            operation=name,
            trace_id=f"{ids.trace_id:032x}",
            span_id=f"{ids.span_id:016x}",
            outcome="success",
        )
        if request_id and re.fullmatch(
            r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", request_id
        ):
            record["request_id"] = request_id
            if event_id == request_id + "#settled":
                record.update(attempt_id=request_id, event_id=event_id)
        try:
            yield record
        except BaseException as exc:
            record.update(outcome="error", reason=type(exc).__name__)
            raise
        finally:
            if record["outcome"] in ("error", "partial"):
                span.set_status(trace.StatusCode.ERROR)
            for key in (
                "request_id",
                "event_id",
                "attempt_id",
                "outcome",
                "reason",
                "status",
            ):
                if key in record:
                    span.set_attribute("aperture." + key, record[key])
            record["duration_ms"] = round((time.monotonic() - started) * 1000, 3)
            logger.info(json.dumps(record, separators=(",", ":")))
