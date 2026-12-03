# Qualification result — semantic_v3 / attempt_006

**Decision: GO for controlled GPU inference of the Qwen 2.5 3B planner pipeline.**

This is the model plus grounded decoding, temporal parsing, independent capability validation and deterministic Asaan POS calculations. The previous 1.5B LoRA adapter remains unqualified; no training was performed. Normal chat remains disabled.

## Results

| Set | Questions | Supported answers correct | False-ready answers | Decision |
|---|---:|---:|---:|---|
| final_check | 60 | 20/20 | 0 | GO |
| confirmation | 82 | 42/42 | 0 | GO |
| qualification | 82 | 42/42 | 0 | GO |
| first100 | 100 | 17/17 | 0 | GO |
| external100 | 100 | 8/8 | 0 | GO |

Total: **424 questions, 129/129 supported answers correct, zero false-ready answers.** Other questions were declined; this is not 424 answered questions.

| Metric | Required | Final result in each set |
|---|---:|---:|
| Valid plans | 95% | 100% |
| Fully correct answer precision | 95% | 100% |
| Supported-answer recall | 90% | 100% |
| Correct calculation | 90% | 100% |
| Each requested plan slot | 90% | 100% |
| Exact supported plan | 80% | 100% |

106 focused/integration tests passed. Independent SQL checked all 129 supported reference plans, using shared audited formulas across wording variants. Original sales and inventory database hashes are unchanged. No Colab usage or LoRA training occurred.

## Changes

- Ground calculation choices, medicine names and categories in the finite catalog and database scope.
- Separate ready JSON from refusal JSON so a ready plan cannot contain unresolved qualifiers.
- Resolve medicines against the queried table; validate main units and decline unconfirmed conversions.
- Preserve explicit dates, grouping, rank and count-versus-money operators.
- Validate that the selected calculation actually answers the requested metric and predicates.
- Handle negated equality correctly for reorder questions.

## Evidence limits

Both user sets and the first qualification/confirmation sets are now regression data. The final 60-question check was authored and frozen before its first inference: 20 ready, 20 clarification and 20 unsupported. It uses new wording and shared SQL operations, not an independent real-user holdout. Two label corrections were explicitly adjudicated and documented in label_audit.md; previous failures are preserved. No thresholds were reduced.

Clarification-versus-unsupported classification is still imperfect: status accuracy is 75% on first100, 84% on external100, 97.6% on qualification/confirmation and 98.3% on final_check. Those mistakes decline the question rather than execute an incorrect calculation. Business-owner validation and genuinely new real-user questions are still required before normal-chat release.

## Efficient replay

Attempt_006 reused 362 predictions only after checking the question, database hints, literal temporal cues, grounded calculation candidates and preflight admission. Planner/model/prompt/generation settings remained unchanged. Only two changed confirmation requests plus 60 final-check questions needed processing; 39 of these required actual Qwen calls. See prediction_reuse.json for hashes and per-question evidence.

## Next step

Use the gated read-only ask_semantic_v3.py pilot on live questions and review its plan and calculated answer. Keep normal chat disabled while business rules and independent user validation are completed. No additional training run is justified by this pipeline score alone.

## Pilot smoke check

The gated pilot answered “Is mahine ab tak kitne bill katay?” with sales.invoice_count, current_month, value 11. This matches the independent external100 Q5 SQL reference. The runtime freeze verification and model qualification gate passed before opening the databases.
