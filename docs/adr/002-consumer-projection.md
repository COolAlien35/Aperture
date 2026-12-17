# Transactional usage reporting

The Team C handler at cfaa96b wrote the marker, usage row and monthly aggregate separately. A crash after writing the marker could suppress a retry before the other writes completed.

The consumer now submits one DynamoDB transaction. It checks for the legacy marker, inserts a tenant-scoped marker with a payload digest, inserts a usage row and increments the reporting aggregate. After a cancellation, only a consistent read of an identical marker counts as successful replay. Other failures propagate before offset commit. This adds transaction cost and per-message commit overhead.

A conflicting payload or legacy marker can halt progress until reviewed. The consumer uses the attempt ID for versioned settlements and the request ID for legacy events. Reporting uses the reservation month when present and the event timestamp month for older records. Authoritative budget settlement retains the original reservation month.

## Version 1 settlement events

A settlement carries `schema_version: 1`, a logical `request_id`, an
`attempt_id`, and the immutable `event_id` formed by appending
`#settled` to the attempt ID. Its successful financial transition
includes the tenant and key IDs, provider and model, pricing version,
currency USD, integer `cost_nano`, authoritative or admin-resolved
usage, reservation month, and the time of settlement. The message
includes the gateway's trace context when available. Kafka headers
carry the relay span context.

Unversioned messages retain their original format and replay digest.
The consumer rejects invalid explicit versions and conflicting payloads
before offset commit.

A version 1 pending event uses `status: pending`, `usage_source: unknown`
and `<attempt_id>#pending`. It has no actual cost or authoritative token
counts. Its marker binds the request, key, provider, model, price version
and reservation month to the eventual settlement. A matching settlement
replaces the pending usage row, decrements the pending count and adds
confirmed cost and tokens in one reporting transaction. A pending event
arriving after settlement records its replay marker without changing usage
or totals. Both transitions preserve the authoritative budget. Legacy
events continue to project and replay with their existing contract.

Upgrade all consumers before allowing version 1 pending events into the
topic. Until that cutover, keep producers on the original settlement-only
format. A rollback must keep consumers that understand pending events for
as long as those events can be replayed.
