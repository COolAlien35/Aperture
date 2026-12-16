# Bound response reads and downstream sends

Checking length after JSON parsing would allow HTTPX to buffer the entire body. A response hook checks the declared length and wraps the incoming byte stream before decoding. It counts actual bytes even without a length header and tracks SSE lines across chunks. Identity encoding avoids expansion of compressed inputs during decoding.

The initial limits are 8 MiB per response and 256 KiB per SSE line. They constrain upstream bytes. Parsed Python objects and transport buffers consume additional memory. Tune the defaults against representative payloads before release.

Request metadata now uses ASGI directly so each send waits on the downstream server. A 15-second send timeout closes the upstream generator. A client disconnect leaves unconfirmed usage held. Sending an error frame over a blocked connection would itself risk stalling.

HTTPX mock transport and ASGI tests cover chunked bodies, split lines, early disconnect and stalled sends. Validate proxy buffering and socket behavior under multi-replica load on the separate machine.
