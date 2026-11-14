"""Conservative experimental repair for explicit compact-plan slots.

This is an offline diagnostic, not a production route. It repairs only slots
that can be read directly from an explicit question cue and resolved against
the selected calculation plus the row's supplied schema.
"""
from __future__ import annotations

import re
from typing import Any

from compact_planner import CALCS


def _has(text: str, terms: tuple[str, ...]) -> bool:
    return any(term in text for term in terms)


def _requested_group(text: str, schema: dict[str, list[str]], calculation: str) -> list[dict[str, str]] | None:
    group_cues = (
        " wise", "-wise", " per ", " har ", "by category", "group by", "grouped by",
        "ke hisaab se", "ke mutabiq", "kay mutabiq", "category-wise", "product-wise",
        "supplier-wise", "vendor-wise", "customer-wise", "medicine-wise",
    )
    # Most questions containing a named entity ask for its best/most result;
    # that implies ranking at that entity's grain.
    customer_rank = _has(text, ("kis customer", "which customer", "customer ka sab se", "customer with the highest"))
    supplier_rank = _has(text, ("kis supplier", "kis vendor", "which supplier", "which vendor", "vendor ka sab se", "supplier ka sab se"))
    rank_requested = _has(text, ("top ", "sab se zyada", "sab se kam", "highest", "lowest", "most ", "least "))
    product_rank = rank_requested and _has(text, ("product", "medicine", "dawa"))
    if not _has(text, group_cues) and not (rank_requested and (customer_rank or supplier_rank or product_rank)):
        return None

    by_alias = schema
    def find_field(field: str, aliases: tuple[str, ...] = ()) -> tuple[str, str] | None:
        for table, fields in by_alias.items():
            if table in aliases and field in fields:
                return table, field
        for table, fields in by_alias.items():
            if field in fields:
                return table, field
        return None

    groups: list[tuple[str, str]] = []
    category = _has(text, ("category", "categories", "category wise", "category-wise", "har category"))
    supplier = _has(text, ("supplier", "vendor"))
    customer = _has(text, ("customer", "client"))
    batch = _has(text, ("batch", "batches", "lot", "lots"))
    product = product_rank or _has(text, (
        "product-wise", "product wise", "medicine-wise", "medicine wise", "per product",
        "per medicine", "har product", "har dawa", "product ke hisaab", "medicine ke hisaab",
    ))

    if category:
        # Sales detail keeps category as text; inventory categories are a
        # separate lookup and stock quantities must preserve their unit.
        category_field = find_field("CATEGORY", ("sales.tbl_22",)) or find_field("NAME", ("inventory.tbl_2",))
        if category_field:
            groups.append(category_field)
        if calculation.startswith("inventory."):
            unit_field = find_field("UNIT_NAME", ("inventory.tbl_3",))
            if unit_field:
                groups.append(unit_field)
    elif supplier:
        field = find_field("NAME", ("inventory.tbl_4",))
        if field:
            groups.append(field)
    elif customer:
        field = find_field("NAME", ("inventory.tbl_7",))
        if field:
            groups.append(field)
    elif batch:
        product_field = find_field("NAME", ("inventory.tbl_3",))
        batch_field = find_field("BATCH_NUMBER", ("inventory.tbl_10",))
        if product_field:
            groups.append(product_field)
        if batch_field:
            groups.append(batch_field)
    elif product:
        product_field = find_field("PRODUCT_NAME", ("sales.tbl_22",)) or find_field("NAME", ("inventory.tbl_3",))
        if product_field:
            groups.append(product_field)
        calc = CALCS.get(calculation, {})
        if calc.get("field") == "QUANTITY" or (calc.get("op") == "sum_product" and "QUANTITY" in calc.get("fields", [])):
            unit_field = find_field("UNIT_NAME", ("sales.tbl_22", "inventory.tbl_3"))
            if unit_field and unit_field not in groups:
                groups.append(unit_field)
    return [{"table": table, "field": field} for table, field in groups] or None


def _sort_field(calculation: str) -> str | None:
    calc = CALCS.get(calculation, {})
    if calc.get("op") == "inventory_value":
        return "inventory_value"
    if calc.get("op") in {"compare_sum_across_periods"}:
        return calc.get("field")
    if calc.get("op") in {"count_distinct", "count_distinct_where_field_lt_field", "count_distinct_where_field_lte_field"}:
        return "ID"
    for key in ("field",):
        if calc.get(key):
            return calc[key]
    fields = calc.get("fields") or []
    return fields[0] if fields else None


def repair_explicit_slots(question: str, compact: dict[str, Any], schema: dict[str, list[str]]) -> dict[str, Any]:
    """Copy and repair clear date, grouping, ranking, and limit cues only."""
    result = {**compact}
    result["group_by"] = list(compact.get("group_by") or [])
    result["filters"] = list(compact.get("filters") or [])
    if result.get("status") != "ready" or result.get("calculation") not in CALCS:
        return result
    text = f" {question.casefold()} "

    # Explicit calendar phrases, checked before rolling-day expressions.
    period_rules = (
        ("next_calendar_month", ("next calendar month", "aglay calendar month", "agley calendar month", "agla calendar month")),
        ("previous_calendar_month", ("previous calendar month", "pichlay calendar month", "pichle calendar month")),
        ("current_month", ("this month", "current month", "is mahine", "iss mahine", "is month")),
        ("previous_calendar_month", ("last month", "previous month", "pichlay mahine", "pichle mahine", "guzishta mahine")),
        ("today", ("today", "aaj")),
        ("yesterday", ("yesterday", "kal guzishta", "guzishta kal", "pichlay din")),
        ("current_calendar_week", ("this week", "current week", "is haftay", "iss haftay")),
        ("previous_calendar_week", ("last week", "previous week", "pichlay haftay", "guzishta haftay")),
    )
    for period, cues in period_rules:
        if _has(text, cues):
            result["period"] = period
            result["days"] = None
            break
    else:
        rolling = re.search(r"\b(aglay|agley|agla|next|pichlay|pichle|last|past|previous)\s+(\d+)\s+(din|days?|roz|rooz)\b", text)
        if rolling:
            result["period"] = "next_n_days" if rolling.group(1) in {"aglay", "agley", "agla", "next"} else "last_n_days"
            result["days"] = int(rolling.group(2))

    inferred_groups = _requested_group(text, schema, result["calculation"])
    if inferred_groups:
        result["group_by"] = inferred_groups

    top = re.search(r"\btop\s*(\d{1,2})\b", text)
    if top:
        result["limit"] = max(1, min(100, int(top.group(1))))
    elif _has(text, ("sab se zyada", "sab se kam", "highest", "lowest", "most ", "least ")) and ("kis " in text or "which " in text or _has(text, ("top product", "top medicine"))):
        result["limit"] = 1

    descending = _has(text, ("sab se zyada", "highest", "most ", "top "))
    ascending = _has(text, ("sab se kam", "lowest", "least "))
    if (top or descending or ascending) and _sort_field(result["calculation"]):
        result["sort"] = {"field": _sort_field(result["calculation"]), "direction": "asc" if ascending and not descending else "desc"}
    return result
