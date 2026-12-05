"""Suite 05: Regenerate/Fallback Safety & FastAPI Report History (Module 6.8)."""
import json
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.core.config import settings
from app.main import app
from app.reporting.report import generate_report


def test_hallucinated_llm_narrative_falls_back_to_verified_deterministic_summary(sample_pharmacy_report_df, tmp_path):
    bad_llm = json.dumps({
        "fact_ids": ["total_revenue"],
        "prose": "Total revenue reached PKR 999,999.00 this week.",
    })
    with patch("app.core.llm.llm.is_online_mode", return_value=False), \
         patch("app.core.llm.llm.is_ollama_alive", return_value=True), \
         patch("app.reporting.narrative._invoke_narrative_llm", return_value=bad_llm), \
         patch.object(settings, "reports_dir", str(tmp_path)):
        res = generate_report(
            source_df=sample_pharmacy_report_df,
            domain="pharmacy",
            business_name="Care Pharmacy",
            report_type="dynamic",
            max_regeneration_attempts=1,
            formats=("html",),
        )
    assert res.verification_passed is True
    assert "999,999" not in res.narrative


def test_report_list_api_scoping(tmp_path):
    client = TestClient(app)
    with patch.object(settings, "reports_dir", str(tmp_path)):
        res = client.get("/api/report/list?domain=finance")
    assert res.status_code == 200
    assert res.json()["reports"] == []
