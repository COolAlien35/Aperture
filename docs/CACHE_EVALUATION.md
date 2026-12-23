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

The approved default threshold is **0.94**. The evaluation requires at least
**98% observed precision** among returned cache hits, at least one semantic
hit, and zero cross-tenant or incompatible hits. Sweep 0.90, 0.94 and 0.98
separately. The approval applies to the opt-in glossary cache and its
versioned corpus.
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

## Version 2 results

The tuning split has 10 pairs and the evaluation split has 36 pairs, each
with one seed request and one query. The evaluation split contains 18
equivalent and 18 negative pairs. The same 22 evaluation queries were
eligible at every threshold. Hit rates below use all 72 evaluation requests.

| Threshold | Tuning exact / semantic hits | Evaluation exact hits | Evaluation semantic hits | False hits | Observed precision | Equivalent coverage |
|---|---:|---:|---:|---:|---:|---:|
| 0.90 | 1 / 4 | 6 (8.3%) | 10 (13.9%) | 0 | 16/16 | 16/18 |
| 0.94 | 1 / 4 | 6 (8.3%) | 10 (13.9%) | 0 | 16/16 | 16/18 |
| 0.98 | 1 / 0 | 6 (8.3%) | 1 (1.4%) | 0 | 7/7 | 7/18 |

The hosted replay used Ubuntu, Docker Compose, Redis, DynamoDB Local and
the mock provider. Each mode sent 72 requests. Exact and semantic modes
used the same gateway and policy, with semantic matching at 0.94.

| Mode | Provider calls | Exact hits | Semantic hits | Settled mock cost (nano-USD) | Median (ms) | p95 (ms) | Redis cache key delta (bytes) |
|---|---:|---:|---:|---:|---:|---:|---:|
| Off | 72 | 0 | 0 | 2,952 | 35.04 | 66.35 | 0 |
| Exact | 66 | 6 | 0 | 2,706 | 39.03 | 78.66 | 23,648 |
| Semantic | 56 | 6 | 10 | 2,296 | 33.00 | 55.15 | 21,760 |

The provider journal agreed with the settled attempt counts. Every cache
hit had a zero-cost ledger audit. The replay recorded zero false hits,
zero cross-tenant hits and zero external embedding calls. Latencies are
end-to-end observations from one run, including cache misses. The Redis
column sums live cache-key allocations at the start and end of each mode.
[Hosted integration run](https://github.com/COolAlien35/Aperture/actions/runs/49983968901/job/154071515950)

Semantic mode reduced provider calls and gross mock spend by 22.2% versus
off and 15.2% versus exact. In this fixture, it breaks even if incremental
matching and infrastructure costs total at most 656 nano-USD over off, or
410 nano-USD over exact, per 72 requests. To calculate deployment net
savings, use the actual avoided provider charges and subtract incremental
Redis, gateway compute for matching and embedding, and audit storage costs
on a representative workload. The hosted run measured no managed-service
charges.

## Hosted threshold sweep

[Run 50079644270](https://github.com/COolAlien35/Aperture/actions/runs/50079644270/job/154396570460)
at `f741eb5` replayed 72 requests per row in the order shown. Each row
used distinct tenants. Compose recreated the cache gateway when the
threshold changed. The probe checked provider calls against settled
attempts, fixture spend and zero-cost hit audits. No false hits occurred.

| Mode | Calls | Exact hits | Semantic hits | Median ms | p95 ms | Mock nano-USD |
|---|---:|---:|---:|---:|---:|---:|
| Off | 72 | 0 | 0 | 29.96 | 42.55 | 2952 |
| Exact | 66 | 6 | 0 | 29.68 | 84.28 | 2706 |
| Semantic 0.94 | 56 | 6 | 10 | 28.41 | 78.14 | 2296 |
| Semantic 0.90 | 56 | 6 | 10 | 27.46 | 33.53 | 2296 |
| Semantic 0.98 | 65 | 6 | 1 | 26.26 | 34.01 | 2665 |

The 0.90 and 0.94 runs saved the same 16 calls. At 0.98 the workload
saved seven. A single fixed-order run cannot separate threshold effects
from warm-up and runner variability. Keep 0.94 pending independent label
review and representative net cost measurements.

The default meets the observed precision target for this synthetic sample.
Independent human review of the v2 corpus remains open. The measured corpus
has SHA-256 `2de895b7c13cb72ae7d24c2c84fa26a5b9486b9fe4079ba07162f055fe676206`.

## Rotated hosted sweep · 19 December 2026

The [integration job](https://github.com/COolAlien35/Aperture/actions/runs/50474842413/job/155743817867)
at `9160ada` extended the [earlier sweep](https://github.com/COolAlien35/Aperture/commit/cd73f1f).
Each of three trials began with cache off and exact mode. Semantic thresholds
rotated through 0.94, 0.90, 0.98, advancing one position each trial.
The [overlay](../integration/cache-sweep.yml) recreated the gateway for each
threshold. CI checked its configured threshold before replay. Each mode used
fresh tenants and each pair used fresh credentials. The first threshold shared
a warm gateway with the controls once per threshold. Gateway order, shared
runner load and service warm-up can still affect comparisons.

Run `python3 -m scripts.cache_sweep` from the repository root to verify the
[15 raw rows](evidence/p11/cache-probe.jsonl), corpus digest, trial order,
labeled outcomes, timings, provider calls and charges. The probe checked
settled attempts and free-hit audit rows against the mock request count.
The table pools 216 client observations per mode including seeds and misses.
Percentiles use nearest rank in milliseconds. The range uses the three
individual nearest-rank p95 values. The raw probe's interpolated trial p95
is verified separately.

| Mode or threshold | Requests | Calls | Reduction vs off | p50 ms | p95 ms | p99 ms | Trial p95 range ms | Mock nano-USD |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| off | 216 | 216 | 0.00% | 24.927 | 39.562 | 124.679 | 35.797–42.99 | 8856 |
| exact | 216 | 198 | 8.33% | 26.495 | 49.248 | 57.033 | 31.709–55.844 | 8118 |
| 0.90 | 216 | 168 | 22.22% | 24.515 | 42.55 | 93.48 | 29.783–43.984 | 6888 |
| 0.94 | 216 | 168 | 22.22% | 23.619 | 51.53 | 112.498 | 35.528–58.818 | 6888 |
| 0.98 | 216 | 195 | 9.72% | 27.264 | 46.056 | 119.503 | 40.578–47.481 | 7995 |

Across 1,080 requests there were 945 paid calls, 135 free hits and zero
observed false hits, including on cross-tenant negatives. At both 0.90 and
0.94 each trial produced six exact and ten semantic hits. At 0.98 it produced
six exact and one semantic hit. These repeat the 36 labeled pairs above.
They add timing observations without expanding the independent quality sample.

Keep 0.94. Its 48 avoided calls saved 1,968 synthetic nano-USD across three
trials versus off. The 40% reduction target remains unmet. Same-concept
phrasing variants score 16/17, so 0.90 and 0.94 made identical decisions.
Their p95 ranges overlap. The data cannot establish a latency advantage
for either threshold. These client timings include the provider and cannot
be compared directly to the [gateway overhead target](PERFORMANCE.md).

See [cost sensitivity and break-even calculations](CACHE_COST.md) for modeled net savings versus off and exact caching.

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

## Independent reviewer worksheet

The team designated `oki-dokii` for independent labeling. Corpus author
`COolAlien35` approved the proposed evaluation criteria on December 23, 2026.
Give the reviewer a copy of the [unlabeled worksheet](cache-review-v2.json).
It mixes all 46 tuning and evaluation pairs without the current labels,
split names or model scores. For each pair, set `reuse` to true only if the
seed answer can safely answer the query unchanged. A different tenant
always forbids reuse. Mark ambiguous or context-dependent requests false
and record disputed IDs for discussion. After labeling, `oki-dokii` fills in `reviewer`.
After reviewing the proposed thresholds, `COolAlien35` fills in
`protocol_reviewer` and records a boolean decision in `accept_protocol`.
Keep the response separate from this blank worksheet.

```sh
.venv/bin/python -m scripts.cache_review compare /path/to/completed-review.json
```

The comparison rejects edited inputs, changed protocol fields and missing
decisions. It lists disagreements by ID and returns nonzero for disagreement
or a rejected protocol. Resolve disputed labels through review and version
any changed corpus before another run. Preserve the original trial evidence.
A matching response cannot prove independence. Record reviewer identity,
date, decision and corpus digest externally before confirmatory testing.
Representative cost measurements remain a separate requirement.

### December 23 worksheet and regression

`COolAlien35` reported human review of the submitted worksheet and approved
using it for the existing glossary evaluation. The original file identifies
itself as AI-assisted and non-blind. All 46 submitted decisions match the
corpus. The worksheet supports agreement with the existing labels.
Independent blind validation remains open. The original is retained locally
with SHA-256 `fcee96ae794663657dd868b24b723c51b0b8236f529d0c1d8f71d29e7683d8e7`.
The threshold approval is recorded here separately from the original file.

The local regression at 0.94 reproduced six exact and ten semantic hits
across 36 evaluation pairs. All 16 hits matched the corpus and the cache
isolation tests passed. Across the same pairs, 0.90 produced the same hits
and 0.98 produced six exact hits and one semantic hit. The 18 focused cache
and worksheet tests passed. Results apply to this fixed glossary corpus.
