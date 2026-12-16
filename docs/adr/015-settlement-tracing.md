# 015 · Trace context across settlement and replay

The gateway starts a new OpenTelemetry server span for every chat request. Public
trace headers cannot override sampling. Child spans cover Redis admission, DynamoDB
reservation and settlement, and upstream HTTP calls through JSON body or SSE headers.
The chat span includes streaming and cleanup.

The attempt stores the chat span's W3C traceparent. Normal settlement and recovery
copy it into the outbox. The relay resumes that context for each publication attempt
and sends the resulting traceparent as a Kafka header. The direct publisher also
forwards the active context. Neither path changes the event body or replay digest.
The consumer resumes the producer context around projection and offset commit.
Older events and invalid or duplicate headers produce independent consumer traces.
Treat internal topics as trusted and restrict writes to authorized publishers.

## Configuration

Set the following environment variables on the gateway, relay and consumer before
starting each process.

- APERTURE_TRACE_SAMPLE_RATIO controls new roots from 0 to 1. The default is 0.1.
  Invalid values disable root sampling. Descendants inherit the parent decision.
- OTEL_EXPORTER_OTLP_TRACES_ENDPOINT enables batched OTLP/HTTP protobuf export.
  Supply the full private collector URL including /v1/traces. Leave it empty to
  disable outbound export. Use TLS and restrict collector access in staging.

The aperture.operations logger writes one JSON line to stderr per operation even
when unsampled. Fields include component, operation, duration_ms, outcome, trace_id
and span_id. Gateway UUIDs and matching settlement IDs support correlation.
Errors record exception class names. The operation logger and spans omit messages,
stack traces, raw keys, prompts and provider bodies. Existing framework and service
diagnostics remain separate. Configure retention, encryption and access controls
before enabling a shared destination.

## Verification

Local tests simulate a failed settlement, recover the hold, capture the Kafka header
and check the parent chain through consumer projection and offset commit. A loopback
HTTP receiver also decoded a chat span at /v1/traces during development.

On the separate machine set sampling to 1 with a disposable mock request. Find the
same trace ID under aperture-gateway, aperture-relay and aperture-consumer in the
deployed backend. Repeat with a relay retry, check the single projected charge,
inspect redaction, then restore normal sampling. Live Kafka, collector forwarding,
backend retention and alarm delivery still need evidence.
