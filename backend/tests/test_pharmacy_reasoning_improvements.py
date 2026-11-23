"""Regression and unseen-dataset verification tests for pharmacy RAG reasoning improvements."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd
import pytest

from app.analytics.dynamic_sql_analyst import (
    _execute_readonly_sql,
    _materialize_tabular_file,
    _normalize_dataframe_dates,
    answer_with_dynamic_sql,
)
from app.analytics.sql_reasoning import (
    check_missing_schema_concepts,
    detect_overlapping_product_ids,
    inspect_schema_metadata,
    sanitize_sqlite_syntax,
    try_compound_growth_and_stock_sql,
    try_multipart_summary_sql,
    try_period_comparison_sql,
)
from app.analytics.tabular_formatter import ensure_tabular_markdown
from app.ingestion.models import RetrievedChunk
from app.rag.chat import RAGChat
from app.rag.history import SessionManager
from app.rag.models import ChatRequest


def _build_unseen_pharmacy_db(db_path: Path) -> Path:
    """Create a completely unseen pharmacy SQLite schema with unfamiliar table & column names."""
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(
            """
            CREATE TABLE dispensing_orders (
                order_id TEXT PRIMARY KEY,
                sale_date TEXT,
                net_amount REAL,
                paid_amount REAL,
                balance_amount REAL,
                is_cancelled INTEGER DEFAULT 0
            );
            CREATE TABLE dispensing_lines (
                line_id INTEGER PRIMARY KEY,
                order_id TEXT,
                item_sku TEXT,
                item_name TEXT,
                sold_qty REAL,
                line_total REAL
            );
            CREATE TABLE formulary_stock (
                item_sku TEXT PRIMARY KEY,
                item_name TEXT,
                stock_qty REAL,
                reorder_level REAL
            );

            -- August 2026 orders (1 cancelled, 2 valid)
            INSERT INTO dispensing_orders VALUES ('ORD-01', '2026-08-05', 1000.0, 1000.0, 0.0, 0);
            INSERT INTO dispensing_orders VALUES ('ORD-02', '2026-08-18', 2000.0, 1500.0, 500.0, 0);
            INSERT INTO dispensing_orders VALUES ('ORD-03', '2026-08-20', 9999.0, 0.0, 9999.0, 1);

            -- September 2026 orders (active span: 2026-09-01 to 2026-09-10 = 10 active days)
            INSERT INTO dispensing_orders VALUES ('ORD-04', '2026-09-01', 2500.0, 2000.0, 500.0, 0);
            INSERT INTO dispensing_orders VALUES ('ORD-05', '2026-09-10', 1700.0, 1700.0, 0.0, 0);

            -- Sales lines:
            -- SKU-A (Amoxil): Aug=10, Sep=30 (grew! daily rate = 30/10 = 3/day), stock=24 -> 8.0 days (<14d) => MATCH!
            -- SKU-B (Panadol): Aug=20, Sep=40 (grew! daily rate = 40/10 = 4/day), stock=200 -> 50.0 days (>=14d) => NO MATCH
            -- SKU-C (Brufen): Aug=50, Sep=20 (declined!), stock=5 -> 2.5 days => NO MATCH (did not sell more)
            INSERT INTO dispensing_lines VALUES (1, 'ORD-01', 'SKU-A', 'Amoxil 500mg Cap', 10, 1000.0);
            INSERT INTO dispensing_lines VALUES (2, 'ORD-02', 'SKU-B', 'Panadol 500mg Tab', 20, 1000.0);
            INSERT INTO dispensing_lines VALUES (3, 'ORD-02', 'SKU-C', 'Brufen 400mg Tab', 50, 1000.0);
            INSERT INTO dispensing_lines VALUES (4, 'ORD-03', 'SKU-C', 'Brufen 400mg Tab', 999, 9999.0);
            INSERT INTO dispensing_lines VALUES (5, 'ORD-04', 'SKU-A', 'Amoxil 500mg Cap', 30, 2500.0);
            INSERT INTO dispensing_lines VALUES (6, 'ORD-05', 'SKU-B', 'Panadol 500mg Tab', 40, 1200.0);
            INSERT INTO dispensing_lines VALUES (7, 'ORD-05', 'SKU-C', 'Brufen 400mg Tab', 20, 500.0);

            INSERT INTO formulary_stock VALUES ('SKU-A', 'Amoxil 500mg Cap', 24, 30);
            INSERT INTO formulary_stock VALUES ('SKU-B', 'Panadol 500mg Tab', 200, 50);
            INSERT INTO formulary_stock VALUES ('SKU-C', 'Brufen 400mg Tab', 5, 20);
            """
        )
        conn.commit()
    finally:
        conn.close()
    return db_path


@pytest.mark.parametrize("question", [
    "Which products sold more units this month than last month and have less than two weeks of stock left?",
    "Which products sold more units in the latest month than the previous month and have less than two weeks of stock left?",
    "Which items increased unit sales month over month and have under 14 days of inventory left?",
])
def test_unseen_schema_compound_growth_and_stock_solver(tmp_path, question):
    """Verify multi-step compound query (MoM unit growth + <2 weeks stock) on an unseen schema."""
    db_path = _build_unseen_pharmacy_db(tmp_path / "unseen_rx.sqlite3")
    unrelated = tmp_path / "other.sqlite3"
    with sqlite3.connect(unrelated) as conn:
        conn.executescript("""
            CREATE TABLE sales_headers (order_id TEXT, sale_date TEXT, net_amount REAL);
            INSERT INTO sales_headers VALUES ('ORD-04', '2027-01-01', 10.0);
        """)
    db_paths = {"other": unrelated, "unseen_rx": db_path}
    db_tables = {
        "other": ["sales_headers"],
        "unseen_rx": ["dispensing_orders", "dispensing_lines", "formulary_stock"],
    }

    meta = inspect_schema_metadata(db_paths, db_tables)
    cites = lambda sql, period=None: [{"source": "unseen_rx", "table_name": "dispensing_lines", "snippet": str(period or "")}]

    res = try_compound_growth_and_stock_sql(
        question,
        db_paths,
        meta,
        _execute_readonly_sql,
        cites,
    )
    assert res is not None
    assert res["values"]["status"] == "ok"
    assert res["values"]["row_count"] == 1
    assert "Amoxil 500mg Cap" in res["answer"]
    assert "SKU-A" in res["answer"]
    assert "8 days" in res["answer"]
    # Panadol has 50 days of stock and Brufen declined — neither should appear
    assert "Panadol 500mg Tab" not in res["answer"]
    assert "Brufen 400mg Tab" not in res["answer"]
    assert len(res["sources"]) >= 1


def test_missing_compound_data_cannot_fall_through_to_date_or_model():
    from app.analytics.offline_query_intent import plan_and_answer_offline

    question = "Which products sold more units in the latest month than the previous month and have less than two weeks of stock left?"
    frame = pd.DataFrame({"date": ["2026-09-01", "2026-10-02"], "product": ["A", "A"], "qty": [1, 3]})
    date_answer = plan_and_answer_offline("What is the latest recorded date?", frame)
    assert "2026-10-02" in date_answer["answer"]
    assert plan_and_answer_offline(question, frame)["values"]["status"] == "unsupported"

    with patch("app.analytics.dynamic_sql_analyst._resolve_db_tables", return_value=({}, {})), \
         patch("app.analytics.dynamic_sql_analyst._call_ollama") as model:
        result = answer_with_dynamic_sql(question, [])
    model.assert_not_called()
    assert result["values"]["status"] == "unsupported"
    assert "on-hand stock" in result["answer"]


@pytest.mark.parametrize(
    ("model_outputs", "status", "reason"),
    [
        (["SELECT COUNT(*) AS order_count FROM source.dispensing_orders"], "ok", None),
        (["SELECT SUM(wrong_column) FROM source.dispensing_orders", "SELECT SUM(net_amount) AS total FROM source.dispensing_orders"], "ok", None),
        (["SELECT SUM(line_total) FROM source.dispensing_lines"], "unavailable", "query_validation_failed"),
        (["SELECT 42"], "unavailable", "query_validation_failed"),
        (["CLARIFY: Which measure should rank the suppliers?"], "needs_clarification", "ambiguous_request"),
        (["UNSUPPORTED: No supplier payment ledger is selected."], "unsupported", "No supplier payment ledger is selected."),
    ],
)
def test_interactive_sql_uses_only_selected_tables_and_bounded_repairs(tmp_path, model_outputs, status, reason):
    db_path = _build_unseen_pharmacy_db(tmp_path / "unseen_rx.sqlite3")
    db_scope = ({"source": db_path}, {"source": ["dispensing_orders"]})
    with patch("app.analytics.dynamic_sql_analyst._resolve_db_tables", return_value=db_scope), \
         patch("app.analytics.dynamic_sql_analyst._call_ollama", side_effect=model_outputs) as model:
        result = answer_with_dynamic_sql("Inspect the recorded orders", ["orders"], interactive=True)
    assert result["values"]["status"] == status
    assert result["values"].get("reason") == reason
    assert model.call_count == len(model_outputs)


def test_scoped_unfamiliar_wording_reaches_dynamic_sql_in_both_chat_modes():
    question = "Which vendor accounted for the largest portion of our procurement bill?"
    request = ChatRequest(question=question, session_id="unfamiliar-analytics", domain="pharmacy", file_ids=["selected"])
    chat = RAGChat()
    result = {"answer": "I cannot verify supplier identities in the selected data.", "values": {"status": "unsupported"}, "sources": []}
    with patch("app.rag.chat.llm.model", "pharmacy-planner-v13:latest"), \
         patch("app.rag.chat.session_manager") as history, \
         patch("app.analytics.fine_tuned_chat.answer", side_effect=AssertionError("Do not call a second planner")), \
         patch("app.analytics.dynamic_sql_analyst.answer_with_dynamic_sql", return_value=result) as dynamic:
        history.scope_signature.return_value = "id:selected"
        history.get_last_scope.return_value = None
        history.get_history.return_value = []
        assert chat.ask(request).answer == result["answer"]
        assert json.loads(next(chat.ask_stream(request)))["chunk"] == result["answer"]
    assert dynamic.call_count == 2
    assert dynamic.call_args.kwargs == {"interactive": True}


def test_interactive_distinct_count_validates_field_and_result_grain(tmp_path):
    db_path = _build_unseen_pharmacy_db(tmp_path / "unseen_rx.sqlite3")
    db_scope = ({"source": db_path}, {"source": ["dispensing_lines"]})
    question = "How many different item names appear in the selected lines?"
    with patch("app.analytics.dynamic_sql_analyst._resolve_db_tables", return_value=db_scope), \
         patch("app.analytics.dynamic_sql_analyst._call_ollama") as model:
        model.return_value = "DISTINCT_COUNT: source.dispensing_lines.item_name"
        result = answer_with_dynamic_sql(question, ["lines"], interactive=True)
        assert result["values"]["status"] == "ok"
        assert result["values"]["row_count"] == 1
        assert "3" in result["answer"]

        model.return_value = "SELECT COUNT(DISTINCT item_name) FROM source.dispensing_lines GROUP BY item_name"
        result = answer_with_dynamic_sql(question, ["lines"], interactive=True)
        assert result["values"]["reason"] == "query_did_not_match_request"


def test_unseen_schema_period_comparison_and_multipart_summary(tmp_path):
    """Verify exact period comparison (excluding cancelled orders) and multi-part summary on unseen schema."""
    db_path = _build_unseen_pharmacy_db(tmp_path / "unseen_rx.sqlite3")
    db_paths = {"unseen_rx": db_path}
    db_tables = {"unseen_rx": ["dispensing_orders", "dispensing_lines", "formulary_stock"]}

    meta = inspect_schema_metadata(db_paths, db_tables)
    cites = lambda sql, period=None: [{"source": "unseen_rx", "table_name": "dispensing_orders", "snippet": str(period or "")}]

    # Aug 2026 valid = 1000 + 2000 = 3000 (ORD-03 cancelled excluded!)
    # Sep 2026 valid = 2500 + 1700 = 4200
    # Delta = +1200, Pct = +40.00%
    cmp_res = try_period_comparison_sql(
        "Compare total sales revenue between August 2026 and September 2026 and show the percentage change.",
        db_paths,
        meta,
        _execute_readonly_sql,
        cites,
    )
    assert cmp_res is not None
    assert cmp_res["values"]["p1"] == pytest.approx(3000.0)
    assert cmp_res["values"]["p2"] == pytest.approx(4200.0)
    assert cmp_res["values"]["change_amount"] == pytest.approx(1200.0)
    assert cmp_res["values"]["pct_change"] == pytest.approx(40.0)
    assert "+40.00%" in cmp_res["answer"]

    # Multi-part summary: 4 non-cancelled bills, total net=7200, balance=1000
    mp_res = try_multipart_summary_sql(
        "How many non-cancelled bills are there, what is the total net sales revenue, and what is the total outstanding balance?",
        db_paths,
        meta,
        _execute_readonly_sql,
        cites,
    )
    assert mp_res is not None
    metrics = mp_res["values"]["metrics"]
    assert metrics["Non-Cancelled Bills"] == 4
    assert metrics["Total Net Sales Revenue"] == pytest.approx(7200.0)
    assert metrics["Total Outstanding Balance"] == pytest.approx(1000.0)


def test_missing_schema_concepts_fail_closed(tmp_path):
    """Verify missing columns (suppliers / delivery lead time) fail closed with exact explanation."""
    db_path = _build_unseen_pharmacy_db(tmp_path / "unseen_rx.sqlite3")
    meta = inspect_schema_metadata({"unseen_rx": db_path}, {"unseen_rx": ["dispensing_orders"]})

    res = check_missing_schema_concepts("Which suppliers had the longest delivery lead time?", meta)
    assert res is not None
    assert res["values"]["status"] == "unsupported"
    assert "supplier" in res["answer"].casefold()
    assert "delivery" in res["answer"].casefold() or "lead-time" in res["answer"].casefold()


def test_overlapping_product_ids_across_sources_detected_and_not_merged(tmp_path):
    """When two sources reuse Product_ID=101 for DIFFERENT medicines, detect conflict and join safely by name."""
    sales_csv = tmp_path / "branch_sales.csv"
    stock_csv = tmp_path / "branch_stock.csv"

    pd.DataFrame([
        {"Bill_No": "B1", "Sale_Date": "15/08/2026", "Product_ID": "101", "Product_Name": "Panadol 500mg", "Qty": 10, "Amount": 500},
        {"Bill_No": "B2", "Sale_Date": "05/09/2026", "Product_ID": "101", "Product_Name": "Panadol 500mg", "Qty": 30, "Amount": 1500},
        {"Bill_No": "B3", "Sale_Date": "14/09/2026", "Product_ID": "101", "Product_Name": "Panadol 500mg", "Qty": 10, "Amount": 500},
    ]).to_csv(sales_csv, index=False)

    # Same Product_ID=101 is Augmentin here, while Panadol is Product_ID=999 with low stock (20 units -> 5 days)!
    pd.DataFrame([
        {"Product_ID": "101", "Product_Name": "Augmentin 625mg", "Stock": 500},
        {"Product_ID": "999", "Product_Name": "Panadol 500mg", "Stock": 20},
    ]).to_csv(stock_csv, index=False)

    rec1 = SimpleNamespace(file_id="f_sales", file_path=str(sales_csv))
    rec2 = SimpleNamespace(file_id="f_stock", file_path=str(stock_csv))
    cache_dir = tmp_path / "cache"
    db1, p1, t1 = _materialize_tabular_file(rec1, cache_dir)
    db2, p2, t2 = _materialize_tabular_file(rec2, cache_dir)

    db_paths = {db1: p1, db2: p2}
    db_tables = {db1: t1, db2: t2}
    meta = inspect_schema_metadata(db_paths, db_tables)

    # Overlap warning must fire for Product_ID=101
    assert len(meta["overlap_warnings"]) >= 1
    assert "101" in meta["overlap_warnings"][0]

    # Compound solver must join by product name (Panadol -> 20 stock, 5 days left), NOT by ID 101 (Augmentin -> 500 stock)!
    cites = lambda sql, period=None: [{"source": "branch_sales.csv", "table_name": "branch_sales", "snippet": ""}]
    res = try_compound_growth_and_stock_sql(
        "Which products sold more units this month than last month and have less than two weeks of stock left?",
        db_paths,
        meta,
        _execute_readonly_sql,
        cites,
    )
    assert res is not None
    assert res["values"]["row_count"] == 1
    assert "Panadol 500mg" in res["answer"]
    assert "20" in res["answer"]
    assert "Augmentin" not in res["answer"]


def test_source_switch_isolates_followup_history(tmp_path):
    """Switching selected file_ids in the same session must NOT carry over prior-source entities/dates."""
    sm = SessionManager()
    sm.storage_path = str(tmp_path / "sessions")
    Path(sm.storage_path).mkdir(parents=True, exist_ok=True)

    scope_a = sm.scope_signature(["file_a"], None)
    scope_b = sm.scope_signature(["file_b"], None)
    assert scope_a != scope_b

    sm.append_turn("sess-1", "user", "What were top 3 products in October 2026?", domain="pharmacy", scope=scope_a)
    sm.append_turn("sess-1", "assistant", "Exforge: 3,575.11", domain="pharmacy", scope=scope_a)

    # Same scope carries history
    assert len(sm.get_history("sess-1", scope=scope_a)) == 2
    # Switched scope isolates history (0 prior turns from scope_a)
    assert len(sm.get_history("sess-1", scope=scope_b)) == 0
    assert sm.get_last_scope("sess-1") == scope_a

    # _rewrite_follow_up must NOT rewrite when scope switched
    with patch("app.rag.chat.session_manager", sm):
        rewritten = RAGChat._rewrite_follow_up("What about that month?", "sess-1", current_scope=scope_b)
        assert rewritten == "What about that month?"


def test_streaming_and_non_streaming_parity_on_priority_sql(tmp_path):
    """Both ask() and ask_stream() must return identical verified answers and citations on compound queries."""
    db_path = _build_unseen_pharmacy_db(tmp_path / "unseen_rx.sqlite3")
    chat = RAGChat()
    req = ChatRequest(
        question="Compare total sales revenue between August 2026 and September 2026 and show the percentage change.",
        session_id="parity-test",
        domain="pharmacy",
        file_ids=["unseen_orders"],
    )

    fake_res = {
        "answer": "**Total Sales Revenue increased by PKR 1,200.00 (+40.00%)** from **2026-08** (PKR 3,000.00) to **2026-09** (PKR 4,200.00).",
        "values": {"status": "ok", "engine": "dynamic_sql_comparison", "p1": 3000.0, "p2": 4200.0, "pct_change": 40.0},
        "sources": [{"source_file": "unseen_rx", "source_row": None, "label": "dispensing_orders (2026-08 vs 2026-09)"}],
    }
    with patch("app.analytics.dynamic_sql_analyst.answer_with_dynamic_sql", return_value=fake_res), \
         patch("app.rag.chat.llm") as mock_llm, \
         patch("app.rag.chat.session_manager") as mock_sm:
        mock_llm.model = "qwen2.5:3b"
        mock_sm.scope_signature.return_value = "id:unseen_orders"
        mock_sm.get_last_scope.return_value = None
        mock_sm.get_history.return_value = []

        non_stream = chat.ask(req)
        stream_events = [json.loads(line) for line in chat.ask_stream(req)]

    assert non_stream.answer == fake_res["answer"]
    assert len(non_stream.sources) == 1
    assert "dispensing_orders" in non_stream.sources[0].label
    assert len(stream_events) == 1
    assert stream_events[0]["chunk"] == non_stream.answer
    assert "dispensing_orders" in stream_events[0]["sources"][0]["label"]
    assert stream_events[0]["computed_values"]["pct_change"] == 40.0


def test_direct_record_answer_no_unbound_local_error():
    """Verify _direct_record_answer initializes `requested` cleanly for non-total exact-ID queries."""
    chunk = RetrievedChunk(
        text="Sale ID: SALE-10001. Customer: Shahid Saeed. Product Name: Sitagliptin 50mg. Quantity: 5.",
        metadata={"invoice_id": "SALE-10001", "source_row": 1},
        score=0.1,
    )
    ans, matched = RAGChat._direct_record_answer("Who is the customer on SALE-10001?", [chunk])
    assert ans is not None
    assert "Shahid Saeed" in ans
    assert len(matched) == 1


def test_tabular_formatter_ignores_internal_intent_plan():
    """Verify ensure_tabular_markdown does not render internal intent_plan metadata as a user table."""
    ans = "The latest recorded date is 2026-10-22."
    vals = {
        "status": "ok",
        "intent_plan": {"planner": "offline_schema_intent_v1", "op": "date_extreme", "field": "date"},
    }
    out = ensure_tabular_markdown(ans, vals, "latest date")
    assert out == ans
    assert "offline_schema_intent_v1" not in out


def test_sanitize_sqlite_syntax_and_date_normalization():
    """Verify PostgreSQL/MySQL syntax sanitization and non-ISO CSV date normalization."""
    bad_sql = "SELECT EXTRACT(YEAR FROM sale_date), DATEDIFF('day', d1, d2) FROM t WHERE name ILIKE '%panadol%' AND d1 < NOW()"
    fixed = sanitize_sqlite_syntax(bad_sql)
    assert "strftime('%Y', sale_date)" in fixed
    assert "julianday(d2) - julianday(d1)" in fixed
    assert "ILIKE" not in fixed
    assert "DATETIME('now')" in fixed

    df = pd.DataFrame({"Sale_Date": ["15/08/2026", "20/09/2026"], "Amount": [100, 200]})
    norm = _normalize_dataframe_dates(df)
    assert norm["Sale_Date"].tolist() == ["2026-08-15", "2026-09-20"]


def test_schema_pruning_keeps_relevant_tables_and_join_neighbors():
    """Verify _prune_schema_for_question trims large schemas while preserving join neighbors."""
    from app.analytics.dynamic_sql_analyst import _prune_schema_for_question

    schema_meta = {
        "tables": [
            {"fq_plain": "db.tbl_SalesHeader", "table": "tbl_SalesHeader", "role": "sales_headers", "cols": ["BillNo", "InvoiceDateTime", "NetTotalAmount"]},
            {"fq_plain": "db.tbl_SalesDetails", "table": "tbl_SalesDetails", "role": "sales_lines", "cols": ["BillNo", "ProductCode", "ProductName", "Quantity", "Amount"]},
            {"fq_plain": "db.tbl_Products", "table": "tbl_Products", "role": "products", "cols": ["Code", "Name", "CurrentStockUnits"]},
            {"fq_plain": "db.tbl_Suppliers", "table": "tbl_Suppliers", "role": "suppliers", "cols": ["SupplierID", "Name", "City"]},
            {"fq_plain": "db.tbl_Doctors", "table": "tbl_Doctors", "role": "doctors", "cols": ["DoctorID", "Name", "Hospital"]},
            {"fq_plain": "db.tbl_Config", "table": "tbl_Config", "role": "generic", "cols": ["ConfigID", "TerminalID", "PrinterName"]},
            {"fq_plain": "db.tbl_AuditLog", "table": "tbl_AuditLog", "role": "generic", "cols": ["LogID", "Event", "CreatedAt"]},
        ],
        "relationships": [
            "db.tbl_SalesDetails.BillNo = db.tbl_SalesHeader.BillNo",
            "db.tbl_SalesDetails.ProductCode = db.tbl_Products.Code",
        ],
    }
    schema_text = "\n".join(
        [f"{t['fq_plain']} (100 rows): {', '.join(t['cols'])}" for t in schema_meta["tables"]]
        + ["Relationships: " + "; ".join(schema_meta["relationships"])]
    )
    pruned = _prune_schema_for_question("Top 3 products by sales revenue in September 2026", schema_text, schema_meta, max_tables=3)
    assert "db.tbl_SalesHeader" in pruned
    assert "db.tbl_SalesDetails" in pruned
    assert "db.tbl_Products" in pruned
    assert "db.tbl_Config" not in pruned
    assert "db.tbl_AuditLog" not in pruned
    assert "Relationships:" in pruned


def test_deterministic_period_swap_followup_without_llm(tmp_path):
    """Verify 'What about October 2026?' swaps the period deterministically in 0ms without calling Ollama."""
    sm = SessionManager()
    sm.storage_path = str(tmp_path / "sessions")
    Path(sm.storage_path).mkdir(parents=True, exist_ok=True)
    scope = sm.scope_signature(["ppos"], None)
    sm.append_turn("swap-sess", "user", "What were the top 3 products by revenue in September 2026?", domain="pharmacy", scope=scope)
    sm.append_turn("swap-sess", "assistant", "Januvia: 7,500", domain="pharmacy", scope=scope)

    with patch("app.rag.chat.session_manager", sm), \
         patch.object(RAGChat, "_llm_rewrite_with_context", side_effect=AssertionError("Should not call LLM rewriter")):
        rewritten = RAGChat._rewrite_follow_up("What about October 2026?", "swap-sess", current_scope=scope)
    assert rewritten == "What were the top 3 products by revenue in October 2026?"


def test_chat_stream_emits_keepalive_while_computing():
    """Verify /api/chat/stream emits keepalive frames when the backend is busy computing."""
    import queue as _q
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.api.chat import router

    app = FastAPI()
    app.include_router(router)

    def _slow_stream(_req):
        import time
        time.sleep(0.15)
        yield json.dumps({"chunk": "Verified answer", "route": "analytics", "sources": []}) + "\n"

    orig_get = _q.Queue.get
    def _fast_timeout_get(self, block=True, timeout=None):
        return orig_get(self, block=block, timeout=0.05 if timeout == 5.0 else timeout)

    with patch("app.api.chat.validate_chat_scope"), \
         patch("app.api.chat.rag_chat.ask_stream", side_effect=_slow_stream), \
         patch.object(_q.Queue, "get", _fast_timeout_get):
        resp = TestClient(app).post("/api/chat/stream", json={"question": "test", "session_id": "ka-1", "domain": "pharmacy"})

    assert resp.status_code == 200
    frames = [json.loads(line) for line in resp.text.splitlines() if line.strip()]
    assert any(f.get("type") == "keepalive" for f in frames)
    assert any(f.get("chunk") == "Verified answer" for f in frames)
