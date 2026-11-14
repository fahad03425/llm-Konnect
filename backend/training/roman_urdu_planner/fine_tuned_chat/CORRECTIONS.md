# Local fine-tuned chat corrections

## Changes

- Pure greetings/thanks/wellbeing use the existing chat responses before LoRA inference. Mixed requests such as “hi, yesterday sales?” still reach the planner.
- `sales_line_amount/sum` maps to recorded `sales.tbl_22.SUB_TOTAL`, joined by `TRANSACTION_ID` to unique invoice `tbl_21.ID` for dates. Header totals are never repeated per line. Supported groupings: day, month, product, unit. Exact product/unit filters are mapped; other filters remain unsupported. Duplicates, orphan lines and nonfinite amounts block execution.
- Forecast scope gets a specific unsupported-capability response explaining the need for dated history, a method and uncertainty. No speculative amount is generated and no fallback model is called.
- Explicit expiry counts and day horizons are retained separately from raw/repaired model outputs. Conflicting limits/windows block execution. Calendar months are not converted to a guessed day count.
- Missing near-expiry window asks a specific question while retaining the requested limit. A short day-window follow-up reuses the prior plan and fills the explicit window; it does not regenerate the whole meaning. Context is bound to session/domain/selected files, expires after ten minutes, and is held only in the current backend process.
- Expiry lists use a declared earliest-expiry-first policy with record-ID ties. Medicine/product requests limit distinct products and retain matching stock records; batch fields remain source-record fields. Invented filters or omitted expiry conditions are never silently erased to obtain an answer.

## Verification

13 unit/adversarial tests plus 4 actual FastAPI route tests pass (streaming and non-streaming greetings, forecast response, expiry clarification). Numeric fixtures distinguish line sums from invoice totals, test joins/filters/grouping, and use arbitrary limits rather than only top ten.

Actual local LoRA calls were also exercised. Yesterday's sales-line request reached the registered read-only executor and the forecast received its specific unsupported reason. Repeated expiry inference varied: one plan retained near expiry; another omitted the expiry condition and invented descending sorting. The latter remains a visible model error and is blocked, with the explicit requested count preserved. Software corrections do not establish improved model generalization or deterministic GPU decoding.

`correction_actual_smoke_LOCAL_ONLY.json` preserves actual observations, including failed cases. It is not a qualification report. No training, adapter change or prompt change was made.

## Use

Restart the backend/desktop application to load the changed Python code. Select `pharmacy-planner-v11:latest` and the relevant registered sales/inventory sources. Start a new chat; ask the expiry question, then give the window in that same chat. Both invoice and line tables must be selected for sales-line sums. Inventory catalog and stock tables must be selected for expiry.

The local runtime is Ollama with a quantized base and JSON syntax constraints followed by strict frozen validation. It is not equivalent to the Kaggle runtime. Monetary values are recorded source amounts; currency, current snapshot authenticity and business policy are not inferred from labels. Zero returned for an empty selected period is not evidence that the source export covers that period completely.

The correction backup includes actual original adapter weights, converted adapter, reference hashes, code, tests and local smoke evidence. Keep it local.
