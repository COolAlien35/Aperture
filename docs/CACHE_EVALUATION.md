# Glossary cache evaluation

## Version 2 evaluation protocol

`glossary-en-v2` is a deterministic local sparse embedding model. It encodes
only allowlisted, single-intent English glossary questions. The Redis index
partitions candidates by compatible tenant, key, role, model, policy,
options and concept. Each group slot has at most five phrasing entries.
It ranks every candidate in its partition by exact cosine similarity and
prefers an exact repeat. A dense exhaustive comparison in the unit suite
checks the reference similarity for every supported concept and phrasing.
Redis GET, SET with expiry and Lua provide the index and fenced writes.
Deployment needs no vector extension or embedding service.

Keep the default threshold at **0.94** for the preregistered comparison.
The preliminary target is at least **98% observed precision** on eligible
positive and negative pairs with at least one semantic hit, plus zero
cross-tenant or incompatible hits. Sweep 0.90, 0.94 and 0.98 separately.
The corpus separates tuning concepts from evaluation concepts and includes
exact repeats, aliases, changed entities, private context, numeric qualifiers
and cross-tenant duplicates. The [v2 corpus](../benchmarks/datasets/glossary-v2.json)
has synthetic labels awaiting independent human review.

In hosted CI, replay the same evaluation pairs with cache off, exact cache
and semantic cache. Isolate each pair's credentials and change tenant for
cross-tenant negatives. Count actual mock-provider requests and compare
them with settled attempt rows and zero-cost cache hit audits. Record
end-to-end median and p95, Redis memory delta, and settled mock cost. Use
41 nano-USD per observed priced mock call for this workload. Local embedding
uses zero external calls. For deployment economics, subtract measured
incremental infrastructure and matching cost from avoided provider spend.
The hosted fixture measures allocated Redis bytes and request latency.
Managed-service cost and workload representativeness require separate evidence.

## Historical version 1 baseline

The glossary-en-v1 matcher accepts ten computing concepts and four English question forms. A fixed sparse vector gives the concept weight 4 and the question form weight 1. Matching requires the same concept, tenant, key, role, model, policy version and generation options. Redis stores one signed candidate per compatible group. Cosine similarity is 1 for the same form or 16/17 across forms. A higher threshold trades coverage for stricter phrasing.

## Local results

Run `.venv/bin/python -m pytest tests/test_semantic_cache.py -q -s` with redis-server installed. The [synthetic corpus](../benchmarks/datasets/glossary-v1.json) has four tuning pairs and twenty evaluation pairs. Each pair starts with an empty namespace, seeds one synthetic answer, then submits a query. Redis is local. Audit writes are mocked. The evaluation used zero external provider or embedding calls.

| Threshold | Eligible queries | Exact hits | Semantic hits | False hits | Hits / 40 requests |
|---|---:|---:|---:|---:|---:|
| 0.90 | 13/20 | 1 | 8 | 0 | 22.5% |
| 0.94 | 13/20 | 1 | 8 | 0 | 22.5% |
| 0.98 | 13/20 | 1 | 1 | 0 | 5% |

At 0.94 the matcher accepted 9 of 10 equivalent pairs and rejected all 10 negatives. Observed precision was 9/9. The unsupported wording “Describe caching” caused the missed equivalent pair. At one simulated provider call per miss the workload would require 31 calls against 40 with caching disabled. The small synthetic sample cannot establish production savings or general-language accuracy. Independent human labels, representative workloads, latency and infrastructure cost measurements remain open.
