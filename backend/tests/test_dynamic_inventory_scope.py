import io
import sqlite3

import pandas as pd

from app.analytics.tabular_query import _answer_dynamic_inventory_aggregate, answer_tabular_question
from app.rag.chat import RAGChat


def inventory_frame():
    return pd.DataFrame(
        [
            {"SKU": "A-1", "Product Name": "Alpha", "Category": "A", "Supplier": "S1", "Available Stock": 3, "Reorder Level": 5, "Unit Cost": 2.0, "Expiry Date": (pd.Timestamp.now().normalize() + pd.Timedelta(days=10)).date().isoformat(), "Warehouse": "North"},
            {"SKU": "B-2", "Product Name": "Beta", "Category": "B", "Supplier": "S2", "Available Stock": 12, "Reorder Level": 6, "Unit Cost": 4.0, "Expiry Date": (pd.Timestamp.now().normalize() + pd.Timedelta(days=50)).date().isoformat(), "Warehouse": "South"},
            {"SKU": "C-3", "Product Name": "Gamma", "Category": "A", "Supplier": "S1", "Available Stock": 0, "Reorder Level": 4, "Unit Cost": 3.0, "Expiry Date": (pd.Timestamp.now().normalize() + pd.Timedelta(days=5)).date().isoformat(), "Warehouse": "North"},
        ]
    )


def test_dynamic_inventory_uses_raw_schema_and_computes_derived_value():
    frame = inventory_frame()
    below = answer_tabular_question("Which products are below reorder level?", frame)
    value = answer_tabular_question("What is the total current inventory value?", frame)
    assert below["values"]["matching_records"] == 2
    assert {row["product"] for row in below["values"]["records"]} == {"Alpha", "Gamma"}
    assert value["values"]["inventory_value"] == 54.0


def test_dynamic_inventory_handles_groups_and_written_number_horizons():
    frame = inventory_frame()
    by_warehouse = answer_tabular_question("What is the total stock in each warehouse?", frame)
    expiry = answer_tabular_question("Which items expire in the next six weeks?", frame)
    assert by_warehouse["values"]["stock_by_group"] == {"North": 3.0, "South": 12.0}
    assert expiry["values"]["matching_records"] == 1


def test_global_reorder_counts_and_percentages_use_distinct_products():
    frame = inventory_frame()
    count = answer_tabular_question("How many products are below their reorder level?", frame)
    percentage = answer_tabular_question("What percentage of products currently need reordering?", frame)
    assert count["values"]["distinct_products"] == 2
    assert count["values"]["below_reorder_records"] == 2
    assert percentage["values"]["distinct_products"] == 2
    assert percentage["values"]["evaluable_products"] == 3
    assert round(percentage["values"]["percentage"], 8) == round(2 / 3 * 100, 8)


def test_inventory_schema_contract_survives_csv_excel_and_sqlite_loads():
    original = inventory_frame()
    csv_data = io.StringIO()
    xlsx_data = io.BytesIO()
    original.to_csv(csv_data, index=False)
    original.to_excel(xlsx_data, index=False)
    with sqlite3.connect(":memory:") as connection:
        original.to_sql("inventory", connection, index=False)
    loaded = [
        pd.read_csv(io.StringIO(csv_data.getvalue())),
        pd.read_excel(io.BytesIO(xlsx_data.getvalue())),
    ]
    with sqlite3.connect(":memory:") as connection:
        original.to_sql("inventory", connection, index=False)
        loaded.append(pd.read_sql_query("select * from inventory", connection))
    answers = [answer_tabular_question("Which products are below reorder level?", frame) for frame in loaded]
    assert [item["values"]["matching_records"] for item in answers] == [2, 2, 2]


def test_sales_only_file_keeps_existing_sales_analytics_path():
    sales = pd.DataFrame(
        [
            {"transaction_id": "I-1", "product_id": "Alpha", "quantity": 2, "amount": 20.0},
            {"transaction_id": "I-2", "product_id": "Beta", "quantity": 1, "amount": 7.0},
        ]
    )
    assert _answer_dynamic_inventory_aggregate("What are total sales?", sales) is None
    assert _answer_dynamic_inventory_aggregate("How many units were sold?", sales) is None


def test_incomplete_stock_and_reorder_fields_are_reported_as_partial():
    frame = inventory_frame()
    frame.loc[0, "Reorder Level"] = None
    frame.loc[1, "Available Stock"] = None
    rate = answer_tabular_question("What percentage of products are below reorder level?", frame)
    total = answer_tabular_question("What is the total stock?", frame)
    assert rate["values"]["status"] == "partial_data"
    assert rate["values"]["missing_reorder_records"] == 1
    assert total["values"]["status"] == "partial_data"
    assert total["values"]["invalid_stock_records"] == 1


def test_expiry_ranking_honors_requested_limit_and_cost_measure():
    frame = inventory_frame()
    nearest = answer_tabular_question("Show the 2 products closest to expiry", frame)
    average_cost = answer_tabular_question("What is the average unit cost of products?", frame)
    highest_cost = answer_tabular_question("Which products have the highest unit cost?", frame)
    normalized_average_cost = answer_tabular_question("What is the average units cost of product?", frame)
    normalized_highest_cost = answer_tabular_question("Which product have the highest units cost?", frame)
    current_nearest = answer_tabular_question("Which products have the nearest expiry dates?", frame)
    frame.loc[0, "Expiry Date"] = (pd.Timestamp.now().normalize() - pd.Timedelta(days=1)).date().isoformat()
    today = pd.Timestamp.now().normalize()
    frame.loc[1, "Expiry Date"] = today.date().isoformat()
    frame.loc[2, "Expiry Date"] = today.replace(year=today.year + 1, month=1, day=1).date().isoformat()
    frame.loc[2, "Available Stock"] = 1
    this_year = answer_tabular_question("Which products expire this year?", frame)
    assert nearest["values"]["matching_records"] == 2
    assert average_cost["values"]["average_unit_cost"] == 3.0
    assert highest_cost["values"]["unit_cost_ranking"][0]["unit_cost"] == 4.0
    assert normalized_average_cost["values"]["average_unit_cost"] == 3.0
    assert normalized_highest_cost["values"]["unit_cost_ranking"][0]["unit_cost"] == 4.0
    assert current_nearest["values"]["matching_records"] <= 10
    assert this_year["values"]["matching_records"] == 1


def test_composite_expiry_risk_groups_by_requested_dimension():
    frame = inventory_frame()
    result = answer_tabular_question("Compare expiry risk across all warehouses", frame)
    assert result["values"]["group_field"] == "Warehouse"
    assert "risk_components_by_group" in result["values"]


def test_expiring_largest_quantity_is_ranked_and_bounded():
    frame = inventory_frame()
    result = answer_tabular_question("Which soon-to-expire products have the largest quantities in stock?", frame)
    records = result["values"]["records"]
    assert len(records) == 2
    assert records[0]["product"] == "Beta"


def test_combined_supplier_risk_is_not_misread_as_global_health_summary():
    frame = inventory_frame()
    result = answer_tabular_question("Which suppliers create the greatest combined low-stock and expiry risk?", frame)
    assert result["values"]["group_field"] == "Supplier"
    assert "risk_components_by_group" in result["values"]


def test_inventory_expiry_periods_bypass_transaction_date_validation():
    assert RAGChat._uses_inventory_expiry_date("Which products expire this year?")
    assert RAGChat._uses_inventory_expiry_date("Compare expiry risk across all warehouses")
    assert not RAGChat._uses_inventory_expiry_date("What were sales this year?")


def test_inventory_health_report_contains_dynamic_group_risks_and_actions():
    result = answer_tabular_question("Give an inventory health report with supplier and warehouse risks", inventory_frame())
    health = result["values"]
    assert health["supplier_risk"]
    assert health["warehouse_risk"]
    assert health["priority_actions"]
    assert "Supplier risks" in result["answer"]
    assert "Warehouse risks" in result["answer"]


def test_superlative_group_counts_include_all_tied_winners():
    frame = pd.DataFrame(
        [
            {"SKU": "A", "Product Name": "Alpha", "Warehouse": "North", "Available Stock": 1},
            {"SKU": "B", "Product Name": "Beta", "Warehouse": "North", "Available Stock": 2},
            {"SKU": "C", "Product Name": "Gamma", "Warehouse": "South", "Available Stock": 3},
            {"SKU": "D", "Product Name": "Delta", "Warehouse": "South", "Available Stock": 4},
        ]
    )
    result = answer_tabular_question("Which warehouse contains the largest number of products?", frame)
    assert result["values"]["product_count_by_group"] == {"North": 2, "South": 2}
