# Dashboard key administration

GET and POST /v1/governance/keys list and issue same-team credentials. PATCH and DELETE on the lookup identifier update a role or revoke the credential. Every endpoint requires an authenticated Admin. The server derives team scope from the credential. A separate operator CLI remains available for bootstrap.

A DynamoDB transaction rechecks the actor's active administrator grant, conditionally mutates the target and inserts a unique KEY_AUDIT row. Role updates condition on the previously displayed role. Operators cannot edit their own key. An administrator can delegate administrator privileges within the same team. The audit includes the action, timestamp and actor and target identifiers. The issue response carries the only plaintext copy returned by the service.

The index can briefly lag a change. Authentication reads the durable key consistently. A timeout can leave issuance uncertain. The dashboard avoids automatic retries. Operator review is required if the one-time response is lost. See [monthly key limits](012-key-budgets.md) for spending controls.
