# Glossary cache evaluation · 17 December 2026

The glossary-en-v1 matcher accepts ten computing concepts and four English question forms. A fixed sparse vector gives the concept weight 4 and the question form weight 1. Matching requires the same concept, tenant, key, role, model, policy version and generation options. Redis stores one signed candidate per compatible group. Cosine similarity is 1 for the same form or 16/17 across forms. A higher threshold trades coverage for stricter phrasing.

## Local results

Run `.venv/bin/python -m pytest tests/test_semantic_cache.py -q -s` with redis-server installed. The [synthetic corpus](../benchmarks/datasets/glossary-v1.json) has four tuning pairs and twenty evaluation pairs. Each pair starts with an empty namespace, seeds one synthetic answer, then submits a query. Redis is local. Audit writes are mocked. The evaluation used zero external provider or embedding calls.

| Threshold | Eligible queries | Exact hits | Semantic hits | False hits | Hits / 40 requests |
|---|---:|---:|---:|---:|---:|
| 0.90 | 13/20 | 1 | 8 | 0 | 22.5% |
| 0.94 | 13/20 | 1 | 8 | 0 | 22.5% |
| 0.98 | 13/20 | 1 | 1 | 0 | 5% |

At 0.94 the matcher accepted 9 of 10 equivalent pairs and rejected all 10 negatives. Observed precision was 9/9. The unsupported wording “Describe caching” caused the missed equivalent pair. At one simulated provider call per miss the workload would require 31 calls against 40 with caching disabled. The small synthetic sample cannot establish production savings or general-language accuracy. Independent human labels, representative workloads, latency and infrastructure cost measurements remain open.
