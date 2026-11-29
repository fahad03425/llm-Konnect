import csv

import pandas as pd
import pytest

from app.connectors.csv_excel import CSVConnector
from app.reporting.grounding import render
from app.reporting.report import _render_source_driven_html_document, gather_report_data
from app.reporting.verifier import VerificationReport


def test_csv_connector_recovers_unquoted_comma_in_trailing_review(tmp_path):
    path = tmp_path / "orders.csv"
    path.write_text(
        "order_id,amount,review_text\n"
        '1,10,"Works well"\n'
        "2,20,Second purchase, love the packaging!\n",
        encoding="utf-8",
    )

    connector = CSVConnector(str(path))
    frame = connector.fetch()

    assert frame["review_text"].tolist() == ["Works well", "Second purchase, love the packaging!"]
    assert connector.preview(n=1)["review_text"].tolist() == ["Works well"]


def test_csv_connector_still_rejects_bad_non_text_rows(tmp_path):
    path = tmp_path / "bad.csv"
    path.write_text("order_id,amount\n1,10\n2,20,unexpected\n", encoding="utf-8")

    with pytest.raises(pd.errors.ParserError):
        CSVConnector(str(path)).fetch()


@pytest.mark.parametrize("commentary", ["Revenue grew 99%.", "Revenue grew five percent."])
def test_grounded_commentary_cannot_bypass_fact_catalog_with_numbers(commentary):
    with pytest.raises(ValueError, match="must not contain numeric claims"):
        render(["total_revenue"], [commentary], {"total_revenue": (100.0, "USD", "Total revenue")})


def test_incomplete_embedded_source_is_carried_into_html_and_pdf(tmp_path, monkeypatch):
    frame = pd.DataFrame({"revenue": [100.0]})
    frame.attrs["incomplete_source"] = True

    report_data = gather_report_data(
        source_df=frame,
        domain="retail",
        business_name="Test business",
        kpi_results={},
    )
    html = _render_source_driven_html_document(report_data, "", VerificationReport(), {})

    assert report_data.source_data_complete is False
    assert report_data.source_data_warning
    assert "Incomplete source data" in html
    assert "Source data completeness: Incomplete; results are partial" in html

    import app.reporting.pdf_report as pdf_report
    paragraph_text = []
    actual_paragraph = pdf_report.Paragraph

    def capture_paragraph(text, *args, **kwargs):
        paragraph_text.append(str(text))
        return actual_paragraph(text, *args, **kwargs)

    monkeypatch.setattr(pdf_report, "Paragraph", capture_paragraph)

    pdf_path = pdf_report.build_pdf_report(report_data, "", VerificationReport(), {}, tmp_path / "partial-report.pdf")
    assert pdf_path.is_file()
    assert any("Incomplete source data" in text for text in paragraph_text)


def test_custom_report_exports_and_reopens_without_ollama(tmp_path, monkeypatch):
    from pathlib import Path

    import pymupdf
    from fastapi.testclient import TestClient

    from app.core.config import settings
    from app.main import app
    from app.core.llm import llm
    from app.reporting import report

    monkeypatch.setattr(settings, "strict_offline", True)
    monkeypatch.setattr(settings, "reports_dir", str(tmp_path / "reports"))
    monkeypatch.setattr(llm, "is_ollama_alive", lambda **kwargs: False)

    def unexpected_inference(*args, **kwargs):
        pytest.fail("Report attempted inference while Ollama was unavailable")

    monkeypatch.setattr(llm, "chat", unexpected_inference)
    render = report.render_charts
    def verify_chart_data(data, *args, **kwargs):
        assert [(point["period"], point["revenue"]) for point in data.monthly_trend] == [("2026-01", 200)]
        return render(data, *args, **kwargs)

    monkeypatch.setattr(report, "render_charts", verify_chart_data)
    path = tmp_path / "ledger.csv"
    path.write_text(
        "date,invoice_id,product_id,quantity,amount,cost,txn_type\n"
        "2026-01-05,INV-601,Desk Tray,3,120,60,sale\n"
        "2026-01-20,INV-602,Storage Box,2,80,30,sale\n"
        "2026-01-20,EXP-604,,,40,,expense\n"
        "2026-02-05,INV-603,Excluded Lamp,5,9000,100,sale\n",
        encoding="utf-8",
    )
    fields = ("date", "invoice_id", "product_id", "quantity", "amount", "cost", "txn_type")
    request = {
        "file_path": str(path), "domain": "pharmacy", "mapping": dict(zip(fields, fields)),
        "business_name": "Cedar Trading", "range_preset": "custom",
        "filters": {"date_from": "2026-01-01", "date_to": "2026-01-20"},
        "formats": ["html", "pdf"], "report_type": "dynamic",
    }
    client = TestClient(app)
    invalid = {**request, "filters": {"date_from": "2026-01-20", "date_to": "2026-01-01"}}
    assert client.post("/api/report/generate", json=invalid).status_code == 422
    result = client.post("/api/report/generate", json=request)
    assert result.status_code == 200, result.text
    data = result.json()
    payload = data["report"]
    assert payload["period"] == {"start": "2026-01-01", "end": "2026-01-20"}
    assert payload["kpi_snapshot"]["total_revenue"]["value"] == 200
    assert payload["blueprint"]["narrative_source"] == "deterministic"
    assert payload["model_used"] is None
    assert payload["charts"]
    assert all(Path(chart).is_file() for chart in payload["charts"].values())
    html = client.get(data["download_url_html"], params={"domain": "pharmacy"})
    pdf = client.get(data["download_url_pdf"], params={"domain": "pharmacy", "download": "true"})
    assert html.status_code == pdf.status_code == 200
    assert "attachment" in pdf.headers["content-disposition"]
    with pymupdf.open(stream=pdf.content, filetype="pdf") as document:
        text = "\n".join(page.get_text() for page in document)
        assert any(page.get_images() for page in document)
    for output in (html.text, text):
        assert "Cedar Trading" in output
        assert "2026-01-20" in output
        assert "Excluded Lamp" not in output
        assert "Desk Tray" in output and "Storage Box" in output
        assert "PKR 200" in output
        assert "historical seasonal upticks" not in output
    history = client.get("/api/report/list", params={"domain": "pharmacy"})
    assert history.status_code == 200
    assert Path(payload["pdf_path"]).name in history.text
    assert client.get(data["download_url_pdf"], params={"domain": "pharmacy"}).content == pdf.content
