# Retry only connection establishment

A read timeout can follow billable inference. Retrying it could create a second charge. Both adapters retry only HTTPX connection timeouts before sending request bytes, with at most three connection attempts and full jitter up to 100 and 200 milliseconds. All attempts share one monotonic 120-second provider deadline. HTTP errors return through the normal adapter path. Future retries of billable requests require distinct attempts and reservations.

The streaming adapter bounds each upstream read by the remaining time. It yields control to the downstream HTTP server between reads. A stalled downstream send can extend elapsed wall time until the next read. The [response limit decision](009-bounded-provider-io.md) covers send timeouts and response sizes. Multi-replica fault drills remain open. Cancellation propagates after cleanup. A broken stream keeps the reservation pending unless complete usage was confirmed.
