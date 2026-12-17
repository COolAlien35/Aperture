# Redis circuit breakers

Gateway routing uses one Redis hash per provider and resolved model. A process-local counter allowed each replica to probe independently. Lua uses Redis server time and atomically grants one probe lease per circuit. Three failures within a fixed 30-second window trigger a 30-second cooldown. A probe has 150 seconds to report its result. These initial settings require tuning under load.

A successful probe closes the circuit. Failure starts another cooldown. Expired tokens and responses from earlier circuit generations cannot overwrite newer state. An expired lease allows a replacement probe, so a long-running upstream call can overlap its replacement. A denied budget releases the probe. Shared-state admission failures return HTTP 503 before dispatch.

JSON and SSE requests can use a configured OpenAI fallback for supported aliases when the primary circuit is unavailable at routing time. The fallback requires authorization, its own breaker permit and a durable hold at the fallback model's price. A failure after dispatch stays attached to the original attempt. An unavailable compatible route returns 503 before a paid reservation.

A valid Retry-After on HTTP 429 or 503 can open the shared circuit immediately. The gateway caps that hint at 300 seconds and uses at least the standard cooldown. Permanent upstream 4xx responses outside the transient classes release the probe without increasing the failure count. Connection retries stay within the provider dispatch deadline.

Run the shared-breaker tests with redis-server installed and permission to open a local Unix socket. The hosted P09 drill verified fallback, cooldown and probe fencing across two gateway replicas. Credentialed provider and deployed ingress checks remain in P15. [Hosted provider drill](https://github.com/COolAlien35/Aperture/actions/runs/49977509491/job/154050563308)
