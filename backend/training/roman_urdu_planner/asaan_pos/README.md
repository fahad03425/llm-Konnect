# Asaan POS Roman Urdu planner

## Current status: verified assisted Qwen3B pipeline

The redesigned local assisted planner passes all three complete frozen benchmark sets. See `assisted_qwen_readiness.md` and `artifacts/qwen_candidate_eval/aggregate_decision.json`. It uses learned CPU answerability and slots, training-only candidate demonstrations, and actual Qwen3B calculation selection. It was tested on the local 4 GB GPU; no Colab quota or new training was used.

Use `predict_qwen_assisted.py --question "Aaj ke recorded invoices ka GRAND_TOTAL jama kar ke batao."` for the verified local JSON planner. It requires the passing gate and exact runtime hashes.

The returned **V2 1.5B LoRA adapter still failed**. Its local readiness is NO_GO and its packaging script blocks reruns of that identical protocol. The old bundle is historical. Its measured results remain in `artifacts/route_v2_decision.json`. The assisted planner's scores are not evidence that V2 weights improved.

## Existing CPU candidate and V1 results

The 80-step Qwen route pilot completed but missed the acceptance thresholds.
Do not rerun that same protocol. See
`gpu_route_pilot_review.md` for the paired results and causes.

The learned CPU planner uses 7,455 training rows, including 7,310 synthetic
policy examples. It predicts wording-dependent properties; catalog expansion
checks required columns, product/unit boundaries and allowed calculations.
The CPU planner passes all three authored benchmarks without per-question
schema hints: every question receives the same 31-table database group. Use
`predict_cpu.py` for local Roman Urdu question-to-plan predictions. See
`gpu_readiness_report.md` for benchmarks and limitations.

The updated GPU runner can canonicalize an unambiguous shortened catalog ID
and uses the learned CPU route when the LLM emits an invalid route. These
repairs are not evidence that the adapter now meets the benchmarks. V1 remains
blocked; the V2 experiment has also failed and is blocked locally. The app integration and real
database answer tests remain separate work.

Local CPU checks, from the repository root:

```powershell
& '.\.test-python313\python.exe' backend/training/roman_urdu_planner/asaan_pos/evaluate_cpu_preflight.py
& '.\.test-python313\python.exe' backend/training/roman_urdu_planner/asaan_pos/gpu_route_probe.py --check-data
& '.\.test-python313\python.exe' backend/training/roman_urdu_planner/asaan_pos/predict_cpu.py --question "Aaj ki total sale kitni hui?"
```

This is a schema-specific question-to-plan experiment for the user's Asaan POS
grouped database. The model returns a strict JSON plan; trusted calculator
code runs only allowlisted calculation IDs. The model never generates SQL or
computes totals itself.

## Package map

- schema.json: allowed table/column metadata only.
- calculation_catalog.json: formulas, grains, and policy status for each metric.
- plan_contract.json and planner_prompt.py: JSON contract and model instructions.
- data/all.jsonl plus train/validation/test.jsonl: 278 question-plan examples
  (258 reviewed and 20 draft labels; reviewed train/validation/test exports are
  generated separately).
- data/gold_*.jsonl: reviewed-only splits exported by the validator.
- executor.py: deterministic calculation functions over rows loaded by trusted
  application code.
- validate_dataset.py: plan/catalog/schema checks and reviewed-only export.
- train_lora.py and evaluate_model.py: Asaan-specific fine-tuning and exact-plan
  evaluation entry points.

## Rebuild, validate, and export reviewed examples

From the repository root:

    python backend/training/roman_urdu_planner/asaan_pos/generate_dataset.py
    python backend/training/roman_urdu_planner/asaan_pos/validate_dataset.py --export-reviewed

Training/export refuses to mix draft labels into gold splits. Gross-profit and
gross-margin examples are intentionally withheld until return/status accounting
rules are known.

## Previous full-plan training workflow (currently no-go)

The Colab notebook and `train_lora.py` below are the earlier full-plan
experiment. The latest no-GPU preflight did not pass its quality gate, so do
not start another Colab/Kaggle training run from these instructions yet. Keep
the notebook for reproducibility; use the compact preflight report to decide
when training is justified again.

For a guided Google Colab run, open
[`Asaan_POS_Roman_Urdu_Colab.ipynb`](Asaan_POS_Roman_Urdu_Colab.ipynb) in Colab,
select a GPU runtime, and upload the project bundle when prompted. The notebook
validates the reviewed labels, runs the base-model evaluation, trains the LoRA
adapter, evaluates it on the same held-out test set, compares the scores, and
downloads the adapter and reports.

Use a CUDA GPU and install compatible versions of transformers, datasets,
trl, peft, accelerate, and torch. Upload/clone this repository, generate and
validate the reviewed splits, then run:

    python backend/training/roman_urdu_planner/asaan_pos/train_lora.py

Defaults: Qwen/Qwen2.5-1.5B-Instruct, three epochs, LoRA. Override the model or
output folder with PLANNER_BASE_MODEL and PLANNER_OUTPUT. The training script
measures full prompt-plus-target length and refuses overlong examples rather
than silently truncating JSON targets.

For Colab, upload asaan_pos_roman_urdu_colab_bundle.zip, unzip it, then run:

    from google.colab import files
    files.upload()
    !unzip -q asaan_pos_roman_urdu_colab_bundle.zip -d /content
    %cd /content/roman_urdu_planner_asaan_pos
    !pip install -q -r requirements-colab.txt
    !python validate_dataset.py --export-reviewed
    !python evaluate_model.py --backend transformers --model Qwen/Qwen2.5-1.5B-Instruct --input data/gold_test.jsonl --output artifacts/base_eval.json
    !python train_lora.py
    !python evaluate_model.py --backend transformers --model Qwen/Qwen2.5-1.5B-Instruct --adapter artifacts/asaan-qwen2.5-1.5b-roman-urdu-lora --input data/gold_test.jsonl --output artifacts/adapter_eval.json
    !zip -qr asaan_qwen_lora.zip artifacts/asaan-qwen2.5-1.5b-roman-urdu-lora
    files.download("asaan_qwen_lora.zip")
    files.download("artifacts/adapter_eval.json")

Colab supplies PyTorch with its GPU runtime; avoid upgrading PyTorch through
pip. Select Runtime > Change runtime type > T4 GPU before these cells. The
baseline and adapter must use the exact same gold_test.jsonl for a fair
comparison.

## Evaluate base or adapter

Transformers:

    python backend/training/roman_urdu_planner/asaan_pos/evaluate_model.py --model Qwen/Qwen2.5-1.5B-Instruct
    python backend/training/roman_urdu_planner/asaan_pos/evaluate_model.py --model Qwen/Qwen2.5-1.5B-Instruct --adapter PATH_TO_ADAPTER

Local Ollama:

    python backend/training/roman_urdu_planner/asaan_pos/evaluate_model.py --backend ollama --model qwen2.5:1.5b-instruct

Evaluation reports valid JSON, valid catalog-linked plan shape, and exact-plan
accuracy. It also reports executable-plan rate, ready recall, and false
clarification rate so a well-formed refusal cannot look like successful
question understanding. It refuses rows without label_status=reviewed.

## Compact planner preflight (experimental; do not train yet)

`compact_planner.py`, `prepare_compact_data.py`, `evaluate_compact.py`, and
`train_compact_lora.py` test a shorter model output whose fixed fields are
expanded deterministically from the catalog. The compact target round-trips
all reviewed plans. The expanded 75-question Qwen evaluation achieved 48%
status accuracy, 62.9% calculation accuracy on ready questions, and 10.7%
exact-plan accuracy. Nine reviewed training examples cover three previously
missing inventory calculations; 22 more add clarification/unsupported
variety. The held-out set is balanced by status and covers all 24 ready
calculations. `offline_quality_gate.py` reports CPU-only SVM answerability,
retrieval, per-slot metrics, deterministic-repair diagnostics, and the GPU
gate. It also selects answerability thresholds using grouped cross-validation
on training data only; it reports no production threshold when the
95%-precision requirement is not met. `deterministic_slot_repair.py` is
experimental and is not wired into the application.

The full local CPU Qwen result and resumable checkpoint are in
`artifacts/compact_qwen_cpu_validation.json` and
`artifacts/compact_qwen_cpu_validation.progress.jsonl`. The Ollama request set
`num_gpu=0`; it did not use Colab or local VRAM. To reproduce it, first run
`prepare_compact_data.py`, then:

```powershell
python backend/training/roman_urdu_planner/asaan_pos/evaluate_compact.py --backend ollama --model qwen2.5:1.5b-instruct --input backend/training/roman_urdu_planner/asaan_pos/data/compact_gold_validation.jsonl --retrieval-data backend/training/roman_urdu_planner/asaan_pos/data/gold_train.jsonl --candidate-count 10 --example-count 3 --num-gpu 0 --output backend/training/roman_urdu_planner/asaan_pos/artifacts/compact_qwen_cpu_validation.json
```

Do not run `train_compact_lora.py` or the older full-plan Colab notebook on a
GPU yet. The model still fails the answerability and plan-slot gates; see
`compact_preflight_report.md` before considering another training run.

## Deterministic execution boundary

Load selected Asaan tables into row sequences in application code, then call
executor.execute_plan(plan, tables, today=business_local_date,
entity_bindings={"product": resolved_product_name}). It rejects non-ready
plans, conditional/unsupported catalog calculations, unknown calculations,
unresolved entities, and filters that it cannot apply. Do not pass untrusted
LLM SQL to a database.

The current executor is a tested package-level implementation, not yet wired
into the production RAG route. The application still needs an Asaan-specific
route adapter that loads the selected grouped database, validates the model
plan against this contract, invokes execute_plan, and returns an explanation
of the result. Keep execution disabled until that route adapter is connected.

See data_quality_summary.md for detailed rules and unresolved status/return
policy.
