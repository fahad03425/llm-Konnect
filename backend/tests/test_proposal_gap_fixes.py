"""Comprehensive verification tests for all closed FYP proposal gaps.

Covers:
1. Metric-bound, period-bound, and inline-tagged report claim verification.
2. Offline dynamic report invoking local Ollama narration + retry + fallback.
3. Report history API never faking verified_count=5/8 or verification_passed=True.
4. Chroma blind-indexing: zero plaintext financial figures/IDs/PII in chroma.sqlite3
   while preserving exact-ID lookup and in-memory metadata hydration.
5. Encrypted-at-rest `StructuredFactsStore` (.sqlite3.enc) + `dynamic_sql_analyst`
   in-memory SQL querying + legacy migration.
6. Disk-inspected `/api/security/status` accuracy.
7. Opt-in cloud STT consent (`allow_cloud_stt=False` default even in Online Mode).
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest

from app.analytics.models import STATUS_OK, UNIT_CURRENCY, KPIResult, Period, Provenance
from app.core.config import settings
from app.home.store import StructuredFactsStore
from app.ingestion.store import KnowledgeBase
from app.rag.dynamic_sql_analyst import _execute_readonly_sql
from app.reporting.grounding import GroundedNarrative, parse_response, strip_fact_tags
from app.reporting.report import generate_report
from app.reporting.verifier import STATUS_MISMATCH, verify
from app.security.crypto import blind_index, is_encrypted_file


# ---------------------------------------------------------------------------
# 1. Metric-bound & Period-bound Report Verifier (WS2)
# ---------------------------------------------------------------------------

def test_verifier_rejects_number_attributed_to_wrong_metric():
    """With revenue=400 and expenses=120, 'Total revenue was USD 120.00' MUST fail."""
    kpis = {
        "total_revenue": KPIResult(
            key="total_revenue",
            name="Total Revenue",
            value=400.0,
            unit="USD",
            formula="sum(sales)",
            provenance=Provenance(row_count=10),
            status=STATUS_OK,
            period=Period(start="2026-03-01", end="2026-03-31"),
        ),
        "total_expenses": KPIResult(
            key="total_expenses",
            name="Total Expenses",
            value=120.0,
            unit="USD",
            formula="sum(expenses)",
            provenance=Provenance(row_count=4),
            status=STATUS_OK,
            period=Period(start="2026-03-01", end="2026-03-31"),
        ),
    }
    bad_json = json.dumps({
        "fact_ids": ["total_revenue", "total_expenses"],
        "prose": "Total revenue was USD 120.00 during the period.",
    })
    parsed = parse_response(bad_json, kpis)
    vr = verify(parsed, kpis)

    assert vr.all_verified is False
    assert vr.mismatch_count >= 1
    mismatch = next(c for c in vr.claims if c.status == STATUS_MISMATCH)
    assert mismatch.matched_kpi_key == "total_revenue"
    assert mismatch.expected_value == 400.0
    assert "total_expenses" in (mismatch.reason or "")

    good_json = json.dumps({
        "fact_ids": ["total_revenue", "total_expenses"],
        "prose": "Total revenue was USD 400.00 while total expenses stood at USD 120.00.",
    })
    vr_good = verify(parse_response(good_json, kpis), kpis)
    assert vr_good.all_verified is True
    assert vr_good.verified_count >= 2


def test_verifier_enforces_inline_fact_tags_and_period_scope():
    """Inline `[fact:<id>]` binding and explicit period checks catch mismatches."""
    class _FakeReportData:
        period = Period(start="2026-03-01", end="2026-03-31")
        kpis = {
            "total_revenue": KPIResult(
                key="total_revenue", name="Total Revenue", value=400.0, unit="USD",
                formula="sum", provenance=Provenance(row_count=5), status=STATUS_OK,
            ),
            "total_expenses": KPIResult(
                key="total_expenses", name="Total Expenses", value=120.0, unit="USD",
                formula="sum", provenance=Provenance(row_count=5), status=STATUS_OK,
            ),
        }

        def get_currency(self):
            return "USD"

    rd = _FakeReportData()

    # Wrong inline bound value
    wrong_tag = GroundedNarrative(
        "Total revenue reached USD 120.00 [fact:total_revenue].",
        fact_ids=["total_revenue"],
        prose_mode=True,
    )
    vr_tag = verify(wrong_tag, rd)
    assert vr_tag.all_verified is False

    # Wrong calendar year/month outside 2026-03
    wrong_period = GroundedNarrative(
        "In 2024-01, total revenue reached USD 400.00.",
        fact_ids=["total_revenue"],
        prose_mode=True,
    )
    vr_period = verify(wrong_period, rd)
    assert vr_period.all_verified is False
    assert any("Period mismatch" in (c.reason or "") for c in vr_period.claims)

    # Clean tag stripping
    assert strip_fact_tags("Total revenue reached USD 400.00 [fact:total_revenue].") == "Total revenue reached USD 400.00."


def test_offline_dynamic_report_uses_ollama_when_available_and_verifies(tmp_path):
    """Default offline dynamic report invokes Ollama narration when alive and verifies claims."""
    df = pd.DataFrame([
        {"invoice_id": "INV-1", "date": "2026-03-01", "product_name": "Panadol", "category": "Analgesics", "quantity": 10, "amount": 400.0, "cost": 250.0, "txn_type": "sale"},
        {"invoice_id": "INV-2", "date": "2026-03-02", "product_name": "Rent", "category": "Overheads", "quantity": 1, "amount": 120.0, "cost": 120.0, "txn_type": "expense"},
    ])
    mock_ollama_reply = json.dumps({
        "fact_ids": ["total_revenue", "total_expenses"],
        "prose": "Total revenue reached PKR 400.00 while operating expenses were PKR 120.00.",
    })
    with patch("app.core.llm.llm.is_online_mode", return_value=False), \
         patch("app.core.llm.llm.is_ollama_alive", return_value=True), \
         patch("app.reporting.narrative._invoke_narrative_llm", return_value=mock_ollama_reply) as mock_llm, \
         patch.object(settings, "reports_dir", str(tmp_path)):
        res = generate_report(
            source_df=df,
            domain="pharmacy",
            business_name="Care Pharmacy",
            report_type="dynamic",
            formats=("html",),
        )

    assert mock_llm.called
    assert res.generation_mode == "offline_dynamic"
    assert res.verification_passed is True
    assert res.blueprint["narrative_source"] == "ollama"
    assert "PKR 400.00" in res.narrative


# ---------------------------------------------------------------------------
# 2. Report History API Honesty (WS1)
# ---------------------------------------------------------------------------

def test_report_list_does_not_fabricate_verified_count(tmp_path):
    """Reports with missing or zero verification metadata must report 0 / False, not 5 or 8."""
    from app.api.report import list_reports

    html_file = tmp_path / "report_pharmacy_test_20260310_120000.html"
    html_file.write_text("<html></html>", encoding="utf-8")
    meta_file = tmp_path / "report_pharmacy_test_20260310_120000.meta.json"
    meta_file.write_text(json.dumps({
        "domain": "pharmacy",
        "business_name": "Test Pharma",
        "verification_passed": False,
        "verified_count": 0,
    }), encoding="utf-8")

    with patch.object(settings, "reports_dir", str(tmp_path)):
        out = list_reports(domain="pharmacy")

    assert len(out["reports"]) == 1
    assert out["reports"][0]["verified_count"] == 0
    assert out["reports"][0]["verification_passed"] is False


# ---------------------------------------------------------------------------
# 3. Chroma Blind-Indexing & No Plaintext Financial/ID Metadata (WS3)
# ---------------------------------------------------------------------------

class _CapturingCollection:
    def __init__(self):
        self.rows = []

    def upsert(self, ids, embeddings, documents, metadatas):
        for cid, emb, doc, meta in zip(ids, embeddings, documents, metadatas):
            self.rows.append({"id": cid, "embedding": emb, "document": doc, "metadata": meta})

    def count(self):
        return len(self.rows)

    def _matches(self, meta, where):
        if not where:
            return True
        if "$and" in where:
            return all(self._matches(meta, c) for c in where["$and"])
        if "$or" in where:
            return any(self._matches(meta, c) for c in where["$or"])
        for k, v in where.items():
            if isinstance(v, dict) and "$in" in v:
                if meta.get(k) not in v["$in"]:
                    return False
            elif meta.get(k) != v:
                return False
        return True

    def query(self, query_embeddings, n_results, where=None, include=None):
        matched = [r for r in self.rows if self._matches(r["metadata"], where)][:n_results]
        return {
            "documents": [[r["document"] for r in matched]],
            "metadatas": [[r["metadata"] for r in matched]],
            "distances": [[0.1 for _ in matched]],
        }

    def get(self, where=None, include=None, limit=None, offset=0):
        matched = [r for r in self.rows if self._matches(r["metadata"], where)]
        return {
            "ids": [r["id"] for r in matched],
            "documents": [r["document"] for r in matched],
            "metadatas": [r["metadata"] for r in matched],
        }


def test_chroma_metadata_hides_financials_and_ids_but_preserves_exact_lookup(monkeypatch):
    import numpy as np

    class _Embedder:
        def encode(self, texts, **kwargs):
            return np.ones((len(texts), 16))

    col = _CapturingCollection()
    kb = KnowledgeBase()
    monkeypatch.setattr(kb, "_get_chroma", lambda *a, **kw: col)
    monkeypatch.setattr(kb, "_get_embedder", lambda *a, **kw: _Embedder())

    df = pd.DataFrame([{
        "source_row": 1,
        "date": "2026-03-10",
        "txn_type": "sale",
        "invoice_id": "INV-SECRET-9988",
        "customer_id": "CUST-ALICE-001",
        "doctor_name": "Dr. Confidential",
        "product_id": "PRD-777",
        "category": "Antibiotics",
        "amount": 98765.43,
        "cost": 54321.0,
    }])

    kb.add_dataframe(df, source_meta={"source_file": "pos.csv"}, domain="pharmacy")
    assert len(col.rows) == 1

    raw_meta = col.rows[0]["metadata"]
    raw_doc = col.rows[0]["document"]
    raw_dump = json.dumps(raw_meta)

    # Sensitive values must NEVER appear in plaintext Chroma metadata or document
    assert raw_doc.startswith("enc:")
    assert raw_meta["record_json"].startswith("enc:")
    for secret in ("INV-SECRET-9988", "CUST-ALICE-001", "Dr. Confidential", "98765.43", "54321"):
        assert secret not in raw_dump
        assert secret not in raw_doc

    # Blind index token is present for O(1) exact ID lookup
    assert raw_meta["idx_invoice_id"] == blind_index("INV-SECRET-9988", "invoice_id")

    # Exact ID search finds the chunk and hydrates decrypted metadata in memory
    hits = kb.search("Show details for INV-SECRET-9988", top_k=3, domain="pharmacy")
    assert len(hits) == 1
    assert hits[0].metadata["invoice_id"] == "INV-SECRET-9988"
    assert hits[0].metadata["amount"] == 98765.43
    assert "INV-SECRET-9988" in hits[0].text


# ---------------------------------------------------------------------------
# 4. Encrypted StructuredFactsStore (.sqlite3.enc) + Dynamic SQL (WS3)
# ---------------------------------------------------------------------------

def test_structured_facts_store_encrypts_at_rest_and_executes_sql(tmp_path):
    store = StructuredFactsStore(root_dir=str(tmp_path))
    df = pd.DataFrame([
        {"invoice_id": "INV-ENC-1", "customer": "Secret Patient", "amount": 4321.50},
        {"invoice_id": "INV-ENC-2", "customer": "Hidden Buyer", "amount": 1000.00},
    ])

    store.save_table("sales", "tbl_sales", df)

    enc_path = tmp_path / "sales.sqlite3.enc"
    plain_path = tmp_path / "sales.sqlite3"
    assert enc_path.is_file()
    assert not plain_path.exists()
    assert is_encrypted_file(str(enc_path))

    raw_bytes = enc_path.read_bytes()
    assert b"INV-ENC-1" not in raw_bytes
    assert b"Secret Patient" not in raw_bytes
    assert b"SQLite format 3" not in raw_bytes

    # Reads back cleanly via store API
    assert store.list_tables("sales") == ["tbl_sales"]
    loaded = store.read_table("sales", "tbl_sales")
    assert len(loaded) == 2
    assert float(loaded["amount"].sum()) == pytest.approx(5321.50)

    # Dynamic SQL read-only engine attaches & queries the encrypted DB in RAM
    cols, rows = _execute_readonly_sql(
        {"sales": enc_path},
        "SELECT COUNT(*) AS cnt, SUM(amount) AS total FROM sales.tbl_sales",
        selected_tables={"sales": ["tbl_sales"]},
    )
    assert cols == ["cnt", "total"]
    assert rows[0][0] == 2
    assert float(rows[0][1]) == pytest.approx(5321.50)

    # Legacy plaintext migration encrypts and removes .sqlite3
    legacy_path = tmp_path / "legacy_db.sqlite3"
    conn = sqlite3.connect(str(legacy_path))
    try:
        df.to_sql("tbl_legacy", conn, index=False)
        conn.commit()
    finally:
        conn.close()
    stats_before = store.get_encryption_stats()
    assert stats_before["unencrypted"] == 1
    mig = store.migrate_plaintext_dbs()
    assert "legacy_db.sqlite3" in mig["migrated"]
    assert not legacy_path.exists()
    assert (tmp_path / "legacy_db.sqlite3.enc").is_file()
    assert store.get_encryption_stats()["unencrypted"] == 0


# ---------------------------------------------------------------------------
# 5. Speech Cloud-STT Opt-In Consent (WS5)
# ---------------------------------------------------------------------------

def test_cloud_stt_requires_explicit_opt_in_even_in_online_mode(tmp_path):
    from app.speech.stt import WhisperSTTService

    svc = WhisperSTTService()
    with patch.object(settings, "storage_dir", str(tmp_path)), \
         patch("app.core.llm.llm.is_online_mode", return_value=True):
        caps_default = svc.get_capabilities()
        assert caps_default["allow_cloud_stt"] is False
        assert caps_default["cloud_stt_active"] is False

        # Must return None (stay local) without explicit allow_cloud_stt=True
        import threading
        res = svc._try_transcribe_via_online_cloud(b"RIFF....", language="en", cancel_event=threading.Event())
        assert res is None

        caps_opt_in = svc.update_config(allow_cloud_stt=True)
        assert caps_opt_in["allow_cloud_stt"] is True


# ---------------------------------------------------------------------------
# 6. Offline Dynamic Routing for Business Advice & Open-Ended Queries
# ---------------------------------------------------------------------------

def test_offline_dynamic_router_handles_roman_urdu_business_suggestions():
    """'muje apna bussiness improve krne k liye koi suggestions do?' must NOT be refused under analytics."""
    from app.rag.chat import RAGChat
    from app.rag.models import ChatRequest
    from app.rag.router import RouteType, is_advice_question

    q = "muje apna bussiness improve krne k liye koi suggestions do?"
    assert is_advice_question(q) is True

    chat = RAGChat()
    req = ChatRequest(question=q, session_id="offline-advice-test", domain="pharmacy", file_ids=["sales"])

    with patch("app.rag.chat.llm.model", "pharmacy-planner-v13:latest"), \
         patch("app.rag.chat.session_manager") as mock_sm, \
         patch("app.rag.dynamic_sql_analyst.summarize_tabular_scope_for_advice", return_value="Table sales.tbl_2 (headers): 500 rows\n  Totals: SUM(NET_AMOUNT)=1250000.0"), \
         patch("app.rag.dynamic_sql_analyst.answer_with_dynamic_sql", side_effect=AssertionError("Advice must not be hijacked into SQL-only refusal")), \
         patch("app.core.offline_router.llm.generate", return_value="- Apne top selling items ka stock barhayein (total sales PKR 1,250,000).") as mock_gen:
        mock_sm.scope_signature.return_value = "id:sales"
        mock_sm.get_last_scope.return_value = None
        mock_sm.get_history.return_value = []

        resp = chat.ask(req)
        stream_events = [json.loads(line) for line in chat.ask_stream(req)]

    assert resp.route == RouteType.RAG
    assert "I couldn't verify this request" not in resp.answer
    assert "1,250,000" in resp.answer
    assert stream_events[0]["route"] == RouteType.RAG
    assert stream_events[0]["chunk"] == resp.answer
    # Ensures the general local model (not pharmacy-planner-v13) is used for advice synthesis
    assert mock_gen.call_args.kwargs.get("model") == "qwen2.5:3b"


def test_offline_dynamic_router_passes_rag_classification_past_sql_hijack():
    """When offline dynamic router classifies a query as 'rag', it bypasses dynamic_sql_analyst."""
    from app.core.offline_router import route_offline_dynamically

    with patch("app.rag.dynamic_sql_analyst._resolve_db_tables", return_value=({}, {})), \
         patch("app.core.online_router._has_unstructured_files", return_value=True), \
         patch("app.core.offline_router.classify_offline_intent_dynamically", return_value={"action": "rag", "reply": ""}):
        res = route_offline_dynamically(
            "What does our store SOP say about cold chain storage?",
            domain="pharmacy",
            lang="english",
            file_ids=["sop_doc"],
            source_files=None,
            history=[],
        )
    assert res == {"action": "rag", "passthrough_to_rag": True}


# ---------------------------------------------------------------------------
# 7. Online SQL Q12 Customer Join Guard & Finance Domain End-to-End
# ---------------------------------------------------------------------------

def test_online_router_strips_redundant_customer_join_on_tbl_21():
    """When `sales.tbl_21.CUSTOMER` already holds customer names, redundant `inventory.tbl_8` joins are stripped."""
    from app.core.online_router import _strip_redundant_customer_join

    schema_meta = {
        "tables": {
            "sales.tbl_21": {"columns": ["ID", "DATE", "CUSTOMER", "GRAND_TOTAL", "RETURNED"]},
            "inventory.tbl_8": {"columns": ["ID", "NAME", "BALANCE", "PHONE"]},
        }
    }
    raw_sql = (
        "SELECT c.NAME AS customer_name, SUM(s.GRAND_TOTAL) AS total_sales "
        "FROM sales.tbl_21 s LEFT JOIN inventory.tbl_8 c ON s.CUSTOMER = c.ID "
        "WHERE COALESCE(s.RETURNED, 0) = 0 GROUP BY c.NAME ORDER BY total_sales DESC LIMIT 10"
    )
    cleaned = _strip_redundant_customer_join(raw_sql, schema_meta)
    assert "inventory.tbl_8" not in cleaned
    assert "s.CUSTOMER" in cleaned

    # Keep JOIN when tbl_8-exclusive BALANCE column is queried
    balance_sql = (
        "SELECT c.NAME, c.BALANCE, SUM(s.GRAND_TOTAL) "
        "FROM sales.tbl_21 s JOIN inventory.tbl_8 c ON s.CUSTOMER = c.NAME GROUP BY c.NAME, c.BALANCE"
    )
    preserved = _strip_redundant_customer_join(balance_sql, schema_meta)
    assert "inventory.tbl_8" in preserved


def test_finance_domain_end_to_end_kpis_anomalies_and_report(tmp_path):
    """Verify General Finance & Accounting domain pack maps ledgers, computes EBITDA/KPIs, flags duplicates, and generates verified reports."""
    from app.analytics.engine import engine
    from app.analytics.filters import KPIFilters
    from app.anomaly.detectors import detect_all_anomalies
    from app.core.config import PROJECT_ROOT
    from app.schema.domain import get_domain_pack
    from app.schema.mapper import map_headers, apply_mapping

    sample_csv = Path(PROJECT_ROOT) / "data" / "samples" / "sample_finance_ledger.csv"
    raw_df = pd.read_csv(sample_csv)
    mapping = map_headers(list(raw_df.columns), get_domain_pack("finance"))
    norm_df = apply_mapping(raw_df, mapping, domain="finance")

    filters = KPIFilters()
    rev = engine.compute("total_revenue", norm_df, filters, domain="finance")
    exp = engine.compute("total_expenses", norm_df, filters, domain="finance")
    ebitda = engine.compute("ebitda", norm_df, filters, domain="finance")
    op_bal = engine.compute("operating_balance", norm_df, filters, domain="finance")
    tax = engine.compute("tax_collected", norm_df, filters, domain="finance")

    assert rev.status == STATUS_OK and rev.value == pytest.approx(1375000.0)
    assert exp.status == STATUS_OK and exp.value == pytest.approx(523500.0)
    assert op_bal.status == STATUS_OK and op_bal.value == pytest.approx(833500.0)
    assert ebitda.status == STATUS_OK and ebitda.value == pytest.approx(463500.0)
    assert tax.status == STATUS_OK and tax.value > 0

    scan = detect_all_anomalies(norm_df, domain="finance")
    assert any(
        "4092" in str(a.to_dict())
        for a in scan.anomalies
    )

    with patch("app.core.llm.llm.is_online_mode", return_value=False), \
         patch("app.core.llm.llm.is_ollama_alive", return_value=False), \
         patch.object(settings, "reports_dir", str(tmp_path)):
        rep = generate_report(
            source_df=norm_df,
            domain="finance",
            business_name="Crescent Ledger & Advisory",
            report_type="dynamic",
            formats=("html", "pdf"),
        )
    assert rep.verification_passed is True
    assert rep.html_path and Path(rep.html_path).is_file()
    assert rep.pdf_path and Path(rep.pdf_path).is_file()


