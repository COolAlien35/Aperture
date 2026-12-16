# Redis circuit breakers

Gateway routing uses one Redis hash per provider and resolved model. A process-local counter allowed each replica to probe independently. Lua uses Redis server time and atomically grants one probe lease per circuit. Three failures within a fixed 30-second window trigger a 30-second cooldown. A probe has 150 seconds to report its result. These initial settings require tuning under load.

A successful probe closes the circuit. Failure starts another cooldown. Expired tokens and responses from earlier circuit generations cannot overwrite newer state. An expired lease allows a replacement probe, so a long-running upstream call can overlap its replacement. A denied budget releases the probe. Shared-state admission failures return HTTP 503 before dispatch.

Nonstreaming requests may use a configured OpenAI fallback for supported aliases when the primary circuit is unavailable. The fallback has its own breaker and budget check. Streaming requests return 503 when the primary circuit is unavailable. The gateway performs no automatic replay of an in-flight provider call.

The health endpoint identifies the breaker storage and scope. A single process-wide count would misrepresent the per-model state. Run the shared-breaker tests with redis-server installed and permission to open a local Unix socket. The test disables TCP and persistence. Multi-process load, provider deadlines, retry policy and live metrics remain open.
