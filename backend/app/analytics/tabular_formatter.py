"""Dynamic Markdown table formatter for structured analytics responses."""

from __future__ import annotations

import re
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional, Sequence, Tuple

def format_money(value):
    """Round display values from their decimal text, avoiding float tie drift."""
    rounded = Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{rounded:,.2f}"


_MARKDOWN_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{3,}")

_IGNORED_VALUE_KEYS = {
    "status",
    "intent",
    "sales_window_days",
    "currency",
    "matching_records",
    "total_products_evaluated",
    "horizon_days",
    "product_count",
    "out_of_stock_count",
    "distinct_products",
    "distinct_in_stock_products",
    "total_stock",
    "expired_units",
    "expired_purchase_value",
    "return_field",
    "valuation_basis",
    "aggregation",
    "execution",
    "sources",
    "error",
    "clarification_context_question",
    "metric",
    "value",
    "cash",
    "non_cash",
    "engine",
    "sql",
    "row_count",
    "reason",
    "required",
    "missing_parameter",
    "source_rows",
    "intent_plan",
    "planner",
    "plan",
    "debug",
    "metadata",
    "schema",
    "period",
    "period_start",
    "period_end",
    "tables_used",
    "units",
}

_NON_OK_STATUSES = {
    "unsupported",
    "clarify",
    "clarification",
    "needs_clarification",
    "unavailable",
    "blocked",
    "unsupported_relationship",
    "unsupported_record_type",
    "unsupported_field",
}

_MONEY_HINT_WORDS = (
    "revenue",
    "sales",
    "profit",
    "cost",
    "price",
    "amount",
    "balance",
    "payable",
    "mrp",
    "loss",
    "budget",
    "discount",
    "payment",
    "purchase_total",
    "valuation",
)

_COUNT_HINT_WORDS = (
    "count",
    "units",
    "qty",
    "quantity",
    "stock",
    "batches",
    "products",
    "items",
    "days",
    "horizon",
    "transactions",
    "invoices",
    "orders",
)

_PCT_HINT_WORDS = ("pct", "percent", "percentage", "margin", "rate", "share")

_SINGULAR_MAP = {
    "products": "Product",
    "suppliers": "Supplier",
    "vendors": "Vendor",
    "customers": "Customer",
    "categories": "Category",
    "batches": "Batch",
    "items": "Item",
    "records": "Record",
    "invoices": "Invoice",
    "orders": "Order",
    "stores": "Store",
}

_MAX_TABLE_ROWS = 50


def has_markdown_table(text: str) -> bool:
    """Return True if text already contains a Markdown table block."""
    if not text or "|" not in text:
        return False
    lines = [line for line in text.splitlines() if line.strip()]
    for idx in range(len(lines) - 1):
        if "|" in lines[idx] and _MARKDOWN_TABLE_SEP_RE.match(lines[idx + 1]):
            return True
    return False


def _detect_currency_prefix(answer: str, values: Dict[str, Any]) -> str:
    currency = str(values.get("currency") or "").strip().upper()
    if currency in {"PKR", "RS"}:
        return "Rs. "
    if currency == "USD":
        return "$"
    if currency:
        return f"{currency} "
    if "Rs." in answer or "Rs " in answer:
        return "Rs. "
    if "PKR " in answer:
        return "PKR "
    if "$" in answer:
        return "$"
    return ""


def _is_scalar(val: Any) -> bool:
    return val is None or isinstance(val, (str, int, float, bool))


def _is_numeric(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _format_cell(val: Any, col_hint: str = "", curr_prefix: str = "") -> str:
    if val is None:
        return "—"
    if isinstance(val, bool):
        return "Yes" if val else "No"
    if isinstance(val, (int, float)):
        hint = col_hint.casefold()
        if any(w in hint for w in _PCT_HINT_WORDS):
            return f"{float(val):,.2f}%"
        is_count = any(w in hint for w in _COUNT_HINT_WORDS)
        is_money = (not is_count) and any(w in hint for w in _MONEY_HINT_WORDS)
        if is_money:
            return f"{curr_prefix}{float(val):,.2f}"
        if isinstance(val, int) or float(val).is_integer():
            return f"{int(round(float(val))):,}"
        return f"{float(val):,.2f}"
    return str(val).replace("|", "\\|").replace("\n", " ").strip() or "—"


def _pretty_header(key: str) -> str:
    clean = str(key).strip()
    if clean == "#":
        return "#"
    if clean.casefold().endswith("_pct"):
        base = clean[:-4].replace("_", " ").title()
        return f"{base} (%)"
    return clean.replace("_", " ").title()


def _singularize(key: str) -> str:
    low = key.strip().casefold()
    if low in _SINGULAR_MAP:
        return _SINGULAR_MAP[low]
    if low.endswith("ies") and len(low) > 3:
        return (key[:-3] + "y").replace("_", " ").title()
    if low.endswith("s") and not low.endswith("ss") and len(low) > 1:
        return key[:-1].replace("_", " ").title()
    return key.replace("_", " ").title()


def _extract_intro(answer: str, is_list_of_items: bool = False) -> str:
    """Keep a concise summary/lead-in line without repeating the inline data dump."""
    text = (answer or "").strip()
    if not text:
        return ""
    # Handle "...; recorded purchase value Rs. X. Products: A, B, C."
    if is_list_of_items:
        prod_split = re.split(r"\.\s*(?:Products|Items|Suppliers|Batches)\s*:\s*", text, maxsplit=1, flags=re.IGNORECASE)
        if len(prod_split) == 2:
            return prod_split[0].strip().rstrip(".") + "."
    # Handle "Cash: X; non-cash: Y. By payment method: ..."
    by_split = re.split(r"\.\s+(By\s+[^:]+:)", text, maxsplit=1, flags=re.IGNORECASE)
    if len(by_split) == 3:
        return f"{by_split[0].strip()}. {by_split[1].strip()}"
    # Default: keep everything up to the first colon if followed by inline list/series
    if ":" in text:
        prefix, rest = text.split(":", 1)
        if rest.strip() and (";" in rest or "," in rest or "|" in rest or len(rest.strip()) > 30):
            return prefix.strip() + ":"
    return text


def _build_markdown_table(headers: Sequence[str], rows: Sequence[Sequence[str]], numeric_cols: Sequence[bool]) -> str:
    header_line = "| " + " | ".join(headers) + " |"
    sep_cells = ["---:" if is_num else "---" for is_num in numeric_cols]
    sep_line = "| " + " | ".join(sep_cells) + " |"
    body_lines = ["| " + " | ".join(row) + " |" for row in rows[:_MAX_TABLE_ROWS]]
    table = "\n".join([header_line, sep_line, *body_lines])
    if len(rows) > _MAX_TABLE_ROWS:
        table += f"\n\n*(Showing {_MAX_TABLE_ROWS} of {len(rows)} rows)*"
    return table


def _format_dict_list(records: List[Dict[str, Any]], curr_prefix: str) -> Optional[str]:
    dict_rows = [r for r in records if isinstance(r, dict) and r]
    if not dict_rows:
        return None
    cols: List[str] = []
    for row in dict_rows:
        for k in row.keys():
            ks = str(k)
            if ks not in cols and ks not in {"row_idx", "key"}:
                cols.append(ks)
    if not cols:
        return None
    headers = [_pretty_header(c) for c in cols]
    numeric_cols = [
        all(_is_numeric(r.get(c)) or r.get(c) is None for r in dict_rows)
        and any(_is_numeric(r.get(c)) for r in dict_rows)
        for c in cols
    ]
    formatted_rows = [
        [_format_cell(r.get(c), col_hint=c, curr_prefix=curr_prefix) for c in cols]
        for r in dict_rows
    ]
    return _build_markdown_table(headers, formatted_rows, numeric_cols)


def _infer_dict_headers(dict_key: str) -> Tuple[str, str]:
    low = dict_key.casefold()
    if "_by_" in low:
        metric_part, dim_part = dict_key.split("_by_", 1)
        return _pretty_header(dim_part), _pretty_header(metric_part)
    if "_with_" in low:
        dim_part, metric_part = dict_key.split("_with_", 1)
        return _singularize(dim_part), _pretty_header(metric_part)
    if low == "daily_sales" or "daily" in low:
        return "Date", "Sales"
    return "Item", _pretty_header(dict_key)


def _format_scalar_dict(dict_key: str, mapping: Dict[Any, Any], curr_prefix: str) -> Optional[str]:
    if not mapping:
        return None
    if not all(_is_scalar(v) for v in mapping.values()):
        return None
    is_grouped_key = ("_by_" in dict_key.casefold()) or ("daily" in dict_key.casefold())
    if len(mapping) < 2 and not is_grouped_key:
        return None
    dim_header, metric_header = _infer_dict_headers(dict_key)
    dim_is_num = all(_is_numeric(k) for k in mapping.keys())
    val_is_num = all(_is_numeric(v) or v is None for v in mapping.values()) and any(
        _is_numeric(v) for v in mapping.values()
    )
    rows = [
        [
            _format_cell(k, col_hint=dim_header, curr_prefix=""),
            _format_cell(v, col_hint=dict_key, curr_prefix=curr_prefix),
        ]
        for k, v in mapping.items()
    ]
    return _build_markdown_table([dim_header, metric_header], rows, [dim_is_num, val_is_num])


def _format_scalar_list(list_key: str, items: List[Any], question: str) -> Optional[str]:
    scalar_items = [x for x in items if _is_scalar(x) and x is not None and str(x).strip()]
    if not scalar_items:
        return None
    asks_list = bool(re.search(r"\b(which|what|list|show|display|name|all)\b", question or "", re.IGNORECASE))
    if len(scalar_items) < 2 and not asks_list:
        return None
    col_header = _singularize(list_key)
    rows = [[str(idx), _format_cell(item)] for idx, item in enumerate(scalar_items, start=1)]
    return _build_markdown_table(["#", col_header], rows, [True, False])


def ensure_tabular_markdown(
    answer: str,
    values: Optional[Dict[str, Any]] = None,
    question: str = "",
) -> str:
    """Dynamically format structured analytics payloads as Markdown tables when appropriate."""
    if not answer or has_markdown_table(answer):
        return answer
    if not isinstance(values, dict) or not values:
        return answer
    # Recorded executions already render their results. The outer payload
    # carries planner diagnostics, which are not customer-facing data rows.
    if isinstance(values.get("execution"), dict) and isinstance(values.get("execution_plan"), dict):
        return answer
    status = str(values.get("status") or "").strip().casefold()
    if status in _NON_OK_STATUSES:
        return answer

    curr_prefix = _detect_currency_prefix(answer, values)
    candidates = [(k, v) for k, v in values.items() if k not in _IGNORED_VALUE_KEYS]

    # 1. List of record dicts
    for key, val in candidates:
        if isinstance(val, list) and val and all(isinstance(x, dict) for x in val):
            table = _format_dict_list(val, curr_prefix)
            if table:
                intro = _extract_intro(answer)
                return f"{intro}\n\n{table}" if intro else table

    # 2. Dict of label -> scalar metric
    for key, val in candidates:
        if isinstance(val, dict) and val:
            table = _format_scalar_dict(key, val, curr_prefix)
            if table:
                intro = _extract_intro(answer)
                return f"{intro}\n\n{table}" if intro else table

    # 3. List of scalar items (e.g., out_of_stock products, expiring products)
    for key, val in candidates:
        if isinstance(val, list) and val and all(_is_scalar(x) for x in val):
            table = _format_scalar_list(key, val, question)
            if table:
                intro = _extract_intro(answer, is_list_of_items=True)
                return f"{intro}\n\n{table}" if intro else table

    return answer
