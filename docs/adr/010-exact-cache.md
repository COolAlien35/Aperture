# Explicit exact response reuse

Run lookup after authentication, schema validation, model translation and authorization. A keyed digest covers the authenticated team, key identifier, role, validated request, resolved Anthropic payload and policy version. Sorted JSON preserves message order and whitespace. Change APERTURE_CACHE_VERSION to invalidate old entries. Omission of the cache secret disables reuse.

Only successful, settled, nonstreaming primary responses with a stop finish reason and a body up to 64 KiB can populate the cache. Redis retains signed response text for five minutes. The signature protects integrity. Response text is readable by Redis operators and may echo user input. Request text is excluded from cache keys and audit rows.

Each team, key and role combination has 128 direct-mapped slots. A digest mismatch causes a miss. Different requests mapping to one slot can evict each other or encounter a busy writer. A 150-second lease limits duplicate work. The writer must still own its lease to publish. Cache hits create a separate zero-cost DynamoDB audit record before the response is served. They create no ledger attempt.

Local Redis tests use mocked provider and audit services. Semantic matching, measured savings, deployment-wide capacity limits and broader admission controls remain open.
