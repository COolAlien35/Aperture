# Hosted settlement integration

The **Isolated settlement integration** job in [CI](../.github/workflows/ci.yml)
runs on a disposable Ubuntu runner. It builds the runtime image once for the
gateway, relay, reporting consumer, mock provider and probe. The separate
[integration Compose file](../integration/compose.yml) uses pinned Redis, Kafka
and DynamoDB Local images. Its internal network has no published ports. No
provider credentials, workstation environment file or cloud account are needed.

The test mounts a gateway entry point that points the Anthropic adapter at the
mock service. This entry point and the test provider stay outside the production
image. The probe creates the single-table schema and a three-partition Kafka
topic before the workers start. It generates one disposable key in memory,
stores its lookup ID and supplies a synthetic tenant allocation.

## Expected evidence

The fixture charges two nano-USD per input token and seven per output token.
The input bound of 100 and requested output limit of 10 require a reservation of
270 nano-USD. Each response reports ten input and three output tokens, costing
41 nano-USD.

| Step | Expected result |
|---|---|
| JSON request | Translated text and 13 total tokens. The initial allocation of 311 leaves 270 available. |
| Streaming request | Matching text and usage, one terminal frame and 229 available. |
| Third request | HTTP 402. The mock has received exactly one JSON and one streaming call. |
| Delivery | The relay publishes both request IDs with the team partition key and trace context. The reporting group commits both offsets. |
| Replay | The probe republishes one original message on the same partition and waits for the reporting group to commit past the duplicate. |
| Audit | Two attempts, two dashboard rows, zero reserved, 82 settled, 229 available and 82 committed to the key. The [independent audit](LEDGER_AUDIT.md) must pass. |

The artifact named `aperture-integration-<commit>` retains the probe summary,
container status and selected diagnostic fields for seven days. On failure,
inspect the first failing step and the job artifact. The cleanup step runs
even after a failed assertion and removes the project's containers and volumes.

This exercise covers a single broker, DynamoDB Local and synthetic provider usage.
A duplicate publication after a successful commit tests idempotency. Crash timing,
unpriced replay, multi-worker contention, dependency outages, managed AWS behavior
and real provider billing still need separate evidence.
