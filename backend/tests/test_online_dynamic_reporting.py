"""
Tests for Phase 2: Online Dynamic Report Engine (`online_report.py`).

All cloud LLM calls are 100% mocked (zero external network calls).
Verifies:
1. Online Mode produces a dynamic LLM-structured blueprint with cross-metric
   diagnostic insights, custom section ordering, and strategic recommendations.
2. PII redaction masks emails/phones/CNICs before building the cloud dossier.
3. Hallucinated figures in Online LLM JSON trigger retry and/or surgical
   sanitization so zero fabricated numbers reach the final report.
4. Online API errors cleanly fall back to Offline Dynamic Mode (`offline_fallback`)
   and still emit valid HTML + PDF reports.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest

from app.core.config import settings
from app.reporting.online_report import build_fact_dossier
from app.reporting.planner import build_offline_dynamic_blueprint
from app.reporting.report import gather_report_data, generate_report


@pytest.fixture
def sample_ecom_df():
    return pd.DataFrame([
        {
            "order_id": "#2001", "date": "2026-03-01", "customer_id": "ali@example.com",
            "product_name": "Merino Sweater", "product_sku": "MS-01", "quantity": 2,
            "unit_price": 100.0, "sale_amount": 200.0, "cost_per_item": 45.0,
            "discount_amount": 10.0, "refund_amount": 0.0, "payment_gateway": "Stripe",
            "fulfillment_status": "fulfilled", "rating": 4.9, "currency": "USD",
        },
        {
            "order_id": "#2002", "date": "2026-03-09", "customer_id": "sara@example.com",
            "product_name": "Denim Jacket", "product_sku": "DJ-02", "quantity": 1,
            "unit_price": 150.0, "sale_amount": 150.0, "cost_per_item": 70.0,
            "discount_amount": 0.0, "refund_amount": 150.0, "payment_gateway": "COD",
            "fulfillment_status": "cancelled", "rating": 1.5, "currency": "USD",
        },
    ])


def test_online_dossier_redacts_pii(sample_ecom_df):
    """PII (emails, phone numbers, CNICs) must be masked before cloud egress."""
    rd = gather_report_data(source_df=sample_ecom_df, domain="ecommerce", business_name="Stitch Co", report_type="dynamic")
    rd.top_debtors = [{"customer": "Ali Khan 0300-1234567 42101-1234567-1 ali@example.com", "balance": 500.0}]
    bp = build_offline_dynamic_blueprint(rd, source_df=sample_ecom_df)

    with patch("app.core.llm.llm.get_online_config", return_value={"pii_redaction": True}):
        dossier, _ = build_fact_dossier(rd, bp, custom_instructions="Check ali@example.com and +923001234567")

    assert "ali@example.com" not in dossier
    assert "0300-1234567" not in dossier
    assert "42101-1234567-1" not in dossier
    assert "[REDACTED_EMAIL]" in dossier
    assert "[REDACTED_PHONE]" in dossier
    assert "[REDACTED_CNIC]" in dossier


def test_online_dynamic_report_end_to_end_verified(sample_ecom_df, tmp_path):
    """Online mode generates verified dynamic blueprint, HTML, and PDF with online metadata."""
    online_json_reply = json.dumps({
        "report_subtitle": "Margin & Return Diagnostics Report",
        "executive_headline": "Denim Jacket refund of USD 150.00 erased 42.9% of store GMV",
        "executive_summary": (
            "Total GMV reached USD 350.00 across 2 orders, but a full USD 150.00 refund on Denim Jacket "
            "cut net sales sharply. Merino Sweater maintained strong demand at USD 200.00 with zero returns."
        ),
        "cited_fact_ids": ["gmv", "total_refunds_ecom", "refund_rate_pct_ecom", "total_orders"],
        "dynamic_sections": [
            {
                "section_id": "refund_root_cause",
                "title": "Urgent Return Leakage on Denim Jacket",
                "subtitle": "Single SKU drove 100.0% of refund losses",
                "priority": "critical",
                "headline_insight": "Denim Jacket generated USD 150.00 in refunds with a 1.50 / 5 rating.",
                "narrative": "All recorded refunds (USD 150.00) came from Denim Jacket, signaling a specific quality or fit mismatch.",
                "recommended_actions": [
                    "Pause ad spend on Denim Jacket until sizing and stitching QC are audited.",
                    "Confirm COD order verification steps before dispatch.",
                ],
                "cited_fact_ids": ["total_refunds_ecom", "refund_rate_pct_ecom"],
            },
            {
                "section_id": "ecommerce_waterfall",
                "title": "Gross-to-Net Revenue Conversion",
                "subtitle": "Impact of discounts and returns on realized net sales",
                "priority": "high",
                "headline_insight": "USD 350.00 GMV experienced USD 10.00 in discounts and USD 150.00 in refunds.",
                "narrative": "Protecting net sales requires resolving product returns before running further discounts.",
                "recommended_actions": ["Focus promo budget on zero-return winners like Merino Sweater."],
                "cited_fact_ids": ["gmv", "total_discounts_applied", "total_refunds_ecom"],
            },
        ],
        "strategic_recommendations": [
            {
                "priority": "P1",
                "horizon": "Immediate (24-48h)",
                "focus_area": "Quality & Returns",
                "title": "Audit Denim Jacket QC and listing fit guide",
                "evidence": "USD 150.00 refunded on Denim Jacket (100.0% SKU return rate)",
                "quantified_impact": "Eliminates USD 150.00 in recurring return loss",
                "recommended_action": "Inspect warehouse batch and update product size chart before resuming ads.",
                "cited_fact_ids": ["total_refunds_ecom"],
            }
        ],
        "risks_and_watchouts": ["High COD cancellation exposure on outerwear orders."],
    })

    with patch("app.core.llm.llm.is_online_mode", return_value=True), \
         patch("app.core.llm.llm.get_online_config", return_value={"mode": "online", "provider": "gemini", "provider_label": "Google Gemini (AI Studio)", "model": "gemini-3-flash-preview", "pii_redaction": True}), \
         patch("app.core.llm.llm.chat", return_value=online_json_reply), \
         patch.object(settings, "reports_dir", str(tmp_path)):
        res = generate_report(
            source_df=sample_ecom_df,
            domain="ecommerce",
            business_name="Stitch Co",
            report_type="dynamic",
            custom_instructions="Explain why net sales dropped",
            formats=("html", "pdf"),
        )

    assert res.generation_mode == "online_dynamic"
    assert res.provider_used == "Google Gemini (AI Studio)"
    assert res.model_used == "gemini-3-flash-preview"
    assert res.verification_passed is True
    assert res.verification.all_verified is True
    assert "Denim Jacket" in (res.executive_headline or "")
    assert res.sections_included[0] == "refund_root_cause"

    html_text = Path(res.html_path).read_text(encoding="utf-8")
    assert "Online AI Dynamic Report" in html_text
    assert "Urgent Return Leakage on Denim Jacket" in html_text
    assert Path(res.pdf_path).stat().st_size > 4000


def test_online_dynamic_report_catches_hallucination_and_retries(sample_ecom_df, tmp_path):
    """Fabricated number triggers self-correction retry and passes on second attempt."""
    bad_reply = json.dumps({
        "report_subtitle": "Sales Review",
        "executive_headline": "Store reached USD 9,999,999.00 in sales",
        "executive_summary": "GMV was USD 9,999,999.00 and profit margin hit 98.7%.",
        "cited_fact_ids": ["gmv"],
        "dynamic_sections": [],
        "strategic_recommendations": [],
        "risks_and_watchouts": [],
    })
    good_reply = json.dumps({
        "report_subtitle": "Sales Review",
        "executive_headline": "Store reached USD 350.00 in GMV across 2 orders",
        "executive_summary": "Recorded GMV was USD 350.00 with USD 150.00 in refunds.",
        "cited_fact_ids": ["gmv", "total_refunds_ecom", "total_orders"],
        "dynamic_sections": [],
        "strategic_recommendations": [],
        "risks_and_watchouts": [],
    })

    with patch("app.core.llm.llm.is_online_mode", return_value=True), \
         patch("app.core.llm.llm.get_online_config", return_value={"mode": "online", "provider": "openai", "provider_label": "OpenAI", "model": "gpt-4o-mini", "pii_redaction": True}), \
         patch("app.core.llm.llm.chat", side_effect=[bad_reply, good_reply]), \
         patch.object(settings, "reports_dir", str(tmp_path)):
        res = generate_report(
            source_df=sample_ecom_df,
            domain="ecommerce",
            business_name="Stitch Co",
            report_type="dynamic",
            max_regeneration_attempts=1,
            formats=("html",),
        )

    assert res.regenerated is True
    assert res.verification_passed is True
    assert "350.00" in res.narrative


def test_online_dynamic_report_falls_back_gracefully_on_api_error(sample_ecom_df, tmp_path):
    """When online LLM fails, report generation still succeeds via offline_fallback."""
    with patch("app.core.llm.llm.is_online_mode", return_value=True), \
         patch("app.core.llm.llm.get_online_config", return_value={"mode": "online", "provider": "gemini", "provider_label": "Google Gemini (AI Studio)", "model": "gemini-3-flash-preview", "pii_redaction": True}), \
         patch("app.core.llm.llm.chat", side_effect=RuntimeError("API rate limit exceeded (429)")), \
         patch.object(settings, "reports_dir", str(tmp_path)):
        res = generate_report(
            source_df=sample_ecom_df,
            domain="ecommerce",
            business_name="Stitch Co",
            report_type="dynamic",
            formats=("html", "pdf"),
        )

    assert res.generation_mode == "offline_fallback"
    assert res.verification_passed is True
    assert any("rate limit" in w.lower() or "fallback" in w.lower() for w in res.warnings)
    assert Path(res.html_path).exists()
    assert Path(res.pdf_path).exists()
