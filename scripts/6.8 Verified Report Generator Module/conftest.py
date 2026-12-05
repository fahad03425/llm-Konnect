"""Pytest configuration and shared fixtures for Module 6.8 Verified Report Generator tests."""
from __future__ import annotations

import sys
from pathlib import Path
import pandas as pd
import pytest

BACKEND_DIR = Path(__file__).resolve().parents[2] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


@pytest.fixture
def sample_pharmacy_report_df():
    return pd.DataFrame([
        {"date": "2026-11-01", "invoice_id": "INV-101", "product_id": "Panadol Extra", "category": "Analgesics", "quantity": 12, "unit_price": 85.0, "amount": 1020.0, "cost": 60.0, "txn_type": "sale", "payment_method": "Cash", "expiry_date": "2027-01-10"},
        {"date": "2026-11-03", "invoice_id": "INV-102", "product_id": "Augmentin 625mg", "category": "Antibiotics", "quantity": 6, "unit_price": 420.0, "amount": 2520.0, "cost": 320.0, "txn_type": "sale", "payment_method": "Card", "expiry_date": "2027-06-30"},
        {"date": "2026-11-05", "invoice_id": "BILL-201", "product_id": "Store Electricity", "category": "Utilities", "quantity": 1, "unit_price": 800.0, "amount": 800.0, "cost": 0.0, "txn_type": "expense", "payment_method": "Bank Transfer", "expiry_date": ""},
        {"date": "2026-11-08", "invoice_id": "RET-301", "product_id": "Augmentin 625mg", "category": "Antibiotics", "quantity": 1, "unit_price": 420.0, "amount": 420.0, "cost": 320.0, "txn_type": "refund", "payment_method": "Card", "expiry_date": "2027-06-30"},
    ])


@pytest.fixture
def sample_finance_report_df():
    return pd.DataFrame([
        {"date": "2026-11-01", "invoice_id": "INV-8001", "account_name": "Sales Ledger", "category": "Consulting", "txn_type": "sale", "amount": 180000.0, "cost": 45000.0, "tax": 14400.0, "payment_method": "Bank Transfer"},
        {"date": "2026-11-04", "invoice_id": "BILL-802", "account_name": "Payroll", "category": "Salaries", "txn_type": "expense", "amount": 60000.0, "cost": 0.0, "tax": 0.0, "payment_method": "Bank Transfer"},
    ])
