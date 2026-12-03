"""Deterministic calculator primitives for approved Asaan POS plan IDs.

Input tables are already read by trusted application code as sequences of row
mappings. This module never accepts or generates SQL. Dates are interpreted in
the caller's local business timezone and `today` must be supplied explicitly.
"""
from __future__ import annotations

from calendar import monthrange
from datetime import date, datetime, timedelta
import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

Row = Mapping[str, Any]
Tables = Mapping[str, Sequence[Row]]


class CalculationDataError(ValueError):
    """Raised when source data cannot support a truthful result."""


def _date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def date_bounds(period: str, today: date, days: int | None = None) -> tuple[date, date] | None:
    """Inclusive date bounds. `next_n_days=30` includes today plus 30 days."""
    if period == "today":
        return today, today
    if period == "yesterday":
        d = today - timedelta(days=1)
        return d, d
    if period == "current_month":
        return today.replace(day=1), today
    if period == "current_calendar_week":
        start = today - timedelta(days=today.weekday())
        return start, today
    if period == "previous_calendar_week":
        end = today - timedelta(days=today.weekday() + 1)
        return end - timedelta(days=6), end
    if period == "previous_calendar_month":
        end = today.replace(day=1) - timedelta(days=1)
        return end.replace(day=1), end
    if period == "next_calendar_month":
        first = (today.replace(day=28) + timedelta(days=4)).replace(day=1)
        return first, first.replace(day=monthrange(first.year, first.month)[1])
    if period in {"last_n_days", "next_n_days"}:
        if not isinstance(days, int) or days < 1:
            raise CalculationDataError(f"{period} requires a positive integer days value")
        delta = timedelta(days=days)
        return (today - timedelta(days=days - 1), today) if period == "last_n_days" else (today, today + delta)
    if period in {"all_available", "unspecified"}:
        return None
    raise CalculationDataError(f"Unsupported date period: {period}")


def _within(row: Row, field: str, bounds: tuple[date, date] | None) -> bool:
    if bounds is None:
        return True
    d = _date(row.get(field))
    return d is not None and bounds[0] <= d <= bounds[1]


def _rows(tables: Tables, name: str) -> Sequence[Row]:
    if name not in tables:
        raise CalculationDataError(f"Required table is missing: {name}")
    return tables[name]


def _numeric(value: Any, *, field: str) -> float:
    if value is None or isinstance(value, bool):
        raise CalculationDataError(f"Missing/non-numeric value in {field}")
    try:
        result = float(value)
        if not math.isfinite(result):
            raise CalculationDataError(f"Non-finite value in {field}")
        return result
    except (TypeError, ValueError) as exc:
        raise CalculationDataError(f"Non-numeric value in {field}") from exc


def batch_reorder(tables: Tables, *, at_or_below: bool = False) -> list[dict[str, Any]]:
    """Return batches compared to their own stored threshold (strict `<` default)."""
    products = {r["ID"]: r for r in _rows(tables, "inventory.tbl_3")}
    result = []
    for batch in _rows(tables, "inventory.tbl_10"):
        qty, level = _numeric(batch.get("QUANTITY"), field="QUANTITY"), _numeric(batch.get("REORDER_LEVEL"), field="REORDER_LEVEL")
        if (qty <= level if at_or_below else qty < level):
            product = products.get(batch.get("PRODUCT_ID"), {})
            result.append({"batch_id": batch.get("ID"), "product_id": batch.get("PRODUCT_ID"), "product_name": product.get("NAME"), "batch_number": batch.get("BATCH_NUMBER"), "quantity": qty, "reorder_level": level, "unit": product.get("UNIT_NAME")})
    return result


def zero_stock_products(tables: Tables) -> list[dict[str, Any]]:
    """Aggregate batches per non-service product; absent batches are data errors."""
    batches_by_product: dict[Any, list[Row]] = {}
    for b in _rows(tables, "inventory.tbl_10"):
        batches_by_product.setdefault(b.get("PRODUCT_ID"), []).append(b)
    result = []
    for p in _rows(tables, "inventory.tbl_3"):
        if bool(p.get("SERVICE_ITEM", 0)):
            continue
        batches = batches_by_product.get(p.get("ID"))
        if not batches:
            raise CalculationDataError(f"Product {p.get('ID')} has no batch rows; zero-stock policy cannot be inferred")
        total = sum(_numeric(b.get("QUANTITY"), field="QUANTITY") for b in batches)
        if total == 0:
            result.append({"product_id": p.get("ID"), "product_name": p.get("NAME"), "quantity": total, "unit": p.get("UNIT_NAME")})
    return result


def expiring_batches(tables: Tables, *, today: date, period: str, days: int | None = None, expired: bool = False, positive_only: bool = False) -> list[dict[str, Any]]:
    products = {r["ID"]: r for r in _rows(tables, "inventory.tbl_3")}
    bounds = date_bounds(period, today, days)
    result = []
    for b in _rows(tables, "inventory.tbl_10"):
        expiry = _date(b.get("EXPIRY_DATE"))
        if expiry is None or (expiry >= today if expired else not _within(b, "EXPIRY_DATE", bounds)):
            continue
        qty = _numeric(b.get("QUANTITY"), field="QUANTITY")
        if positive_only and qty <= 0:
            continue
        p = products.get(b.get("PRODUCT_ID"), {})
        result.append({"batch_id": b.get("ID"), "product_id": b.get("PRODUCT_ID"), "product_name": p.get("NAME"), "batch_number": b.get("BATCH_NUMBER"), "quantity": qty, "unit": p.get("UNIT_NAME"), "expiry_date": expiry.isoformat()})
    return result


def latest_purchase_prices(tables: Tables, *, date_field: str = "SENT_DATE", product_id: Any | None = None, bounds: tuple[date,date] | None = None) -> list[dict[str, Any]]:
    """Return latest price per product; ties at the latest date are preserved."""
    headers = {r["ID"]: r for r in _rows(tables, "inventory.tbl_14")}
    products = {r["ID"]: r for r in _rows(tables, "inventory.tbl_3")}
    latest: dict[Any, date] = {}
    candidates: list[tuple[Row, Row, date, Row]] = []
    for line in _rows(tables, "inventory.tbl_15"):
        p_id = line.get("PRODUCT_ID")
        if product_id is not None and p_id != product_id:
            continue
        if date_field == "DELIVERY_DATE" and _numeric(line.get("RECEIVED_QUANTITY", 0), field="RECEIVED_QUANTITY") <= 0:
            continue
        header = headers.get(line.get("PORDER_ID"))
        d = _date(header.get(date_field)) if header else None
        if d is None or (bounds is not None and not bounds[0] <= d <= bounds[1]):
            continue
        product = products.get(p_id, {})
        candidates.append((line, header, d, product))
        if p_id not in latest or d > latest[p_id]:
            latest[p_id] = d
    return [{"product_id": line.get("PRODUCT_ID"), "product_name": product.get("NAME"), "unit_price": _numeric(line.get("UNIT_PRICE"), field="UNIT_PRICE"), "date": d.isoformat(), "date_field": date_field, "purchase_order_id": header.get("ID")} for line, header, d, product in candidates if d == latest.get(line.get("PRODUCT_ID"))]


def inventory_value(tables: Tables, *, price_field: str, expiry_bounds: tuple[date, date] | None = None, positive_only: bool = False, group_by: Sequence[Mapping[str, str]] | None = None, limit: int | None = None, sort_direction: str = "desc") -> dict[str, Any]:
    """Value main units and sub-items using configured ITEMS_PER_UNIT."""
    if price_field not in {"PURCHASE_PRICE", "SALE_PRICE"}:
        raise CalculationDataError("price_field must be PURCHASE_PRICE or SALE_PRICE")
    products = {r["ID"]: r for r in _rows(tables, "inventory.tbl_3")}
    total = 0.0
    details = []
    for b in _rows(tables, "inventory.tbl_10"):
        if expiry_bounds is not None and not _within(b, "EXPIRY_DATE", expiry_bounds):
            continue
        p = products.get(b.get("PRODUCT_ID"))
        if p is None:
            raise CalculationDataError(f"Batch {b.get('ID')} has no product master")
        if bool(p.get("SERVICE_ITEM", 0)):
            continue
        factor = _numeric(p.get("ITEMS_PER_UNIT"), field="ITEMS_PER_UNIT")
        if factor <= 0:
            raise CalculationDataError(f"Product {p.get('ID')} has invalid ITEMS_PER_UNIT")
        qty = _numeric(b.get("QUANTITY"), field="QUANTITY")
        if positive_only and qty <= 0:
            continue
        sub = _numeric(b.get("SUB_ITEMS", 0), field="SUB_ITEMS")
        price = _numeric(b.get(price_field), field=price_field)
        value = qty * price + sub * (price / factor)
        total += value
        details.append({"product_id": p.get("ID"), "product_name": p.get("NAME"), "value": value, "main_quantity": qty, "main_unit": p.get("UNIT_NAME"), "sub_quantity": sub, "sub_unit": p.get("SUB_UNIT_NAME")})
    if group_by and any(g.get("field") == "NAME" and g.get("table") == "inventory.tbl_3" for g in group_by):
        grouped: dict[tuple[Any, Any], dict[str, Any]] = {}
        for d in details:
            key = (d["product_id"], d["product_name"])
            item = grouped.setdefault(key, {"product_id": d["product_id"], "product_name": d["product_name"], "value": 0.0, "unit": d["main_unit"]})
            item["value"] += d["value"]
        details = list(grouped.values())
    if group_by and not all(g.get("field") == "NAME" and g.get("table") == "inventory.tbl_3" for g in group_by):
        source=[{"PRODUCT_ID":d["product_id"],"value":d["value"]} for d in details]
        details=_grouped_sum(_enrich_for_groups(source,tables,group_by),value="value",group_fields=_source_groups(group_by))
    details.sort(key=lambda d: d["value"], reverse=sort_direction == "desc")
    if limit:
        details = details[:limit]
    return {"total": total, "basis": price_field, "details": details}


def _group_value(row: Row, table: str, field: str) -> Any:
    value = row.get(field)
    if (table, field) in {("sales.tbl_21", "TIME_STAMP"), ("inventory.tbl_17", "DATED"), ("inventory.tbl_14", "SENT_DATE"), ("inventory.tbl_14", "DELIVERY_DATE")}:
        parsed = _date(value)
        if parsed is None:
            raise CalculationDataError("Cannot group records by an invalid business-local date")
        return parsed.isoformat()
    return value


def _grouped_sum(rows: Sequence[Row], *, value: str, group_fields: Sequence[tuple[str, str]] = (), aliases: Mapping[tuple[str, str], Mapping[Any, Any]] | None = None) -> list[dict[str, Any]]:
    aliases = aliases or {}
    buckets: dict[tuple[Any, ...], float] = {}
    for row in rows:
        key = tuple(aliases.get((table, field), {}).get(_group_value(row, table, field), _group_value(row, table, field)) for table, field in group_fields)
        buckets[key] = buckets.get(key, 0.0) + _numeric(row.get(value), field=value)
    result = []
    for key, amount in buckets.items():
        item = {field: part for (_, field), part in zip(group_fields, key)}
        item["value"] = amount
        result.append(item)
    return result


def _source_groups(group_by: Sequence[Mapping[str, str]] | None) -> list[tuple[str, str]]:
    return [(g["table"], g["field"]) for g in (group_by or ())]


def _sort_limit(rows: list[dict[str, Any]], *, sort_field: str | None, direction: str = "desc", limit: int | None = None) -> list[dict[str, Any]]:
    if sort_field:
        if rows and "count" in rows[0] and sort_field == "ID":sort_field="count"
        key = sort_field if sort_field in (rows[0] if rows else {}) else {
            "QUANTITY": "value" if rows and "value" in rows[0] else "quantity", "SUB_TOTAL": "value", "TOTAL": "value",
            "AMOUNT": "value", "BALANCE": "value", "gross_profit": "value",
            "EXPIRY_DATE": "expiry_date", "UNIT_PRICE": "unit_price",
        }.get(sort_field, sort_field)
        rows.sort(key=lambda r: (r.get(key) is None, r.get(key)), reverse=direction == "desc")
    return rows[:limit] if limit else rows


def _filtered_headers(tables: Tables, *, today: date, period: str, days: int | None) -> list[Row]:
    bounds = date_bounds(period, today, days)
    return [r for r in _rows(tables, "sales.tbl_21") if _within(r, "TIME_STAMP", bounds)]


def _sales_lines(tables: Tables, *, today: date, period: str, days: int | None) -> tuple[list[Row], dict[Any, Row]]:
    headers = {r["ID"]: r for r in _filtered_headers(tables, today=today, period=period, days=days)}
    lines = [r for r in _rows(tables, "sales.tbl_22") if r.get("TRANSACTION_ID") in headers]
    return lines, headers


def _aggregate_metric(rows: Sequence[Row], *, calculation_id: str, group_by: Sequence[Mapping[str, str]] | None = None, aliases: Mapping[tuple[str, str], Mapping[Any, Any]] | None = None) -> Any:
    groups = _source_groups(group_by)
    value_field = {
        "sales.line_subtotal": "SUB_TOTAL",
        "sales.units_recorded": "QUANTITY",
        "expenses.total": "AMOUNT",
        "sales.header_total": "GRAND_TOTAL",
        "purchase_total": "TOTAL",
    }.get(calculation_id)
    if calculation_id == "sales.recorded_gross_profit":
        def metric(r: Row) -> float:
            return _numeric(r.get("SUB_TOTAL"), field="SUB_TOTAL") - _numeric(r.get("PURCHASE_SUB_TOTAL"), field="PURCHASE_SUB_TOTAL")
    elif calculation_id == "sales.recorded_gross_margin":
        revenue = sum(_numeric(r.get("SUB_TOTAL"), field="SUB_TOTAL") for r in rows)
        cost = sum(_numeric(r.get("PURCHASE_SUB_TOTAL"), field="PURCHASE_SUB_TOTAL") for r in rows)
        if not groups:
            return None if revenue == 0 else (revenue - cost) / revenue * 100.0
        buckets: dict[tuple[Any, ...], list[float]] = {}
        aliases = aliases or {}
        for row in rows:
            key = tuple(aliases.get((table, field), {}).get(_group_value(row, table, field), _group_value(row, table, field)) for table, field in groups)
            values = buckets.setdefault(key, [0.0, 0.0])
            values[0] += _numeric(row.get("SUB_TOTAL"), field="SUB_TOTAL")
            values[1] += _numeric(row.get("PURCHASE_SUB_TOTAL"), field="PURCHASE_SUB_TOTAL")
        return [{**{field: value for (_, field), value in zip(groups, key)}, "gross_margin_pct": None if vals[0] == 0 else (vals[0] - vals[1]) / vals[0] * 100} for key, vals in buckets.items()]
    else:
        def metric(r: Row) -> float:
            return _numeric(r.get(value_field), field=str(value_field))
    if not groups:
        return sum(metric(r) for r in rows)
    buckets: dict[tuple[Any, ...], float] = {}
    aliases = aliases or {}
    for row in rows:
        key = tuple(aliases.get((table, field), {}).get(_group_value(row, table, field), _group_value(row, table, field)) for table, field in groups)
        buckets[key] = buckets.get(key, 0.0) + metric(row)
    return [{**{field: value for (_, field), value in zip(groups, key)}, "value": value} for key, value in buckets.items()]


def _group_counts(rows: Sequence[Row], group_by: Sequence[Mapping[str, str]]) -> list[dict[str, Any]]:
    groups = _source_groups(group_by)
    buckets: dict[tuple[Any, ...], set[Any]] = {}
    for row in rows:
        values=[]
        for table,field in groups:
            value=_group_value(row,table,field)
            if table=="sales.tbl_21" and field=="TIME_STAMP":
                parsed=_date(value)
                if parsed is None:raise CalculationDataError("Cannot group invoice count by an invalid business-local date")
                value=parsed.isoformat()
            values.append(value)
        key=tuple(values)
        buckets.setdefault(key, set()).add(row.get("ID"))
    return [{**{field: value for (_, field), value in zip(groups, key)}, "count": len(values)} for key, values in buckets.items()]


def _group_aliases(tables: Tables) -> dict[tuple[str, str], Mapping[Any, Any]]:
    links = [
        ("inventory.tbl_3", "NAME", "inventory.tbl_3", "ID", "NAME"),
        ("inventory.tbl_3", "UNIT_NAME", "inventory.tbl_3", "ID", "UNIT_NAME"),
        ("inventory.tbl_2", "NAME", "inventory.tbl_2", "ID", "NAME"),
        ("inventory.tbl_4", "NAME", "inventory.tbl_4", "ID", "NAME"),
        ("inventory.tbl_7", "NAME", "inventory.tbl_7", "ID", "NAME"),
        ("inventory.tbl_16", "NAME", "inventory.tbl_16", "ID", "NAME"),
    ]
    aliases: dict[tuple[str, str], Mapping[Any, Any]] = {}
    for target_table, target_field, source_table, key_field, value_field in links:
        if source_table in tables:
            aliases[(target_table, target_field)] = {r.get(key_field): r.get(value_field) for r in tables[source_table]}
    # Product names/units decorate batch rows through PRODUCT_ID.
    if "inventory.tbl_3" in tables:
        products = {r.get("ID"): r for r in tables["inventory.tbl_3"]}
        aliases[("inventory.tbl_3", "NAME")] = {k: v.get("NAME") for k, v in products.items()}
    return aliases


def _enrich_for_groups(rows: Sequence[Row], tables: Tables, group_by: Sequence[Mapping[str, str]] | None) -> list[dict[str, Any]]:
    groups = _source_groups(group_by)
    products = {r.get("ID"): r for r in tables.get("inventory.tbl_3", ())}
    categories = {r.get("ID"): r.get("NAME") for r in tables.get("inventory.tbl_2", ())}
    vendors = {r.get("ID"): r.get("NAME") for r in tables.get("inventory.tbl_4", ())}
    customers = {r.get("ID"): r.get("NAME") for r in tables.get("inventory.tbl_7", ())}
    expense_categories = {r.get("ID"): r.get("NAME") for r in tables.get("inventory.tbl_16", ())}
    sales_headers = {r.get("ID"): r for r in tables.get("sales.tbl_21", ())}
    out = []
    for source in rows:
        row = dict(source)
        p = products.get(row.get("PRODUCT_ID"), {})
        if ("inventory.tbl_3", "NAME") in groups:
            row["NAME"] = p.get("NAME")
        if ("inventory.tbl_3", "UNIT_NAME") in groups:
            row["UNIT_NAME"] = p.get("UNIT_NAME")
        if ("inventory.tbl_2", "NAME") in groups:
            row["NAME"] = categories.get(p.get("CATEGORY_ID"))
        if ("inventory.tbl_4", "NAME") in groups:
            row["NAME"] = vendors.get(row.get("VENDOR_ID"))
        if ("inventory.tbl_7", "NAME") in groups:
            row["NAME"] = customers.get(row.get("CUSTOMER_ID"))
        if ("inventory.tbl_16", "NAME") in groups:
            row["NAME"] = expense_categories.get(row.get("CATEGORY_ID"))
        if ("sales.tbl_21", "TIME_STAMP") in groups and row.get("TIME_STAMP") is None:
            header = sales_headers.get(row.get("TRANSACTION_ID"), sales_headers.get(row.get("ID"), {}))
            row["TIME_STAMP"] = header.get("TIME_STAMP")
        out.append(row)
    return out


def _batch_count_result(rows: Sequence[Row], tables: Tables, group_by, *, sort_field=None, direction="desc", limit=None):
    ids={r["batch_id"] for r in rows}
    if not group_by:return len(ids)
    source=[r for r in _rows(tables,"inventory.tbl_10") if r.get("ID") in ids]
    return _sort_limit(_group_counts(_enrich_for_groups(source,tables,group_by),group_by),sort_field=sort_field,direction=direction,limit=limit)


def execute(calculation_id: str, tables: Tables, *, today: date, period: str = "all_available", days: int | None = None, positive_only: bool = False, product_id: Any | None = None, group_by: Sequence[Mapping[str, str]] | None = None, comparison_period: str | None = None, comparison_days: int | None = None, sort_field: str | None = None, sort_direction: str = "desc", limit: int | None = None) -> Any:
    """Execute supported draft catalog IDs. Unsupported IDs fail closed."""
    bounds = date_bounds(period, today, days)
    if calculation_id in {"inventory.batch_below_reorder", "inventory.below_reorder_batch_count"}:
        rows = batch_reorder(tables)
        return _batch_count_result(rows,tables,group_by,sort_field=sort_field,direction=sort_direction,limit=limit) if calculation_id.endswith("_count") else _sort_limit(rows, sort_field=sort_field, direction=sort_direction, limit=limit)
    if calculation_id in {"inventory.batch_at_or_below_reorder", "inventory.at_or_below_reorder_batch_count"}:
        rows = batch_reorder(tables, at_or_below=True)
        return _batch_count_result(rows,tables,group_by,sort_field=sort_field,direction=sort_direction,limit=limit) if calculation_id.endswith("_count") else _sort_limit(rows, sort_field=sort_field, direction=sort_direction, limit=limit)
    if calculation_id == "inventory.zero_stock_products":
        return _sort_limit(zero_stock_products(tables),sort_field=sort_field,direction=sort_direction,limit=limit)
    if calculation_id in {"inventory.near_expiry_batches", "inventory.near_expiry_batch_count", "inventory.expired_batches", "inventory.expired_batch_count"}:
        expired = calculation_id in {"inventory.expired_batches", "inventory.expired_batch_count"}
        if calculation_id in {"inventory.near_expiry_batch_count", "inventory.expired_batch_count"} and not group_by:
            bounds = date_bounds(period, today, days)
            count = 0
            for batch in _rows(tables, "inventory.tbl_10"):
                expiry = _date(batch.get("EXPIRY_DATE"))
                matches = expiry is not None and (expiry < today if expired else _within(batch, "EXPIRY_DATE", bounds))
                quantity = _numeric(batch.get("QUANTITY"), field="QUANTITY")
                if matches and (not positive_only or quantity > 0):
                    count += 1
            return count
        rows = expiring_batches(tables, today=today, period=period, days=days, expired=expired, positive_only=positive_only)
        return _batch_count_result(rows,tables,group_by,sort_field=sort_field,direction=sort_direction,limit=limit) if calculation_id.endswith("_count") else _sort_limit(rows, sort_field=sort_field, direction=sort_direction, limit=limit)
    if calculation_id == "inventory.value_at_purchase_cost":
        return inventory_value(tables, price_field="PURCHASE_PRICE", group_by=group_by, limit=limit, sort_direction=sort_direction)
    if calculation_id == "inventory.estimated_sale_value":
        return inventory_value(tables, price_field="SALE_PRICE", group_by=group_by, limit=limit, sort_direction=sort_direction)
    if calculation_id == "inventory.near_expiry_stock_value":
        return inventory_value(tables, price_field="PURCHASE_PRICE", expiry_bounds=date_bounds(period, today, days), positive_only=True, group_by=group_by, limit=limit, sort_direction=sort_direction)
    if calculation_id in {"purchases.last_unit_price", "purchases.last_unit_price_per_product"}:
        return _sort_limit(latest_purchase_prices(tables, product_id=product_id,bounds=bounds),sort_field=sort_field,direction=sort_direction,limit=limit)
    if calculation_id == "purchases.last_received_unit_price":
        return _sort_limit(latest_purchase_prices(tables, date_field="DELIVERY_DATE", product_id=product_id,bounds=bounds),sort_field=sort_field,direction=sort_direction,limit=limit)
    if calculation_id in {"sales.invoice_total", "sales.invoice_count"}:
        headers = _filtered_headers(tables, today=today, period=period, days=days)
        if calculation_id == "sales.invoice_count":
            return len({r["ID"] for r in headers}) if not group_by else _group_counts(headers, group_by)
        result = _aggregate_metric(_enrich_for_groups(headers, tables, group_by), calculation_id="sales.header_total", group_by=group_by)
        return _sort_limit(result, sort_field=sort_field, direction=sort_direction, limit=limit) if isinstance(result, list) else result
    if calculation_id == "sales.compare_periods":
        if comparison_period is None:
            raise CalculationDataError("sales.compare_periods requires an explicit comparison_period")
        current = _numeric(execute("sales.invoice_total", tables, today=today, period=period, days=days), field="current total")
        previous = _numeric(execute("sales.invoice_total", tables, today=today, period=comparison_period, days=comparison_days), field="comparison total")
        return {"current_total": current, "comparison_total": previous, "difference": current - previous, "percent_change": None if previous == 0 else (current - previous) / previous * 100}
    if calculation_id in {"sales.line_subtotal", "sales.units_recorded", "sales.recorded_gross_profit", "sales.recorded_gross_margin"}:
        lines, _ = _sales_lines(tables, today=today, period=period, days=days)
        if calculation_id == "sales.units_recorded" and not group_by:
            units = {r.get("UNIT_NAME") for r in lines if r.get("UNIT_NAME")}
            if len(units) > 1:
                raise CalculationDataError("Cannot total QUANTITY across different UNIT_NAME values")
        result = _aggregate_metric(_enrich_for_groups(lines, tables, group_by), calculation_id=calculation_id, group_by=group_by)
        return _sort_limit(result, sort_field=sort_field, direction=sort_direction, limit=limit) if isinstance(result, list) else result
    if calculation_id == "inventory.on_hand_quantity":
        batches = _rows(tables, "inventory.tbl_10")
        products = {p["ID"]: p for p in _rows(tables, "inventory.tbl_3")}
        stock_rows = []
        for b in batches:
            p = products.get(b.get("PRODUCT_ID"), {})
            if product_id is not None and b.get("PRODUCT_ID") != product_id:
                continue
            stock_rows.append({**b, "NAME": p.get("NAME"), "PRODUCT_NAME": p.get("NAME"), "UNIT_NAME": p.get("UNIT_NAME"), "CATEGORY_ID": p.get("CATEGORY_ID")})
        if not group_by:
            units = {r.get("UNIT_NAME") for r in stock_rows if r.get("UNIT_NAME")}
            if len(units) > 1:
                raise CalculationDataError("Cannot total QUANTITY across different main units")
            return sum(_numeric(r.get("QUANTITY"), field="QUANTITY") for r in stock_rows)
        return _sort_limit(_grouped_sum(_enrich_for_groups(stock_rows, tables, group_by), value="QUANTITY", group_fields=_source_groups(group_by)), sort_field=sort_field, direction=sort_direction, limit=limit)
    if calculation_id == "inventory.near_expiry_quantity":
        rows = expiring_batches(tables, today=today, period=period, days=days, positive_only=True)
        buckets: dict[tuple[Any, ...], float] = {}
        for r in rows:
            key = (r.get("product_id"), r.get("product_name"), r.get("unit"))
            buckets[key] = buckets.get(key, 0) + r["quantity"]
        return _sort_limit([{"product_id": k[0], "product_name": k[1], "unit": k[2], "quantity": v} for k, v in buckets.items()], sort_field=sort_field, direction=sort_direction, limit=limit)
    if calculation_id == "purchases.order_total":
        headers = _rows(tables, "inventory.tbl_14")
        bounds = date_bounds(period, today, days)
        headers = [r for r in headers if _within(r, "SENT_DATE", bounds)]
        if not group_by:
            return sum(_numeric(r.get("TOTAL"), field="TOTAL") for r in headers)
        return _sort_limit(_aggregate_metric(_enrich_for_groups(headers, tables, group_by), calculation_id="purchase_total", group_by=group_by), sort_field=sort_field, direction=sort_direction, limit=limit)
    if calculation_id in {"balances.customer", "balances.supplier"}:
        table = "inventory.tbl_8" if calculation_id == "balances.customer" else "inventory.tbl_5"
        rows = _rows(tables, table)
        if not group_by:
            return sum(_numeric(r.get("BALANCE"), field="BALANCE") for r in rows)
        return _sort_limit(_grouped_sum(_enrich_for_groups(rows, tables, group_by), value="BALANCE", group_fields=_source_groups(group_by)), sort_field=sort_field, direction=sort_direction, limit=limit)
    if calculation_id == "expenses.total":
        rows = _rows(tables, "inventory.tbl_17")
        bounds = date_bounds(period, today, days)
        rows = [r for r in rows if _within(r, "DATED", bounds)]
        return _sort_limit(_aggregate_metric(_enrich_for_groups(rows, tables, group_by), calculation_id=calculation_id, group_by=group_by), sort_field=sort_field, direction=sort_direction, limit=limit)
    raise CalculationDataError(f"No deterministic implementation registered for {calculation_id}")


def execute_plan(plan: Mapping[str, Any], tables: Tables, *, today: date, entity_bindings: Mapping[str, Any] | None = None) -> Any:
    """Execute a validated ready plan; draft policy calculations fail closed."""
    required = {"status", "reason", "intent", "calculation", "source_tables", "measure", "time", "comparison", "group_by", "filters", "sort", "limit"}
    if set(plan) != required:
        raise CalculationDataError("Plan keys do not match the Asaan POS contract")
    if plan.get("status") != "ready":
        raise CalculationDataError("Only ready plans can be executed")
    if plan.get("reason") != "" or not isinstance(plan.get("time"), Mapping):
        raise CalculationDataError("Ready plan has an invalid reason or time object")
    calc_id = plan.get("calculation")
    package = json.loads((Path(__file__).with_name("calculation_catalog.json")).read_text(encoding="utf-8"))
    catalog = {c["id"]: c for c in package["calculations"]}
    calc = catalog.get(calc_id)
    if calc is None or not calc["state"].startswith("ready"):
        raise CalculationDataError(f"Calculation is conditional or unsupported: {calc_id}")
    if plan.get("intent") != calc["intent"] or not isinstance(plan.get("measure"), Mapping):
        raise CalculationDataError("Plan intent/measure does not match the calculation catalog")
    expected_op = calc.get("op")
    actual_op = plan["measure"].get("op")
    if expected_op != actual_op and not (expected_op == "compare_sum_across_periods" and actual_op == "sum"):
        raise CalculationDataError("Plan operation does not match the calculation catalog")
    if not isinstance(plan.get("source_tables"), list) or not set(plan["source_tables"]).issubset(set(calc.get("source_tables", []))):
        raise CalculationDataError("Plan source tables exceed calculation catalog inputs")
    schema = json.loads((Path(__file__).with_name("schema.json")).read_text(encoding="utf-8"))
    known_columns = {f"{db['alias']}.{t['name']}": {c["name"] for c in t.get("columns", [])} for db in schema["databases"] for t in db["tables"] if t.get("kind") == "table"}
    for entry in list(plan.get("group_by") or []) + list(plan.get("filters") or []):
        if not isinstance(entry, Mapping) or entry.get("field") not in known_columns.get(entry.get("table"), set()):
            raise CalculationDataError("Plan refers to a field outside the approved schema")
    groups=plan.get("group_by") or []
    if len({g["field"] for g in groups})!=len(groups):
        raise CalculationDataError("Multiple grouping dimensions use the same output field name")
    joined={
        "sales.invoice_total":{("inventory.tbl_7","NAME")},
        "sales.invoice_count":{("inventory.tbl_7","NAME")},
        "sales.line_subtotal":{("sales.tbl_21","TIME_STAMP")},
        "sales.units_recorded":{("sales.tbl_21","TIME_STAMP")},
        "inventory.on_hand_quantity":{("inventory.tbl_3","NAME"),("inventory.tbl_3","UNIT_NAME"),("inventory.tbl_2","NAME")},
        "purchases.order_total":{("inventory.tbl_4","NAME")},
        "balances.customer":{("inventory.tbl_7","NAME")},
        "balances.supplier":{("inventory.tbl_4","NAME")},
        "expenses.total":{("inventory.tbl_16","NAME")},
    }
    primary={"sales.invoice_total":"sales.tbl_21","sales.invoice_count":"sales.tbl_21","sales.line_subtotal":"sales.tbl_22","sales.units_recorded":"sales.tbl_22","purchases.order_total":"inventory.tbl_14","balances.customer":"inventory.tbl_8","balances.supplier":"inventory.tbl_5","expenses.total":"inventory.tbl_17","inventory.on_hand_quantity":"inventory.tbl_10"}
    stock_groups={("inventory.tbl_3","NAME"),("inventory.tbl_3","UNIT_NAME"),("inventory.tbl_2","NAME")}
    for g in groups:
        pair=(g["table"],g["field"])
        if calc_id in primary:
            allowed=g["table"]==primary[calc_id] or pair in joined.get(calc_id,set())
        elif calc_id in {"inventory.value_at_purchase_cost","inventory.estimated_sale_value","inventory.near_expiry_stock_value"}:allowed=pair in stock_groups
        elif calc_id in {"inventory.below_reorder_batch_count","inventory.at_or_below_reorder_batch_count","inventory.expired_batch_count","inventory.near_expiry_batch_count"}:allowed=g["table"]=="inventory.tbl_10" or pair in stock_groups
        elif calc_id=="inventory.near_expiry_quantity":allowed=pair in {("inventory.tbl_3","NAME"),("inventory.tbl_3","UNIT_NAME")}
        elif calc_id in {"inventory.batch_below_reorder","inventory.batch_at_or_below_reorder","inventory.zero_stock_products","inventory.expired_batches","inventory.near_expiry_batches","purchases.last_unit_price","purchases.last_unit_price_per_product","purchases.last_received_unit_price"}:allowed=pair in {("inventory.tbl_3","NAME"),("inventory.tbl_3","UNIT_NAME")}
        else:allowed=not groups
        if not allowed:raise CalculationDataError(f"Grouping is not implemented for {calc_id}: {g['table']}.{g['field']}")
    time_plan = plan["time"]
    if time_plan.get("period") not in {"today", "yesterday", "current_calendar_week", "previous_calendar_week", "current_month", "previous_calendar_month", "next_calendar_month", "last_n_days", "next_n_days", "all_available", "unspecified"}:
        raise CalculationDataError("Plan uses an unknown date period")
    if time_plan["period"] in {"last_n_days", "next_n_days"} and (not isinstance(time_plan.get("days"), int) or time_plan["days"] < 1):
        raise CalculationDataError("Rolling date periods require a positive days count")
    if plan.get("limit") is not None and (not isinstance(plan["limit"], int) or not 1 <= plan["limit"] <= 100):
        raise CalculationDataError("Plan limit must be between 1 and 100")
    time_plan = plan.get("time") or {}
    filters = plan.get("filters") or []
    entity_bindings = entity_bindings or {}
    positive_only = any(f.get("table") == "inventory.tbl_10" and f.get("field") == "QUANTITY" and f.get("op") == "gt" and f.get("value") == 0 for f in filters)
    product_id = None
    supported_product_filters = {
        "inventory.on_hand_quantity", "inventory.zero_stock_products",
        "inventory.near_expiry_batches", "inventory.expired_batches",
        "purchases.last_unit_price", "purchases.last_unit_price_per_product",
        "purchases.last_received_unit_price",
    }
    for filt in filters:
        if filt.get("table") == "inventory.tbl_10" and filt.get("field") == "QUANTITY" and filt.get("op") == "gt" and filt.get("value") == 0 and calc_id in {"inventory.near_expiry_batches", "inventory.near_expiry_batch_count", "inventory.near_expiry_quantity", "inventory.near_expiry_stock_value", "inventory.expired_batches", "inventory.expired_batch_count"}:
            continue
        if calc_id in {"sales.line_subtotal", "sales.units_recorded", "sales.recorded_gross_profit", "sales.recorded_gross_margin"} and filt.get("table") == "sales.tbl_22" and filt.get("field") in {"PRODUCT_NAME", "CATEGORY"} and filt.get("op") in {"eq", "ne"}:
            continue
        if filt.get("table") == "inventory.tbl_3" and filt.get("field") == "NAME" and filt.get("op") == "eq" and calc_id in supported_product_filters:
            pass
        else:
            raise CalculationDataError(f"Unsupported filter for {calc_id}: {filt.get('table')}.{filt.get('field')} {filt.get('op')}")
        value = filt.get("value")
        if isinstance(value, dict) and "from_question" in value:
            entity = value["from_question"]
            if entity not in entity_bindings:
                raise CalculationDataError(f"Entity resolution required for {entity}")
            value = entity_bindings[entity]
        if filt.get("field") == "NAME" and filt.get("table") == "inventory.tbl_3":
            if calc_id not in supported_product_filters:
                raise CalculationDataError(f"Product-name filter is not implemented for {calc_id}")
            matches = [r.get("ID") for r in _rows(tables, "inventory.tbl_3") if str(r.get("NAME", "")).casefold() == str(value).casefold()]
            if len(matches) != 1:
                raise CalculationDataError("Product name does not resolve to exactly one product ID")
            product_id = matches[0]
    comparison = plan.get("comparison") or {}
    sort = plan.get("sort") or {}
    # Apply joined sales-line filters before aggregating, so a named medicine's
    # quantity is not first mistaken for a cross-product unit total.
    if filters and calc_id in {"sales.line_subtotal", "sales.units_recorded", "sales.recorded_gross_profit", "sales.recorded_gross_margin"}:
        lines, _ = _sales_lines(tables, today=today, period=time_plan.get("period", "all_available"), days=time_plan.get("days"))
        filtered = []
        for line in lines:
            keep = True
            for filt in filters:
                field = filt.get("field")
                value = filt.get("value")
                if isinstance(value, dict) and "from_question" in value:
                    value = entity_bindings.get(value["from_question"])
                op = filt.get("op")
                actual = line.get(field)
                keep &= actual == value if op == "eq" else actual != value if op == "ne" else True
            if keep: filtered.append(line)
        filtered = _enrich_for_groups(filtered, tables, plan.get("group_by") or [])
        result = _aggregate_metric(filtered, calculation_id=calc_id, group_by=plan.get("group_by") or [])
        if isinstance(result, list):
            result = _sort_limit(result, sort_field=sort.get("field"), direction=sort.get("direction", "desc"), limit=plan.get("limit"))
    else:
        result = execute(
            calc_id, tables, today=today,
            period=time_plan.get("period", "all_available"), days=time_plan.get("days"),
            positive_only=positive_only, product_id=product_id,
            group_by=plan.get("group_by") or [],
            comparison_period=comparison.get("period"), comparison_days=comparison.get("days"),
            sort_field=sort.get("field"), sort_direction=sort.get("direction", "desc"),
            limit=plan.get("limit"),
        )
    if product_id is not None and calc_id not in {"inventory.on_hand_quantity", "purchases.last_unit_price", "purchases.last_unit_price_per_product", "purchases.last_received_unit_price"}:
        if isinstance(result, list) and all("product_id" in item for item in result):
            result = [item for item in result if item.get("product_id") == product_id]
        elif isinstance(result, dict) and isinstance(result.get("details"), list):
            selected = [item for item in result["details"] if item.get("product_id") == product_id]
            result = {**result, "total": sum(item["value"] for item in selected), "details": selected}
        else:
            raise CalculationDataError(f"Product filter cannot be applied to {calc_id}")
    elif filters and not positive_only and product_id is None and calc_id not in {"sales.line_subtotal", "sales.units_recorded", "sales.recorded_gross_profit", "sales.recorded_gross_margin"}:
        raise CalculationDataError("This executor does not recognize every plan filter; refusing to ignore it")
    return result
