# Compact planner preflight (no GPU training)

**Superseded for the new CPU candidate:** see [gpu_readiness_report.md](gpu_readiness_report.md).
The original Qwen experiments below retain their failures. The new learned CPU
planner passes all three fixed authored benchmark gates and permits one bounded
route-only GPU pilot; it does not retroactively improve these Qwen results.

## Why this check was run

The prior adapter produced valid-looking JSON but falsely asked for clarification
on 26 of 29 answerable test questions. Before another LoRA run, this check asks
whether simplifying the model's output is enough for the existing base model.

## Changes tested

- The model now predicts only status, calculation ID, time period, comparison
  period, groupings, filters, sort, and limit.
- Trusted code fills intent, measure, source tables, and date columns from the
  calculation catalog.
- Every one of the 221 reviewed labels was compacted and expanded back to a
  structurally valid full plan. The full system prompt fell from 18,016 to 9,956
  characters; mean target size fell from 363 to 221 characters.
- Ollama's JSON Schema constrained output during the local base-model check.

## Validation result

Run: `qwen2.5:1.5b-instruct`, local Ollama, 38 reviewed validation examples.

| Measure | Result |
| --- | ---: |
| Valid JSON | 100% |
| Valid compact plan shape | 97.4% |
| Valid executable plan | 97.4% |
| Exact compact plan | 0% |
| Status accuracy | 65.8% |
| Recall of answerable questions | 100% (25/25) |
| Correct calculation on answerable questions | 24% (6/25) |
| Correct status on clarification/unsupported questions | 0% (0/13) |

The model returned `ready` for all 38 examples. Structured output solved most
formatting errors, but did not solve calculation selection or refusal policy.
This is a no-go for another GPU training run with the same all-calculations
prompt.

## Data coverage finding

The first audit found three ready calculations with no ready training examples:
`inventory.zero_stock_products`, `inventory.near_expiry_stock_value`, and
`inventory.at_or_below_reorder_batch_count`. Nine reviewed, wording-diverse
examples have now been added to the training split (three per calculation).
The reviewed training split is now 145 examples, up from 114. It also had a
severe status imbalance, so 22 more reviewed clarification/unsupported
phrasings were added under existing policy rules. I expanded the held-out
validation set with 37 reviewed challenge questions: 10 covering calculations
previously absent from validation, 11 clarification cases, and 16 unsupported
cases. The final reviewed validation has 75 examples (35 ready, 20
clarification, 20 unsupported) and includes all 24 ready catalog calculations.
The reviewed test split is unchanged at 38 examples. Dataset validation
confirms full training and validation calculation coverage.

These labels encode the catalog rules: zero-stock selects non-service products
whose recorded batch quantities sum to zero; reorder count is distinct batches
with each row's `QUANTITY <= REORDER_LEVEL`; near-expiry purchase value uses
positive stock and the catalog's price/unit conversion. The executor must
continue to report snapshot data-quality and unit caveats at runtime.

## Retrieval experiment and GPU decision

Character and word n-gram retrieval over reviewed training questions narrowed
the candidate calculations before asking the base model to choose. On the same
38 reviewed validation examples, the updated retrieval pool placed the correct
calculation in the top 1 for 15/25 answerable questions (60%), top 3 for
20/25 (80%), and top 5 or top 10 for 23/25 (92%).
With the top 10 calculations and three similar reviewed examples supplied to
Qwen, results were:

| Measure | Result |
| --- | ---: |
| Valid compact plan shape | 100% (38/38) |
| Exact compact plan | 13.2% (5/38) |
| Status accuracy | 65.8% (25/38) |
| Recall of answerable questions | 100% (25/25) |
| Correct calculation on answerable questions | 60% (15/25) |
| Correct status on clarification/unsupported questions | 0% (0/13) |

The saved Qwen retrieval run still labeled every question `ready`: its
answerability precision is 65.8%, clarification recall is 0/9, and unsupported
recall is 0/4. Its per-slot exact accuracy when a slot was requested was:
calculation 15/25 (60%), period 20/25 (80%), group-by 4/15 (26.7%), sort 1/6
(16.7%), limit 1/6 (16.7%), days 2/2 (100%), comparison period 1/2 (50%), and
filters 0/1. Tiny supports for days, comparison, filters, sorting, and limits
make those rates preliminary. Exact compact-plan accuracy was 5/38 (13.2%).
**Do not spend Colab GPU on another LoRA run yet.**

## CPU-only answerability and slot diagnostics

`offline_quality_gate.py` consumes the saved validation predictions, fits a
small character/word TF-IDF + linear SVM baseline on reviewed training text,
and reports status confusion, per-class precision/recall/F1, ready
calculation accuracy, retrieval recall, and each compact plan slot. It uses no
language model, Ollama, Transformers, or GPU.

On the expanded 75-example validation set, the CPU SVM status baseline scored
69.3% accuracy and 0.673 macro-F1. Per-class recall was 30/35 ready (85.7%),
9/20 clarification (45%), and 13/20 unsupported (65%). It falsely classified
16 non-ready examples as ready. Ready-calculation accuracy was 25/35 (71.4%).
The balanced held-out examples make these errors more informative, but the
baseline still is not safe as an answerability gate. This is diagnostic, not a
deployment result.

Run the diagnostics without making any model calls:

```powershell
python backend/training/roman_urdu_planner/asaan_pos/offline_quality_gate.py
```

The JSON report is written to
`backend/training/roman_urdu_planner/asaan_pos/artifacts/offline_quality_gate.json`.
It records `gpu_used: false` and applies a conservative no-go gate: at least 20
validation examples per status, full saved-model coverage of the validation
set, ready precision >=95%, ready recall >=90%, ready calculation accuracy
>=90%, each requested slot >=90%, and joint exact ready-plan accuracy >=80%.
The Qwen artifact initially covered only the original 38 rows. A complete
CPU-only Qwen evaluation of the expanded 75-row set has now been run and is
reported below. The gate remains `NO_GO` because answerability and slot
accuracy are below thresholds.

The full 75-row CPU-only Qwen evaluation and diagnostic post-processing below
now supersede the original 38-row recommendation. Use those measured errors to
guide the next offline answerability/slot work. Any GPU run should test a
narrow hypothesis (for example, improving calculation choice after retrieval)
against the full saved baseline. The current artifacts are diagnostic, not
production quality.

## Full expanded Qwen run (current)

The expanded 75-question validation set was evaluated with local
`qwen2.5:1.5b-instruct` through Ollama. Ollama was explicitly given
`num_gpu=0`; its process report showed `size_vram: 0`, and `nvidia-smi` showed
0 MiB / 0% during and after the run. The run used no Colab GPU. Predictions
were checkpointed row by row so an interrupted CPU run can resume.

| Measure | Result |
| --- | ---: |
| Valid JSON | 75/75 (100%) |
| Valid compact plan | 73/75 (97.3%) |
| Valid executable plan | 72/75 (96.0%) |
| Exact compact plan | 8/75 (10.7%) |
| Status accuracy | 36/75 (48.0%) |
| Ready precision / recall | 35/74 (47.3%) / 35/35 (100%) |
| Clarification recall | 0/20 (0%) |
| Unsupported recall | 1/20 (5%) |
| Correct calculation on answerable questions | 22/35 (62.9%) |

The base model's dominant failure is status: it called 74 questions ready. It
rejected none of the 20 clarification cases and only one unsupported case.
That makes its high ready recall unsafe; more than half of its ready outputs
are false-ready predictions on this balanced test set.

### Slot results on the 35 expected-ready questions

| Slot | Exact on all 35 | Exact when explicitly present |
| --- | ---: | ---: |
| Calculation | 22/35 (62.9%) | 22/35 |
| Period | 29/35 (82.9%) | 29/35 |
| Days | 32/35 (91.4%) | 4/5 (80%) |
| Comparison period | 32/35 (91.4%) | 1/2 (50%) |
| Group-by | 18/35 (51.4%) | 5/18 (27.8%) |
| Filters | 32/35 (91.4%) | 1/4 (25%) |
| Sort | 22/35 (62.9%) | 1/7 (14.3%) |
| Limit | 29/35 (82.9%) | 1/7 (14.3%) |

The high all-row values for days, comparison, and filters mostly reflect the
correct null output. When the question actually requests those slots, the
model often misses them. Common errors include treating batch lists as counts,
confusing expired with near-expiry stock, skipping group-by fields, omitting
top-N sort/limit, and inventing a period for an unbounded question.

### CPU-only repair and answerability experiments

`deterministic_slot_repair.py` applies only explicit date windows, clear
category/product/customer/supplier/batch grouping cues, and top-N ranking
markers. Scored against the same Qwen outputs, it raised exact ready plans
from 7/35 to 11/35, period accuracy from 29/35 to 31/35, group-by from 18/35
to 24/35, sort from 22/35 to 26/35, and limit from 29/35 to 34/35. It did not
fix calculation choice, filters, comparison periods, or status. This is an
offline experiment only; the repair module is not connected to the app and
should not be treated as a general Roman Urdu parser.

The CPU TF-IDF/SVM status classifier on the 75-row set reached 69.3% accuracy
and 0.673 macro-F1. Its ready precision was 65.2%, with 85.7% ready recall; it
still marked 16 non-ready questions ready. A threshold sweep showed the usual
coverage trade-off: at one exploratory threshold, precision reached 79.4%
while recall fell to 77.1%; a more conservative point reached 100% precision
but only 28.6% ready recall. Thresholds were examined on the held-out set, so
these points are diagnostics and must not be selected for deployment.

### Grouped cross-validation for a CPU answerability gate

`offline_quality_gate.py` now estimates the ready-margin threshold using only
the training split. It uses three-fold `StratifiedGroupKFold`, grouping all
wording variants from the same authored question family together, and repeats
the folds with three fixed seeds. This avoids tuning the threshold on the
75-question validation set. The gate requires mean ready precision of at least
95%, matching the planner's proposed minimum; if no threshold meets it, the
report records that no production threshold was found.

No candidate met that requirement. The most conservative threshold in the
grouped training folds reached 89.1% mean ready precision, but only 11.2% mean
ready recall. Applied once to the untouched validation set, it had 100%
precision (10/10 predicted-ready questions) and 28.6% recall (10/35 answerable
questions); it marked zero non-ready questions as ready, but rejected 25 of
the 35 answerable questions. Its total accuracy was 57.3%. This is a useful
demonstration of abstention, not a useful production gate.

The instability is expected from the current label coverage: the 145-row
training set contains 92 ready, 38 clarification, and only 15 unsupported
examples, with unsupported examples concentrated in two authored question
families. Three grouped fold seeds put the mean precision at the zero-margin
operating point near 75.4% and ready recall near 81.2%; raising the threshold
trades away answerable coverage without reaching the required precision.
Thus the main fix is not another Qwen run or a hand-picked threshold. Add and
review more independent clarification and unsupported question families,
especially cases that resemble ordinary answerable analytics questions, then
repeat this grouped cross-validation. Keep the gate fail-closed and execution
disabled until it passes the precision/recall criteria on a new held-out set.

The grouped-OOF results and conservative validation diagnostic are recorded
in `artifacts/offline_quality_gate_full_qwen.json`. They use CPU only; no GPU
was used. The SVM gate and deterministic slot repair remain experiments and
are not connected to the app.

The complete prediction set is
`artifacts/compact_qwen_cpu_validation.json`; the row-by-row resumable output
is `artifacts/compact_qwen_cpu_validation.progress.jsonl`. Combined metrics,
slot errors, candidate coverage, the CPU status baseline, and the no-go gate
are in `artifacts/offline_quality_gate_full_qwen.json`. **The gate remains
NO-GO for fine-tuning.** First improve or replace the separate answerability
gate and strengthen calculation/slot selection. A LoRA run now would consume
GPU time without evidence that it fixes the dominant failure.
