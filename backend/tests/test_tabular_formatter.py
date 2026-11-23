"""Tests for dynamic Markdown table formatting of analytics responses."""

from app.analytics.dynamic_sql_analyst import _format_sql_result
from app.analytics.tabular_formatter import ensure_tabular_markdown, has_markdown_table


def test_list_of_strings_formats_as_table():
    answer = "5 products are out of stock: Amoxil 250mg Suspension, Brufen 400mg Tablets."
    values = {
        "status": "ok",
        "out_of_stock_count": 2,
        "products": ["Amoxil 250mg Suspension", "Brufen 400mg Tablets"],
    }
    formatted = ensure_tabular_markdown(answer, values, "Which products are completely out of stock?")
    assert has_markdown_table(formatted)
    assert formatted.startswith("5 products are out of stock:")
    assert "| # | Product |" in formatted
    assert "| 1 | Amoxil 250mg Suspension |" in formatted
    assert "| 2 | Brufen 400mg Tablets |" in formatted


def test_scalar_dict_formats_as_table():
    answer = "Revenue by product category: Antibiotics: Rs. 50,000.00; Analgesics: Rs. 30,000.00."
    values = {
        "status": "ok",
        "currency": "PKR",
        "revenue_by_category": {"Antibiotics": 50000.0, "Analgesics": 30000.0},
    }
    formatted = ensure_tabular_markdown(answer, values, "What is revenue by category?")
    assert has_markdown_table(formatted)
    assert "| Category | Revenue |" in formatted
    assert "| Antibiotics | Rs. 50,000.00 |" in formatted
    assert "| Analgesics | Rs. 30,000.00 |" in formatted


def test_dict_list_formats_as_table():
    answer = "Nearest positive-stock batches: Amoxil | batch B1 | 2026-12-01 | 10 units."
    values = {
        "status": "ok",
        "batches": [
            {"product": "Amoxil", "batch": "B1", "expiry_date": "2026-12-01", "stock": 10},
            {"product": "Brufen", "batch": "B2", "expiry_date": "2026-12-15", "stock": 25},
        ],
    }
    formatted = ensure_tabular_markdown(answer, values, "Show nearest expiry batches")
    assert has_markdown_table(formatted)
    assert "| Product | Batch | Expiry Date | Stock |" in formatted
    assert "| Amoxil | B1 | 2026-12-01 | 10 |" in formatted
    assert "| Brufen | B2 | 2026-12-15 | 25 |" in formatted


def test_single_scalar_stays_prose():
    answer = "Total sales tax collected: **Rs. 1,234.00**."
    values = {"status": "ok", "tax_collected": 1234.0}
    assert ensure_tabular_markdown(answer, values, "How much tax was collected?") == answer


def test_rendered_execution_preserves_revenue_and_excludes_audit_rules():
    answer = "**Total Invoice Revenue: Rs. 123,456.00**"
    values = {
        "status": "answer",
        "execution": {"status": "answer", "result": {"value": 123456}},
        "execution_plan": {"metric": "invoice_amount"},
        "execution_constraint_rules": ["user_confirmed_reporting_period"],
    }
    assert ensure_tabular_markdown(answer, values, "all records") == answer


def test_existing_markdown_table_is_unchanged():
    answer = "**Top Products**\n\n| Rank | Product |\n|---:|---|\n| 1 | Amoxil |"
    values = {"status": "ok", "products": ["Amoxil"]}
    assert ensure_tabular_markdown(answer, values, "Top products") == answer


def test_unsupported_status_is_unchanged():
    answer = "The selected data cannot answer this request."
    values = {"status": "unsupported", "products": ["A", "B"]}
    assert ensure_tabular_markdown(answer, values, "Which products?") == answer


def test_dynamic_sql_single_scalar_vs_multicolumn_table():
    scalar = _format_sql_result("Total sales?", ["total_sales"], [(1234.5,)])
    assert not has_markdown_table(scalar)
    assert "**total sales**: 1,234.50" == scalar

    multi_col = _format_sql_result("Top product?", ["product", "revenue"], [("Amoxil", 5000.0)])
    assert has_markdown_table(multi_col)
    assert "| product | revenue |" in multi_col
    assert "| Amoxil | 5,000 |" in multi_col
