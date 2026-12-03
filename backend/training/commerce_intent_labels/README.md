# Commerce intent labels

The migration processed all 1,500 CSV rows. It produced 632 candidate analysis labels and kept the original targets for the 868 rows that require review. The output retains row IDs and source-set provenance for auditing.

- `target.schema.json` describes the strict `commerce-intent/1` target. The selected source is supplied by the application. The executor calculates all values and validates data availability.
- `candidates.jsonl` contains plans that can be expressed by the existing commerce executor. Each row includes a question and a canonical target. Unspecified rankings use the executor's 20-group display limit.
- `review.jsonl` records why each remaining row was held back. This includes anchored repeat-purchase cohorts, shipment-level measures, ambiguous questions, and source evidence gaps. Preserve these rows for review as the executor and response contract expand.

Return-rate labels now use distinct eligible orders and consistent order-level flags. The conversion preserves structured periods, equality filters, breakdowns, and explicit rank direction. A relative period uses the application's supplied reporting reference date. The original CSV remains the record of the old labels.

From the backend directory, regenerate and verify the outputs with the project's test Python.

```powershell
& ..\.test-python313\python.exe -B -m training.commerce_intent 'C:/Users/User/Downloads/ecommerce_intent_gold_1200.csv' training/commerce_intent_labels
& ..\.test-python313\python.exe -B -m pytest tests/test_commerce_intent_dataset.py -q -s -p no:cacheprovider
```

The fresh questions in the test module are an independent synthetic smoke test. Both chat endpoint handlers run against the same fixture. Each result records whether the chat passed the intended plan to the executor, whether the response handled evidence availability correctly, and whether executing the reference plan produced the hand-calculated result.

Review candidate meanings against approved source mappings before creating a training split. Keep paraphrases and template families together, reserve unseen source schemas for testing, and supply approved source capabilities in the adapter input. The candidate pool still needs that review and split. The dataset conversion runs independently of the chat router, which currently uses its existing rules.
