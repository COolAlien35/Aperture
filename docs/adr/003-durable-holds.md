# Durable monthly holds and settlement

The gateway checks the Redis tenant limit as an advisory preflight. The check reads the existing monthly usage key without incrementing it. A conditional DynamoDB transaction owns the hold. This avoids having to undo a provisional Redis deduction after an ambiguous DynamoDB response. The Redis usage display can be stale until the reporting mirror is implemented.

## Configuration

Set DYNAMODB_ENDPOINT and DYNAMODB_TABLE consistently for the gateway and worker. Configure APERTURE_PRICES as JSON keyed by provider and resolved model. This synthetic test entry illustrates the units.

    {"anthropic":{"claude-sonnet-4-6":{"version":"synthetic","input_nano":2,"output_nano":7,"max_input_tokens":100}}}

One USD equals 1,000,000,000 nano-USD. Configure positive integer rates for the highest applicable input and output cost per token and a verified upper bound on all accepted input tokens, including overhead. The hold covers that entire input ceiling and the output limit sent to the provider. This reduces concurrency for small requests. The two-rate calculation assumes standard text usage with no additional charges or discounts. Real-provider pricing and model ceilings require validation before use.

For a fresh tenant and UTC month, create a unique row with PK TEAM#<tenant>, SK BUDGET#<YYYY-MM> and numeric available_nano equal to the starting limit. Set reserved_nano and settled_nano to zero. Use a conditional insert to prevent resetting existing commitments. Existing Redis-only limits and dashboard approvals require migration. Missing prices block dispatch with 503. Insufficient durable funds return 402.

Readiness and chat admission reload the budget script when Redis has lost
its script cache. When the explicit Redis tenant limit is absent, admission
rebuilds a 60-second, UTC-month-scoped availability snapshot with a strongly
consistent read of the monthly ledger. A restrictive snapshot triggers a
fresh read. A permissive snapshot still needs a conditional DynamoDB hold
and dispatch intent. A missing monthly ledger with an absent Redis limit
returns 503. Explicit Redis limits apply when present. After an empty Redis
restart, rate counters and concurrency leases start empty. Historical Redis
reporting keys require separate restoration.

## Failure and recovery

Admission subtracts the bound from available_nano and adds it to reserved_nano while creating the attempt. A failed or ambiguous write blocks dispatch. Each current route dispatches at most once, so the request ID identifies that attempt. Multiple attempts will require distinct IDs.

On complete provider counts within bounds, one transaction removes the hold, refunds the difference, increments settled_nano, closes the attempt and creates a pending outbox row. The attempt condition protects against repeat settlement. Missing, invalid or excessive counts leave the hold for review. An ambiguous transaction result requires a consistent read of the attempt before recovery. The [recovery worker](005-hold-recovery.md) retries persisted counts. Redis refresh remains open. The [settlement relay](004-settlement-relay.md) now publishes ledger-backed usage.

Moto tests cover conditional writes and rollback. Repeat the contention and crash scenarios against the deployment database before release.

## Budget administration and migration

A team budget approval requires an initialized UTC-month ledger. Approval
uses a single DynamoDB transaction to conditionally change the monthly
available balance and move the request from pending to approved. Existing
reservations and settlements are preserved. The old balance is compared in
the transaction so concurrent admissions, settlements or policy changes can
cause a retry instead of overwriting commitments. A previously approved
request can be read back, and a concurrent denial cannot overwrite it.
Redis is refreshed after the commit and remains advisory. A Redis failure
can restrict service until the mirror is repaired.

Use `python -m scripts.budget_policy` with the exact team, UTC month, table
and region. The command previews by default. For a legacy cutover, quiesce
legacy writers and verify the opening spend and absence of unsettled legacy
calls from independent evidence. Supply `--opening-spend-usd` and an opaque
`--evidence-ref`. Initialization records the verified spend and only inserts
a missing row. Repeating the same import leaves activity after cutover
unchanged. Keep prior reporting evidence for comparison with the opening
balance. The ledger audit counts opening spend separately from newly settled
attempts.

To resize or roll back a change, supply `--expected-limit-usd` and the desired
`--limit-usd`. The compare-and-set preserves both reserved and settled spend.
A reduction below those commitments is rejected. Rollback never deletes an
active ledger. For the current month, a successful apply or a replay of the
same operation refreshes the advisory Redis limit when `REDIS_URL` is set.

Budget amounts accept at most nine fractional USD digits of precision and
are stored as exact integer nano-USD. Active holds retain their provider,
model, price version, input ceiling and maximum output across later catalog
edits. The two-rate text calculation assumes an input ceiling verified for
the upstream route and excludes unsupported charge dimensions. DynamoDB
Local validation uses synthetic prices. Confirm live provider ceilings and
pricing in the bounded staging checks before enabling real spend.

## Free-tier deployment constraint

Development and hosted tests use DynamoDB Local. For managed staging use
DynamoDB Standard with provisioned read and write capacity within the
account's available free-tier allocation, and keep traffic capped. Account
for indexes, strongly consistent reads and transactional writes. Run load
and fault tests locally or in hosted CI and keep managed staging to a small
smoke test unless separately authorized. Other AWS services and DynamoDB
features can incur charges. [AWS DynamoDB pricing](https://aws.amazon.com/dynamodb/pricing/)
