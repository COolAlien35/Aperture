# Request sequence and storage

The [service map](../README.md#how-a-paid-request-moves-through-aperture) shows the runtime components. This sequence covers an uncached JSON request with confirmed provider counts. The dashboard can lag a successful response.

```mermaid
sequenceDiagram
    participant C as Client
    participant G as Gateway
    participant D as DynamoDB
    participant P as Provider
    participant R as Relay
    participant K as Kafka
    participant W as Consumer
    C->>G: Authenticated chat request
    G->>G: Validate input, check admission and select route
    G->>D: Reserve bounded cost and create attempt
    alt Insufficient funds
        G-->>C: 402 before dispatch
    else Reservation accepted
        G->>D: Record dispatch intent
        G->>P: Send request
        P-->>G: Completion and token counts
        G->>D: Persist evidence
        G->>D: Settle balance and write outbox atomically
        G-->>C: Completion
        R->>D: Claim outbox event
        R->>K: Publish and await acknowledgement
        R->>D: Record delivery
        K->>W: Deliver event
        W->>D: Project usage, marker and reporting total
        W->>K: Commit offset after successful processing
    end
```

[Exact cache](adr/010-exact-cache.md) hits avoid provider dispatch. [Streaming](API.md) can expose content before final usage arrives. If counts are missing, follow [hold recovery](adr/005-hold-recovery.md). Reconciliation can settle recorded evidence without calling the provider again.

## Single-table relationships

The diagram shows logical relationships for priced attempts. DynamoDB enforces the write conditions through application transactions. These lines describe shared identifiers rather than database foreign keys.

```mermaid
erDiagram
    MONTHLY_BUDGET ||--o{ ATTEMPT : funds
    ATTEMPT ||--o| OUTBOX : emits
    OUTBOX ||--o| PROCESSED : projects
    PROCESSED ||--|| USAGE : identifies
    MONTHLY_SPEND ||--o{ USAGE : aggregates
```

| Record | Partition / sort key pattern | Responsibility |
|---|---|---|
| Budget | TEAM#tenant / BUDGET#YYYY-MM | Available, reserved and settled nano-USD |
| Attempt | TEAM#tenant / ATTEMPT#attempt | Reservation month, price snapshot, intent and evidence |
| Outbox | TEAM#tenant / OUTBOX#attempt | Durable work for the relay |
| Marker | TEAM#tenant / PROCESSED#attempt | Digest used to recognize replay |
| Usage | KEY#key_id / USAGE#timestamp#attempt | Per-key reporting detail |
| Reporting total | TEAM#tenant / SPEND#YYYY-MM | Consumer projection for the month |

The [ledger](../gateway/budget/ledger.py) controls admission. The [projection](../consumer/handler.py) uses the request ID for legacy events without attempt IDs. An identical replay must leave spend unchanged. Investigate conflicting payloads via [quarantine](KAFKA_QUARANTINE.md). Verify totals against independent allocation and dispatch evidence using the [ledger audit](LEDGER_AUDIT.md).
