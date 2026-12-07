"""Targeted regression tests verifying core bug fixes across RAG, Anomaly, and Reporting modules."""
from unittest.mock import MagicMock, patch

import pandas as pd

from app.anomaly.detectors import (
    detect_abnormal_refund_patterns,
    detect_ecommerce_margin_erosion,
    detect_pharmacy_stock_level_anomaly,
    detect_unusual_discounts,
)
from app.anomaly.service import (
    load_triage_map,
    run_unified_anomaly_scan,
    save_finding_triage,
)
from app.api.analytics import KPIRequest, _filters
from app.core.online_llm import redact_pii_text
from app.language.roman_urdu import normalize_roman_urdu_intent
from app.reporting.grounding import _classify_fact_family
from app.reporting.planner import build_offline_dynamic_blueprint
from app.reporting.report import gather_report_data
from app.reporting.verifier import verify_report_blueprint


def test_discount_pct_detector_has_no_name_error_and_valid_provenance():
    df = pd.DataFrame([
        {"invoice_id": "INV-1", "date": "2026-03-01", "amount": 1000.0, "discount_pct": 5.0, "txn_type": "sale"},
        {"invoice_id": "INV-2", "date": "2026-03-02", "amount": 1200.0, "discount_pct": 4.0, "txn_type": "sale"},
        {"invoice_id": "INV-3", "date": "2026-03-03", "amount": 950.0, "discount_pct": 6.0, "txn_type": "sale"},
        {"invoice_id": "INV-4", "date": "2026-03-04", "amount": 1100.0, "discount_pct": 5.0, "txn_type": "sale"},
        {"invoice_id": "INV-5", "date": "2026-03-05", "amount": 1500.0, "discount_pct": 65.0, "txn_type": "sale"},
    ])
    findings = detect_unusual_discounts(df)
    assert len(findings) >= 1
    assert all(f.id and isinstance(f.observed_value, float) for f in findings)


def test_abnormal_refund_pattern_observed_value_is_scalar_float():
    rows = []
    for prod in ("SKU-NORMAL-1", "SKU-NORMAL-2", "SKU-NORMAL-3", "SKU-NORMAL-4"):
        rows.append({
            "invoice_id": f"REF-{prod}-1",
            "date": "2026-03-01",
            "product_id": prod,
            "amount": 50.0,
            "txn_type": "refund",
        })
    for r in range(12):
        rows.append({
            "invoice_id": f"REF-BAD-{r}",
            "date": "2026-03-03",
            "product_id": "SKU-REFUND-SPIKE",
            "amount": 500.0,
            "txn_type": "refund",
        })
    findings = detect_abnormal_refund_patterns(pd.DataFrame(rows))
    assert len(findings) >= 1
    for f in findings:
        assert isinstance(f.observed_value, float)
        assert not isinstance(f.observed_value, dict)


def test_ecommerce_margin_erosion_uses_unit_price_derived_from_amount_div_quantity():
    df = pd.DataFrame([
        {"order_id": "ORD-1", "date": "2026-03-01", "product_name": "Denim Jacket", "amount": 100.0, "quantity": 5.0, "cost": 35.0, "txn_type": "sale"},
        {"order_id": "ORD-2", "date": "2026-03-02", "product_name": "Cotton Tee", "amount": 200.0, "quantity": 2.0, "cost": 40.0, "txn_type": "sale"},
    ])
    findings = detect_ecommerce_margin_erosion(df)
    assert len(findings) == 1
    assert "Denim Jacket" in (findings[0].description or "")


def test_pharmacy_stock_anomaly_works_with_canonical_inventory_quantity():
    df = pd.DataFrame([
        {"product_id": "P-1", "product_name": "Panadol", "txn_type": "inventory", "quantity": -4.0},
        {"product_id": "P-2", "product_name": "Brufen", "txn_type": "inventory", "quantity": 50.0},
    ])
    findings = detect_pharmacy_stock_level_anomaly(df)
    assert len(findings) >= 1
    assert any(
        "negative" in f"{f.title or ''} {f.description or ''}".lower()
        or (isinstance(f.observed_value, (int, float)) and f.observed_value < 0)
        for f in findings
    )


def test_anomaly_triage_persists_encrypted_and_merges_into_scans(tmp_path):
    df = pd.DataFrame([
        {"invoice_id": "INV-1", "date": "2026-03-01", "amount": 500.0, "txn_type": "sale"},
        {"invoice_id": "INV-1", "date": "2026-03-01", "amount": 500.0, "txn_type": "sale"},
    ])
    cache_dir = tmp_path / "anomaly_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    with patch("app.anomaly.service._cache_dir", return_value=cache_dir):
        scan = run_unified_anomaly_scan(df, domain="pharmacy", source_path="sample.csv")
        assert len(scan.anomalies) >= 1
        fid = scan.anomalies[0].id
        saved = save_finding_triage(
            finding_id=fid,
            domain="pharmacy",
            status="acknowledged",
            note="Verified duplicate entry",
        )
        assert saved["triage_status"] == "acknowledged"
        tmap = load_triage_map()
        assert fid in tmap
        scan2 = run_unified_anomaly_scan(df, domain="pharmacy", source_path="sample.csv")
        assert scan2.anomalies[0].triage_status == "acknowledged"


def test_analytics_filters_support_30d_and_90d_presets():
    canonical = pd.DataFrame([
        {"date": "2026-01-01", "txn_type": "sale", "amount": 100.0},
        {"date": "2026-04-01", "txn_type": "sale", "amount": 200.0},
    ])
    f30 = _filters(KPIRequest(file_path="x.csv", range_preset="30d"), canonical)
    f90 = _filters(KPIRequest(file_path="x.csv", range_preset="90d"), canonical)
    assert f30.date_from is not None and f30.date_to is not None
    assert f90.date_from is not None and f90.date_to is not None
    d30 = (pd.Timestamp(f30.date_to) - pd.Timestamp(f30.date_from)).days
    d90 = (pd.Timestamp(f90.date_to) - pd.Timestamp(f90.date_from)).days
    assert d30 == 29
    assert d90 == 89


def test_roman_urdu_average_price_not_rewritten_to_average_daily_sales():
    normalized = normalize_roman_urdu_intent("Panadol ki average price kya hai?")
    assert "average daily sales" not in normalized.lower()
    assert "average price" in normalized.lower()


def test_pii_redactor_masks_pk_landline_and_iban():
    text = "Call 042-35761234 or wire to PK36SCBL0000001123456702 for refund."
    redacted = redact_pii_text(text)
    assert "35761234" not in redacted
    assert "PK36SCBL" not in redacted
    assert "[REDACTED_PHONE]" in redacted
    assert "[REDACTED_IBAN]" in redacted


def test_finance_dynamic_blueprint_generates_verified_cashflow_report():
    df = pd.DataFrame([
        {"date": "2026-02-01", "txn_type": "income", "amount": 500000.0, "category": "Retainer", "invoice_id": "F-1"},
        {"date": "2026-02-10", "txn_type": "expense", "amount": 180000.0, "category": "Payroll", "invoice_id": "F-2"},
        {"date": "2026-03-01", "txn_type": "income", "amount": 620000.0, "category": "Retainer", "invoice_id": "F-3"},
        {"date": "2026-03-10", "txn_type": "expense", "amount": 210000.0, "category": "Payroll", "invoice_id": "F-4"},
    ])
    rd = gather_report_data(source_df=df, domain="finance", business_name="Crescent Ledger", report_type="dynamic")
    bp = build_offline_dynamic_blueprint(rd, source_df=df)
    assert "Finance & Accounting" in bp.report_subtitle
    assert any(s.section_id == "finance_cashflow_summary" for s in bp.sections)
    vr = verify_report_blueprint(bp, rd)
    assert vr.all_verified is True


def test_grounding_fact_family_leaf_suffix_precedence():
    assert _classify_fact_family("category_margin:Antibiotics:revenue", "Antibiotics", "PKR") == "revenue"
    assert _classify_fact_family("refund_offender:SKU-1:sales_amount", "SKU-1", "USD") == "revenue"
    assert _classify_fact_family("category_margin:Antibiotics:margin_pct", "Antibiotics", "percent") == "margin"
