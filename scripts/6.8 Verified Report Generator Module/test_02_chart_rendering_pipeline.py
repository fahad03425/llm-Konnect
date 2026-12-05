"""Suite 02: Deterministic Matplotlib Publication Charts (Module 6.8)."""
from app.reporting.charts import render_charts
from app.reporting.report import gather_report_data


def test_render_publication_charts_creates_png_assets(sample_pharmacy_report_df, tmp_path):
    rd = gather_report_data(source_df=sample_pharmacy_report_df, domain="pharmacy", business_name="Care Pharmacy")
    chart_paths = render_charts(rd, output_dir=tmp_path)
    assert isinstance(chart_paths, dict)
    existing = [p for p in chart_paths.values() if p and p.exists() and p.stat().st_size > 500]
    assert len(existing) >= 1
