"""Suite 04: End-to-End HTML & Multi-Page ReportLab PDF Assembly (Module 6.8)."""
from pathlib import Path
from unittest.mock import patch
from app.core.config import settings
from app.reporting.report import generate_report


def test_pdf_and_html_report_export_across_pharmacy_and_finance(sample_pharmacy_report_df, sample_finance_report_df, tmp_path):
    with patch("app.core.llm.llm.is_online_mode", return_value=False), \
         patch("app.core.llm.llm.is_ollama_alive", return_value=False), \
         patch.object(settings, "reports_dir", str(tmp_path)):
        ph = generate_report(
            source_df=sample_pharmacy_report_df,
            domain="pharmacy",
            business_name="Care Pharmacy",
            report_type="dynamic",
            formats=("html", "pdf"),
        )
        fn = generate_report(
            source_df=sample_finance_report_df,
            domain="finance",
            business_name="Crescent Advisory",
            report_type="dynamic",
            formats=("html", "pdf"),
        )

    for rep in (ph, fn):
        assert rep.verification_passed is True
        assert Path(rep.html_path).is_file() and Path(rep.html_path).stat().st_size > 1000
        assert Path(rep.pdf_path).is_file() and Path(rep.pdf_path).read_bytes().startswith(b"%PDF")
