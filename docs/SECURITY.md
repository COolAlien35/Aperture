# Gateway security

## Tenant permissions

Caller identity comes from a strongly consistent lookup of the virtual key in DynamoDB. The result supplies the tenant and role. The gateway applies the role policy and validates the request before making a paid reservation.

| Action | Developer | Team Lead | Admin |
| --- | --- | --- | --- |
| Chat | Standard models in the role allowlist | Standard and higher-cost models in the role allowlist | Supported and priced models |
| Submit a budget request for own tenant | Yes | Yes | Yes |
| Read own tenant's dashboard, forecast, summary and budget requests | | Yes | Yes |
| Approve or deny a budget request, or resolve a flagged hold | | | Yes |
| List, issue, revoke, change roles or cap keys for own tenant | | | Yes |

Developer access includes `gpt-4o-mini`, `gpt-3.5-turbo` and `claude-haiku-4`. Team leads also have `gpt-4o`, `gpt-4-turbo` and `claude-sonnet-4-6`. See the [role allowlists](../gateway/auth/rbac.py) for retained older model names. Provider pricing and availability apply to every role.

Revocation applies to subsequent reads on every replica. If provisioning sets the optional numeric `expires_at_epoch` field, a key expires at that UTC epoch second. Paid reservations also check the key status, expiry, tenant, limit and authorized role within the transaction. Administrative mutations recheck their actor in the transaction. A failed DynamoDB lookup returns 503. Existing admitted requests may finish and reconcile against their original holds.

## Threats and control boundaries

- **Tenant isolation and stolen virtual keys.** Tenant queries and writes use the authenticated tenant. Role changes and revocations take effect for subsequent requests. Dashboard page cursors bind to the tenant, key and filter. Virtual keys have one-time display and a versioned digest identifier. [Key design and rotation](adr/001-virtual-key-lookup.md)
- **Browser origin and credential exposure.** Configure explicit browser origins with `DASHBOARD_ORIGINS`. Prefer a same-origin HTTPS deployment with `/api` forwarded to the gateway. The dashboard keeps the bearer key in memory. Cookies carry no gateway authentication. Gateway entry points ignore forwarded scheme and client-address headers, and API routes use canonical paths without slash redirects. Terminate TLS and validate the dashboard host at the ingress.
- **Untrusted request content and upstream selection.** The gateway validates text chat and model permissions before dispatch. Operator-configured provider endpoints handle the outbound calls and redirects are disabled. Treat user text and generated output as untrusted content. Provider credentials stay on the server.
- **Spend abuse, outages and replay.** Shared admission bounds request bodies and in-flight work. Durable holds authorize paid attempts, and the outbox cap limits outstanding reporting work. Projection replay uses tenant-scoped markers and atomic updates. [Admission and stream contract](API.md) · [Settlement delivery](adr/004-settlement-relay.md)
- **Secrets in logs and dependencies.** Gateway entry points disable the default URL access log. Structured operational events use request IDs, bounded labels and error types. Keep bearer keys, prompts and customer data out of workflow evidence and issue reports. CI scans history, dependencies, application code and the runtime image. [Security scans and exceptions](SECURITY_SCANS.md)

## Incident response

Revoke a leaked virtual key through a second tenant admin or the scoped operator CLI. Verify a request using the revoked key fails on another healthy replica. Pause affected paid traffic if key state cannot be confirmed. Retain sanitized request IDs, timestamps, ledger rows and audit records, then reconcile unresolved holds. Rotate exposed provider or infrastructure credentials through the owning secret store, reload affected services and verify access with a bounded smoke test.

Report a vulnerability privately to the repository maintainer, `COolAlien35`. Use GitHub's private vulnerability report form when available. Include the affected revision, impact and a sanitized description. For temporary exceptions follow the owner, rationale, compensating control and expiry requirements in the [security scan policy](SECURITY_SCANS.md).

## Local fixtures and staging

The local schema command creates the table by default. Demo seeding requires `python -m scripts.init_dynamodb --seed-local` and an allowlisted DynamoDB Local endpoint. Use independently created synthetic v1 credentials for integration tests. Deploy the staging schema and issue scoped staging keys through the approved environment workflow.
