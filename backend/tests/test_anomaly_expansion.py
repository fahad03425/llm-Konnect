import pandas as pd
import pytest

from app.anomaly.detectors import (
    detect_all_anomalies,
    detect_ecommerce_product_sales_anomaly,
    detect_ecommerce_refund_anomaly,
    detect_ecommerce_return_rate_anomaly,
    detect_ecommerce_suspicious_order_anomaly,
    detect_pharmacy_medicine_demand_anomaly,
    detect_pharmacy_medicine_price_anomaly,
    detect_pharmacy_stock_level_anomaly,
    detect_pharmacy_unusual_quantity,
    detect_transaction_spikes,
    detect_unusual_discounts,
)
from app.anomaly.explainer import generate_template_explanation
from app.anomaly.models import AnomalyType, Severity


# ---------------------------------------------------------------------------
# 1. Pharmacy: Medicine Demand Anomaly
# ---------------------------------------------------------------------------

def test_pharmacy_medicine_demand_spike_and_drop():
    rows = [
        {"medicine_name": "Panadol", "date": "2026-01-01", "quantity": 10, "txn_type": "sale"},
        {"medicine_name": "Panadol", "date": "2026-01-02", "quantity": 11, "txn_type": "sale"},
        {"medicine_name": "Panadol", "date": "2026-01-03", "quantity": 9, "txn_type": "sale"},
        {"medicine_name": "Panadol", "date": "2026-01-04", "quantity": 10, "txn_type": "sale"},
        {"medicine_name": "Panadol", "date": "2026-01-05", "quantity": 10, "txn_type": "sale"},
        {"medicine_name": "Panadol", "date": "2026-01-06", "quantity": 10, "txn_type": "sale"},
        {"medicine_name": "Panadol", "date": "2026-01-07", "quantity": 10, "txn_type": "sale"},
        {"medicine_name": "Panadol", "date": "2026-01-08", "quantity": 10, "txn_type": "sale"},
        {"medicine_name": "Panadol", "date": "2026-01-09", "quantity": 10, "txn_type": "sale"},
        {"medicine_name": "Panadol", "date": "2026-01-10", "quantity": 80, "txn_type": "sale"},
    ]
    findings = detect_pharmacy_medicine_demand_anomaly(pd.DataFrame(rows))
    assert len(findings) == 1
    f = findings[0]
    assert f.anomaly_type == AnomalyType.MEDICINE_DEMAND_ANOMALY
    assert f.domain == "pharmacy"
    assert f.detected_date == "2026-01-10"
    assert f.observed_value == 80.0
    assert f.severity == Severity.HIGH
    assert "spike" in f.rule_reason.lower()


def test_pharmacy_medicine_demand_normal_and_edge_cases():
    assert detect_pharmacy_medicine_demand_anomaly(pd.DataFrame()) == []
    assert detect_pharmacy_medicine_demand_anomaly(pd.DataFrame({"foo": [1, 2, 3]})) == []
    normal = pd.DataFrame([
        {"medicine_name": "Amoxil", "date": f"2026-01-0{i}", "quantity": 10 + (i % 2)}
        for i in range(1, 7)
    ])
    assert detect_pharmacy_medicine_demand_anomaly(normal) == []


# ---------------------------------------------------------------------------
# 2. Pharmacy: Unusual Quantity Anomaly
# ---------------------------------------------------------------------------

def test_pharmacy_unusual_quantity_flags_bulk_outlier():
    rows = [
        {"medicine_name": "Augmentin", "invoice_id": f"INV-{i}", "date": "2026-02-01", "quantity": 2}
        for i in range(1, 12)
    ] + [{"medicine_name": "Augmentin", "invoice_id": "INV-99", "date": "2026-02-02", "quantity": 60}]
    findings = detect_pharmacy_unusual_quantity(pd.DataFrame(rows))
    assert len(findings) == 1
    assert findings[0].anomaly_type == AnomalyType.UNUSUAL_QUANTITY
    assert findings[0].observed_value == 60.0
    assert findings[0].severity == Severity.HIGH
    assert findings[0].domain == "pharmacy"


def test_pharmacy_unusual_quantity_handles_missing_and_invalid_values():
    df = pd.DataFrame([
        {"medicine_name": "X", "quantity": None},
        {"medicine_name": "X", "quantity": "bad"},
        {"medicine_name": "X", "quantity": -5},
    ])
    assert detect_pharmacy_unusual_quantity(df) == []


# ---------------------------------------------------------------------------
# 3. Pharmacy: Medicine Price Anomaly
# ---------------------------------------------------------------------------

def test_pharmacy_medicine_price_increase_and_decrease():
    rows = [
        {"medicine_name": "Brufen", "date": "2026-03-01", "unit_price": 100.0},
        {"medicine_name": "Brufen", "date": "2026-03-02", "unit_price": 100.0},
        {"medicine_name": "Brufen", "date": "2026-03-03", "unit_price": 100.0},
        {"medicine_name": "Brufen", "date": "2026-03-04", "unit_price": 100.0},
        {"medicine_name": "Brufen", "date": "2026-03-05", "unit_price": 220.0},
        {"medicine_name": "Brufen", "date": "2026-03-06", "unit_price": 40.0},
    ]
    findings = detect_pharmacy_medicine_price_anomaly(pd.DataFrame(rows))
    assert len(findings) == 2
    assert all(f.anomaly_type == AnomalyType.MEDICINE_PRICE_ANOMALY for f in findings)
    reasons = " ".join(f.rule_reason.lower() for f in findings)
    assert "increase" in reasons and "decrease" in reasons


def test_pharmacy_medicine_price_normal_and_missing():
    assert detect_pharmacy_medicine_price_anomaly(pd.DataFrame()) == []
    normal = pd.DataFrame([
        {"medicine_name": "Calpol", "unit_price": 50.0},
        {"medicine_name": "Calpol", "unit_price": 51.0},
        {"medicine_name": "Calpol", "unit_price": 49.0},
    ])
    assert detect_pharmacy_medicine_price_anomaly(normal) == []


# ---------------------------------------------------------------------------
# 4. Pharmacy: Stock Level Anomaly
# ---------------------------------------------------------------------------

def test_pharmacy_stock_level_shortage_and_overstock():
    rows = [
        {"product_name": "MedA", "stock_qty": 0, "reorder_level": 20},
        {"product_name": "MedB", "stock_qty": 10, "reorder_level": 15},
        {"product_name": "MedC", "stock_qty": 100, "reorder_level": 20},
        {"product_name": "MedD", "stock_qty": 110, "reorder_level": 20},
        {"product_name": "MedE", "stock_qty": 105, "reorder_level": 20},
        {"product_name": "MedF", "stock_qty": 95, "reorder_level": 20},
        {"product_name": "MedG", "stock_qty": 102, "reorder_level": 20},
        {"product_name": "MedH", "stock_qty": 98, "reorder_level": 20},
        {"product_name": "MedI", "stock_qty": 1200, "reorder_level": 20},
    ]
    findings = detect_pharmacy_stock_level_anomaly(pd.DataFrame(rows))
    kinds = {f.metadata["kind"] for f in findings}
    assert "shortage" in kinds
    assert "low_stock" in kinds
    assert "overstock" in kinds
    assert all(f.anomaly_type == AnomalyType.STOCK_LEVEL_ANOMALY for f in findings)


def test_pharmacy_stock_level_requires_actual_inventory_column():
    sales_only = pd.DataFrame([{"product_name": "MedA", "quantity": 5, "unit_price": 20}])
    assert detect_pharmacy_stock_level_anomaly(sales_only) == []
    scan = detect_all_anomalies(sales_only, domain="pharmacy")
    cov = {c.check_id: c for c in scan.coverage}
    assert cov["stock_level_anomaly"].status == "missing_fields"


# ---------------------------------------------------------------------------
# 5. E-commerce: Return Rate Anomaly
# ---------------------------------------------------------------------------

def test_ecommerce_return_rate_anomaly():
    rows = []
    for i in range(1, 7):
        rows.append({"order_id": f"O-{i}", "product_name": "GoodShirt", "order_date": f"2026-01-0{i}", "order_status": "Delivered"})
    for i in range(10, 16):
        rows.append({"order_id": f"O-{i}", "product_name": "BadShoes", "order_date": f"2026-01-{i}", "order_status": "Returned" if i >= 12 else "Delivered"})
    findings = detect_ecommerce_return_rate_anomaly(pd.DataFrame(rows))
    assert len(findings) == 1
    assert findings[0].anomaly_type == AnomalyType.RETURN_RATE_ANOMALY
    assert findings[0].domain == "ecommerce"
    assert findings[0].metadata["product"] == "BadShoes"
    assert findings[0].observed_value > 50.0


# ---------------------------------------------------------------------------
# 6. E-commerce: Refund Anomaly
# ---------------------------------------------------------------------------

def test_ecommerce_refund_anomaly_over_refund_and_repeat_customer():
    rows = [
        {"order_id": "O1", "customer_id": "C1", "order_date": "2026-02-01", "sale_amount": 100.0, "refund_amount": 150.0, "is_returned": True},
        {"order_id": "O2", "customer_id": "C1", "order_date": "2026-02-02", "sale_amount": 100.0, "refund_amount": 20.0, "is_returned": True},
        {"order_id": "O3", "customer_id": "C1", "order_date": "2026-02-03", "sale_amount": 100.0, "refund_amount": 20.0, "is_returned": True},
        {"order_id": "O4", "customer_id": "C2", "order_date": "2026-02-04", "sale_amount": 100.0, "refund_amount": 20.0, "is_returned": True},
        {"order_id": "O5", "customer_id": "C2", "order_date": "2026-02-05", "sale_amount": 100.0, "refund_amount": 0.0, "is_returned": False},
    ]
    findings = detect_ecommerce_refund_anomaly(pd.DataFrame(rows))
    methods = {f.method for f in findings}
    assert "refund_amount_outlier" in methods
    assert "repeated_customer_refunds" in methods
    assert all(f.anomaly_type == AnomalyType.REFUND_ANOMALY for f in findings)


# ---------------------------------------------------------------------------
# 7. E-commerce: Product Sales Anomaly
# ---------------------------------------------------------------------------

def test_ecommerce_product_sales_spike():
    rows = [
        {"order_id": f"O-{i}", "product_name": "Watch", "order_date": f"2026-04-{i:02d}", "sale_amount": 100.0}
        for i in range(1, 10)
    ] + [{"order_id": "O-99", "product_name": "Watch", "order_date": "2026-04-10", "sale_amount": 950.0}]
    findings = detect_ecommerce_product_sales_anomaly(pd.DataFrame(rows))
    assert len(findings) == 1
    assert findings[0].anomaly_type == AnomalyType.PRODUCT_SALES_ANOMALY
    assert findings[0].observed_value == 950.0
    assert findings[0].detected_date == "2026-04-10"


# ---------------------------------------------------------------------------
# 8. E-commerce: Suspicious Order Anomaly
# ---------------------------------------------------------------------------

def test_ecommerce_suspicious_order_anomaly():
    rows = [
        {"order_id": f"O-{i}", "customer_id": f"C-{i}", "order_date": "2026-05-01", "quantity": 1, "sale_amount": 50.0, "discount_pct": 5.0}
        for i in range(1, 12)
    ] + [
        {"order_id": "O-BAD", "customer_id": "C-BAD", "order_date": "2026-05-02", "quantity": 40, "sale_amount": 2000.0, "discount_pct": 55.0}
    ]
    findings = detect_ecommerce_suspicious_order_anomaly(pd.DataFrame(rows))
    assert len(findings) == 1
    f = findings[0]
    assert f.anomaly_type == AnomalyType.SUSPICIOUS_ORDER
    assert f.severity == Severity.HIGH
    assert "40" in f.rule_reason and "discount" in f.rule_reason.lower()
    assert generate_template_explanation(f) == f.rule_reason


# ---------------------------------------------------------------------------
# Preservation of Existing Transaction & Discount Detections
# ---------------------------------------------------------------------------

def test_existing_transaction_and_discount_detectors_unchanged():
    df = pd.DataFrame([
        {"invoice_id": f"I-{i}", "amount": 100.0, "discount": 5.0, "unit_price": 50.0}
        for i in range(1, 12)
    ] + [
        {"invoice_id": "I-SPIKE", "amount": 5000.0, "discount": 5.0, "unit_price": 50.0},
        {"invoice_id": "I-DISC", "amount": 100.0, "discount": 120.0, "unit_price": 50.0},
    ])
    tx_findings = detect_transaction_spikes(df, domain="pharmacy")
    disc_findings = detect_unusual_discounts(df, domain="pharmacy")
    assert any(f.anomaly_type == AnomalyType.TRANSACTION_SPIKE for f in tx_findings)
    assert any(f.anomaly_type == AnomalyType.UNUSUAL_DISCOUNT for f in disc_findings)


def test_real_sample_datasets_scan_cleanly():
    ecom = pd.read_csv("../data/samples/sample_ecommerce_orders.csv", on_bad_lines="skip")
    res = detect_all_anomalies(ecom, domain="ecommerce")
    assert res.total_records_scanned == len(ecom)
    assert all(f.domain == "ecommerce" for f in res.anomalies)
