"""Generalized multi-file-type and dynamic RAG regression tests.

Covers CSV, TSV, semicolon-CSV with currency/branding rows, multi-sheet Excel,
encrypted JSON/JSONL, standalone SQLite DBs, db://<name> home_facts resolution,
canonical validation of heterogeneous schemas, and chat routing invariants.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest

from app.analytics.pharmacy_intelligence import (
    answer_pharmacy_business_question,
    detect_pharmacy_business_intent,
)
from app.analytics.sql_reasoning import (
    check_missing_schema_concepts,
    discover_relationships,
    format_verified_sql_answer,
    inspect_schema_metadata,
)
from app.connectors.json import JSONConnector
from app.rag.chat import RAGChat
from app.rag.dynamic_sql_analyst import (
    _materialize_tabular_file,
    _normalize_dataframe_numbers,
    _resolve_db_tables,
    answer_with_dynamic_sql,
    summarize_tabular_scope_for_advice,
)
from app.rag.intent import analytics_request_guard, document_ids
from app.schema.canonical import validate_core_dataframe
from app.schema.mapper import apply_mapping, suggest_mapping
from app.schema.pharmacy import PharmacyDomainPack
from app.security.crypto import encrypt_bytes


def test_normalize_dataframe_numbers_parses_currency_and_protects_ids():
    df = pd.DataFrame({
        "TransactionID": ["TXN00001", "TXN00002", "TXN00003"],
        "ZipCode": ["00123", "04567", "08901"],
        "Amount": ["PKR 1,250.50", "Rs. 2,500", "$45.00"],
        "DiscountPct": ["10%", "5.5%", "0%"],
        "Quantity": ["2", "5", "10"],
    })
    out = _normalize_dataframe_numbers(df)
    assert list(out["TransactionID"]) == ["TXN00001", "TXN00002", "TXN00003"]
    assert list(out["ZipCode"]) == ["00123", "04567", "08901"]
    assert pd.api.types.is_numeric_dtype(out["Amount"])
    assert out["Amount"].tolist() == pytest.approx([1250.50, 2500.0, 45.0])
    assert pd.api.types.is_numeric_dtype(out["DiscountPct"])
    assert out["DiscountPct"].tolist() == pytest.approx([10.0, 5.5, 0.0])
    assert pd.api.types.is_numeric_dtype(out["Quantity"])
    assert out["Quantity"].tolist() == [2, 5, 10]


def test_encrypted_json_and_jsonl_connectors_and_sqlite_materialization(tmp_path):
    rows = [
        {"sku": "SKU-001", "product": "Panadol 500mg", "revenue": "PKR 1,200.00", "qty": "4"},
        {"sku": "SKU-002", "product": "Augmentin 625mg", "revenue": "PKR 2,800.50", "qty": "2"},
    ]
    json_path = tmp_path / "sales_export.json"
    json_path.write_bytes(encrypt_bytes(json.dumps({"records": rows}).encode("utf-8")))

    df_json = JSONConnector(str(json_path)).fetch()
    assert len(df_json) == 2
    assert set(df_json["product"]) == {"Panadol 500mg", "Augmentin 625mg"}

    from types import SimpleNamespace
    rec_json = SimpleNamespace(file_id="test_json_1", file_path=str(json_path), filename="sales_export.json")
    mat = _materialize_tabular_file(rec_json, tmp_path / "cache")
    assert mat is not None
    _db_name, db_path, tables = mat
    assert db_path is not None and len(tables) == 1
    from app.security.crypto import open_readonly_sqlite
    con = open_readonly_sqlite(db_path)
    try:
        total = con.execute(f'SELECT SUM("revenue") FROM "{tables[0]}"').fetchone()[0]
    finally:
        con.close()
    assert total == pytest.approx(4000.50)

    jsonl_path = tmp_path / "events.jsonl"
    jsonl_raw = "\n".join(json.dumps(r) for r in rows).encode("utf-8")
    jsonl_path.write_bytes(encrypt_bytes(jsonl_raw))
    df_jsonl = JSONConnector(str(jsonl_path)).fetch()
    assert len(df_jsonl) == 2


def test_tsv_and_multisheet_xlsx_and_sqlite_materialization(tmp_path):
    # 1. TSV with currency values
    tsv_path = tmp_path / "branch_sales.tsv"
    tsv_path.write_text(
        "TransactionID\tDrug\tTotalAmount\tQty\n"
        "TXN00001\tAmoxicillin\t$120.50\t3\n"
        "TXN00002\tMetformin\t$80.00\t2\n",
        encoding="utf-8",
    )
    from types import SimpleNamespace
    from app.security.crypto import open_readonly_sqlite
    rec_tsv = SimpleNamespace(file_id="test_tsv_1", file_path=str(tsv_path), filename="branch_sales.tsv")
    mat_tsv = _materialize_tabular_file(rec_tsv, tmp_path / "cache")
    assert mat_tsv is not None
    _, tsv_db, tsv_tables = mat_tsv
    assert tsv_db is not None and len(tsv_tables) == 1
    con = open_readonly_sqlite(tsv_db)
    try:
        total = con.execute(f'SELECT SUM("TotalAmount") FROM "{tsv_tables[0]}"').fetchone()[0]
    finally:
        con.close()
    assert total == pytest.approx(200.50)

    # 2. Multi-sheet Excel with cross-sheet join by Product_Name (no shared ID)
    xlsx_path = tmp_path / "pharmacy_workbook.xlsx"
    sales_df = pd.DataFrame({
        "Product_Name": ["Panadol", "Brufen"],
        "Quantity_Sold": [10, 5],
        "Total_Sales": [500.0, 250.0],
    })
    inv_df = pd.DataFrame({
        "Product_Name": ["Panadol", "Brufen"],
        "Stock_Quantity": [40, 8],
        "Reorder_Level": [20, 15],
    })
    with pd.ExcelWriter(xlsx_path) as writer:
        sales_df.to_excel(writer, sheet_name="sales_sheet", index=False)
        inv_df.to_excel(writer, sheet_name="inventory_sheet", index=False)

    rec_xlsx = SimpleNamespace(file_id="test_xlsx_1", file_path=str(xlsx_path), filename="pharmacy_workbook.xlsx")
    mat_xlsx = _materialize_tabular_file(rec_xlsx, tmp_path / "cache")
    assert mat_xlsx is not None
    _, xlsx_db, xlsx_tables = mat_xlsx
    assert xlsx_db is not None and len(xlsx_tables) == 2
    meta = inspect_schema_metadata({"wb": xlsx_db}, {"wb": xlsx_tables})
    rels = discover_relationships(meta["tables"])
    assert any("Product_Name" in r for r in rels)

    # 3. Standalone SQLite file materialization (read-only direct attach)
    sqlite_path = tmp_path / "standalone_store.db"
    with sqlite3.connect(sqlite_path) as con:
        con.execute("CREATE TABLE orders (id INTEGER, drug TEXT, amount REAL)")
        con.execute("INSERT INTO orders VALUES (1, 'Augmentin', 450.0)")
        con.commit()
    rec_sq = SimpleNamespace(file_id="test_sq_1", file_path=str(sqlite_path), filename="standalone_store.db")
    mat_sq = _materialize_tabular_file(rec_sq, tmp_path / "cache")
    assert mat_sq is not None
    _, sq_db, sq_tables = mat_sq
    assert Path(sq_db) == sqlite_path
    assert "orders" in sq_tables


def test_inventory_only_schema_blocks_sales_questions_cleanly(tmp_path):
    db_path = tmp_path / "inv_only.sqlite3"
    with sqlite3.connect(db_path) as con:
        con.execute("CREATE TABLE drugs (DrugID TEXT, DrugName TEXT, StockQuantity INTEGER, ReorderLevel INTEGER, UnitPrice REAL)")
        con.execute("INSERT INTO drugs VALUES ('DRG001', 'Paracetamol', 50, 20, 12.5)")
        con.commit()
    meta = inspect_schema_metadata({"inv": str(db_path)}, {"inv": ["drugs"]})
    missing = check_missing_schema_concepts("What were the total sales in January 2025?", meta)
    assert missing is not None
    assert "sales" in str(missing.get("answer", "")).lower()


def test_format_verified_sql_answer_no_false_top_result_without_order_by():
    cols = ["Category", "TotalSales"]
    rows = [("Analgesics", 500.0), ("Antibiotics", 1200.0)]
    no_order = format_verified_sql_answer(
        "Show sales by category",
        cols,
        rows,
        "SELECT Category, SUM(Amount) AS TotalSales FROM sales GROUP BY Category",
        {},
        [{"source_file": "sales.csv"}],
    )
    assert "Top result" not in no_order

    with_order = format_verified_sql_answer(
        "Which category has highest sales?",
        cols,
        list(reversed(rows)),
        "SELECT Category, SUM(Amount) AS TotalSales FROM sales GROUP BY Category ORDER BY TotalSales DESC",
        {},
        [{"source_file": "sales.csv"}],
    )
    assert "Top result" in with_order
    assert "Antibiotics" in with_order


def test_canonical_validation_accepts_heterogeneous_pharmacy_schemas():
    pack = PharmacyDomainPack()

    # Clinical / prescription CSV
    rx_df = pd.DataFrame({
        "PatientID": ["PAT001", "PAT002"],
        "PatientName": ["Ali Khan", "Sara Ahmed"],
        "MedicationPrescribed": ["Metformin 500mg", "Amoxicillin 250mg"],
        "PrescriptionDate": ["2025-01-10", "2025-01-12"],
        "Diagnosis": ["Diabetes", "Infection"],
    })
    prop = suggest_mapping(list(rx_df.columns), rx_df.to_dict("records"), pack)
    mapping = {s.source_column: s.canonical_field for s in prop.suggestions if getattr(s, "canonical_field", None)}
    mapped_rx = apply_mapping(rx_df, mapping, domain="pharmacy")
    errs_rx = [p for p in validate_core_dataframe(mapped_rx) if getattr(p, "severity", "error") == "error"]
    assert errs_rx == []

    # Invoice header table (InvoiceTotal / NetPayable, no line product_id)
    hdr_df = pd.DataFrame({
        "InvoiceNo": ["INV-001", "INV-002"],
        "SaleDate": ["2025-02-01", "2025-02-02"],
        "NetPayable": [1500.0, 2200.0],
        "PaymentMethod": ["Cash", "Card"],
    })
    prop_h = suggest_mapping(list(hdr_df.columns), hdr_df.to_dict("records"), pack)
    mapping_h = {s.source_column: s.canonical_field for s in prop_h.suggestions if getattr(s, "canonical_field", None)}
    mapped_h = apply_mapping(hdr_df, mapping_h, domain="pharmacy")
    errs_h = [p for p in validate_core_dataframe(mapped_h) if getattr(p, "severity", "error") == "error"]
    assert errs_h == []

    # Config / directory table (non-inventory metadata)
    cfg_df = pd.DataFrame({"ConfigKey": ["StoreName", "TaxRate"], "ConfigValue": ["Care Pharmacy", "17%"]})
    prop_c = suggest_mapping(list(cfg_df.columns), cfg_df.to_dict("records"), pack)
    mapping_c = {s.source_column: s.canonical_field for s in prop_c.suggestions if getattr(s, "canonical_field", None)}
    mapped_c = apply_mapping(cfg_df, mapping_c, domain="pharmacy")
    errs_c = [p for p in validate_core_dataframe(mapped_c) if getattr(p, "severity", "error") == "error"]
    assert errs_c == []


def test_pharmacy_business_intent_revenue_vs_units_and_supplier_ranking():
    assert detect_pharmacy_business_intent("What are the top 5 products by revenue?") == "top_revenue_products"
    assert detect_pharmacy_business_intent("What are the top 5 best selling medicines by units?") == "top_units_products"

    supplier_df = pd.DataFrame([
        {"txn_type": "supplier", "supplier_name": "Alpha Distributors", "balance": 50000.0, "amount": 50000.0},
        {"txn_type": "supplier", "supplier_name": "Beta Pharma", "balance": 120000.0, "amount": 120000.0},
        {"txn_type": "supplier", "supplier_name": "Gamma Meds", "balance": 25000.0, "amount": 25000.0},
    ])
    res = answer_pharmacy_business_question("Which suppliers have the highest balance payable?", supplier_df)
    assert res is not None
    assert "Beta Pharma" in res["answer"]
    assert "Alpha Distributors" in res["answer"]
    assert "| Rank |" in res["answer"]


def test_chat_language_detection_source_inquiry_and_advice_guard():
    chat = RAGChat()
    assert chat._detect_query_language("bussiness improve krne k liye suggestions do") == "roman_urdu"
    assert chat._detect_query_language("sab se ziada bikne wali medicines konsi hain?") == "roman_urdu"
    assert chat._detect_query_language("What are the total sales this month?") == "english"

    assert chat._is_data_source_inquiry("What tables and data sources are connected?") is True
    assert chat._is_data_source_inquiry("Which databases and files are loaded?") is True

    # Advice question mentioning "performance" must not trigger vague metric clarification
    assert analytics_request_guard("How can we improve our pharmacy sales performance?") is None
    assert "txn00001" in document_ids("Give me details for transaction TXN00001")
    assert "drg00042" in document_ids("Inspect drug DRG00042")


def test_advice_summary_prioritizes_sales_over_purchases_and_skips_flag_columns(tmp_path):
    sales_db = tmp_path / "sales.sqlite3"
    inv_db = tmp_path / "inventory.sqlite3"
    with sqlite3.connect(sales_db) as con:
        con.execute("CREATE TABLE tbl_21 (ID INTEGER, NET_AMOUNT REAL, PAID_AMOUNT REAL, BALANCE REAL)")
        con.execute("INSERT INTO tbl_21 VALUES (1, 10000.0, 9000.0, 1000.0)")
        con.commit()
    with sqlite3.connect(inv_db) as con:
        con.execute("CREATE TABLE tbl_14 (ID INTEGER, TOTAL_AMOUNT REAL, DISABLE_TAX INTEGER, ITEMS_PER_UNIT INTEGER)")
        con.execute("INSERT INTO tbl_14 VALUES (1, 50000.0, 1, 10)")
        con.commit()

    with patch(
        "app.rag.dynamic_sql_analyst._resolve_db_tables",
        return_value=({"inventory": str(inv_db), "sales": str(sales_db)}, {"inventory": ["tbl_14"], "sales": ["tbl_21"]}),
    ):
        summary = summarize_tabular_scope_for_advice(["sales", "inventory"], None)
    assert "tbl_21" in summary
    assert "DISABLE_TAX" not in summary
    assert "ITEMS_PER_UNIT" not in summary
    assert summary.index("tbl_21") < summary.index("tbl_14")


def test_db_uri_resolves_directly_from_home_facts_store(tmp_path):
    facts_dir = tmp_path / "home_facts"
    facts_dir.mkdir(parents=True, exist_ok=True)
    db_file = facts_dir / "customdb.sqlite3"
    with sqlite3.connect(db_file) as con:
        con.execute("CREATE TABLE tbl_SalesHeader (SaleID INTEGER, NetPayable REAL)")
        con.execute("INSERT INTO tbl_SalesHeader VALUES (1, 500.0)")
        con.commit()

    with patch("app.core.config.settings.storage_dir", str(tmp_path)):
        db_paths, db_tables = _resolve_db_tables(None, ["db://CustomDB"])
    assert "customdb" in {k.lower() for k in db_paths}
    key = next(k for k in db_paths if k.lower() == "customdb")
    assert db_tables[key] == ["tbl_SalesHeader"]


def test_dataset_overview_handles_sql_databases_and_followup_phrasing(tmp_path):
    from app.rag.chat import ChatRequest
    from app.rag.intent import is_dataset_overview_question

    assert is_dataset_overview_question("what types of data is this?") is True
    assert is_dataset_overview_question("what are you saying? I asked the type of data?") is True

    db_file = tmp_path / "demo_pos.sqlite3"
    with sqlite3.connect(db_file) as con:
        con.execute("CREATE TABLE tbl_SalesHeader (BillNo TEXT, InvoiceDate TEXT, NetTotalAmount REAL)")
        con.execute("INSERT INTO tbl_SalesHeader VALUES ('B1', '2026-07-01', 1200.0)")
        con.execute("CREATE TABLE tbl_Doctors (DoctorID INTEGER, Name TEXT)")
        con.execute("INSERT INTO tbl_Doctors VALUES (1, 'Dr. Ali')")
        con.commit()

    chat = RAGChat()
    req = ChatRequest(question="what types of data is this?", session_id="overview-db-test", domain="pharmacy", source_files=["db://DemoPOS"])
    with patch("app.rag.dynamic_sql_analyst._resolve_db_tables", return_value=({"DemoPOS": db_file}, {"DemoPOS": ["tbl_SalesHeader", "tbl_Doctors"]})), \
         patch("app.rag.chat.session_manager") as sm:
        sm.scope_signature.return_value = "src:db://DemoPOS"
        resp = chat._tabular_overview(req.question, req, 0.0)
    assert resp is not None
    assert "DemoPOS" in resp.answer
    assert "2 tables" in resp.answer
    assert "2 total rows" in resp.answer
    assert "tbl_SalesHeader" in resp.answer
    assert "tbl_Doctors" in resp.answer


def test_stream_preserves_custom_active_model_during_prose_fallback():
    from types import SimpleNamespace
    from app.rag.chat import ChatRequest

    chat = RAGChat()
    req = ChatRequest(question="Summarize the store SOP guidelines", session_id="stream-model-keep", domain="pharmacy", file_ids=["sop_doc"])
    fake_chunk = SimpleNamespace(
        text="Cold chain items must stay between 2C and 8C.",
        source_file="store_sop.txt",
        file_id="sop_doc",
        source_row=1,
        score=0.95,
        metadata={"source_file": "store_sop.txt"},
    )
    with patch("app.rag.chat.llm.model", "pharmacy-planner-v13:latest"), \
         patch("app.rag.chat.llm.is_online_mode", return_value=False), \
         patch.object(chat, "_resolve_request_chat_model", return_value="qwen2.5:3b"), \
         patch.object(chat, "_try_offline_dynamic_router", return_value=(None, True)), \
         patch.object(chat.kb, "search", return_value=[fake_chunk]), \
         patch("app.rag.chat.llm.chat_stream", return_value=iter(["Keep cold chain items at 2-8C."])), \
         patch("app.rag.chat.session_manager") as sm:
        sm.scope_signature.return_value = "id:sop_doc"
        sm.get_last_scope.return_value = None
        sm.get_history.return_value = []
        sm.get_last_assistant_turn.return_value = None
        events = [json.loads(line) for line in chat.ask_stream(req)]

    assert events
    assert events[0]["active_model"] == "pharmacy-planner-v13:latest"
    assert events[0]["generation_model"] == "qwen2.5:3b"


def test_single_period_total_sql_handles_singular_month_and_empty_month(tmp_path):
    from app.analytics.sql_reasoning import try_single_period_total_sql
    from app.rag.dynamic_sql_analyst import _execute_readonly_sql

    db_file = tmp_path / "monthly_pos.sqlite3"
    with sqlite3.connect(db_file) as con:
        con.execute("CREATE TABLE tbl_SalesHeader (BillNo TEXT, InvoiceDateTime TEXT, NetTotalAmount REAL, IsCancelled INTEGER)")
        con.execute("INSERT INTO tbl_SalesHeader VALUES ('B1', '2026-09-01 09:23:00', 361.0, 0)")
        con.execute("INSERT INTO tbl_SalesHeader VALUES ('B2', '2026-09-15 12:00:00', 1000.5, 0)")
        con.execute("INSERT INTO tbl_SalesHeader VALUES ('B3', '2026-09-20 14:00:00', 500.0, 1)")
        con.execute("INSERT INTO tbl_SalesHeader VALUES ('B4', '2026-08-10 10:00:00', 800.0, 0)")
        con.commit()

    db_paths = {"DemoDB": db_file}
    meta = inspect_schema_metadata(db_paths, {"DemoDB": ["tbl_SalesHeader"]})
    cite = lambda sql, period=None: [{"table_name": "tbl_SalesHeader", "source_file": "DemoDB"}]

    res = try_single_period_total_sql("tell me sale of september", db_paths, meta, _execute_readonly_sql, cite)
    assert res is not None
    assert res["values"]["total"] == pytest.approx(1361.50)
    assert res["values"]["record_count"] == 2
    assert "1,361.50" in res["answer"]

    res_roman = try_single_period_total_sql("september ki sale btao", db_paths, meta, _execute_readonly_sql, cite)
    assert res_roman is not None
    assert res_roman["values"]["total"] == pytest.approx(1361.50)

    res_empty = try_single_period_total_sql("tell me sale of february", db_paths, meta, _execute_readonly_sql, cite)
    assert res_empty is not None
    assert res_empty["values"]["total"] == 0.0
    assert "No recorded sales" in res_empty["answer"]


