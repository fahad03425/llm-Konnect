import sqlite3

from app.regulatory.drap_service import detect_drap_intent
from app.regulatory.drap_store import upsert_mrp_rows
from app.regulatory.mrp_comparison import compare_prices


def test_price_comparison_is_distinct_from_reference_lookup():
    assert detect_drap_intent("is there any medicine overpriced according to DRAP?") == "mrp_comparison"
    assert detect_drap_intent("Did our sales exceed the maximum retail price?") == "mrp_comparison"
    assert detect_drap_intent("What is the official MRP of this product?") == "mrp"


def test_compares_exact_pack_and_effective_date_with_coverage(tmp_path, monkeypatch):
    pos = tmp_path / "pos.sqlite3"
    with sqlite3.connect(pos) as conn:
        conn.executescript("""
            CREATE TABLE sale_lines(ProductName, DRAPRegistrationNumber, PackSize, SaleDate, ActualUnitPricePKR, SaleUnit);
            INSERT INTO sale_lines VALUES
                ('Example', 'D-123', '10 tablets', '2026-10-05', 120, 'pack'),
                ('Example', 'D-123', '10 tablets', '2026-10-05', 100, 'pack'),
                ('Example', 'D-123', '20 tablets', '2026-10-05', 120, 'pack'),
                ('Example', 'D-123', '10 tablets', '2026-08-05', 120, 'pack'),
                ('Example', 'D-123', '10 tablets', '2026-10-05', 120, 'tablet');
        """)
    monkeypatch.setattr("app.analytics.dynamic_sql_analyst._resolve_db_tables",
                        lambda *_: ({"pos": pos}, {"pos": ["sale_lines"]}))
    cache = tmp_path / "drap.sqlite3"
    upsert_mrp_rows([{
        "product_name": "Example 10 mg tablets", "reg_no": "D-123",
        "pack_size": "10 tablets", "mrp_pkr": 100, "effective_from": "01 Sep, 2026",
    }], cache)

    answer, sources, values = compare_prices(["sales"], None, cache)

    assert (values["checked_rows"], values["unmatched_rows"], values["exceedances"]) == (2, 3, 1)
    assert "charged PKR 120.00, cached MRP PKR 100.00, difference PKR 20.00" in answer
    assert sources[0]["source_file"] == "sale_lines"
    assert sources[1]["date"] == "01 Sep, 2026"


def test_missing_sales_schema_is_not_a_no_exceedance_result(tmp_path, monkeypatch):
    pos = tmp_path / "pos.sqlite3"
    with sqlite3.connect(pos) as conn:
        conn.execute("CREATE TABLE sale_lines(ProductName, SaleDate, UnitPrice)")
    monkeypatch.setattr("app.analytics.dynamic_sql_analyst._resolve_db_tables",
                        lambda *_: ({"pos": pos}, {"pos": ["sale_lines"]}))
    answer, _, values = compare_prices(["sales"], None, tmp_path / "drap.sqlite3")
    assert values["status"] == "unsupported"
    assert "DRAP registration number" in answer
