# Untouched commerce adapter decision benchmark

Prototype a separate commerce intent adapter after fixing the deterministic routing and offline fallback defects. Evaluate the prototype against both the rules and a prompted local base model before deciding whether to deploy it.

The frozen set has 20 scenarios in English and Roman Urdu, each run through both production chat handlers. Four new synthetic mapped layouts cover order lines, refund events, inventory observations, and another store with order headers and a different currency. None of the 44 distinct target or context utterances exactly matches the supplied training CSV or the three previous benchmark suites. The runner verifies the frozen manifest before inference.

| Measurement | Score |
|---|---:|
| Expected intent and filters reached | 54/80 |
| Correct result or specific abstention | 52/80 |
| Expected evidence handling after reaching the intended operation | 52/54 |
| Correct numeric result with reference intent supplied | 60/60 |
| Correct abstention with reference intent supplied | 20/20 |
| In-scope data loads and citations among assessable runs | 78/78 |
| Correct numeric responses with a row citation | 38/38 |

| Family | Correct end to end |
|---|---:|
| Refund basis | 6/12 |
| Follow-up | 6/16 |
| Scope and evidence | 8/12 |
| Ranking and filters | 12/16 |
| Exact identity | 14/16 |
| Sales controls | 6/8 |

English and Roman Urdu each scored 26/40. Standard and streaming each scored 26/40. These are 40 target utterances tested twice. The two handlers returned different error envelopes for one failed pair.

## Failure attribution

- **Language and context.** Both languages missed a paraphrase about money sent back on August purchases. Switching refund basis returned order counts. Keeping July while swapping the country failed in both languages. Other misses included “earned least,” Roman Urdu for “first place,” and Roman Urdu AOV wording.
- **Date parsing.** An English question explicitly asking for the July order cohort received August filters and returned USD 15 instead of USD 70.
- **Wrong operation on a correct ID.** An English depot question reached the exact SKU lookup and returned zero units sold. It should have requested a variant ID because the inventory alias was ambiguous. The automated intent score checks the lookup key and ID, so this case appears under evidence handling. Its root cause was selecting sales within the lookup.
- **Evidence.** Both scope-switch runs safely refused July against an August-only source. The strict benchmark expected a missing-refund-events explanation. The response cited date coverage, which is also a valid limitation.
- **Offline runtime and fallback.** One English follow-up failed in both handlers because the offline path used an uninitialized variable. A Roman Urdu refund paraphrase returned an unrelated PKR revenue number from a USD ledger.

Fix the offline exception, prevent unrelated numeric fallbacks, and correct explicit month parsing first. Then run a three-way comparison on a second frozen set using the same executor, source scope, and capability catalog. Compare the current rules, a prompted local base model, and a separate commerce adapter. A candidate should improve intent accuracy on unseen examples in both languages while preserving safe abstention, scope isolation, and numeric grounding. Use these benchmark findings to identify training categories and keep the frozen questions and fixtures out of training.

The benchmark called the production handlers with mapped synthetic records, in-memory session history, and local narration offline. It did not test live import or HTTP transport. No production code was changed and no adapter was trained.

Manifest SHA-256 is `f471a1615573688eb734b160b2a26967699ca85372932b03436a7e1b650def01`.

From the backend directory:

```powershell
& ..\.test-python313\python.exe -B -m scripts.commerce_adapter_holdout training/commerce_intent_labels/adapter_holdout_results.json 'C:/Users/User/Downloads/ecommerce_intent_gold_1200.csv'
```
