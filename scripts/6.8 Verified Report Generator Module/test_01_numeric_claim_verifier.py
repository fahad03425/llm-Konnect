"""Suite 01: Metric-Bound & Period-Bound Numeric Claim Verifier (Module 6.8)."""
import json
from app.analytics.models import KPIResult, Period, Provenance, STATUS_OK
from app.reporting.grounding import parse_response
from app.reporting.verifier import STATUS_MISMATCH, verify


def test_verifier_passes_exact_grounded_figures():
    kpis = {
        "total_revenue": KPIResult("total_revenue", "Total Revenue", 3540.0, "PKR", "sum(sales)", Provenance(row_count=2), status=STATUS_OK, period=Period("2026-11-01", "2026-11-08")),
        "total_expenses": KPIResult("total_expenses", "Total Expenses", 800.0, "PKR", "sum(expenses)", Provenance(row_count=1), status=STATUS_OK, period=Period("2026-11-01", "2026-11-08")),
    }
    good = parse_response(json.dumps({
        "fact_ids": ["total_revenue", "total_expenses"],
        "prose": "Total revenue reached PKR 3,540.00 while total expenses were PKR 800.00.",
    }), kpis)
    vr = verify(good, kpis)
    assert vr.all_verified is True
    assert vr.verified_count >= 2


def test_verifier_blocks_swapped_metric_hallucination():
    kpis = {
        "total_revenue": KPIResult("total_revenue", "Total Revenue", 3540.0, "PKR", "sum(sales)", Provenance(row_count=2), status=STATUS_OK),
        "total_expenses": KPIResult("total_expenses", "Total Expenses", 800.0, "PKR", "sum(expenses)", Provenance(row_count=1), status=STATUS_OK),
    }
    bad = parse_response(json.dumps({
        "fact_ids": ["total_revenue", "total_expenses"],
        "prose": "Total revenue was PKR 800.00 during the week.",
    }), kpis)
    vr = verify(bad, kpis)
    assert vr.all_verified is False
    assert any(c.status == STATUS_MISMATCH for c in vr.claims)
