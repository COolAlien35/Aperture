# Durable monthly holds and settlement

The gateway checks the Redis tenant limit as an advisory preflight. The check reads the existing monthly usage key without incrementing it. A conditional DynamoDB transaction owns the hold. This avoids having to undo a provisional Redis deduction after an ambiguous DynamoDB response. The Redis usage display can be stale until the reporting mirror is implemented.

## Configuration

Set DYNAMODB_ENDPOINT and DYNAMODB_TABLE consistently for the gateway and worker. Configure APERTURE_PRICES as JSON keyed by provider and resolved model. This synthetic test entry illustrates the units.

    {"anthropic":{"claude-sonnet-4-6":{"version":"synthetic","input_nano":2,"output_nano":7,"max_input_tokens":100}}}

One USD equals 1,000,000,000 nano-USD. Configure positive integer rates for the highest applicable input and output cost per token and a verified upper bound on all accepted input tokens, including overhead. The hold covers that entire input ceiling and the output limit sent to the provider. This reduces concurrency for small requests. The two-rate calculation assumes standard text usage with no additional charges or discounts. Real-provider pricing and model ceilings require validation before use.

For a fresh tenant and UTC month, create a unique row with PK TEAM#<tenant>, SK BUDGET#<YYYY-MM> and numeric available_nano equal to the starting limit. Set reserved_nano and settled_nano to zero. Use a conditional insert to prevent resetting existing commitments. Also configure the Redis budget:limit:<tenant> value in USD. Existing Redis-only limits and dashboard approvals require migration. Missing prices block dispatch with 503. An absent monthly balance or insufficient funds returns 402 after Redis approval.

## Failure and recovery

Admission subtracts the bound from available_nano and adds it to reserved_nano while creating the attempt. A failed or ambiguous write blocks dispatch. Each current route dispatches at most once, so the request ID identifies that attempt. Multiple attempts will require distinct IDs.

On complete provider counts within bounds, one transaction removes the hold, refunds the difference, increments settled_nano, closes the attempt and creates a pending outbox row. The attempt condition protects against repeat settlement. Missing, invalid or excessive counts leave the hold for review. An ambiguous transaction result requires a consistent read of the attempt before recovery. The [recovery worker](005-hold-recovery.md) retries persisted counts. Redis refresh remains open. The [settlement relay](004-settlement-relay.md) now publishes ledger-backed usage.

Moto tests cover conditional writes and rollback. Repeat the contention and crash scenarios against the deployment database before release.
