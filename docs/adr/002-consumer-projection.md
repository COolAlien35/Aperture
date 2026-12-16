# Transactional usage reporting

The Team C handler at cfaa96b wrote the marker, usage row and monthly aggregate separately. A crash after writing the marker could suppress a retry before the other writes completed.

The consumer now submits one DynamoDB transaction. It checks for the legacy marker, inserts a tenant-scoped marker with a payload digest, inserts a usage row and increments the reporting aggregate. After a cancellation, only a consistent read of an identical marker counts as successful replay. Other failures propagate before offset commit. This adds transaction cost and per-message commit overhead.

A conflicting payload or legacy marker can halt progress until reviewed. The current identity is one request per tenant. Multiple attempts and pricing corrections require distinct event identities before rollout. Reporting uses the reservation month when present and the event timestamp month for legacy records. Authoritative budget settlement must retain the original reservation month. See the [phase tracker](../PROGRESS.md) for integration checks.
