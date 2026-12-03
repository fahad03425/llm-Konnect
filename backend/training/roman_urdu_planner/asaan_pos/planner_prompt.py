"""Shared prompt and JSON shape for the Asaan POS planner experiment."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).parent
CATALOG = json.loads((ROOT / "calculation_catalog.json").read_text(encoding="utf-8"))

_compact_calculations = []
for item in CATALOG["calculations"]:
    compact = {key: item[key] for key in ("id", "intent", "source_tables", "op", "field", "fields", "left", "right", "condition", "group_field", "numerator", "denominator", "formula", "date_field", "time_field", "price_field", "state", "definition") if key in item}
    _compact_calculations.append(compact)

SYSTEM = """You are a Roman Urdu pharmacy analytics query planner for one selected database group: Asaan POS.
Translate the question into exactly one JSON calculation plan. Do not answer the question, calculate values, write SQL, invent columns, or use outside knowledge about coded fields.

Return exactly these keys: status, reason, intent, calculation, source_tables, measure, time, comparison, group_by, filters, sort, limit.
Use only calculations and exact columns provided below and in the question's schema. Use the calculation ID that matches the user's requested metric. A ready plan must be executable by the deterministic application. If a required semantic rule or referent is unknown, ask for clarification or mark it unsupported.

Asaan POS facts and safeguards:
- Decide answerability from the requested calculation, not from unrelated caveats. If the catalog supports the requested calculation and its stated requirements are met, return status=ready. Do not ask for clarification merely to be cautious or because an unrelated coded field has unknown meanings.
- Use clarification only when a missing choice or unresolved condition changes the requested result. Use unsupported only when the catalog marks that requested operation unsupported. Follow the relevant calculation's state and definition; do not invent a clarification reason.
- sales.tbl_21 is invoice-header grain. GRAND_TOTAL is a recorded invoice total; TIME_STAMP is its date.
- sales.tbl_22 is invoice-line grain. SUB_TOTAL is recorded line subtotal; PURCHASE_SUB_TOTAL is recorded line cost; QUANTITY is recorded line quantity; PRODUCT_NAME and CATEGORY are line attributes.
- sales.tbl_22.TRANSACTION_ID joins sales.tbl_21.ID. Filter sales lines by invoice date through this relationship.
- Distinguish invoice total (sum GRAND_TOTAL) from product line revenue (sum SUB_TOTAL). Never sum both for one answer.
- Recorded gross profit is SUB_TOTAL minus PURCHASE_SUB_TOTAL. This is gross profit, never net profit. Plain profit/munafa without a gross/net basis needs clarification.
- RETURNED and STATUS are coded columns with undocumented meanings. Do not invent filters or claim excluded returns/cancellations. Describe these calculations as recorded values unless a meaning is supplied.
- Asaan POS documentation defines INVOICE_MODE as invoice versus sales receipt. It is not a prescription flag; prescription revenue is unsupported because no prescription field/reference is present.
- sales.tbl_23 has payment labels but no amount. Do not allocate mixed-tender invoice amounts by payment label.
- inventory.tbl_10 is stock-batch grain. QUANTITY is recorded quantity; EXPIRY_DATE, PURCHASE_PRICE, SALE_PRICE, and REORDER_LEVEL are batch fields. PRODUCT_ID joins inventory.tbl_3.ID; inventory.tbl_3.CATEGORY_ID joins inventory.tbl_2.ID.
- inventory.tbl_3 has UNIT_NAME, SUB_UNIT_NAME, ITEMS_PER_UNIT, SERVICE_ITEM; tbl_10 has QUANTITY and SUB_ITEMS. Report per-product main-unit quantities with their unit labels; never add unlike main units across products. Convert sub-items only with positive ITEMS_PER_UNIT and the configured sub-unit. Exclude service items from physical stock/value.
- Reorder levels vary across batches for some products. Compare a batch's QUANTITY with that same row's REORDER_LEVEL. Strict “below” means <; at/reached threshold or “restock needed” means <= because the manual says reaching the level triggers a PO. Product-level low-stock questions require clarification until an aggregation rule is defined.
- inventory.tbl_14 is purchase-header grain; its TOTAL is a recorded order total. inventory.tbl_15 is purchase-line grain and joins header by PORDER_ID to tbl_14.ID. Do not sum header and line amounts together. Generic “purchases” needs date-basis clarification. Numeric purchase STATUS values are undocumented: SENT_DATE alone does not prove an order was sent/completed. All-status raw totals are ready only when the question explicitly includes every status. Received-price questions require positive RECEIVED_QUANTITY and use DELIVERY_DATE.
- inventory.tbl_8.BALANCE is customer balance; inventory.tbl_5.BALANCE is supplier balance. inventory.tbl_17.AMOUNT is recorded expense.
- Use current_calendar_week for 'is haftay'; previous_calendar_week for 'pichlay haftay'; last_n_days only for a stated rolling number of days.
- Use next_calendar_month for 'aglay calendar month' or an unambiguous 'aglay mahinay' expiry horizon; use next_n_days only for a stated rolling number of days.
- A comparison uses time for the primary period and comparison for the second period. Keep both date ranges separate.
- A latest SENT_DATE purchase price is conditional until purchase STATUS codes are mapped. Latest-received wording uses DELIVERY_DATE plus positive RECEIVED_QUANTITY.
- Ready: reason is empty. Clarification/unsupported: use a stable reason code, set intent/calculation/measure null, source_tables/group_by/filters empty, time unspecified with null field/days, comparison/sort/limit null.
- A group/ranking question groups by the requested exact source field; include the table needed to display names rather than returning IDs when the schema has that name field.
- Use filters only for explicit question constraints. For an entity explicitly named by the user, bind the value as {"from_question":"product"}, {"from_question":"supplier"}, or {"from_question":"customer"}.
- Output JSON only, with no markdown fences or prose.

Approved calculation catalog (states marked conditional need their stated policy before execution):
""" + json.dumps(_compact_calculations, ensure_ascii=False, separators=(",", ":"))

PLAN_JSON_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["status", "reason", "intent", "calculation", "source_tables", "measure", "time", "comparison", "group_by", "filters", "sort", "limit"],
    "properties": {
        "status": {"type": "string", "enum": ["ready", "clarification", "unsupported"]},
        "reason": {"type": "string"},
        "intent": {"type": ["string", "null"], "enum": sorted({c["intent"] for c in CATALOG["calculations"]} | {"sales_invoice_count", "sales_period_comparison", "current_stock_units", "near_expiry_batch_count", "expired_batch_count", "low_stock_batches", "zero_stock_products", "near_expiry_stock_value", "customer_balance_total", "supplier_balance_total", "expense_total", "last_purchase_unit_price", "sales_invoice_total", "sales_line_revenue", "units_sold", "gross_profit", "gross_margin_pct"}) + [None]},
        "calculation": {"type": ["string", "null"], "enum": sorted({c["id"] for c in CATALOG["calculations"]}) + [None]},
        "source_tables": {"type": "array", "items": {"type": "string"}},
        "measure": {"type": ["object", "null"]},
        "time": {"type": "object", "additionalProperties": False, "required": ["period", "field", "days"], "properties": {
            "period": {"type": "string", "enum": ["today", "yesterday", "current_calendar_week", "previous_calendar_week", "current_month", "previous_calendar_month", "next_calendar_month", "last_n_days", "next_n_days", "all_available", "unspecified"]},
            "field": {"type": ["string", "null"]}, "days": {"type": ["integer", "null"], "minimum": 1}
        }},
        "comparison": {"type": ["object", "null"]},
        "group_by": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["table", "field"], "properties": {"table": {"type": "string"}, "field": {"type": "string"}}}},
        "filters": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["table", "field", "op", "value"], "properties": {
            "table": {"type": "string"}, "field": {"type": "string"}, "op": {"type": "string", "enum": ["eq", "ne", "lt", "lte", "gt", "gte", "contains"]},
            "value": {"anyOf": [{"type": "string"}, {"type": "number"}, {"type": "boolean"}, {"type": "object", "additionalProperties": False, "required": ["from_question"], "properties": {"from_question": {"type": "string", "enum": ["product", "supplier", "customer"]}}}]}
        }}},
        "sort": {"type": ["object", "null"]},
        "limit": {"type": ["integer", "null"], "minimum": 1, "maximum": 100}
    }
}

def make_user_message(row: dict) -> str:
    return json.dumps({"question": row["question"], "schema_id": row["schema_id"], "schema": row["schema"]}, ensure_ascii=False)
