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
