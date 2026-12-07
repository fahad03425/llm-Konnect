# Pharmacy Planner v13 intent evaluation

The [v1–v13 adapter training history](PHARMACY_ADAPTER_TRAINING_HISTORY.md) explains how the adapter and its training data evolved before this evaluation.

On the v13 validation set, the Ollama model `pharmacy-planner-v13:latest` selected the exact expected intent for **171 of 188 questions (90.96%)**. Its **macro F1 was 76.28%**.

## Results

| Averaging method | Precision | Recall | F1 |
|---|---:|---:|---:|
| Macro (equal weight per intent) | 77.63% | 75.61% | 76.28% |
| Weighted (weight by expected intent frequency) | 92.39% | 90.96% | 91.37% |
| Micro (pool all predictions) | 90.96% | 90.96% | 90.96% |

| Language | Correct | Total | Intent accuracy |
|---|---:|---:|---:|
| English | 43 | 48 | 89.58% |
| Roman Urdu | 128 | 140 | 91.43% |
| **Overall** | **171** | **188** | **90.96%** |

All 188 responses had a readable intent. The two most frequent errors were predicting `sales_line_amount` for `invoice_amount` and predicting `invoice_amount` for `invoice_count`, with four cases each. Neither of the two `runout_risk` questions received the expected label. The [metrics JSON](../../model-data/v13_kaggle_output/intent_validation_metrics.json) contains the support, prediction count, true positives, precision, recall, and F1 for every scored label. The [prediction JSONL](../../model-data/v13_kaggle_output/intent_validation_predictions.jsonl) contains all 188 raw responses, expected labels, predicted labels, and language tags.

## Data used

The run used all rows of the [v13 Kaggle validation JSONL](../../model-data/v13_kaggle_output/validation.jsonl), in file order. Each row contains an ID, a pharmacy POS question, a language tag, and a labeled target plan. The evaluator used `question` as model input, `target.metric` as the expected intent, and `language` for the breakdown above. Roman Urdu combines the `ur-Latn` and `ur_ro` tags.

The dataset builder starts with the v12 training and corrective examples. It normalizes question text by case and whitespace, deduplicates by that normalized text, and inserts or replaces rows with v13 additions. It shuffles the combined data with seed 42 and creates a 90/10 split. The table shows the resulting files from the completed Kaggle run. [Dataset builder](../../model-data/v13_training_package/build_v13_dataset.py)

| Source | v13 training rows | v13 validation rows used in this evaluation |
|---|---:|---:|
| Historical anchors (`historical_anchor`) | 963 | 109 |
| Bilingual candidates (`bilingual_candidate`) | 365 | 34 |
| v12 corrective chat-audit examples (`v12_corrective_chat_audit`) | 263 | 29 |
| v13 additions or replacements (`v13_aug_*` IDs) | 94 | 16 |
| **Total** | **1,685** | **188** |

| File | Role |
|---|---|
| [v13 training JSONL](../../model-data/v13_kaggle_output/train.jsonl) | Used to fine-tune the adapter. The scoring run used the validation JSONL. |
| [v13 validation JSONL](../../model-data/v13_kaggle_output/validation.jsonl) | Supplies the questions and expected intent labels for all reported scores. |
| [v12 training JSONL](../../model-data/v12_training_package/train.jsonl) | Upstream source of inherited examples and one of the files used to check question overlap. |
| [v12 corrective training JSONL](../../model-data/v12_training_package/corrective_train.jsonl) | Upstream source of corrective examples and the other file used to check question overlap. |
| [v13 system prompt](../../model-data/v13_kaggle_output/system_prompt.txt) and [Ollama Modelfile](../../model-data/v13_kaggle_output/v13_adapter/Modelfile) | Define the planner instructions and how the adapter is loaded for inference. |

For example, the question “How much money is still due from customers?” has `customer_balance` as its expected `target.metric`. Its other plan fields provide context for the application. The intent score uses only that one label.

## How the scores were calculated

1. Run the installed `pharmacy-planner-v13:latest` model directly through Ollama's local `/api/generate` endpoint. Its adapter layer matched the SHA-256 of the [Kaggle GGUF adapter](../../model-data/v13_kaggle_output/v13_adapter/adapter.gguf), `7c5b7e6ac031443cf2cadc30dbdf1ca679fde077fbe17d478758126f78562470`. The model uses `qwen2.5:3b` as its base.
2. Send each question independently with the installed model's system prompt, temperature `0`, a `4096`-token context, and a `220`-token generation limit. The request includes the question and inference settings. The evaluator keeps the expected label for scoring. The local API call bypasses the application's router and plan repair.
3. Parse the generated response as JSON and read its `metric` string. Compare it with `target.metric` using exact, case-sensitive equality. An unparseable response or a response without an intent counts as an incorrect prediction. There were zero missing intents in this run.
4. For each intent, count true positives (TP) when prediction and expected label both equal that intent. Count false positives (FP) when the model predicts the intent for another label, and false negatives (FN) when an example of that intent receives a different prediction or no intent. The class support is its number of expected examples, or `TP + FN`.

| Metric | Formula |
|---|---|
| Precision | `TP / (TP + FP)` |
| Recall | `TP / (TP + FN)` |
| F1 | `2 × TP / (2 × TP + FP + FN)` |
| Accuracy | `exactly correct predictions / total questions` |

The scorer assigns zero when a class metric has a zero denominator. For example, `invoice_count` had 24 true positives, zero false positives, and four false negatives. Its precision was `24 / 24 = 100.00%`, its recall was `24 / 28 = 85.71%`, and its F1 was `48 / 52 = 92.31%`.

- **Macro** takes the arithmetic mean of each metric across the union of expected and predicted labels. The validation data had 33 expected labels. The model emitted five additional labels absent from the expected set, giving 38 classes in the macro average.
- **Weighted** multiplies each class's metric by its support, sums those products, and divides by 188. The five predicted-only classes have zero support. Weighted recall equals accuracy because the support-weighted recall numerator reduces to the total number of correct predictions.
- **Micro** pools the counts across questions before calculating each metric. With one label per question and a readable prediction for every row, each of the 17 errors contributes one pooled FP and one pooled FN. Micro precision, recall, and F1 therefore all equal `171 / 188 = 90.96%`.

## Scope and limitations

The report measures exact intent labels on the saved validation split. The score leaves operation, date range, filters, the other plan fields, and the final database answer unscored. The Kaggle trainer's 98.96% validation token accuracy measures individual completion tokens, so it answers a different question. [Kaggle trainer state](../../model-data/v13_kaggle_output/v13_adapter/checkpoint-212/trainer_state.json)

Of the 188 validation questions, **172** match question text in the v12 training or corrective source files after trimming, collapsing whitespace, and ignoring case. The v13 run continued from the v12 corrective adapter. This limits what the evaluation establishes about performance on unseen questions. Rare intents also have few examples, so a single error can materially change their class scores. [Kaggle training log](../../model-data/v13_kaggle_output/v13-pharmacy-planner-training.log)

## Reproduce the evaluation

Run the scripts with PowerShell 7 from the workspace folder containing both `llm-Konnect` and `model-data`. The prediction step requires a running local Ollama instance with `pharmacy-planner-v13:latest` installed. Use the scorer alone to recompute the table from the existing predictions.

```powershell
& ./model-data/v13_kaggle_output/intent-scoring.ps1
```

For a fresh run, move the existing `intent_validation_predictions.jsonl` to a backup location first. The prediction script resumes from the number of rows already present in that file. After generation, the scorer checks all 188 row IDs and expected labels against the validation file before writing the metrics JSON.

```powershell
& ./model-data/v13_kaggle_output/intent-evaluation.ps1
& ./model-data/v13_kaggle_output/intent-scoring.ps1
```

The linked training data, scripts, and outputs live in the workspace's sibling `model-data` folder. Keep that folder alongside `llm-Konnect` when sharing the report with its evidence. [Prediction script](../../model-data/v13_kaggle_output/intent-evaluation.ps1) · [Scoring script](../../model-data/v13_kaggle_output/intent-scoring.ps1)
