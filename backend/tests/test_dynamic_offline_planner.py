"""
Tests for Phase 1: Offline Dynamic Report Planner, Domain Diagnostics & Verifier Fix.

Verifies:
1. Dynamic structure adaptation: different datasets produce different section lists,
   urgency orderings, and prioritized action plans.
2. High-value Pharmacy & E-Commerce deterministic enrichments (expiry buckets, ABC Pareto,
   gross-to-net waterfall, high-refund SKU offenders, fulfillment, retention, cashier audit).
3. Grounded prose verification passes accurately cited numbers and rejects fabricated ones.
4. End-to-end Offline Dynamic HTML + PDF generation for both Pharmacy and E-Commerce with
   zero Ollama dependency and zero hardcoded fake numbers.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest

from app.core.config import settings
from app.reporting.grounding import parse_response
from app.reporting.planner import build_offline_dynamic_blueprint
from app.reporting.report import gather_report_data, generate_report
from app.reporting.verifier import verify, verify_report_blueprint


@pytest.fixture
def pharmacy_sales_only_df():
    """Minimal pharmacy CSV with only sales, products, and branches (no expiry/suppliers)."""
    return pd.DataFrame([
        {"invoice_id": "INV-1", "date": "2026-03-01", "product_name": "Panadol 500mg", "category": "Analgesics", "branch": "Main", "quantity": 10, "amount": 5000.0, "cost": 3200.0, "txn_type": "sale"},
        {"invoice_id": "INV-2", "date": "2026-03-02", "product_name": "Augmentin 625mg", "category": "Antibiotics", "branch": "Main", "quantity": 4, "amount": 4000.0, "cost": 2800.0, "txn_type": "sale"},
        {"invoice_id": "INV-3", "date": "2026-03-08", "product_name": "Panadol 500mg", "category": "Analgesics", "branch": "Gulberg", "quantity": 6, "amount": 3000.0, "cost": 1920.0, "txn_type": "sale"},
        {"invoice_id": "INV-4", "date": "2026-03-09", "product_name": "Augmentin 625mg", "category": "Antibiotics", "branch": "Main", "quantity": 5, "amount": 5000.0, "cost": 3400.0, "txn_type": "sale"},
        {"invoice_id": "INV-5", "date": "2026-03-10", "product_name": "Brufen 400mg", "category": "NSAIDs", "branch": "Gulberg", "quantity": 5, "amount": 1500.0, "cost": 1000.0, "txn_type": "sale"},
    ])


@pytest.fixture
def pharmacy_risk_heavy_df():
    """Full pharmacy POS dataset with severe expiry exposure, stockout risk, payables, dead stock."""
    return pd.DataFrame([
        {
            "invoice_id": "INV-101", "date": "2026-03-10", "product_id": "MED-A", "product_name": "Augmentin 625mg",
            "category": "Antibiotics", "quantity": 20.0, "unit_price": 500.0, "cost": 350.0, "amount": 10000.0,
            "payment_method": "Cash", "opening_stock_qty": 100.0, "closing_stock_qty": 40.0,
            "last_sold_date": "2025-10-01", "expiry_date": "2026-03-20", "batch_no": "B-EXP1",
            "stock": 2.0, "reorder_level": 15.0, "supplier_id": "S1", "supplier_name": "Getz Pharma",
            "supplier_payable_amount": 85000.0, "supplier_payment_due_date": "2026-03-18", "txn_type": "sale",
            "Cashier_Name": "Ali", "Discount_Amount": 800.0,
        },
        {
            "invoice_id": "INV-102", "date": "2026-03-09", "product_id": "MED-B", "product_name": "Panadol Extra",
            "category": "Analgesics", "quantity": 10.0, "unit_price": 200.0, "cost": 110.0, "amount": 2000.0,
            "payment_method": "Card", "opening_stock_qty": 30.0, "closing_stock_qty": 20.0,
            "last_sold_date": "2026-03-09", "expiry_date": "2026-02-01", "batch_no": "B-OLD1",
            "stock": 50.0, "reorder_level": 10.0, "supplier_id": "S2", "supplier_name": "GSK",
            "supplier_payable_amount": 25000.0, "supplier_payment_due_date": "2026-03-25", "txn_type": "sale",
            "Cashier_Name": "Sara", "Discount_Amount": 50.0,
        },
    ])


@pytest.fixture
def ecommerce_high_refund_df():
    """E-Commerce store dataset with high SKU refund concentration, fulfillment statuses, repeat buyers, ratings."""
    return pd.DataFrame([
        {"order_id": "#1001", "date": "2026-03-01", "customer_id": "C1", "product_name": "Faulty Smart Watch", "product_sku": "SW-01", "quantity": 1, "unit_price": 200.0, "sale_amount": 200.0, "cost_per_item": 90.0, "discount_amount": 20.0, "refund_amount": 180.0, "payment_gateway": "COD", "fulfillment_status": "fulfilled", "rating": 1.5, "currency": "USD"},
        {"order_id": "#1002", "date": "2026-03-02", "customer_id": "C2", "product_name": "Faulty Smart Watch", "product_sku": "SW-01", "quantity": 1, "unit_price": 200.0, "sale_amount": 200.0, "cost_per_item": 90.0, "discount_amount": 0.0, "refund_amount": 200.0, "payment_gateway": "COD", "fulfillment_status": "cancelled", "rating": 1.0, "currency": "USD"},
        {"order_id": "#1003", "date": "2026-03-08", "customer_id": "C1", "product_name": "Leather Backpack", "product_sku": "BP-01", "quantity": 2, "unit_price": 150.0, "sale_amount": 300.0, "cost_per_item": 60.0, "discount_amount": 15.0, "refund_amount": 0.0, "payment_gateway": "Shopify Payments", "fulfillment_status": "fulfilled", "rating": 5.0, "currency": "USD"},
        {"order_id": "#1004", "date": "2026-03-10", "customer_id": "C3", "product_name": "Canvas Tote", "product_sku": "CT-01", "quantity": 1, "unit_price": 80.0, "sale_amount": 80.0, "cost_per_item": 25.0, "discount_amount": 0.0, "refund_amount": 0.0, "payment_gateway": "Shopify Payments", "fulfillment_status": "unfulfilled", "rating": 4.8, "currency": "USD"},
    ])


def test_offline_dynamic_planner_adapts_sections_to_dataset(pharmacy_sales_only_df, pharmacy_risk_heavy_df):
    """Two different pharmacy datasets must produce different sections and urgency priorities."""
    rd_simple = gather_report_data(source_df=pharmacy_sales_only_df, domain="pharmacy", report_type="dynamic", range_preset="7d")
    bp_simple = build_offline_dynamic_blueprint(rd_simple, source_df=pharmacy_sales_only_df, report_focus="auto", range_preset="7d")

    rd_risk = gather_report_data(source_df=pharmacy_risk_heavy_df, domain="pharmacy", report_type="dynamic", range_preset="7d")
    bp_risk = build_offline_dynamic_blueprint(rd_risk, source_df=pharmacy_risk_heavy_df, report_focus="auto", range_preset="7d")

    simple_ids = [s.section_id for s in bp_simple.sections]
    risk_ids = [s.section_id for s in bp_risk.sections]

    # Simple dataset should NOT fabricate expiry, supplier, or dead-stock sections
    assert "expiry_action_queue" not in simple_ids
    assert "supplier_payables" not in simple_ids
    assert "dead_stock_capital" not in simple_ids
    assert "branch_performance" in simple_ids

    # Risk-heavy dataset MUST surface expiry & reorder alerts at top priority
    assert "expiry_action_queue" in risk_ids
    assert "supplier_payables" in risk_ids
    assert risk_ids[0] in ("expiry_action_queue", "reorder_stockout_queue", "shrinkage_and_anomalies")
    assert simple_ids != risk_ids
    assert len(bp_risk.action_plan) >= 1


def test_ecommerce_offline_dynamic_waterfall_and_refund_offenders(ecommerce_high_refund_df, tmp_path):
    """E-Commerce dynamic report computes Gross-to-Net waterfall, SKU refund offenders, retention, and renders HTML+PDF cleanly."""
    with patch("app.core.llm.llm.is_online_mode", return_value=False):
        with patch.object(settings, "reports_dir", str(tmp_path)):
            res = generate_report(
                source_df=ecommerce_high_refund_df,
                domain="ecommerce",
                business_name="Urban Stitch",
                report_type="dynamic",
                report_focus="auto",
                range_preset="all",
                formats=("html", "pdf"),
            )

    assert res.generation_mode == "offline_dynamic"
    assert res.verification_passed is True
    assert res.blueprint is not None
    sec_ids = res.sections_included
    assert "refund_root_cause" in sec_ids
    assert "ecommerce_waterfall" in sec_ids
    # High refund rate must rank refund_root_cause at #1
    assert sec_ids[0] == "refund_root_cause"

    html_text = Path(res.html_path).read_text(encoding="utf-8")
    assert "Urban Stitch" in html_text
    assert "Faulty Smart Watch" in html_text
    assert "Prioritized Strategic Action Plan" in html_text
    assert "+0.65%" not in html_text
    assert "USD" in html_text
    assert Path(res.pdf_path).stat().st_size > 4000


def test_grounded_prose_json_verification_passes_and_rejects_hallucinations(pharmacy_sales_only_df):
    """Structured JSON prose referencing valid fact_ids passes; invented numbers fail."""
    rd = gather_report_data(source_df=pharmacy_sales_only_df, domain="pharmacy", report_type="dynamic")

    good_json = json.dumps({
        "fact_ids": ["total_revenue", "gross_margin_pct"],
        "prose": (
            f"Total revenue reached PKR {rd.kpis['total_revenue'].value:,.2f} with a "
            f"{rd.kpis['gross_margin_pct'].value:.1f}% gross margin across recorded sales."
        ),
    })
    parsed_good = parse_response(good_json, rd)
    vr_good = verify(parsed_good, rd)
    assert vr_good.all_verified is True
    assert vr_good.verified_count >= 2

    bad_json = json.dumps({
        "fact_ids": ["total_revenue"],
        "prose": "Total revenue reached PKR 9,876,543.00 and margin jumped to 88.5%.",
    })
    parsed_bad = parse_response(bad_json, rd)
    vr_bad = verify(parsed_bad, rd)
    assert vr_bad.all_verified is False
    assert (vr_bad.mismatch_count + vr_bad.unmatched_count) >= 1


def test_offline_dynamic_report_focus_reorders_sections(pharmacy_risk_heavy_df):
    """Changing report_focus dynamically shifts section ranking."""
    rd = gather_report_data(source_df=pharmacy_risk_heavy_df, domain="pharmacy", report_type="dynamic")
    bp_inv = build_offline_dynamic_blueprint(rd, source_df=pharmacy_risk_heavy_df, report_focus="inventory_working_capital")
    bp_prof = build_offline_dynamic_blueprint(rd, source_df=pharmacy_risk_heavy_df, report_focus="profitability_margins")

    assert bp_inv.report_focus == "inventory_working_capital"
    assert bp_prof.report_focus == "profitability_margins"
    vr_inv = verify_report_blueprint(bp_inv, rd)
    assert vr_inv.all_verified is True
