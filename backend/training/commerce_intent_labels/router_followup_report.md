# Commerce router changes and retest

Commerce follow-ups now apply a requested country, period, or refund-basis change to the preceding supported question. They preserve the other request constraints and resolve the resulting query against the current source selection. The router keeps explicit equality filters separate from grouping terms, and monetary refunds with an explicit date basis go through the commerce analytics path in both chat modes.

| Measurement | Original baseline | Original retest | Fresh bilingual cases |
|---|---:|---:|---:|
| Correct intent and end-to-end answer | 58/80 | 80/80 | 46/48 |
| Correct evidence handling once intended operation was reached | 58/58 | 80/80 | 46/46 |
| Numeric correctness with reference intent | 52/52 | 52/52 | 36/36 |
| Correct abstention with reference intent | 28/28 | 28/28 | 12/12 |

The original suite went from 4/16 to 16/16 on follow-ups and from 10/16 to 16/16 on time-window rankings. The fresh suite passed all 12 follow-up runs and all 16 filter-plus-ranking runs. Standard and streaming outcomes agreed on all 64 retest and fresh pairs.

The two fresh failures were the same English question in both modes. “How many units are on hand for item code 007?” went to sales-unit aggregation. The source had two variants with that alias, so the correct response was to request a variant ID. The Roman Urdu equivalent reached the inventory lookup and correctly requested disambiguation. This is a routing error.

Row citation coverage remains incomplete. The original retest returned row citations for 24 of 52 correct numeric answers. The fresh run returned them for 20 of 36. Source selection stayed within the request in all 128 runs. The focused pytest run had 62 passes and one failure in the AOV seam test. That test expects the public key `average_order_value_ecom`, while the structured route returned `commerce_aov` with the expected value of 75.

The fresh questions use new phrasings and combinations on the same four mapped fixture layouts. The original and fresh sets had no exact matches in the supplied CSV. Both suites call the production chat handlers with in-memory sessions and mapped synthetic data. They do not exercise live import, network transport, or a trained adapter.

Next, normalize inventory lookup aliases and qualify provenance with the source ID before citations are built. Then freeze a larger bilingual evaluation with new source layouts and more multi-turn requests. Consider a separate adapter if that evaluation still shows recurring intent errors after deterministic routing fixes. Keep model output constrained to validated intents and keep calculations in the executor.
