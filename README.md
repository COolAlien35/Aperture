# Aperture

Aperture is a gateway for OpenAI-style text chat. It authenticates tenant virtual keys, reserves budget before provider dispatch and records usage for a React dashboard. The [release evidence inventory](docs/RELEASE_EVIDENCE.md) tracks what has been verified. AWS deployment and release sign-off remain open.

## Run the mock demo

Use Docker Engine with Compose v2, Python 3.11.15 and Node 22.17.1. Run these commands from the repository root on a machine with space for the disposable stack. The demo needs no provider credentials.

```sh
npm --prefix dashboard ci
make bootstrap
make demo-up
make demo-smoke
make demo-url
```

Sign in at the printed loopback URL with a disposable Admin or Team Lead key from `.reports/demo/keys.json`. Keep the file private. The [SDK smoke test](scripts/demo_sdk.py) checks the response and waits for the charge to appear in the dashboard. Run `make demo-down` when finished, including after a failed smoke. It removes the demo volumes and key file. See the [demo runbook](docs/DEMO.md) for browser checks and isolation.

## Send a request

Use the loopback URL printed by the demo as the origin. The demo proxy adds an `/api` prefix to the gateway's [chat endpoint](docs/API.md). This example uses only the disposable local key.

```python
import json
import subprocess
from pathlib import Path
from openai import OpenAI

origin = subprocess.check_output(["make", "--no-print-directory", "demo-url"], text=True).strip()
key = json.loads(Path(".reports/demo/keys.json").read_text())["admin"]
with OpenAI(base_url=origin + "/api/v1", api_key=key, max_retries=0) as client:
    result = client.chat.completions.create(
        model="gpt-4o",
        messages=[{"role": "user", "content": "demo fixture"}],
        max_completion_tokens=10,
    )
    print(result.choices[0].message.content)
```

Only a [subset of text chat](docs/API.md) is supported. Tool calls, multimodal requests and structured output are rejected. Check the request ID and settlement state before retrying an ambiguous failure.

## How a paid request moves through Aperture

```mermaid
flowchart LR
    SDK[Chat client] --> GW[FastAPI gateway]
    UI[React dashboard] --> GW
    GW <--> R[Redis admission, breakers and cache]
    GW <--> D[(DynamoDB)]
    GW <--> P[Provider or mock]
    D --> Relay --> Kafka --> Consumer
    Consumer --> D
    Consumer --> DLQ[Kafka quarantine]
    Recovery[Reconciliation worker] <--> D
```

The [request sequence and schema](docs/ARCHITECTURE.md) explain how the monthly ledger and asynchronous dashboard stay consistent. A missing provider receipt can leave money reserved for review. The [incident runbooks](docs/INCIDENT_RUNBOOKS.md) cover interrupted settlement and replay.

## Development and operations

| Task | Start here |
|---|---|
| Run Python and dashboard tests | [CI commands and dependencies](docs/CI.md) and [integration tests](docs/INTEGRATION.md) |
| Review a change | [Branch history](docs/BASELINE.md#p00-integration-review), [design decisions](docs/adr/) and [execution tracker](docs/APERTURE_EXECUTION_TRACKER.md) |
| Review tenant controls | [Security](docs/SECURITY.md) and [scan coverage](docs/SECURITY_SCANS.md) |
| Investigate usage and spend | [Ledger audit](docs/LEDGER_AUDIT.md), [Grafana](docs/GRAFANA.md) and [alerts](docs/ALERTS.md) |
| Evaluate performance | [Benchmark method](docs/BENCHMARKS.md) and [measured results](docs/PERFORMANCE.md) |
| Plan deployment and cleanup | [Staging plan and costs](docs/STAGING_PLAN.md), [deployment controls](docs/STAGING.md) and [infrastructure](infra/terraform/README.md) |

## License and contributions

Aperture's original project material uses the [MIT License](LICENSE).
Third-party material remains subject to its own terms. See
[contributor attribution](docs/ATTRIBUTION.md) and [third-party notices](docs/DEPENDENCIES.md).

To propose a change, follow the [contribution guide](CONTRIBUTING.md) and open
a pull request for the maintainers to review.
