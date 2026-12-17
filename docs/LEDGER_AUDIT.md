# Monthly ledger audit

Run this read-only check after pausing writes and draining the settlement relay and consumer. Configure the DynamoDB endpoint, table, region and read-only credentials for the target environment. The script uses a paginated, strongly consistent scan. Concurrent changes can span multiple pages and produce a mixed view. A full scan consumes read capacity and holds the selected tenant's records in memory.

Supply the original monthly allocation in nano-USD from an independent policy record. For a controlled workload, also supply the expected count of durable attempts from the test harness. Exclude requests rejected before reservation. The following example uses synthetic values.

    python -m scripts.verify_ledger --team tenant --month 2025-12 --limit-nano 270 --expected-attempts 1

The JSON summary contains aggregate amounts, counts and issue categories. Exit zero requires matching balances, usage, markers, reporting totals and outbox records with no pending work. A nonzero result warrants investigation. Check pending holds with the recovery worker and outstanding deliveries with the relay before rerunning. The auditor never repairs records.

The calculation uses stored price snapshots. It cannot verify the provider invoice or detect a wholly absent attempt without independent evidence. The count check cannot identify equal numbers of missing and extra attempts. Use a dedicated tenant and month for a controlled run. Legacy usage without a reservation month falls back to its timestamp, and historical reporting totals can trigger discrepancies.

For a controlled mock run, pass `--dispatch-journal journal.json` to
compare every durable attempt with independent provider observations.
The journal is a JSON array restricted to the audited tenant and UTC
reservation month. Each entry provides `attempt_id`, `provider` and
`model`, plus `input_tokens`, `output_tokens` and `cost_nano` for a
confirmed charge. Discrepancies identify missing or duplicate dispatches,
missing attempts, mismatched charges or a stale pending count. The
isolated Compose provider captures only these fields for the integration
audit. Its journal uses the mock provider's own fixed tariff.
