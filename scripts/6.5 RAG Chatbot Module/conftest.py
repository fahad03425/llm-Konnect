"""Pytest configuration and shared fixtures for Module 6.5 RAG Chatbot tests."""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path
import pandas as pd
import pytest

BACKEND_DIR = Path(__file__).resolve().parents[2] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import settings
from app.ingestion.registry import FileRegistry
from app.ingestion.store import KnowledgeBase
from app.rag.chat import RAGChat
from app.schema.domain import get_domain_pack
from app.schema.mapper import apply_mapping, map_headers


@pytest.fixture
def isolated_rag_env(monkeypatch):
    """Provides an isolated ChromaDB + FileRegistry + RAGChat instance with Pharmacy & Finance fixtures."""
    monkeypatch.setattr(settings, "chroma_process_isolation", False)
    tmp_dir = Path(tempfile.mkdtemp(prefix="mod65_rag_"))
    try:
        kb = KnowledgeBase(chroma_dir=str(tmp_dir / "chroma"), collection_name="mod65_test")
        reg = FileRegistry(db_path=str(tmp_dir / "registry.sqlite3"))

        import app.ingestion.registry as reg_mod
        import app.rag.chat as chat_mod
        monkeypatch.setattr(reg_mod, "file_registry", reg)
        if hasattr(chat_mod, "kb"):
            monkeypatch.setattr(chat_mod, "kb", kb)

        ph_csv = tmp_dir / "pharmacy_pos.csv"
        pd.DataFrame([
            {"date": "2026-11-01", "invoice_id": "INV-701", "product_id": "Panadol Extra", "category": "Analgesics", "quantity": 10, "unit_price": 85.0, "amount": 850.0, "cost": 60.0, "txn_type": "sale"},
            {"date": "2026-11-02", "invoice_id": "INV-702", "product_id": "Augmentin 625mg", "category": "Antibiotics", "quantity": 5, "unit_price": 420.0, "amount": 2100.0, "cost": 320.0, "txn_type": "sale"},
            {"date": "2026-11-03", "invoice_id": "BILL-88", "product_id": "Store Rent", "category": "Overheads", "quantity": 1, "unit_price": 500.0, "amount": 500.0, "cost": 0.0, "txn_type": "expense"},
        ]).to_csv(ph_csv, index=False)

        raw_ph = pd.read_csv(ph_csv)
        raw_ph["source_row"] = range(2, len(raw_ph) + 2)
        norm_ph = apply_mapping(raw_ph, map_headers(list(raw_ph.columns), get_domain_pack("pharmacy")), domain="pharmacy")
        sum_ph = kb.add_dataframe(norm_ph, {"source_file": str(ph_csv), "filename": ph_csv.name, "source_connector": "csv", "domain": "pharmacy"}, domain="pharmacy", file_id="fid_ph")
        reg.register_or_update(str(ph_csv), sum_ph.total_chunks, domain="pharmacy", file_id="fid_ph", filename_override=ph_csv.name)

        fn_csv = tmp_dir / "finance_ledger.csv"
        pd.DataFrame([
            {"date": "2026-11-05", "invoice_id": "INV-9001", "account_name": "Sales Ledger", "category": "Consulting", "txn_type": "sale", "amount": 120000.0, "cost": 30000.0, "tax": 9600.0},
            {"date": "2026-11-06", "invoice_id": "BILL-902", "account_name": "Payroll", "category": "Salaries", "txn_type": "expense", "amount": 45000.0, "cost": 0.0, "tax": 0.0},
        ]).to_csv(fn_csv, index=False)

        raw_fn = pd.read_csv(fn_csv)
        raw_fn["source_row"] = range(2, len(raw_fn) + 2)
        norm_fn = apply_mapping(raw_fn, map_headers(list(raw_fn.columns), get_domain_pack("finance")), domain="finance")
        sum_fn = kb.add_dataframe(norm_fn, {"source_file": str(fn_csv), "filename": fn_csv.name, "source_connector": "csv", "domain": "finance"}, domain="finance", file_id="fid_fn")
        reg.register_or_update(str(fn_csv), sum_fn.total_chunks, domain="finance", file_id="fid_fn", filename_override=fn_csv.name)

        chat = RAGChat()
        if hasattr(chat, "kb"):
            chat.kb = kb

        yield {"kb": kb, "reg": reg, "chat": chat, "ph_fid": "fid_ph", "fn_fid": "fid_fn", "tmp_dir": tmp_dir}
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
