# Commerce router and citation verification

Item and product codes now use the existing exact SKU lookup. The lookup preserves leading zeros, requests a variant ID for ambiguous inventory aliases, and uses the latest mapped observation for each inventory location. It cites the observations that contributed to the result.

Commerce analytics carries source-qualified row references alongside the existing row numbers. The chat citation builder uses the registered file ID when available. For example, the March refund total of EUR 55 cites settlement adjustments row 4 and terminal reversals row 2. Dispatch ledger row 2 shares the same local row number and is excluded. Scalar AOV uses the public `average_order_value_ecom` key.

| Benchmark | Correct intent | Correct evidence handling given the intended operation | Numeric reference calculation | Correct end to end |
|---|---:|---:|---:|---:|
| Original bilingual set | 80/80 | 80/80 | 52/52 | 80/80 |
| Earlier fresh bilingual set | 48/48 | 48/48 | 36/36 | 48/48 |
| Five new layouts, first run | 80/96 | 80/80 | 64/68 | 76/96 |
| Five new layouts, after fixes | 96/96 | 96/96 | 68/68 | 96/96 |

The first run on the new layouts exposed wording and follow-up errors as well as a deterministic inventory bug. The inventory fixture stored the observation timestamp in the approved `date` field. The old lookup returned 9 from the earlier observation. The fixed lookup returned 6 from the March 31 observation and cited only row 3. The routing fixes cover reimbursement phrasing for order cohorts, short period follow-ups, country articles, and explicit ascending or descending sort ranges.

All 156 correct numeric responses in the final suites had a returned row citation. Standard and streaming results agreed on all 112 paired cases. The new-layout suite had zero exact matches among 52 distinct target and context utterances and the 1,500 supplied CSV rows. Its five new schemas represent a dispatch ledger, two different refund exports, inventory observations, and a second store's order headers in another currency.

The tests invoke the production chat handlers with mapped synthetic records and in-memory history. They exercise the router, calculations, and citation builder. Live import, HTTP transport, and an adapter are outside this run. The new-layout suite is now a regression suite because its first-run findings informed the fixes.

From the backend directory:

```powershell
& ..\.test-python313\python.exe -B -m scripts.benchmark_commerce_router training/commerce_intent_labels/router_citations_new-layouts.json --suite new-layouts --original-csv 'C:/Users/User/Downloads/ecommerce_intent_gold_1200.csv'
```

Keep the benchmark out of training. Use a new untouched evaluation before deciding whether to train an adapter. The failures observed here responded to routing and calculation fixes, so this run gives no reason to start training yet.
