# Qwen route pilot review

The downloaded paired run completed all 80 optimizer steps on 768 balanced
examples. The adapter's loss fell from 1.62 to 0.24, but it did not meet the
quality gates. Lower training loss alone did not translate into reliable routing.

| Split | Base ready precision / recall | Adapter ready precision / recall | Adapter exact ready plans |
|---|---:|---:|---:|
| Validation (75; 35 ready) | 100% / 5.7% | 71.4% / 57.1% | 11/35 (31.4%) |
| Confirmation (67; 27 ready) | 100% / 18.5% | 80.6% / 92.6% | 19/27 (70.4%) |

The acceptance requirements are 95% ready precision and 80% exact ready plans.
The adapter missed both on both sets, so this protocol is **NO-GO for another
GPU run**. The output ZIP remains a record of that experiment.

## Main error patterns

- The model sometimes emitted a short calculation name without its catalog
  namespace, such as `zero_stock_products`. The original evaluator converted
  these into generic clarification plans even when the short name mapped to one
  unique catalog entry.
- It marked raw quantity rankings across medicines as ready, although packs,
  tablets and bottles cannot safely be ranked by a combined count.
- It confused lists and counts, such as expired batch rows versus expired batch
  counts, or strict-below versus at-or-below reorder operations.
- It confused neighboring calculations, including stock value at purchase cost
  versus sale price, and expiry-window value versus all-stock value.
- Some refusal cases became ready, while some answerable questions became
  clarification or unsupported.

## Repairs made without another GPU run

- The route prompt now gives the calculation intent and a short meaning, tells
  Qwen to copy the exact full ID, and emphasizes the list/count, reorder, unit,
  expiry and profit distinctions found in the errors.
- The runner maps a shortened ID only when it uniquely matches a catalog suffix.
  Unknown calculations and unrecognized refusal reasons use the established CPU
  route instead of being silently converted to a generic clarification.
- The completed NO-GO decision is recorded in
  `artifacts/gpu_route_pilot_decision.json`. The packaging and training entry
  points block repeating this same GPU protocol.

These runner changes have not been evaluated with another adapter run, so they
do not change the recorded Qwen metrics. The saved CPU planner separately passed
the original validation, audit and confirmation gates. Use `predict_cpu.py` as
the current local planner candidate; do not interpret this benchmark evidence
as production certification or a successful adapter.
