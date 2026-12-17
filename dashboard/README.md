# Aperture team dashboard

From the dashboard directory run `npm ci`, then `npm run dev`. The Vite proxy forwards /api to the local gateway on port 8080. Sign in with a team lead or admin virtual key. The page holds the key in memory until sign-out or reload. Use a private HTTPS origin and route /api to the gateway with the prefix removed when hosting the production build. DASHBOARD_ORIGINS accepts comma-separated browser origins for direct gateway access.

Use explicit origins such as `https://dashboard.example.com`. The deployed proxy owns TLS and host validation. See the [gateway security guide](../docs/SECURITY.md) for the browser and key boundaries.

Run `npm test` for server-rendered component checks, `npm run lint` for lint, `npm run typecheck` for strict TypeScript checks and `npm run build` for the production bundle. The React entry point, package setup, logo and metric cards come from team-c-integration at cfaa96b. The reporting view replaces the original default identity and sample-data fallback.

The [demo runbook](../docs/DEMO.md) starts the same-origin dashboard and runs the hosted browser scenarios against real gateway and storage processes.

## Data contract

GET /v1/governance/dashboard derives the tenant from the authenticated key. Month defaults to the current UTC month. The budget cards show the selected reservation month's ledger. Requests use the reporting timestamp and can appear in a later month. Read time indicates when the gateway queried the data. The usage index is eventually consistent. A missing budget displays an empty state. Money crosses the API as integer nano-USD strings.

The team_id-index query evaluates up to 25 records per page before applying the optional exact model filter. Empty filtered pages can have a next page. Redis holds opaque cursor state for ten minutes, bound to tenant, key, month and model. Refresh returns to page one. The gateway needs access to the configured DynamoDB table and its team_id-index, plus Redis for pagination.

The Actual charge column displays reported charges and pending pricing. Cache savings estimates are tracked separately in P11.

## Virtual keys

An Admin can open Manage keys, select a role and confirm issuance. Copy the new credential before dismissing it. The dashboard keeps the secret in component memory until dismissal or sign-out. Subsequent reads return identifiers and permissions only. Use a second administrator key to change the current credential.

Role edits require the displayed previous role. Refresh if another operator changed the record. The list reads the eventually consistent team index. If a creation response is lost, inspect the list and revoke any newly issued credential whose secret was lost before issuing a replacement.

## Monthly key limits

Under Manage keys, enter a USD amount with up to nine decimal places, save and confirm. The cap repeats each UTC month. An empty field removes the key cap while the team budget continues to apply. Zero blocks new paid requests when the key has no existing commitments. A limit below settled spend plus outstanding holds is rejected. Use another admin credential to edit the signed-in key.

PUT /v1/governance/keys/{identifier}/limit accepts limit_nano and expected_limit_nano as integer strings of up to 18 digits or null. Refresh before retrying a conflict. The displayed limit is read from the team index and can briefly lag a change.
