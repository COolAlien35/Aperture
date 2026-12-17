# Chat completion input contract

POST /v1/chat/completions accepts a bearer-authenticated JSON object with a model and a nonempty messages array. Include at least one user message. Supported roles are system, developer, user and assistant. Content can be a nonempty string or an array of text blocks with type and text fields.

The gateway accepts a single completion per request. Specify at most one of max_tokens and max_completion_tokens. Explicit limits range from 1 through 4096. Temperature and top_p range from 0 through 1. Stop accepts a nonempty string or one to four nonempty strings. Stream takes a JSON boolean.

Unsupported fields, tool calls, multimodal inputs and structured-output requests return HTTP 400 before budget reservation. Both providers support JSON and SSE for the supported OpenAI aliases. OpenAI fallback is selected before any provider dispatch when the resolved Anthropic circuit is open and the configured fallback is compatible. Direct Claude models have no OpenAI fallback. With no eligible stream route, the gateway returns HTTP 503 before reserving funds.

## Request IDs and retries

`X-Request-ID` identifies one chat submission. Aperture generates a new ID
for each submission and does not implement the `Idempotency-Key` request
header. Resubmitting after a timeout or disconnect can dispatch another
paid attempt, including when the first attempt remains pending. SSE
streams cannot be resumed or replayed through the chat endpoint.

Each billable dispatch has a separate attempt ID and durable hold.
Accounting replay uses the existing attempt ID so replay cannot repeat
a charge or call the provider. The governance dashboard keeps the
logical request ID in `id` and includes `attempt_id` on newer usage rows.

## Usage reporting

Kafka usage records carry the admission estimate when available. An unknown actual charge is JSON null, including when the provider supplied token counts. A numeric zero denotes a reported zero charge. The gateway's DynamoDB item formatter omits unknown monetary attributes. Historical numeric values retain their original representation and provenance limitations.

The consumer on this branch records unpriced usage as pending and excludes it from settled spend. A priced correction to a pending record still needs a separate settlement workflow. See the [phase tracker](PROGRESS.md).

## Resolve a flagged hold

An authenticated Admin can submit `POST /v1/governance/holds/{attempt_id}/resolve` for the tenant associated with their key. The recovery worker must first flag the attempt for missing provider evidence. Verify the billing record externally and supply an opaque case identifier. The gateway checks its format and relies on the administrator to verify the evidence.

    {"decision":"verified_usage","evidence_ref":"CASE-12","input_tokens":5,"output_tokens":3}

Use `confirmed_no_charge` with both counts set to zero only after confirming the provider charged nothing. Verified usage requires a positive combined count within the original bounds. The response contains the attempt ID, settled state and cost in nano-USD.

A 403 indicates insufficient privileges. A 404 means the attempt is unavailable in the authenticated tenant. A 409 indicates a conflicting decision, provider evidence or ineligible state. A 422 indicates invalid fields or counts. After a 503, consistently read the tenant's RESOLUTION#<attempt_id> and ATTEMPT#<attempt_id> records before deciding whether to retry. Duplicate decisions cannot increment spend twice.

## Provider deadlines and stream failures

Both provider adapters share a 120-second provider I/O deadline per dispatch. A connection timeout before HTTP transmission can trigger two additional connection attempts with randomized backoff. Reads, writes, provider HTTP responses and partial streams never trigger an automatic replay.

An eligible provider 429 or 503 can provide `Retry-After` as seconds or an HTTP date. The gateway bounds the hint to 300 seconds and applies it to the shared provider/model circuit cooldown. JSON errors include the normalized hint. The gateway does not retry the billed call.

After SSE starts, a timeout produces an error chunk with code provider_timeout. Malformed JSON, an upstream error event or a missing terminal event produces stream_interrupted. The final [DONE] marker closes the stream even after an error. Check the error chunk and finish reason before treating the response as successful. Unconfirmed usage remains held for reconciliation.

The OpenAI adapter requests the provider's usage frame on SSE. A complete
stream releases the finish reason and confirmed usage after the upstream
`[DONE]`. The original hold stays available for reconciliation when
authoritative usage is missing. The contract tests use the
[OpenAI Python SDK](https://github.com/openai/openai-python/tree/v2.15.0)
against both mock provider transports.

## Response limits and slow clients

Both adapters request identity encoding and accept up to 8 MiB per upstream response. SSE lines have a 256 KiB limit. Oversized or compressed responses produce HTTP 502 with code provider_response_limit before a JSON response starts. After SSE starts the gateway reports that code in an error chunk followed by one completion marker.

Each downstream streaming send has 15 seconds to complete. A stalled send closes the provider iterator. The client may see a truncated stream. Incomplete usage stays reserved for review. X-Latency-Ms measures time to response headers.

## Exact response cache

Configure APERTURE_CACHE_SECRET with at least 32 random bytes encoded as text. Send X-Aperture-Cache with value exact and set temperature to zero on a nonstreaming request. Omit the header or send Cache-Control with no-store or no-cache to bypass reuse and storage. Use only for content suitable for temporary storage in Redis.

An eligible request returns X-Aperture-Cache with hit or miss. A hit gets a fresh request ID, zero provider token counts and an audit entry. A failed audit returns 503. The cache allows 60 eligible lookups per minute per tenant, key and role. A busy slot or an exceeded limit returns 429. A Redis cache error proceeds through normal provider admission, which still requires Redis and DynamoDB.

## Semantic glossary cache

Set X-Aperture-Cache to semantic for a single public English glossary question at temperature zero. The exact cache secret, scope, rate and opt-out rules apply. The gateway bypasses reuse for unsupported subjects, extra context, stop sequences, content blocks and streams. Example requests include “What is DNS?” and “Define the domain name system.” The local v2 sparse model searches at most five compatible phrasing candidates per concept. Set APERTURE_CACHE_TTL_SECONDS to a whole number from 1 to 300. The default is 300 seconds.

APERTURE_SEMANTIC_THRESHOLD defaults to 0.94. Values outside (0, 1] disable semantic lookup. A hit includes the match kind and similarity score in _aperture and the audit record. See the [evaluation](CACHE_EVALUATION.md).

## Shared chat admission

The gateway accepts up to 96 KiB of chat JSON by default and stops reading
chunked bodies when they exceed that bound. Body upload has a ten-second
deadline. Explicit and default output limits are capped at 4,096 tokens.
The ledger still reserves the configured provider input ceiling and the
requested output limit before dispatch.

Authenticated, authorized and valid chat requests share two rolling
60-second rate limits across replicas. Defaults are 120 requests per tenant
and 60 per key. Concurrent defaults are 12 active chats per tenant and four
per key. Cache hits count against the same admission controls. Admission
makes one Redis decision across both scopes, with no waiting queue. Rate
and concurrency failures return an OpenAI-style 429 with `Retry-After`.
Oversized bodies return 413 and a body timeout returns 408. Unavailable
Redis admission state returns 503 before cache access, budget reservation
or provider dispatch.

A request holds its capacity through its final ASGI send. The gateway releases
capacity on completion, error or disconnect. The overall chat deadline is
150 seconds, and the Redis lease expires after 180 seconds if the process
or release call fails. A cold or freshly restored Redis instance cannot
recover active leases it lost. DynamoDB budget reservations still govern
every paid dispatch. Keep Redis admission storage protected from eviction
and plan for safe traffic recovery after a state loss.

Set `APERTURE_CHAT_BODY_BYTES`, `APERTURE_CHAT_TENANT_RATE`,
`APERTURE_CHAT_KEY_RATE`, `APERTURE_CHAT_TENANT_ACTIVE`, and
`APERTURE_CHAT_KEY_ACTIVE` consistently on all gateway replicas.

## Streaming completion and proxies

The gateway emits a successful finish reason and final usage after the
provider's terminal event. If the provider disconnects after reporting token
counts but before its terminal event, the gateway emits a stream error and
retains the hold for reconciliation. A clean stream ends with one `[DONE]`
marker. A client that stops reading or disconnects can see a truncated stream.

Chat SSE responses send `X-Accel-Buffering: no` so a compatible reverse proxy
can forward chunks as they arrive. Configure upstream idle timeouts above the
gateway's provider deadline so the gateway can report upstream timeout errors.
Verify the proxy forwards client cancellation and preserves the gateway's
bounded downstream send behavior. The hosted test uses a pinned NGINX image
and shortened fixture deadlines with mock providers. The deployment plan
retains a separate ALB verification. [NGINX proxy buffering](https://nginx.org/en/docs/http/ngx_http_proxy_module.html#proxy_buffering)
