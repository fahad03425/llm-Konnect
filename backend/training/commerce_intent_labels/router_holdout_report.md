# Commerce router holdout benchmark

The router understood **58 of 80 runs (72.5%)**, and **58 of 80** delivered the expected result or a specific abstention. The executor matched **52 of 52** hand-calculated numeric results when given the reference intent. It also handled **28 of 28** reference cases that required abstention. This suite isolates failures in intent selection, follow-up context, and filter composition. The arithmetic checks apply to the operations exercised here.

| Question family | Correct intent | Correct response |
|---|---:|---:|
| Refund date versus order cohort | 14/16 | 14/16 |
| Follow-up changing one filter or date basis | 4/16 | 4/16 |
| Source change during a follow-up | 4/4 | 4/4 |
| SKU, variant, and order identity | 20/20 | 20/20 |
| Ranking within a period | 10/16 | 10/16 |
| Explicit missing-evidence requests | 6/8 | 6/8 |

English passed **28/40**, and Roman Urdu passed **30/40**. Each chat mode passed **29/40**, and the modes agreed on the evaluated result for all 40 paired runs. Evidence handling passed **58/58** after the router reached the expected intent. The other 22 runs failed the intent check, so their evidence handling for the intended operation was unscored.

## What failed

| Case | Expected | Observed |
|---|---|---|
| F02, English | CAD 90 refunded for April orders, including the May refund | Counted 2 distinct orders. The Roman Urdu version returned CAD 90. |
| T02, both languages | Change the country from Chile to Peru and keep April. CAD 90. | Lost the revenue intent and the April context. |
| T03, both languages | Change the month to May and keep Chile. Explain the absence of matching records. | Kept May and lost the revenue intent and Chile selector. Returned a generic unsupported message. |
| T04, both languages | Change March's refund date basis to the order cohort. CAD 45. | Returned 6 orders across the observed period. |
| R03, Roman Urdu | Peru had the lowest April revenue at CAD 90. | Dropped the grouping and ascending rank. Returned the April total of CAD 290. |
| R04, both languages | Rank Chile's Q2 categories by units. Outdoor 4, Outerwear 1. | English grouped by country and returned Chile's total of 5 units. Roman Urdu also absorbed the rest of the question into the country value. |
| E02, English | Explain that the selected export lacks refund event dates. | Fell back to showing order records, including an order total of CAD 600. The Roman Urdu version reported the missing event dates. |

The follow-up that only changed the month of a refund query worked in both languages. The scope-change version correctly reported missing refund dates in the newly selected source. Both languages asked for an immutable variant ID when SKU `007` mapped to two variants. The specific variant returned 11 units on hand. SKU `7` was absent, and order `#0042` was disambiguated when both stores were selected.

All observed source loads and returned citations stayed within the requested scope. Citation completeness remains a separate issue. Only **14 of 36** successful numeric responses had returned row citations. Correct multi-source refund and order responses retained source provenance in their computed payloads, but exposed no row citations when local row numbers overlapped across files.

## Fixture and scoring

The benchmark defines four synthetic export layouts with explicit approved mappings. The fixtures cover order lines, refund events, inventory by variant and location, and a second store with order headers only. The raw columns and fixture data were authored for this benchmark. The overlap check found zero exact matches among the 40 distinct target or context utterances and all 1,500 supplied CSV rows.

April refund events total CAD 65 (45 + 20). The April order cohort totals CAD 90 in refunds (20 in April + 70 in May). March's order cohort totals CAD 45, and July refund events total CAD 15. Q2 includes April 1 and June 30, and excludes March 31, July 1, and the cancelled order. Chile's Q2 revenue is CAD 250, and Peru's is CAD 210. Outdoor sold 6 units across the two countries and Outerwear sold 4.

The script calls both production endpoint handlers and records the actual intents and filters received by the executor. It separately runs the reference intents and compares them with the hand-calculated expectations. Month filters may include redundant bounds clipped to observed records, so the scorer checks the requested month and year separately from reported coverage. The run uses in-memory session history and mapped fixtures with local narration offline. It does not exercise import mapping inference, HTTP transport, the live datastore, or a trained adapter.

From the backend directory:

```powershell
& ..\.test-python313\python.exe -B -m scripts.benchmark_commerce_router training/commerce_intent_labels/router_holdout_results.json --original-csv 'C:/Users/User/Downloads/ecommerce_intent_gold_1200.csv'
```

Keep these questions and fixtures out of adapter training. Address follow-up state and the distinction between a grouping and a filter first. If fresh bilingual questions still show recurring intent errors, use this benchmark to compare the rule baseline with a separate commerce adapter and keep all financial calculations in the deterministic executor.
