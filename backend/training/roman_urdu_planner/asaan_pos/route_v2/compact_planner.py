"""Compact Asaan POS planner target and deterministic plan expansion.

The model predicts only wording-dependent choices. Fixed intent, source tables,
measure, and date columns are filled from the reviewed calculation catalog.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).parent
CATALOG = json.loads((ROOT / "calculation_catalog.json").read_text(encoding="utf-8"))
SCHEMA = json.loads((ROOT / "schema.json").read_text(encoding="utf-8"))
CALCS = {item["id"]: item for item in CATALOG["calculations"]}
VALID_PERIODS = {
    "today", "yesterday", "current_calendar_week", "previous_calendar_week",
    "current_month", "previous_calendar_month", "next_calendar_month",
    "last_n_days", "next_n_days", "all_available", "unspecified",
}
COMPACT_KEYS = {
    "status", "reason", "calculation", "period", "days", "comparison_period",
    "group_by", "filters", "sort", "limit",
}
COMPACT_JSON_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": sorted(COMPACT_KEYS),
    "properties": {
        "status": {"type": "string", "enum": ["ready", "clarification", "unsupported"]},
        "reason": {"type": "string"},
        "calculation": {"type": ["string", "null"], "enum": sorted(CALCS) + [None]},
        "period": {"type": "string", "enum": sorted(VALID_PERIODS)},
        "days": {"type": ["integer", "null"], "minimum": 1},
        "comparison_period": {"type": ["string", "null"], "enum": sorted(VALID_PERIODS) + [None]},
        "group_by": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["table", "field"],
            "properties": {"table": {"type": "string"}, "field": {"type": "string"}},
        }},
        "filters": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["table", "field", "op", "value"],
            "properties": {
                "table": {"type": "string"}, "field": {"type": "string"},
                "op": {"type": "string", "enum": ["eq", "ne", "lt", "lte", "gt", "gte", "contains"]},
                "value": {"type": ["string", "number", "boolean", "object"]},
            },
        }},
        "sort": {"anyOf": [
            {"type": "null"},
            {"type": "object", "additionalProperties": False, "required": ["field", "direction"],
             "properties": {"field": {"type": "string"}, "direction": {"type": "string", "enum": ["asc", "desc"]}}},
        ]},
        "limit": {"type": ["integer", "null"], "minimum": 1, "maximum": 100},
    },
}

_prompt_calculations = []
for item in CATALOG["calculations"]:
    short = {key: item[key] for key in (
        "id", "intent", "source_tables", "op", "field", "fields", "left", "right",
        "condition", "group_by_field", "numerator", "denominator", "formula",
        "date_field", "time_field", "price_field", "state",
    ) if key in item}
    _prompt_calculations.append(short)

SYSTEM = """You are an Asaan POS Roman Urdu analytics planner. Return one compact JSON plan only. Never write SQL or answer with a calculated value.

Decision rules:
1. Choose the catalog calculation that directly answers the question.
2. If that calculation is marked ready in the catalog and its stated requirements are met, use status=ready. Unrelated unknown fields or caveats are not reasons to refuse.
3. Use clarification only when a missing choice materially changes the requested result. Use unsupported only for operations marked unsupported in the catalog. Do not invent reasons.
4. For ready plans, calculation must be the exact catalog ID. Extract only explicit time periods, groupings, filters, sort direction, limit, and comparison period. Leave unspecified values empty/null.

Important Asaan rules:
- sales.invoice_total sums invoice-header GRAND_TOTAL; sales.line_subtotal sums line SUB_TOTAL. Never substitute one for the other. Use recorded values; do not invent STATUS or RETURNED filters.
- sales.units_recorded is quantity, not revenue. Never add unlike units across products; ambiguous cross-product totals need clarification.
- Gross profit/margin require their own catalog entries and policy; plain profit is ambiguous. Prescription revenue and split-tender amounts are unsupported.
- Inventory quantity is batch QUANTITY. Keep product units distinct. Reorder compares QUANTITY to REORDER_LEVEL on the same batch; below is strict, at-or-below includes equality.
- Expiry uses calendar-month wording as next_calendar_month and explicit rolling days as next_n_days. Expired means before today.
- Generic purchase wording may need date/status clarification; do not infer completed/sent from coded STATUS. Explicit all-status totals use the catalog rule. Received prices use DELIVERY_DATE and positive received quantity.
- The date field is fixed by the selected calculation and will be filled by code. Do not output table names, measure fields, intent, or source_tables.

JSON keys, always exactly these: status, reason, calculation, period, days, comparison_period, group_by, filters, sort, limit.
- status is ready, clarification, or unsupported.
- Non-ready: calculation=null, period=unspecified, days=null, comparison_period=null, group_by=[], filters=[], sort=null, limit=null; provide a short stable reason code.
- Ready: reason=""; calculation is a catalog ID; period is one of the allowed values; days is positive only for last_n_days/next_n_days; comparison_period is null unless comparing two periods.
- group_by is an array of {"table":"exact table","field":"exact column"}. filters is an array of {"table":"...","field":"...","op":"eq|ne|lt|lte|gt|gte|contains","value":...}. For a named entity use {"from_question":"product|supplier|customer"} as the value.
- sort is null or {"field":"exact field","direction":"asc|desc"}; limit is null or an integer from 1 to 100.

Allowed calculations (compact catalog):
""" + json.dumps(_prompt_calculations, ensure_ascii=False, separators=(",", ":"))


def make_user_message(row: dict[str, Any]) -> str:
    return json.dumps({
        "question": row["question"],
        "schema_id": row["schema_id"],
        "schema": row["schema"],
    }, ensure_ascii=False, separators=(",", ":"))


def compact_from_full(plan: dict[str, Any]) -> dict[str, Any]:
    """Remove plan fields that the catalog can supply deterministically."""
    comparison = plan.get("comparison")
    return {
        "status": plan["status"],
        "reason": plan["reason"],
        "calculation": plan["calculation"],
        "period": plan["time"]["period"],
        "days": plan["time"]["days"],
        "comparison_period": comparison["period"] if comparison else None,
        "group_by": plan["group_by"],
        "filters": plan["filters"],
        "sort": plan["sort"],
        "limit": plan["limit"],
    }


def _date_column(calc: dict[str, Any]) -> str | None:
    raw = calc.get("date_field") or calc.get("time_field")
    if not raw:
        return None
    qualified = re.search(r"((?:sales|inventory)\.tbl_\d+\.[A-Z_]+)", raw)
    if qualified:
        return qualified.group(1)
    column = raw.split()[0]
    available: dict[str, set[str]] = {}
    for db in SCHEMA["databases"]:
        for table in db["tables"]:
            available[f"{db['alias']}.{table['name']}"] = {c["name"] for c in table.get("columns", [])}
    candidates = [table for table in calc.get("source_tables", []) if column in available.get(table, set())]
    if len(candidates) == 1:
        return f"{candidates[0]}.{column}"
    if candidates:
        # Catalog table order is deliberate for calculations whose date lives on
        # the header rather than the detail row.
        return f"{candidates[0]}.{column}"
    raise ValueError(f"Cannot resolve catalog date column {raw!r} for {calc['id']}")


def _measure(calc: dict[str, Any]) -> dict[str, Any]:
    op = calc["op"]
    # The comparison calculation's catalog operation includes comparison
    # behavior; its ordinary measure is still a sum for each date period.
    result: dict[str, Any] = {"op": "sum" if op == "compare_sum_across_periods" else op}
    if op == "compare_sum_across_periods":
        result["field"] = calc["field"]
        return result
    for key in ("field", "fields", "left", "right", "condition", "price_field", "numerator", "denominator"):
        if key in calc:
            result[key] = calc[key]
    return result


def expand_compact(compact: dict[str, Any]) -> dict[str, Any]:
    """Expand a compact model output into the application's full plan contract."""
    if not isinstance(compact, dict) or set(compact) != COMPACT_KEYS:
        raise ValueError(f"Compact plan must have exactly these keys: {sorted(COMPACT_KEYS)}")
    status = compact["status"]
    if status not in {"ready", "clarification", "unsupported"}:
        raise ValueError(f"Invalid status: {status!r}")
    if status != "ready":
        if not isinstance(compact["reason"], str) or not compact["reason"]:
            raise ValueError("A non-ready plan needs a reason code")
        if compact["calculation"] is not None or compact["period"] != "unspecified" or compact["days"] is not None or compact["comparison_period"] is not None or compact["group_by"] or compact["filters"] or compact["sort"] is not None or compact["limit"] is not None:
            raise ValueError("Non-ready plans must not contain executable slots")
        return {
            "status": status, "reason": compact["reason"], "intent": None,
            "calculation": None, "source_tables": [], "measure": None,
            "time": {"period": "unspecified", "field": None, "days": None},
            "comparison": None, "group_by": [], "filters": [], "sort": None, "limit": None,
        }

    calc = CALCS.get(compact["calculation"])
    if calc is None:
        raise ValueError(f"Unknown calculation: {compact['calculation']!r}")
    if not str(calc.get("state", "")).startswith("ready"):
        raise ValueError(f"Calculation is not ready for deterministic execution: {calc['id']}")
    period, days = compact["period"], compact["days"]
    if period not in VALID_PERIODS:
        raise ValueError(f"Invalid period: {period!r}")
    if period in {"last_n_days", "next_n_days"}:
        if not isinstance(days, int) or days < 1:
            raise ValueError("Rolling periods require a positive integer day count")
    elif days is not None:
        raise ValueError("days must be null unless period is rolling")
    date_field = _date_column(calc)
    time_field = date_field if period != "unspecified" else None
    comparison_period = compact["comparison_period"]
    comparison = None
    if comparison_period is not None:
        if calc["id"] != "sales.compare_periods" or comparison_period not in VALID_PERIODS or comparison_period == "unspecified":
            raise ValueError("Comparison period is invalid for this calculation")
        comparison = {
            "period": comparison_period,
            "field": date_field,
            "calculation": "absolute_and_percent_change",
        }
    if not isinstance(compact["reason"], str) or compact["reason"]:
        raise ValueError("Ready plans must have an empty reason")
    return {
        "status": "ready",
        "reason": "",
        "intent": calc["intent"],
        "calculation": calc["id"],
        "source_tables": list(calc["source_tables"]),
        "measure": _measure(calc),
        "time": {"period": period, "field": time_field, "days": days},
        "comparison": comparison,
        "group_by": compact["group_by"],
        "filters": compact["filters"],
        "sort": compact["sort"],
        "limit": compact["limit"],
    }


def valid_compact(compact: Any) -> bool:
    if not isinstance(compact, dict) or set(compact) != COMPACT_KEYS:
        return False
    if compact["status"] not in {"ready", "clarification", "unsupported"} or not isinstance(compact["reason"], str):
        return False
    if not isinstance(compact["group_by"], list) or not isinstance(compact["filters"], list):
        return False
    if compact["status"] != "ready":
        try:
            expand_compact(compact)
            return True
        except (TypeError, ValueError, KeyError):
            return False
    if compact["calculation"] not in CALCS or compact["period"] not in VALID_PERIODS:
        return False
    try:
        full = expand_compact(compact)
    except (TypeError, ValueError, KeyError):
        return False
    return all(isinstance(g, dict) and set(g) == {"table", "field"} and all(isinstance(v, str) for v in g.values()) for g in full["group_by"]) and all(isinstance(f, dict) for f in full["filters"])
