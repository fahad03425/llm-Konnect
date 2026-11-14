# Asaan planner and database executor integration

Verified on 2026-10-10 (Asia/Karachi). This integrates the previously benchmarked retrieval-assisted Qwen 2.5 3B pipeline. It does not upgrade the failed 1.5B adapter or retrain any model.

## Implemented

- Read original registered sales.stardb and inventory.stardb tables in a read-only SQLite transaction; validate schema and preserve explicitly selected table scope.
- Expand compact JSON into catalog-approved calculations. Execute trusted arithmetic in Python; never accept model-generated SQL.
- Resolve exact medicine names against selected source data; ambiguous or missing names stop execution.
- Veto ready decisions rejected by the independently trained answerability head. Block conflicting CPU/Qwen calculation selections before database reads.
- Integrate both regular and streaming Roman Urdu pharmacy analytics chat paths. Provide POST /api/analytics/asaan/query for explicit testing with registered source IDs/groups.
- Fix daily date aggregation, grouped batch counts, last-N-day bounds, latest-price date-window handling, category stock valuation and non-finite source rejection.

## Numerical evidence

`artifacts/database_executor_verification.json`: 27/27 independent SQL comparisons passed on the original databases. Includes scalar and daily invoice totals, distinct counts, calendar and rolling date windows, customer/supplier balances, expenses, purchase totals, strict/inclusive reorder counts with product grouping, expired/near-expiry counts, sales-line subtotal, stock valuation with sub-item conversion, and category stock valuations. SHA-256 before and after confirms both database files unchanged.

Real totals independently checked:

- September 2026 invoice GRAND_TOTAL sum: PKR 118,805.00.
- Today (2026-10-10) invoice GRAND_TOTAL sum: PKR 0.00. Data is not silently shifted to its latest recorded date.
- Customer balances: PKR 404,415.38.
- Supplier balances: PKR 2,365,930.97.
- Batches strictly below their own reorder threshold: 34.
- Expired batches: 15 (all quantities; positive-stock-only is a separate filter).

`artifacts/database_live_questions.json`: actual local Qwen-to-executor calls, including customer/supplier totals and reorder/expired batch counts. Numerical SQL checks test arithmetic independently; they do not establish natural-language correctness for every possible question.

`artifacts/database_live_guard_checks.json`: 4/4 final checks passed: September total, today total, repeated all-invoice total (safe abstention also permitted), and blocking the unmapped sent-status request. Local responses can vary; route disagreement is always blocked.

## Execution guard regression

`artifacts/execution_guard_replay.json` replays saved frozen Qwen predictions with new execution safeguards. No GPU used, no labels changed:

| Set | Ready precision | Ready recall | Exact ready plan | False ready |
|---|---:|---:|---:|---:|
| Validation 75 | 100% | 91.4% | 85.7% | 0 |
| Audit 90 | 100% | 96.7% | 96.7% | 0 |
| Confirmation 67 | 100% | 92.6% | 92.6% | 0 |

These are replay results, not a new independent model benchmark. Valid questions are sometimes deferred by the extra safeguards.

## Run and use

Use the existing project Python from the backend directory:

```powershell
& '..\.test-python313\python.exe' -m pytest tests/test_asaan_pos_executor.py tests/test_asaan_pos_integration.py tests/test_asaan_pos_compact_planner.py -q
```

To repeat original-database numerical checks:

```powershell
& '..\.test-python313\python.exe' training/roman_urdu_planner/asaan_pos/verify_database_executor.py --sales C:/Users/User/AsaanPOS/sales.stardb --inventory C:/Users/User/AsaanPOS/inventory.stardb --as-of 2026-10-10 --output training/roman_urdu_planner/asaan_pos/artifacts/database_executor_verification.json
```

After restarting the backend, test the explicit endpoint:

```json
POST /api/analytics/asaan/query
{"question":"Pichlay mahine invoices ka grand total kitna tha?","file_ids":["Asaan POS"]}
```

Use the actual registered group name or table file IDs shown by your app. A missing or unrecognized scope returns an error. The endpoint is available for explicit testing. Normal chat activation is opt-in: set ASAAN_PLANNER_ENABLED=true in backend environment and restart; default remains false because novel wording errors persist.

## Remaining limitations

- A novel invoice-total phrasing caused Qwen to choose customer balances; CPU/Qwen disagreement now blocks this type of conflict. On a later call both agreed on invoices and returned the independently verified PKR 448,106.75 all-recorded total. A novel expense-total phrasing was incorrectly deferred. The earlier customer-total question that incorrectly requested grouping is not solved by these two guards. Do not claim all analytical questions are reliable.
- Recorded totals include stored statuses. Verified net sales, returns, prescription revenue and status-filtered purchases remain unavailable until source semantics are established.
- Stock quantity and zero-stock mean recorded main units; sub-items are converted for valuation only. Do not combine different units into one physical quantity.
- Evidence includes table provenance and row counts, not fabricated per-row chat citations. Databases are separate SQLite files; one connection holds read transactions across them, but there is no cross-file writer-coordination guarantee while the POS actively writes.
- Read-only verification covers these files and tested operations, not arbitrary schemas, every calculation, or production certification. No Colab GPU quota was consumed.


## Fresh 100-question evaluation (2026-10-10)

The user-provided 100-question DOCX was parsed and evaluated without adding these questions to training. The schema-based expected plans are an evaluation draft, not pharmacy-owner-approved business policy. Each question was sent through local Qwen once; the saved plans were then replayed through the final guarded database service without additional model/GPU calls.

- Raw plan status accuracy: 50/100.
- Among 15 schema-reviewed ready questions, exact ready plans: 2/15; ready recall: 80%; ready precision: 24%.
- The deterministic executor matched independent SQL for all 15 reviewed answerable calculation cases.
- Final end-to-end replay returned 5 correct answers out of those 15 answerable cases; it returned no answer for any case labeled clarification/unsupported. Other questions were safely deferred.
- The same offline test suite passed 37 tests.

**Decision: NO-GO for controlled normal-chat testing.** Keep `ASAAN_PLANNER_ENABLED` off. The next useful work is to fix plan interpretation against this held-out set and build another fresh set for evaluation; do not train on these 100 and then reuse them as a test set.

Artifacts: `artifacts/fresh_100_plan_evaluation.json`, `artifacts/fresh_100_final_workflow.json`, `artifacts/fresh_100_final_report.json`, and the fixed independent-SQL runner `evaluate_fresh_100.py`.
