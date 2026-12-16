# Audited hold resolution

A tenant administrator can resolve missing evidence using a referenced billing case. Automatic expiry could refund a billable request. The operator supplies verified counts or confirms a zero charge. The ledger calculates the charge using the stored price snapshot.

A conditional transaction updates the original monthly balance and attempt, writes a settlement outbox record with admin provenance and creates a unique resolution record. The audit stores the operator's key identifier, timestamp, decision, evidence reference, counts, hold amount and cost. Any failed condition rolls back all four writes. A provider count already saved on the attempt takes precedence. Provider evidence arriving after manual closure requires investigation.

The upstream case system remains external. The gateway cannot verify the contents of the case. The audit row is protected against replacement by this transaction. Table-level retention controls and live race tests remain deployment work.
