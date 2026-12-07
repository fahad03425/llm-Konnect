# How the pharmacy planner was developed, v1 to v13

The pharmacy planner turns English or Roman Urdu questions into instructions the app can check and use. The numbered versions include short training experiments, longer training runs, a prompt test, and a change to the app's code. The deployed bilingual v13 was trained by continuing the **v12 corrective LoRA adapter** on **1,685 labeled questions**.

## What the adapter learns

Think of the planner as the part that decides **what calculation to request**. For “How many invoices did we make yesterday?”, an example target plan uses `invoice_count` for the metric, `count` for the operation, and `yesterday` for the time. It can also specify grouping, filters, which records are in scope, and what needs clarification. The app validates the plan and uses its executor to calculate the answer from the POS records.

- **Base model** is the starting language model. The numbered pilots and the bilingual runs used Qwen2.5-3B-Instruct.
- **LoRA adapter** is a small set of extra weights attached to the base model. During fine-tuning the base weights stay frozen and the optimizer updates the adapter.
- **QLoRA** uses a low-memory, quantized copy of the frozen base during LoRA training. The bilingual v12 and v13 trainers used 4-bit NF4. The adapter is saved separately.
- **Training row** means a question paired with the desired plan. **Replay** means adding some older rows to a later training set so the model practices existing behavior alongside new corrections.
- **Step** means one optimizer update. An **epoch** is a pass through the run's training schedule. Some schedules repeat selected rows, so the number of times a row is shown can differ from the count of distinct training rows.
- **Exact-plan score** checks the entire expected plan. **Intent accuracy** checks only the metric label. A run's **development set** helps the team decide what to change next. Many early suites were authored or inspected while developing the model, so their scores describe those suites.

Before the numbered 3B pilots, the project also had a starter Colab exercise for Qwen2.5-1.5B and baseline checks on smaller models. Its dataset generator describes 445 synthetic examples, split 267/89/89, with sales, profit, expiry, ambiguity, and missing-data examples. That exercise has its own data and output format. [Starter training guide and notebooks](../backend/training/roman_urdu_planner/README.md) · [Starter generator](../backend/training/roman_urdu_planner/generate_dataset.py)

## Timeline at a glance

| Version | Starting point | Training data or change | Main lesson |
|---|---|---|---|
| v1 | Fresh Qwen2.5-3B | 406 focused rows, 80 steps | The small pilot still missed most exact plans. |
| v2 | Fresh Qwen2.5-3B | 413 contrast-focused rows, stopped at 40 steps | More exact plans on the quick check came with more incorrectly cleared requests. |
| v3 | Saved v2 step 40 | 483 rows, 80 steps | Scope handling improved on the quick check. The larger wording set still failed the gate. |
| v4 | v3 adapter | 615-row pool, stopped at 80 steps | Corrective examples helped selection, with a regression on a request that should have been blocked. |
| v5 | v3 tested with a revised prompt/schema | 682 rows prepared, zero training steps | The revised interface failed the pre-training check. |
| v6 | v3 adapter with the v4 prompt | 139 training rows, stopped at 40 steps | Earlier cases used to catch regressions got worse. |
| v7.2 | v4 adapter | 1,086 rows, 417 steps | Persistent checkpoints completed a full pass. Exact-plan errors remained common. |
| v8 / v8.1 | v7 adapter | v8 prompt test, then 1,131 rows and 283 steps in v8.1 | Keeping the trained prompt and adding targeted examples improved the development score. |
| v9 E1 / E2 | v8.1 adapter | 1,249 rows, one-pass and two-pass experiments | More of the development set was solved. The smaller wording test still exposed gaps. |
| v10 | Recovered v9 E2 adapter | 1,075 rows, 293 steps | Exact-plan results improved modestly. A number of explicit details were still dropped. |
| v11 | v10 adapter | Same weights, added plan-repair code | The app recovered more exact plans on the known development questions. |
| v12 bilingual | Qwen2.5-3B with a new bilingual adapter | 1,475 baseline training rows, then a corrective package with 392 rows | Teach English and Roman Urdu together, then target specific mistakes. |
| v13 bilingual | v12 corrective adapter | 1,685 training rows, two epochs and 212 steps | Broaden coverage for all-time and compound business questions. |

## v1–v3 — teach the planner when to calculate or ask

### v1 — the first capped 3B pilot

The team first tested whether a small LoRA run could learn the basic planning decisions. The dataset audit records 423 older examples, a strengthened pool of 639 after adding 216 authored examples, and **406 focused rows actually selected for this pilot**. It also records 68 development rows and a 24-question quick check with 12 supported requests and 12 requests that should be blocked or clarified. The pilot excluded the sealed test and databases. It used LoRA rank 8 on the attention projections and stopped at the 80-step cap.

The quick check went from **6/24 to 8/24 exact plans**. Incorrectly cleared requests fell from three to two. That gave the next experiment a practical question to investigate: would better examples and a more deliberate balance between calculation and clarification improve the result? [v1 backup](../../../capped_pilot_results.zip) · In the ZIP, see `dataset_audit.json`, `config.json`, and `results/provenance.json`.

### v2 — learn from closely related questions

v2 started fresh from the 3B base. Its **413 training rows** cover 28 scenarios and contrast similar requests whose plans should differ, such as a request the app can calculate versus one with a missing detail. The sampler assigned 60% of draws to calculation, 30% to clarification, and 10% to blocked examples. This was a deliberate change from the previous sampler, which put most weight on clarification. The evaluation pool included 222 new-wording questions and 68 historical development questions.

At step 40, the quick-check score rose from **8/24 to 13/24**. Incorrect clearances also rose from two to three, so the run stopped. That failure drove v3 to focus on whether the request concerned the pharmacy's own records, an outside source, or an unsupported activity. [v2 backup](../../../contrast_pilot_v2_results.zip) · See `dataset_audit.json`, `sampling_preflight.json`, and `results/provenance.json`.

### v3 — teach the boundary of the available data

v3 continued the saved v2 step-40 adapter at a lower learning rate. It used **483 rows**, including 70 new training examples and 58 examples organized as pairs. The training schedule gave 30% of draws to non-own-record requests. This helped teach when a question about outside information, a forecast, or another unsupported action should receive a different plan from an ordinary POS calculation.

After 80 steps, its quick check was **22/24 exact** with zero incorrect clearances. On the larger 252-question wording set it scored **192/252 exact (76.19%)**, with one incorrect clearance. The run failed its development gate. The larger set showed why v4 needed targeted corrections even after the small check looked strong. [v3 backup](../../../scope_pilot_v3_results.zip) · See `dataset_audit.json`, `results/provenance.json`, and `results/adapter_dev.json`.

## v4–v6 — target mistakes and protect older behavior

### v4 — practice the mistakes that still appeared

v4 continued the v3 adapter with a pool of **615 training rows**. It sampled older practice rows and new corrective questions about distinctions such as invoice count versus amount, averages, expiry, and unclear requests. It kept 86 selection questions, 36 challenge questions, and 209 known regression questions in separate files. A regression question checks whether a change breaks behavior the earlier planner already handled.

The best selection score rose from **66/86 to 69/86**. The recorded challenge result was **26/36** and the known regression result was **189/209**. The run stopped at 80 steps due to an incorrect clearance in the regression check. The remaining errors prompted a review of whether the prompt, allowed plan shape, and labels agreed with one another. [v4 backup](../../../corrective_v4_results.zip) · See `dataset_audit.json`, `label_changes.json`, and the reports in `results/`.

### v5 — test a changed plan contract before training

v5 prepared **682 training rows**, including 67 new examples, and retained the 86-question selection, 36-question challenge, and 209-question regression sets. The experiment tested the existing v3 adapter with the revised prompt and schema first. It produced **12/86 exact plans**, so the run stopped before any optimizer updates. The 682 rows were a prepared dataset for this experiment.

That result made compatibility a concrete concern for the next run. v6 kept the v4 prompt and existing contract while expanding which filters the schema could represent. [v5 backup](../../../contract_fix_v5_results.zip) · See `config.json`, `dataset_audit.json`, and `results/decision.json`.

### v6 — use more selective labels and rerun old checks

v6 trained the v3 adapter using **139 selected rows**. Its audit records 189 candidate labeled examples, 111 source examples set aside, and 50 labeled examples reserved outside training. The review was AI-assisted. The 71-question selection suite included 46 older guard questions, used to detect damage to behavior the parent already handled.

The run stopped at step 40 when older guard cases regressed. The saved best selection score remained the parent's **46/71**. The next experiment used a wider mix of old and new examples, expanded what the plan could represent, and saved progress so a longer run could survive notebook interruptions. [v6 backup](../../../labeled_v6_results.zip) · See `dataset_audit.json`, `config.json`, and `results/decision.json`.

## v7–v10 — train through the whole dataset, then correct specific errors

### v7.2 — finish a full training pass with saved checkpoints

The completed durable run started with the **v4 parent**. Its **1,086 training rows** were 615 replay rows, 137 rows in the external pool, 175 corrective rows, 83 reviewed extension rows, and 76 extension contrasts. Its bundle also contains selection, challenge, and regression data. The schedule showed every training row, repeated selected cases, and finished at 417 steps. Checkpoints saved adapter and optimizer state to Drive so a later session could resume.

The candidate improved from **87/214 to 111/214 exact plans** on selection. Incorrect clearances fell from 21 to 12. The development decision still failed. v8 therefore investigated the prompt and grouped or time-related requests before spending on another long run. [v7 input bundle with `train.json`, dataset audit, and run notes](../../../roman_urdu_planner_v7_durable/roman_urdu_planner_v7_durable/run_01/input_bundle.zip) · [v7 review](../../../v7_durable_review.zip)

### v8 and v8.1 — keep the prompt the adapter learned with

The v8 prompt pilot tried a rewritten prompt on the same parent. It scored **3/64**, compared with **31/64** under the older prompt. v8.1 used the saved v7 weights and the exact v7 prompt, then continued training for 283 steps on **1,131 rows**. The training audit records 540 targeted v8 rows and 120 representative replay rows that keep the distinct targets from the original replay pool.

v8.1 scored **129/214 exact plans**, compared with its parent's **111/214**. Incorrect clearances fell from 12 to six. The run still failed its development gate. v9 then reviewed the failures and added examples designed to distinguish similar questions with different meanings. [v8 prompt review](../../../v8_review.zip) · [v8.1 input bundle with `train.json` and `data_audit.json`](../../../roman_urdu_planner_v8_1/roman_urdu_planner_v8_1/run_01/input_bundle.zip) · [v8.1 review](../../../v8_1_review.zip)

### v9 — add specific corrections and compare two schedules

Both runs started from **v8.1** with the same prompt and schema. The audit records **85 reviewed failures**, 85 authored corrections, 17 minimal pairs, **1,249 distinct training rows**, and a separate 32-question wording set. A minimal pair changes one part of a question to show which part should change in the plan.

| Run | Optimizer steps | Development selection | Wording set |
|---|---:|---:|---:|
| v9 E1 | 313 | 140/214 | 12/32 |
| v9 E2, first review | 626 | 159/214 | 15/32 |
| v9 E2, recovered run used for v10 | 626 | 158/214 | 15/32 |

E2 did better on these reported sets, but runtime differences between E1 and E2 limit what can be attributed to the extra pass alone. Natural wording remained hard, so v10 focused on specific meaning errors and used the recovered E2 weights. [v9 E1 review](../../../v9_e1_review.zip) · [v9 E2 review](../../../v9_e2_review.zip) · [Recovered E2 review](<../../../v9_e2_review (1).zip>) · [v9 full backup with training data audit and run code](../../../v9_e2_run_01_FULL_BACKUP.zip)

### v10 — clean up the training examples and use a smaller update

v10 started from the recovered v9 E2 adapter. The audit records **56 reviewed failures**, **96 new examples**, 12 time-label repairs, and 12 time contrasts. It removed 270 redundant wrappers while keeping examples of their target plans. It trained **1,075 distinct rows** in 293 updates at a learning rate of `0.000005`, repeating new examples once in the schedule.

The raw candidate scored **165/214 exact** on selection, **16/32** on original wording, and **9/16** on a separate transfer set. Remaining mistakes included missing groupings and filters, wrong periods, and wrong signals about whether more information was needed. v11 tested whether code could reliably preserve explicit information in the question. [v10 full backup with `V10_ANALYSIS.md`, data and code](../../../v10_run_02_FULL_BACKUP.zip) · [v10 evaluation review](../../../v10_review.zip)

## v11–v13 — repair explicit plan details and broaden bilingual coverage

### v11 — reuse v10 weights and repair the generated plan

v11 packaged the **same v10 adapter weights** and added code to check and repair details such as an explicit group-by phrase, a date range, or a missing prerequisite. The archive contains the original raw outputs, exposed development data, and repaired outputs. It records zero new training updates.

On the known 214-question set, the score went from **165/214 raw** to **201/214 after repair**. The wording set improved from **16/32 to 21/32**, and transfer improved from **9/16 to 11/16**. These are development results from a repair layer built using the known failures. They describe the model plus code on that data. The remaining wording and meaning errors help explain why subsequent work focused on improving labeled examples and bilingual coverage. [v11 backup](../../model-data/v11_contract_run_01_FULL_BACKUP.zip) · In the ZIP, see `experiment_code/V11_ANALYSIS.md`, `experiment_code/data/`, and `experiment_code/reports/`.

### v12 bilingual — train across English and Roman Urdu, then target chat errors

The baseline bilingual package combines **1,075 historical anchors** and **400 bilingual candidate examples**, for **1,475 training rows**. It has a separate **100-row validation file** and **100-row test file**. The original bilingual runner creates a new LoRA adapter on Qwen2.5-3B-Instruct. One saved Kaggle log records a one-epoch run at learning rate `0.0002`. The output folders contain multiple attempts, so that one log describes its own run.

The corrective notebook starts from the saved bilingual v12 adapter. It is configured for two epochs and uses **392 corrective-package rows**, made up of **292 targeted chat-audit examples and 100 anchors**. The corrective builder covers errors such as confusing relative dates, counting the wrong kind of record, and treating “how many units did we purchase?” as money spent. The v13 log verifies that v13 loaded a completed v12 corrective adapter from Kaggle. The notebook and builder show the intended corrective schedule. The exact completed corrective run's step count is unverified here. [v12 package guide](../../model-data/v12_training_package/README.md) · [Baseline training code](../../model-data/v12_bilingual_run_01/train_v12.py) · [Saved baseline log](../../model-data/v12_kaggle_output_v9/v12-bilingual-pharmacy-planner-training.log) · [Baseline train](../../model-data/v12_training_package/train.jsonl) · [Validation](../../model-data/v12_training_package/validation.jsonl) · [Test](../../model-data/v12_training_package/test.jsonl) · [Corrective data](../../model-data/v12_training_package/corrective_train.jsonl) · [Corrective builder](../../model-data/v12_training_package/build_corrective_dataset.py) · [Corrective notebook](../../model-data/v12_corrective_kaggle/Train_V12_Corrective_Planner_Kaggle.ipynb)

### v13 bilingual — cover all-time totals and compound business questions

v13 started from the **v12 corrective adapter**. The dataset builder combined the baseline and corrective sources, deduplicated normalized questions, and added or replaced examples for all-time totals, sales paid as a percentage, supplier purchases and balances, and first-expiring-first-out batch selection. It also added questions that combine several signals, such as fast-selling items below their reorder level, near-expiry items unlikely to sell in time, and profitable items at risk of going out of stock.

| Source in the final Kaggle files | Training | Validation |
|---|---:|---:|
| Historical anchors | 963 | 109 |
| Bilingual candidates | 365 | 34 |
| v12 corrective chat audit | 263 | 29 |
| v13 authored additions or replacements | 94 | 16 |
| **Total** | **1,685** | **188** |

The trainer formats the system prompt and question using the Qwen chat template and serializes the expected seven-field JSON plan as the answer. It measures token prediction errors on the answer portion and updates only the LoRA weights. The run used PyTorch, Transformers, PEFT, bitsandbytes, and TRL's supervised fine-tuning trainer on a Kaggle Tesla T4.

| v13 training setting | Value |
|---|---|
| Quantized base | Qwen2.5-3B-Instruct, 4-bit NF4 with double quantization |
| LoRA settings | Rank 16, alpha 32, dropout 0.05 |
| LoRA placements | Four attention projections and three feed-forward projections |
| Trainable weights reported | 29,933,568, about 0.96% of counted parameters |
| Schedule | Two epochs, 212 updates, starting learning rate 0.00015 with cosine decay |
| Batching | Two rows per device batch, eight batches accumulated before an update |
| Training time | About 10 hours 30 minutes |
| Saved output | PEFT Safetensors adapter and GGUF adapter for local Ollama |

The final checkpoint recorded **98.96% validation token accuracy**. A separate run generated one plan per validation question with Ollama and found **171/188 exact intent labels (90.96%)** and **76.28% macro F1**. Because 172 validation questions also appear in the v12 source files after normalizing case and whitespace, the scores give limited evidence about unseen questions. [v13 intent report](V13_INTENT_EVALUATION.md) · [Dataset builder](../../model-data/v13_training_package/build_v13_dataset.py) · [Training JSONL](../../model-data/v13_kaggle_output/train.jsonl) · [Validation JSONL](../../model-data/v13_kaggle_output/validation.jsonl) · [Trainer](../../model-data/v13_kaggle_output/train_v13.py) · [Kaggle notebook](../../model-data/v13_kaggle/Train_V13_Planner_Kaggle.ipynb) · [Run log](../../model-data/v13_kaggle_output/v13-pharmacy-planner-training.log) · [Training summary](../../model-data/v13_kaggle_output/v13_adapter/training_summary.json) · [Adapter config](../../model-data/v13_kaggle_output/v13_adapter/adapter_config.json)

## Other experiments using the same version numbers

The **v12 contrast** and **v13 contrast** archives describe a parallel experiment line. Their notes name the saved v10/v11 adapter as the parent. The parallel v12 concentrated on label conventions and contrasts and recorded a failed development gate. The parallel v13 used 350 unique training rows, tightened ambiguous labels and prerequisites, and recorded a development candidate in the saved run. The bilingual v13 evaluated above is identified by its Kaggle log, v12 corrective parent, and 1,685-row training file. [v12 contrast backup](<../../../v12_contrast_run_01_FULL_BACKUP (4).zip>) · [v13 contrast backup](<../../../v13_contrast_run_01_FULL_BACKUP (2).zip>)

## Finding the original files

Links into `model-data` expect it alongside the `llm-Konnect` checkout. Older review ZIPs and full backups are in the surrounding Downloads folder. Open a ZIP to find the listed internal files. Several early result ZIPs preserve counts, configurations, predictions, and dataset hashes while the original question rows live in the corresponding input bundle. The report links to those input bundles where available. Evaluation scores from different versions should be read with their own suite and scoring rule.
