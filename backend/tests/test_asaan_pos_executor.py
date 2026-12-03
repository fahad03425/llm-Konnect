from datetime import date

import pytest

from training.roman_urdu_planner.asaan_pos.executor import (
    CalculationDataError,
    date_bounds,
    execute,
    execute_plan,
    inventory_value,
    latest_purchase_prices,
    zero_stock_products,
)


@pytest.fixture
def tables():
    return {
        "inventory.tbl_3": [
            {"ID": 1, "NAME": "Med A", "UNIT_NAME": "box", "SUB_UNIT_NAME": "tablet", "ITEMS_PER_UNIT": 10, "SERVICE_ITEM": 0},
            {"ID": 2, "NAME": "Med B", "UNIT_NAME": "bottle", "SUB_UNIT_NAME": "tablet", "ITEMS_PER_UNIT": 20, "SERVICE_ITEM": 0},
            {"ID": 3, "NAME": "Service", "UNIT_NAME": "service", "SUB_UNIT_NAME": "", "ITEMS_PER_UNIT": 1, "SERVICE_ITEM": 1},
        ],
        "inventory.tbl_10": [
            {"ID": 11, "PRODUCT_ID": 1, "BATCH_NUMBER": "A1", "QUANTITY": 3, "SUB_ITEMS": 5, "REORDER_LEVEL": 3, "EXPIRY_DATE": "2026-11-01", "PURCHASE_PRICE": 100, "SALE_PRICE": 150},
            {"ID": 12, "PRODUCT_ID": 1, "BATCH_NUMBER": "A2", "QUANTITY": 0, "SUB_ITEMS": 0, "REORDER_LEVEL": 2, "EXPIRY_DATE": "2026-10-07", "PURCHASE_PRICE": 100, "SALE_PRICE": 150},
            {"ID": 13, "PRODUCT_ID": 2, "BATCH_NUMBER": "B1", "QUANTITY": 2, "SUB_ITEMS": 0, "REORDER_LEVEL": 5, "EXPIRY_DATE": "2026-11-30", "PURCHASE_PRICE": 50, "SALE_PRICE": 80},
            {"ID": 14, "PRODUCT_ID": 3, "BATCH_NUMBER": "S1", "QUANTITY": 99, "SUB_ITEMS": 0, "REORDER_LEVEL": 0, "EXPIRY_DATE": "2026-11-01", "PURCHASE_PRICE": 0, "SALE_PRICE": 0},
        ],
        "inventory.tbl_14": [
            {"ID": 21, "SENT_DATE": "2026-01-01", "DELIVERY_DATE": "2026-01-04"},
            {"ID": 22, "SENT_DATE": "2026-02-01", "DELIVERY_DATE": "2026-02-05"},
        ],
        "inventory.tbl_15": [
            {"PORDER_ID": 21, "PRODUCT_ID": 1, "UNIT_PRICE": 8, "RECEIVED_QUANTITY": 1},
            {"PORDER_ID": 22, "PRODUCT_ID": 1, "UNIT_PRICE": 9, "RECEIVED_QUANTITY": 2},
            {"PORDER_ID": 21, "PRODUCT_ID": 2, "UNIT_PRICE": 4, "RECEIVED_QUANTITY": 1},
        ],
        "sales.tbl_21": [
            {"ID": 101, "TIME_STAMP": "2026-10-07", "GRAND_TOTAL": 100, "STATUS": 1},
            {"ID": 102, "TIME_STAMP": "2026-10-06", "GRAND_TOTAL": -10, "STATUS": 1},
        ],
        "sales.tbl_22": [
            {"TRANSACTION_ID": 101, "PRODUCT_NAME": "Med A", "CATEGORY": "Pain", "QUANTITY": 2, "UNIT_NAME": "box", "SUB_TOTAL": 100, "PURCHASE_SUB_TOTAL": 60, "RETURNED": 0},
            {"TRANSACTION_ID": 102, "PRODUCT_NAME": "Med B", "CATEGORY": "Cold", "QUANTITY": 1, "UNIT_NAME": "bottle", "SUB_TOTAL": -10, "PURCHASE_SUB_TOTAL": -5, "RETURNED": 0},
        ],
    }


def test_reorder_strict_vs_at_threshold(tables):
    below = execute("inventory.batch_below_reorder", tables, today=date(2026, 10, 7))
    at_or_below = execute("inventory.batch_at_or_below_reorder", tables, today=date(2026, 10, 7))
    assert [r["batch_id"] for r in below] == [12, 13]
    assert [r["batch_id"] for r in at_or_below] == [11, 12, 13]
    assert execute("inventory.below_reorder_batch_count", tables, today=date(2026, 10, 7)) == 2
    assert execute("inventory.at_or_below_reorder_batch_count", tables, today=date(2026, 10, 7)) == 3


def test_date_window_distinguishes_next_calendar_month_from_rolling_days(tables):
    today = date(2026, 10, 7)
    assert date_bounds("next_calendar_month", today) == (date(2026, 11, 1), date(2026, 11, 30))
    assert date_bounds("next_n_days", today, 30) == (date(2026, 10, 7), date(2026, 11, 6))
    rows = [{"ID": 1, "PRODUCT_ID": 1, "EXPIRY_DATE": "2026-11-20", "QUANTITY": 1}]
    t = {"inventory.tbl_3": tables["inventory.tbl_3"], "inventory.tbl_10": rows}
    assert len(execute("inventory.near_expiry_batches", t, today=today, period="next_calendar_month")) == 1
    assert len(execute("inventory.near_expiry_batches", t, today=today, period="next_n_days", days=30)) == 0


def test_expiry_counts_count_batches_and_can_filter_positive_stock(tables):
    assert execute("inventory.expired_batch_count", tables, today=date(2026, 10, 7)) == 0
    tables["inventory.tbl_10"][0]["EXPIRY_DATE"] = "2026-10-06"
    assert execute("inventory.expired_batch_count", tables, today=date(2026, 10, 7)) == 1
    assert execute("inventory.expired_batch_count", tables, today=date(2026, 10, 7), positive_only=True) == 1


def test_batch_expiry_count_does_not_need_product_join(tables):
    tables["inventory.tbl_10"][0]["EXPIRY_DATE"] = "2026-10-10"
    assert execute(
        "inventory.near_expiry_batch_count",
        {"inventory.tbl_10": tables["inventory.tbl_10"]},
        today=date(2026, 10, 7), period="next_n_days", days=30,
    ) == 3


def test_zero_stock_is_product_aggregated_and_services_excluded(tables):
    assert [r["product_id"] for r in zero_stock_products(tables)] == []
    tables["inventory.tbl_10"][0]["QUANTITY"] = 0
    assert [r["product_id"] for r in zero_stock_products(tables)] == [1]
    tables["inventory.tbl_10"] = [b for b in tables["inventory.tbl_10"] if b["PRODUCT_ID"] != 2]
    with pytest.raises(CalculationDataError, match="no batch rows"):
        zero_stock_products(tables)


def test_purchase_latest_returns_each_product_and_uses_explicit_date_field(tables):
    sent = latest_purchase_prices(tables)
    assert {(r["product_id"], r["unit_price"]) for r in sent} == {(1, 9.0), (2, 4.0)}
    received = latest_purchase_prices(tables, date_field="DELIVERY_DATE")
    assert {(r["product_id"], r["unit_price"]) for r in received} == {(1, 9.0), (2, 4.0)}
    assert len(execute("purchases.last_unit_price_per_product", tables, today=date(2026, 10, 7))) == 2


def test_received_price_requires_received_quantity(tables):
    tables["inventory.tbl_15"][0]["RECEIVED_QUANTITY"] = 0
    rows = latest_purchase_prices(tables, date_field="DELIVERY_DATE")
    assert {(r["product_id"], r["unit_price"]) for r in rows} == {(1, 9.0), (2, 4.0)}


def test_inventory_value_converts_subitems_from_main_unit_price(tables):
    result = inventory_value(tables, price_field="PURCHASE_PRICE")
    assert result["total"] == pytest.approx(3 * 100 + 5 * 10 + 2 * 50)
    assert all(d["product_id"] != 3 for d in result["details"])


def test_unknown_calculation_fails_closed(tables):
    with pytest.raises(CalculationDataError, match="No deterministic implementation"):
        execute("sales.prescription_revenue", tables, today=date(2026, 10, 7))


def test_recorded_sales_include_signed_rows_without_guessing_status_policy(tables):
    assert execute("sales.invoice_total", tables, today=date(2026, 10, 7)) == 90
    assert execute("sales.invoice_count", tables, today=date(2026, 10, 7)) == 2
    assert execute("sales.line_subtotal", tables, today=date(2026, 10, 7)) == 90
    assert execute("sales.recorded_gross_profit", tables, today=date(2026, 10, 7)) == 35


def test_cross_product_recorded_quantity_fails_closed(tables):
    with pytest.raises(CalculationDataError, match="different UNIT_NAME"):
        execute("sales.units_recorded", tables, today=date(2026, 10, 7))
    rows = execute("sales.units_recorded", tables, today=date(2026, 10, 7), group_by=[
        {"table": "sales.tbl_22", "field": "PRODUCT_NAME"},
        {"table": "sales.tbl_22", "field": "UNIT_NAME"},
    ])
    assert {r["value"] for r in rows} == {1, 2}


def test_ready_plan_executes_and_policy_pending_plan_is_blocked(tables):
    plan = {
        "status": "ready", "reason": "", "intent": "sales_invoice_total",
        "calculation": "sales.invoice_total", "source_tables": ["sales.tbl_21"],
        "measure": {"op": "sum", "field": "GRAND_TOTAL"},
        "time": {"period": "all_available", "field": "sales.tbl_21.TIME_STAMP", "days": None},
        "comparison": None, "group_by": [], "filters": [], "sort": None, "limit": None,
    }
    assert execute_plan(plan, tables, today=date(2026, 10, 7)) == 90
    plan["calculation"] = "sales.recorded_gross_profit"
    with pytest.raises(CalculationDataError, match="conditional or unsupported"):
        execute_plan(plan, tables, today=date(2026, 10, 7))


def test_entity_filter_is_applied_before_quantity_aggregation(tables):
    plan = {
        "status": "ready", "reason": "", "intent": "units_sold",
        "calculation": "sales.units_recorded", "source_tables": ["sales.tbl_22", "sales.tbl_21"],
        "measure": {"op": "sum", "field": "QUANTITY"},
        "time": {"period": "all_available", "field": "sales.tbl_21.TIME_STAMP", "days": None},
        "comparison": None, "group_by": [], "filters": [
            {"table": "sales.tbl_22", "field": "PRODUCT_NAME", "op": "eq", "value": {"from_question": "product"}}
        ], "sort": None, "limit": None,
    }
    assert execute_plan(plan, tables, today=date(2026, 10, 7), entity_bindings={"product": "Med A"}) == 2


def test_named_product_stock_filter_resolves_exactly(tables):
    plan = {
        "status": "ready", "reason": "", "intent": "current_stock_units",
        "calculation": "inventory.on_hand_quantity", "source_tables": ["inventory.tbl_10", "inventory.tbl_3"],
        "measure": {"op": "sum", "field": "QUANTITY"},
        "time": {"period": "unspecified", "field": None, "days": None},
        "comparison": None, "group_by": [], "filters": [
            {"table": "inventory.tbl_3", "field": "NAME", "op": "eq", "value": {"from_question": "product"}}
        ], "sort": None, "limit": None,
    }
    assert execute_plan(plan, tables, today=date(2026, 10, 7), entity_bindings={"product": "Med A"}) == 3


def test_executor_rejects_unapproved_plan_fields(tables):
    plan = {
        "status": "ready", "reason": "", "intent": "sales_invoice_total",
        "calculation": "sales.invoice_total", "source_tables": ["sales.tbl_21"],
        "measure": {"op": "sum", "field": "GRAND_TOTAL"},
        "time": {"period": "all_available", "field": "sales.tbl_21.TIME_STAMP", "days": None},
        "comparison": None, "group_by": [{"table": "sales.tbl_21", "field": "HACK"}],
        "filters": [], "sort": None, "limit": None,
    }
    with pytest.raises(CalculationDataError, match="outside the approved schema"):
        execute_plan(plan, tables, today=date(2026, 10, 7))


def test_batch_counts_retain_requested_product_grouping(tables):
    result=execute('inventory.below_reorder_batch_count',tables,today=date(2026,10,7),group_by=[dict(table='inventory.tbl_3',field='NAME')])
    assert {r['NAME']:r['count'] for r in result}=={'Med A':1,'Med B':1}


def test_latest_purchase_price_respects_requested_period(tables):
    result=execute('purchases.last_unit_price_per_product',tables,today=date(2026,2,20),period='current_month')
    assert [(r['product_id'],r['unit_price']) for r in result]==[(1,9)]


def test_nonfinite_source_price_is_rejected(tables):
    tables['inventory.tbl_10'][0]['PURCHASE_PRICE']=float('nan')
    with pytest.raises(CalculationDataError):
        execute('inventory.value_at_purchase_cost',tables,today=date(2026,10,7))
