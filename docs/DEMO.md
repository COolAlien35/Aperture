# Local mock demo

The demo uses Docker Engine and Compose v2, Node from [.node-version](../.node-version), Python from [.python-version](../.python-version), and the locked npm and Python dependencies. Hosted CI verifies the clean workflow on Ubuntu 24.04 amd64. macOS users can run the same commands with Docker Desktop and its Linux engine.

Run from the repository root.

```sh
npm --prefix dashboard ci
make bootstrap
make demo-up
make demo-smoke
make demo-url
```

Open the printed loopback origin and sign in with the Admin or Team Lead credential in `.reports/demo/keys.json`. The file is created with owner-only permissions. It also contains a Developer key for the permission check and an Admin key for a second tenant. Treat these as disposable test credentials. Demo provisioning creates the schema, Kafka topic, synthetic usage, and a reserved hold. The SDK smoke issues a real gateway request to a mock provider, then waits for the charged request to appear in the tenant dashboard.

The default demo project is `aperture-demo`. The gateway, mock providers, workers, Redis, Kafka and DynamoDB Local share an isolated network. NGINX serves the built dashboard and forwards its same-origin `/api/v1` path to the gateway. The only published port is a dynamically allocated IPv4 loopback port on NGINX. The demo uses a fixed Compose configuration and an empty Compose env file. Normal development uses `docker-compose.yml`. Staging uses its own approved configuration and credentials.

| Demo path | Fixture coverage |
| --- | --- |
| `gpt-4o` → mock Anthropic Sonnet | JSON and text SSE, with confirmed token counts |
| `gpt-4o-mini` → mock Anthropic Haiku | JSON and text SSE, with confirmed token counts |
| Configured `gpt-4o` → mock OpenAI fallback | JSON and text SSE when selected before dispatch |

Use a ten-token output limit with this mock provider. Provider support beyond the demo and live credential checks follow the [chat contract](API.md).

## Browser suite and cleanup

Run the suite after one successful SDK smoke on a fresh demo dataset.

```sh
cd dashboard
npx --no-install playwright install chromium
cd ..
APERTURE_DEMO_URL="$(make --no-print-directory demo-url)" npm --prefix dashboard run test:browser
make demo-down
```

CI installs Chromium's Linux system dependencies and records sanitized pass/fail results. Traces, videos and screenshots are off because the browser exercises credential issuance. `make demo-down` removes the Compose project, test volumes and credential file. Run it before recreating a clean dataset. Use separate `aperture-demo-*` project names and separate `APERTURE_DEMO_KEYS` paths for concurrent instances.

## Staging dashboard hosting

Serve the static Vite bundle behind an HTTPS ingress with `/api/v1/` proxied to the gateway on its private origin. Access to tenant data and key operations uses the existing bearer authorization. The browser makes same-origin requests and keeps the key in memory. Configure an explicit dashboard origin if direct cross-origin access is required. Limit ingress forwarding to the public API routes and keep operations endpoints private. P14 owns the AWS infrastructure and P15 verifies deployed origin, TLS and browser behavior. [Gateway security](SECURITY.md)
