# Chat completion input contract

POST /v1/chat/completions accepts a bearer-authenticated JSON object with a model and a nonempty messages array. Include at least one user message. Supported roles are system, developer, user and assistant. Content can be a nonempty string or an array of text blocks with type and text fields.

The gateway accepts a single completion per request. Specify at most one of max_tokens and max_completion_tokens. Explicit limits range from 1 through 4096. Temperature and top_p range from 0 through 1. Stop accepts a nonempty string or one to four nonempty strings. Stream takes a JSON boolean.

Unsupported fields, tool calls, multimodal inputs and structured-output requests return HTTP 400 before budget reservation. When the primary circuit routes to the nonstreaming fallback, streaming requests receive HTTP 503 with code streaming_unavailable before reservation. Provider contract verification currently uses mocked HTTP responses.

## Usage reporting

Kafka usage records carry the admission estimate when available. An unknown actual charge is JSON null, including when the provider supplied token counts. A numeric zero denotes a reported zero charge. The gateway's DynamoDB item formatter omits unknown monetary attributes. Historical numeric values retain their original representation and provenance limitations.

The consumer on this branch records unpriced usage as pending and excludes it from settled spend. A priced correction to a pending record still needs a separate settlement workflow. See the [phase tracker](PROGRESS.md).
