# GPU pilot readiness — 8 October 2026

**9 October update:** a distinct V2 protocol now passes its offline readiness
gates. Use `Asaan_POS_Route_V2.ipynb` and read `route_v2_readiness.md`. The NO-GO
decision below applies to the completed V1 experiment; its adapter is not accepted.

The preflight decision was GO and the 80-step route pilot has now been run. Its
Qwen adapter missed the acceptance gates; the current decision is **NO-GO for
another GPU run**. See `gpu_route_pilot_review.md` for the paired model metrics.
No GPU was used for the CPU planner fixes or follow-up analysis.

The CPU planner preflight remains GO:

| Authored benchmark | Questions | Ready precision | Ready recall | Exact ready plans |
|---|---:|---:|---:|---:|
| Development validation | 75 | 100% | 97.1% | 32/35 (91.4%) |
| Development audit | 90 | 100% | 100% | 29/30 (96.7%) |
| Confirmation | 67 | 96.4% | 100% | 26/27 (96.3%) |

Original gates retained: at least 20 examples per status, ready precision 95%,
ready recall 90%, calculation accuracy 90%, each requested plan-slot accuracy
90%, exact ready plans 80%. Valid compact shape must also reach 95%. All pass
on each set. `artifacts/gpu_probe_preflight.json` holds detailed metrics and
hashes; the three `cpu_factorized_*.json` files include every prediction.

## What changed

- Added 7,310 constructed training-only policy examples to 145 reviewed train
  rows. All 24 allowed ready calculations are covered. The validator finds zero
  question overlap with evaluation splits and unchanged frozen benchmark hashes.
- Learned joint status/calculation/reason decisions plus abstract grain and filter
  properties on CPU. Full grouped schema is used for all benchmark questions;
  per-question schema/topic hints do not enter learned features.
- Enforced quantity product/unit boundaries, named-product referents, required
  fields before execution, and monetary ranking dimensions. Missing sources do
  not trigger substitution of a different available calculation.
- Fixed invoice-count grouping to use calendar dates instead of timestamps.
- Kept older raw-Qwen and failed semantic embedding measurements as diagnostics.
  These passing figures belong to the new CPU planner, not an improved Qwen adapter.

## Limits of the evidence

Validation and audit informed development. Confirmation questions were excluded
from training, but their initial aggregate failures informed general prerequisite
fixes. These are authored policy benchmarks, not a blind external-user study.
Synthetic reviewed labels mean policy-checked construction, not thousands of
independent human annotations. The older small gold test remains unchanged and
does not satisfy this gate's status support requirements. No production reliability
claim or app integration follows from the preflight.

## Next GPU run

Open `Asaan_POS_Bounded_GPU_Probe.ipynb` in Colab and upload
`asaan_pos_gpu_probe_bundle.zip`. The 5.31 MB bundle includes the fitted CPU model,
catalog, source hashes, training rows and paired evaluation questions; no database
records or previous large adapters are included.

The pilot uses Qwen2.5 1.5B, LoRA rank 8 on query/value projections, 768 training
examples (256 per status), accumulation 8, maximum 80 optimizer updates. Targets
contain only three fields. It evaluates base and adapter on the same questions
using the same CPU expansion. Training checkpoints are kept in the runtime;
download contains only the adapter and results. An interrupted runtime can resume
while its files survive. A completed experiment blocks accidental retraining.

Approve a longer run only after comparing ready precision/recall, calculation
accuracy, exact-ready plans and the individual new mistakes. Loss reduction alone
does not pass the gate. Local four-GB GPU training is not configured by this pilot;
local CPU prediction remains available.
