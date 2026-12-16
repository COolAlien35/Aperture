# Monthly commitments per virtual key

The team budget and an optional recurring key cap both apply. Admission conditionally increments the key's UTC-month commitment in the same DynamoDB transaction as the team hold and attempt record. The transaction verifies the active key, team and observed cap. A concurrent edit invalidates stale admission decisions. Settlement subtracts the unused amount from the original month's commitment, including after revocation. Outstanding holds stay committed until settled. A key cap can restrict access but cannot increase the team budget.

Key metadata stores one integer counter per active month, including uncapped months. This adds one transactional update per admission and settlement. Removing a cap preserves the counter. Limit edits require an admin, the expected previous cap and sufficient room for existing commitments. The audit row and policy change commit together.

## Upgrade

Drain older gateway writers before enabling caps. They lack the key accounting transaction. When first applying a limit during a month, the API queries the tenant's earlier attempts and imports settled charges from records predating key tracking. It refuses to enable the cap while such holds are unresolved. A monthly import marker prevents recounting after removal and reapplication. The history query can be expensive for high-volume tenants. New attempts use the tracked counter. Keep revoked metadata until outstanding settlements complete.

Moto tests cover eight contending reservations, late settlement across UTC months, stale edits, historical charges and cap removal. Repeat against the deployment database before relying on production concurrency guarantees.
