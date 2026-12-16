# Aperture team dashboard

From the dashboard directory run `npm ci`, then `npm run dev`. The Vite proxy forwards /api to the local gateway on port 8080. Sign in with a team lead or admin virtual key. The page holds the key in memory until sign-out or reload. Use a private HTTPS origin and route /api to the gateway with the prefix removed when hosting the production build. DASHBOARD_ORIGINS accepts comma-separated browser origins for direct gateway access.

Run `npm test` for server-rendered component checks, `npm run lint` for lint and `npm run build` for the production bundle. The React entry point, package setup, logo and metric cards come from team-c-integration at cfaa96b. The reporting view replaces the original default identity and sample-data fallback.

## Data contract

GET /v1/governance/dashboard derives the tenant from the authenticated key. Month defaults to the current UTC month. The budget cards show the selected reservation month's ledger. Requests use the reporting timestamp and can appear in a later month. Read time indicates when the gateway queried the data. The usage index is eventually consistent. A missing budget displays an empty state. Money crosses the API as integer nano-USD strings.

The team_id-index query evaluates up to 25 records per page before applying the optional exact model filter. Empty filtered pages can have a next page. Redis holds opaque cursor state for ten minutes, bound to tenant, key, month and model. Refresh returns to page one. The gateway needs access to the configured DynamoDB table and its team_id-index, plus Redis for pagination.
