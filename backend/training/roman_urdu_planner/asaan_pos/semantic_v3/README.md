# Asaan POS semantic planner candidate

## Workflow

1. Read the user's Roman Urdu question and the selected database scope.
2. Reject explicitly unavailable operations and unresolved accounting policies.
3. Extract compositional analytical cues (amount/count, comparison operators, grouping, literal dates). Ground medicine and category options in database names.
4. Qwen 2.5 3B selects a structured semantic plan. The output contract separates executable plans from refusals; an executable plan cannot contain unresolved constraints.
5. Compile to the existing finite calculation catalog. Resolve a medicine against the table actually queried and validate units, dates and qualifiers independently.
6. Execute the catalog calculation deterministically. No model-generated SQL is executed.
7. Render the measured result with its basis and date.

## Qualification

`evaluate.py --attempt NAME --prepare` freezes source files, labels, reference SQL, a restricted-column database snapshot and unchanged thresholds. `--run` makes resumable local Ollama predictions and checks the complete plan and calculated answer. Use a new attempt after any candidate change; previous results stay intact.

Thresholds: valid plans >=95%, fully correct answered-question precision >=95%, supported-answer recall >=90%, calculation selection >=90%, each requested slot >=90%, exact ready plans >=80%. A balanced qualification set must include at least 20 examples of each status. Each source set must pass individually.

Both user-provided 100-question sets are regression sets because prior failures have been inspected. The initial confirmation set became regression data after its failures were examined. A final balanced 60-question set was authored and frozen before its first predictions; its SQL formulas are shared with reviewed catalog operations. It is not an independent real-user holdout. Do not add these test questions to training.

## Limits

This candidate evaluates Qwen plus grounding, validation and deterministic execution. It does not certify the previously trained LoRA adapter. No new training is performed. A qualifying result permits a controlled inference pilot, not normal-chat release. Business semantics still need owner confirmation: status/return handling, net revenue, purchase dates, unit conversions and reorder policy.

The original POS databases are opened read-only and connections close before model inference. Snapshots omit credentials and irrelevant fields. Keep local benchmark snapshots private.

## Controlled local pilot

From the project `backend` directory, after the aggregate gate passes:

```powershell
& '..\.test-python313\python.exe' '.\training\roman_urdu_planner\asaan_pos\ask_semantic_v3.py' --question 'Aaj total kitne rupay ki billing hui?'
```

The pilot checks the frozen runtime and model gate, opens original databases read-only, closes connections before inference, and prints the JSON plan and measured answer. It uses local Ollama `qwen2.5:3b`. It does not enable normal chat. A different model needs separate qualification.
