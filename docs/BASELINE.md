# Aperture baseline, 15 December 2026

See the [phase tracker](PROGRESS.md) for current implementation and test results.

The initial main checkout was clean at e42f29c673e2df361a90a094d36f26d3384d4332. Counts below compare committed history to that snapshot.

| Upstream branch | Tip | Ahead / behind main | Finding |
|---|---|---:|---|
| main | e42f29c | 0 / 0 | FastAPI gateway, governance, scripts, four Compose services and one CI workflow. Consumer and dashboard have placeholders. |
| team-a-integration | 74ee8fa | 0 / 12 | Gateway, routing and test commits are ancestors of main. |
| team_b_integration | 9b3fe02 | 1 / 0 | Adds 30 governance tests. Fast-forwarded into the local Phase 1 branch with original authorship. |
| team-c-integration | cfaa96b | 7 / 3 | Contains Kafka consumer, React dashboard, lockfile, integration scripts and schema work. A trial three-way merge reported source conflicts in gateway/main.py and gateway/middleware/budget.py and seven tracked bytecode conflicts. Review these components during their respective phases. |

## Reproducing the test counts

Use Python 3.11.15 with requirements.lock. Run the following command from the repository root.

    .venv/bin/python -m pytest -q tests test_gateway.py test_reconciliation.py --import-mode=importlib

Main passed 117 tests. After including Team B, 147 passed. Both runs reported a Starlette TestClient deprecation. These runs exclude the service-dependent scripts under scripts/. The baseline CI workflow masks pytest failures. Coverage, persisted mock usage and benchmarks remain unverified.

On the initial checkout, docker compose config --quiet failed on a missing .env file. It passes after making that file optional. Host ports now bind to loopback.

## Implementation sequence and exit evidence

1. Baseline and reproducible local setup. Verify a clean-clone mock request with persisted usage.
2. Authentication, validation and provider contracts. Verify role and tenant denials before reservation.
3. Pricing, durable reservations and reconciliation. Verify ledger invariants under contention and crashes.
4. Outbox and consumer. Integrate Team C accounting work and verify replay and outage recovery.
5. Routing and streaming. Verify cross-replica breakers, bounded retries and disconnect behavior.
6. Cache, dashboard and telemetry. Evaluate isolation and cache quality and integrate dashboard functionality.
7. CI and container hardening. Require green checks on the candidate SHA.
8. AWS staging. Verify deployment and rollback after account, region and spending limit approval.
9. Benchmarks. Record measured workload results and independently audit the ledger.
10. Recovery, release and cleanup. Verify restore, attribution, release gates and resource audit.

Team ownership and personal contribution claims await contributor confirmation.

## Separate-machine verification

Run the container build, Compose startup, readiness and authenticated mock completion on a machine with adequate disk capacity. Verify the matching persisted usage record before marking the local-stack gate complete. The original machine's image pull ended with a container storage I/O error. Python unit and mocked HTTP tests run independently with make test-unit.

## P00 integration review

Main was at `b3089be` with the tracker. The review branch merges
`codex/consumer-recovery@c37684b` into that base without conflicts and retains the
original commits. Review it into main using a merge commit to preserve the
cumulative branch history. [Comparison](https://github.com/COolAlien35/Aperture/compare/b3089be...c37684b)

| Area | Contribution and review scope |
|---|---|
| Gateway and governance | Main contains Team A's gateway work. The candidate includes Team B's additional governance tests at `9b3fe02` and the subsequent request, routing and accounting changes. Review the [chat contract](API.md) and request admission before financial changes proceed. |
| Event delivery and schema | Team C's consumer and reporting work is represented by the transactional implementation described in [ADR 002](adr/002-consumer-projection.md). Retain its migration caveat for legacy markers. The current consumer identifies a request per tenant. P07 owns separate attempt and event identity and pending-to-priced updates. |
| Dashboard and remaining Team C commits | The candidate integrates real tenant budget, request and key data. The separate Team C tip `cfaa96b` includes mock-backed views, earlier schema and README diagrams. Use those as references for P10 and P18 and compare against current contracts before importing any material. PR attribution and coverage views remain product follow-ups subject to team agreement. |
| Infrastructure and CI | The candidate runs Python, React, monitoring, hosted Docker and security jobs. CI and Security both passed historically at `c37684b`. Recheck the PR revision. AWS infrastructure and protections belong to P13–P15. |

DynamoDB owns the UTC monthly ledger in integer nano-USD. The current Redis
check and Kafka reporting aggregate do not own budget admission. See
[ADR 003](adr/003-durable-holds.md) and the [engineering specification](APERTURE_COMPLETION_PLAN.md).
Component ownership and approval are pending team confirmation. Git history
preserves the existing author attribution.

### Functional baseline

The original result was 117 Python tests on `e42f29c`. The reviewed branch's
hosted Compose smoke is the first available end-to-end mock baseline. The
`Isolated settlement integration` job records `Uncached mock baseline` in
`result.log` with one JSON completion and one fully consumed SSE response,
measured from the client in milliseconds. Cache opt-in is omitted, and the probe
verifies one mock call in each mode, expected budget rejection, delivery, replay
and reconciled totals. This baseline describes a single sequential smoke run
using Redis, Kafka and DynamoDB Local. P16 owns matched repeat runs, throughput,
percentiles, and AWS measurements.

[PR #1](https://github.com/COolAlien35/Aperture/pull/1) merged as `4374f2c`
at the user's direction. GitHub recorded no separate reviewer approval.
The PR head was `4482fde` and GitHub's tested merge revision was `c02e82f`.
[CI](https://github.com/COolAlien35/Aperture/actions/runs/49912292184) and
[Security](https://github.com/COolAlien35/Aperture/actions/runs/49912292709)
passed. The mock smoke recorded 201.66 ms for JSON and 5,153.83 ms for SSE.
These are individual client wall-clock samples.
