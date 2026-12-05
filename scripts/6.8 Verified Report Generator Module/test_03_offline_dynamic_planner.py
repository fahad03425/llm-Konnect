"""Suite 03: Offline Dynamic Report Planner & Priority Ranking (Module 6.8)."""
from unittest.mock import patch
from app.core.config import settings
from app.reporting.report import generate_report


def test_offline_dynamic_planner_builds_verified_blueprint(sample_pharmacy_report_df, tmp_path):
    with patch("app.core.llm.llm.is_online_mode", return_value=False), \
         patch("app.core.llm.llm.is_ollama_alive", return_value=False), \
         patch.object(settings, "reports_dir", str(tmp_path)):
        res = generate_report(
            source_df=sample_pharmacy_report_df,
            domain="pharmacy",
            business_name="Care Pharmacy",
            report_type="dynamic",
            formats=("html",),
        )
    assert res.verification_passed is True
    assert res.blueprint is not None
    assert "3,540" in res.narrative or "3540" in res.narrative
