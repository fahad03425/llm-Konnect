# Asaan POS planner: rule and label audit

## Current CPU training extension

The original corpus contains 278 labels: 258 reviewed and 20 draft. Drafts are
excluded from training. The CPU training extension adds 7,310 constructed,
policy-reviewed training-only examples to 145 reviewed gold training examples
(7,455 total), covering all 24 currently allowed ready calculations. Synthetic
construction is not equivalent to independent human annotation. Validation finds
zero question overlap with all four evaluation splits and unchanged frozen
evaluation hashes. Current benchmark evidence and its limitations are documented
in `gpu_readiness_report.md`; old adapter scores below remain historical.

## What was inspected

The Asaan group uses sales.stardb plus inventory.stardb (31 tables).
Database checks were aggregate/schema checks only; no names, sales amounts,
customer/supplier records, or transaction rows were copied into this package.

The inspected snapshot has 130 invoice headers, 406 invoice lines, and 248
stock/batch rows. Join checks found no unmatched sales-line/header,
purchase-line/header, or stock/product links. Each observed stock product had
at least one stock row. There were 120 product-master rows, including service
item metadata; service items must not be counted as physical stock.

## Rules now applied in the plans

1. **Sales grain and status:** sales.tbl_21.GRAND_TOTAL is one recorded
   invoice total; sales.tbl_22.SUB_TOTAL is a recorded line subtotal. The
   package never adds header and line totals together. The observed
   sales.tbl_21.STATUS and sales.tbl_22.RETURNED codes do not document their
   business meanings. Basic sales plans therefore mean recorded values, with
   no guessed status/return filter. These are not asserted to be recognized,
   return-adjusted sales.
2. **Gross profit and margin:** formulas use recorded line subtotal less
   recorded line cost, and weighted margin uses total gross profit divided by
   total line subtotal. The training labels stay draft until return and
   invoice-status handling is specified. Net profit remains a different,
   unsupported metric without expense allocation.
3. **Prescription sales:** not available. The Asaan manual describes
   INVOICE_MODE as invoice versus sales receipt; no prescription identifier
   is in the supplied schema. It is unsafe to map an integer mode to
   prescriptions.
4. **Purchase date and state:** recorded all-status header totals can use
   SENT_DATE and TOTAL only when the question explicitly includes all statuses.
   The manual documents states such as draft, sent, partial, and received, but
   the numeric inventory.tbl_14.STATUS values in the attached database are
   unmapped. SENT_DATE alone cannot prove an order was sent or completed.
   Generic purchase/latest-price wording asks which basis/status is intended.
   Explicit received-price questions use DELIVERY_DATE and require positive
   inventory.tbl_15.RECEIVED_QUANTITY. Header TOTAL and line LINE_TOTAL are
   never summed together.
5. **Stock units:** stock quantity is reported per product in UNIT_NAME.
   Main units differ across products, so cross-product totals/rankings are
   clarified or split by category and unit. Product stock is the sum of its
   batch rows. Missing batch rows fail as a data-quality issue, not silently
   zero.
6. **Sub-items and inventory value:** product metadata supplies
   ITEMS_PER_UNIT, UNIT_NAME, SUB_UNIT_NAME; batch and sales-line records
   can carry SUB_ITEMS. Conversion is permitted only when ITEMS_PER_UNIT
   is positive. For a unit price per main unit, value is
   QUANTITY * price + SUB_ITEMS * (price / ITEMS_PER_UNIT). Listed-price
   value is an estimate, not realized sales. Service items are excluded.
7. **Reorder:** compare each batch against that same row's REORDER_LEVEL.
   Strict “below” is <; “at/reached threshold” or “needs restock” is <=.
   The manual says reaching the level triggers a purchase order. Do not
   collapse inconsistent batch thresholds into one product threshold.
8. **Expiry:** “next 30 days” is a rolling horizon; “next month” is the next
   calendar month. Expired means expiry date before the business-local
   today. Counts use distinct batch IDs. At-risk stock/value filters to
   positive quantity.
9. **Balances:** totals use stored BALANCE values and are described as
   account balances. The package does not claim due direction or aging from a
   balance alone.
10. **Mixed payments:** sales.tbl_23 has payment labels but no amount; exact
    split-tender revenue by payment method is unsupported.

The reorder, unit/sub-item, stock, sales receipt/invoice, return, and purchase
order distinctions were checked against the [Asaan POS User Manual](https://www.asaanpos.pk/support/asaanpos-user-manual.php)
and [official downloads page](https://www.asaanpos.pk/downloads/). Where the
manual and supplied schema do not resolve a rule, the label remains
clarification/draft.

## Label status

generate_dataset.py now builds 210 examples. validate_dataset.py checks
plan shape, referenced calculations, fields, date slots, and review status.
After this audit, 190 labels are marked reviewed; 20 gross-profit/margin
labels remain draft_needs_policy_review. Only reviewed examples are exported
to gold_train.jsonl, gold_validation.jsonl, and gold_test.jsonl.

The label reviewed means the question-to-plan mapping was checked against the
rules above. It does not claim the underlying POS source is a complete
accounting ledger, nor that the planner model already performs accurately.
The held-out examples remain separated by wording family.

## Local base-model baseline

Qwen2.5-1.5B-Instruct through the user's local Ollama ran against the 38 reviewed
gold test examples. It returned parseable JSON for 38/38, but 0/38 outputs
matched the required plan shape and 0/38 were exact plans. Status accuracy was
2/38, intent accuracy 8/38, and calculation accuracy 2/38. This confirms that
valid JSON alone is not useful plan accuracy; run the exact same test after
fine-tuning and compare every metric.

## Still needed for accounting-grade net sales/profit

- Asaan's official numeric map for invoice STATUS and line RETURNED.
- Asaan's numeric purchase-order STATUS map, so draft/sent/partial/received
  orders can be distinguished.
- Written rule for whether returned/cancelled bills are excluded or reversed
  in recognized sales, units, gross profit, and margin.

Until then, do not train the 20 profit/margin drafts or claim all sales/profit
questions produce accounting-grade net answers.
