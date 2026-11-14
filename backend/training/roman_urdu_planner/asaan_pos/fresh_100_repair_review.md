# Fresh-question repair review — 10 October 2026

## Verified result

| Measurement | Default pipeline | Offline candidate |
|---|---:|---:|
| Correct end-to-end ready answers | 7 / 14 | 10 / 14 |
| Correct answers / all returned answers | 7 / 7 | 10 / 10 |
| Answers returned for provisionally non-ready cases | 0 / 86 | 0 / 86 |
| Expected-plan calculator vs independent SQL | 14 / 14 | 14 / 14 |

56 targeted regression tests passed. All inference outputs were replayed from the saved real Qwen predictions. No new model inference or GPU training was performed. These are pipeline results, not an improvement in Qwen weights: raw exact-ready plans remain 2 / 14.

## Repairs

- Reject unrecognized medicine strengths instead of falling back to another strength.
- Validate arbitrary date expressions rather than special-casing dates from the challenge document.
- Correct directly stated supported periods, keeping compound/custom/future expressions out of past-period repairs.
- Keep recorded quantity units; a request for strips cannot be answered with a pack sum without an approved conversion.
- Retain unit grouping for sold quantities even when the user does not request a breakdown.
- Interpret explicitly medicine-wise sales as line subtotal, rather than duplicating invoice header totals across medicines. Explicit invoice-total requests are not rewritten.
- Remove unrequested customer/supplier grouping when wording explicitly asks for a total amount.
- Read calculation and entity-resolution tables only, within the registered scope. Unrelated users, passwords, logs and shift tables are not loaded for these calculations.
- Evaluate final responses for all 100 questions, not only the expected-ready subset.
- Preserve original draft labels; the v2 provisional labels fix the first-ten-days vs month-to-date error. The Flagyl quantity answer retains Pack; its question does not request strips.

## Offline candidate only

The candidate disables the separately trained answerability-head veto and allows insertion of an omitted product filter only after a unique database-name resolution. It still checks schema scope, plan semantics, catalog arithmetic and units. Both switches default to their conservative original behavior in the app. Normal chat remains disabled by its existing default setting.

The veto incorrectly refused clear sales questions using unrelated purchase/prescription reasons. Removing it improves coverage on this set, but zero false-ready decisions in 86 cases cannot establish deployment reliability.

## Remaining failures

The candidate still fails:

- Question 29: current-week/Monday sales incorrectly classified as a forecast.
- Question 31: daily sales incorrectly classified as split-tender amounts.
- Question 57: one named medicine's quantity incorrectly classified as cross-product quantity.
- Question 97: category-filtered daily sales gets the wrong calculation and lacks a reliable category filter.

The model currently chooses a route; the CPU classifier predicts most slots. Therefore an adapter-only retraining run will not directly repair all these failures. The next model candidate must predict supported calculation and semantic slots together, with database-grounded entity resolution and deterministic execution. Keep these 100 questions out of training.

## Evaluation limits and release gate

**NO_GO.** Reference labels are provisional schema reviews, not independently approved business gold. Some non-ready cases represent missing executor capabilities, not missing database fields. Cash-shift, cashier, custom dates, averages and multi-step operations require a separate capability review; do not label them globally impossible.

These questions have now informed debugging. They are regression tests, no longer a blind holdout. Before a GPU training run or chat rollout, finish the business-label review and evaluate another untouched set. Do not claim that 10 / 14 answers or zero observed false-ready cases meets the previous readiness thresholds.

## Reproduce locally (from backend)

```powershell
& '..\.test-python313\python.exe' '.\training\roman_urdu_planner\asaan_pos\evaluate_fresh_100.py'
& '..\.test-python313\python.exe' '.\training\roman_urdu_planner\asaan_pos\evaluate_fresh_100.py' --without-status-veto
```

The second command evaluates the offline candidate, including unique-product filter repair. Both commands use saved predictions and read-only database connections. Database paths and the fixed as-of date are declared at the top of the evaluator. Outputs are `artifacts/fresh_100_final_report_v2.json` and `artifacts/fresh_100_final_report_candidate.json`, with corresponding full workflow files.
