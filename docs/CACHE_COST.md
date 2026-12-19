# Glossary cache cost sensitivity

**At 0.94, semantic caching can absorb 1,230 nano-USD of additional cost over exact caching before the two tie.** This is a fixture result. The provider price is synthetic and production operating costs are unknown.

## Measured inputs

The [rotated sweep](CACHE_EVALUATION.md#rotated-hosted-sweep--19-december-2026) tested 216 requests per mode over three trials. Off made 216 provider calls, exact made 198 and 0.94 made 168. Each settlement charged 41 nano-USD. Every hit had a zero-charge audit. The embedding model made zero external calls, but local matching consumes compute. One nano-USD equals one billionth of a US dollar.

At 0.94, the 48 avoided calls support 1,968 nano-USD of total incremental cost versus off, or 9.11 per request on average. The 30 extra hits versus exact support 5.69 per request on average. At 0.98 only three extra calls were avoided versus exact, leaving 123 nano-USD for the entire window. Use the integer totals when comparing costs.

## Scenario results

All money columns are **nano-USD**. Gross savings use only provider charges. A and B are illustrative sensitivity cases chosen to show the point where savings change sign. Positive net values mean savings versus off. The last column gives the minimum whole provider price per avoided call that covers B's costs versus off.

| Mode | Hits | Provider spend | Gross vs off | Gross vs exact | A total | A net | B total | B net | B minimum price |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| off | 0 | 8856 | 0 | -738 | 8856 | 0 | 8856 | 0 | — |
| exact | 18 | 8118 | 738 | 0 | 8568 | 288 | 8784 | 72 | 37 |
| 0.90 | 48 | 6888 | 1968 | 1230 | 7800 | 1056 | 8880 | -24 | 42 |
| 0.94 | 48 | 6888 | 1968 | 1230 | 7800 | 1056 | 8880 | -24 | 42 |
| 0.98 | 21 | 7995 | 861 | 123 | 8880 | -24 | 9960 | -1104 | 94 |

Both cases charge 1 per cache lookup and 1 per hit audit. A adds 2 per semantic request for local embedding and matching, plus 216 per cached workload for incremental capacity. B raises those figures to 6 and 432. Neither case assumes extra fixed capacity exclusive to semantic mode.

For 0.94 in A, provider charges of 6,888 plus 216 for lookups, 432 for matching, 48 for audits and 216 for capacity total 7,800. That saves 1,056 versus off and 768 versus exact. In B, the same hit rate loses 24 versus off and 96 versus exact. A higher hit rate alone cannot establish lower overall cost.

## Reproduce or vary assumptions

From the repository root, run `python3 -m scripts.cache_cost` for the table. Supply any cost option for a JSON breakdown. This example reproduces B.

```sh
python3 -m scripts.cache_cost --provider 41 --lookup 1 --embedding 6 \
  --audit 1 --capacity 432 --semantic-capacity 0
```

Use whole, nonnegative nano-USD. Defaults are 41 for provider and zero for all other inputs. The calculator verifies the [archived trials](evidence/p11/cache-probe.jsonl) before applying the following assumptions.

- Provider cost equals calls times a uniform price. Lookup and embedding are amortized over all requests in eligible modes, including misses and bypasses. Audit costs apply per hit.
- Capacity is the incremental cost for one 216-request window, charged once to each cached alternative. Semantic capacity adds any further fixed cost specific to semantic mode. Exclude shared baseline spend and avoid counting compute twice.
- Divide non-provider costs by avoided calls and round up to find the minimum whole provider price. With no avoided calls the ratio is undefined.

## Remaining evidence

Do not infer billed memory from the probe's Redis deltas. The probe counts live keys across tenants and expiry can reduce the total during a trial. One uncached trial recorded a decrease of 136 bytes. End-to-end latency likewise includes provider wait and cannot price CPU.

For deployment review, repeat on independently labeled representative traffic. Match avoided calls by provider, model and token usage, then reconcile actual avoided charges with incremental Redis capacity, gateway compute, embedding and audit storage over the same period. Retain the measurements and billing basis. The [staging estimate](STAGING_PLAN.md) prices shared resources and cannot supply those deltas.
