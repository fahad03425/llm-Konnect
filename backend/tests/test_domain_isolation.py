"""Regression coverage for switching between pharmacy and e-commerce."""

import json
from unittest.mock import AsyncMock, Mock

from fastapi import HTTPException
import pytest

from app.api import analytics, chat, files, kb, report, routes
from app.ingestion.registry import FileRegistry
from app.rag.models import ChatRequest


@pytest.fixture
def registry(tmp_path, monkeypatch):
    registry = FileRegistry(str(tmp_path / "registry.sqlite3"))
    monkeypatch.setattr("app.ingestion.registry.file_registry", registry)
    for module in (analytics, files, kb):
        monkeypatch.setattr(module, "file_registry", registry)
    return registry


def test_registered_source_cannot_be_opened_or_relabelled_in_other_domain(registry, tmp_path):
    source = tmp_path / "merchant.csv"
    source.write_text("Order ID,Revenue\n0001,40\n", encoding="utf-8")
    record = registry.set_file_status(str(source), "pending", domain="ecommerce")
    calls = [
        lambda: routes.list_sheets(str(source), domain="pharmacy"),
        lambda: routes.preview_source(routes.PreviewRequest(file_path=str(source), domain="pharmacy")),
        lambda: analytics._load_canonical(analytics.KPIRequest(file_path=str(source), domain="pharmacy")),
        lambda: kb.get_ingest_progress(str(source), domain="pharmacy"),
        lambda: files.delete_file_and_source(str(source), record.file_id, domain="pharmacy"),
    ]
    for call in calls:
        with pytest.raises(HTTPException) as error:
            call()
        assert error.value.status_code == 404
    with pytest.raises(ValueError, match="different domain"):
        registry.set_file_status(str(source), "pending", domain="pharmacy")
    assert source.exists()
    assert registry.get_file_by_id(record.file_id).domain == "ecommerce"


def test_same_upload_name_and_bytes_do_not_cross_domains(registry, monkeypatch, tmp_path):
    uploads = tmp_path / "data" / "uploads"
    monkeypatch.setattr("app.ingestion.registry.PROJECT_ROOT", str(tmp_path))
    monkeypatch.setattr(files, "get_base_dirs", lambda: (
        str(tmp_path), str(uploads), str(tmp_path / "samples"), str(tmp_path / "storage"),
    ))

    def upload(domain):
        file = Mock(filename="same.csv", read=AsyncMock(return_value=b"Order,Amount\n1,40\n"))
        with pytest.raises(StopIteration) as completed:
            files.store_upload(file, domain).send(None)
        return completed.value.value

    commerce = upload("ecommerce")
    pharmacy = upload("pharmacy")
    assert commerce["file_id"] != pharmacy["file_id"]
    assert commerce["file_path"] != pharmacy["file_path"]
    assert upload("ecommerce")["file_id"] == commerce["file_id"]
    for domain, expected in (("ecommerce", commerce), ("pharmacy", pharmacy)):
        listed = files.list_all_files(domain)["files"]
        assert [item["file_id"] for item in listed] == [expected["file_id"]]
    monkeypatch.setattr(files, "_kb", Mock())
    registry.register_or_update(commerce["file_path"], chunk_count=2, domain="ecommerce")
    files.uningest_file(files.UningestRequest(file_id=commerce["file_id"], domain="ecommerce"))
    saved = registry.get_file_by_id(commerce["file_id"])
    assert (saved.status, saved.domain, saved.chunk_count) == ("pending", "ecommerce", 0)
    files.delete_file_and_source(commerce["file_path"], commerce["file_id"], domain="ecommerce")
    assert files.list_all_files("ecommerce")["files"] == []
    assert [item["file_id"] for item in files.list_all_files("pharmacy")["files"]] == [pharmacy["file_id"]]


def test_database_metadata_with_same_group_name_stays_in_scope(monkeypatch, registry):
    monkeypatch.setattr(analytics, "_df_cache", {})
    monkeypatch.setattr(analytics, "_fetch_metadatas_from_sqlite", lambda *_, **__: [
        {"domain": "ecommerce", "order_id": "commerce-only"},
        {"domain": "pharmacy", "order_id": "pharmacy-only"},
    ])
    monkeypatch.setattr(analytics, "_build_canonical_database", lambda frame: frame)
    for domain, expected in (("pharmacy", "pharmacy-only"), ("ecommerce", "commerce-only")):
        result, _ = analytics._load_canonical(analytics.KPIRequest(file_path="db://same-group", domain=domain))
        assert result["order_id"].tolist() == [expected]


def test_chat_cannot_resume_or_delete_a_session_from_another_domain(monkeypatch):
    session = Mock()
    session.get_session.return_value = {"domain": "ecommerce", "messages": [{"content": "Order 0001"}]}
    monkeypatch.setattr(chat, "session_manager", session)
    request = ChatRequest(question="What did we discuss?", session_id="same-id", domain="pharmacy")
    for call in (
        lambda: chat.chat(request),
        lambda: chat.chat_stream(request),
        lambda: chat.get_session("same-id", "pharmacy"),
        lambda: chat.delete_session("same-id", "pharmacy"),
    ):
        with pytest.raises(HTTPException) as error:
            call()
        assert error.value.status_code == 404
    session.delete_session.assert_not_called()
    assert chat.get_session("same-id", "ecommerce")["domain"] == "ecommerce"


def test_reports_and_progress_are_scoped(monkeypatch, tmp_path):
    monkeypatch.setattr(report.settings, "reports_dir", str(tmp_path))
    monkeypatch.setattr(report, "_generation_progress", {})
    (tmp_path / "report_commerce.html").write_text("Commerce", encoding="utf-8")
    (tmp_path / "report_commerce.meta.json").write_text(json.dumps({"domain": "ecommerce"}), encoding="utf-8")
    report._set_progress("job", 40, "Calculating", domain="ecommerce")
    assert report.list_reports("pharmacy")["reports"] == []
    for call in (
        lambda: report.download_report("report_commerce.html", domain="pharmacy"),
        lambda: report.delete_report("report_commerce", domain="pharmacy"),
        lambda: report.delete_report("report_commerce.meta.json", domain="pharmacy"),
        lambda: report.report_progress("job", "pharmacy"),
    ):
        with pytest.raises(HTTPException) as error:
            call()
        assert error.value.status_code == 404
    assert report.report_progress("job", "ecommerce")["progress"] == 40
    assert report.download_report("report_commerce.html", domain="ecommerce").status_code == 200


def test_commerce_report_kpi_snapshot_is_only_exposed_for_commerce(monkeypatch, tmp_path):
    monkeypatch.setattr(report.settings, "reports_dir", str(tmp_path))
    snapshot = {"ecommerce_net_sales": {"value": 120, "unit": "USD", "status": "ok"}}
    for domain in ("ecommerce", "pharmacy"):
        (tmp_path / f"report_{domain}.meta.json").write_text(
            json.dumps({"domain": domain, "kpi_snapshot": snapshot}), encoding="utf-8"
        )

    assert report.get_report_meta("report_ecommerce", "ecommerce")["kpi_snapshot"] == snapshot
    assert "kpi_snapshot" not in report.get_report_meta("report_pharmacy", "pharmacy")
    with pytest.raises(HTTPException) as error:
        report.get_report_meta("report_ecommerce", "pharmacy")
    assert error.value.status_code == 404


def test_ecommerce_chat_scope_rejects_mixed_unknown_spoofed_and_legacy_sessions(registry, tmp_path, monkeypatch):
    from app.rag.history import SessionManager

    ecom_file = tmp_path / "orders.csv"
    ecom_file.write_text("order_id,sale_amount,currency,date\n0001,100,USD,2026-03-01\n", encoding="utf-8")
    pharm_file = tmp_path / "pharmacy.csv"
    pharm_file.write_text("invoice_id,amount,date\nINV-1,50,2026-03-01\n", encoding="utf-8")

    ecom_rec = registry.register_or_update(str(ecom_file), chunk_count=1, domain="ecommerce")
    pharm_rec = registry.register_or_update(str(pharm_file), chunk_count=1, domain="pharmacy")

    # Mixed-domain selection rejected as a whole
    mixed_req = ChatRequest(question="Net sales", session_id="s-mixed", domain="ecommerce", file_ids=[ecom_rec.file_id, pharm_rec.file_id])
    with pytest.raises(HTTPException) as exc:
        chat.validate_chat_scope(mixed_req)
    assert exc.value.status_code == 404

    # Unknown file_id rejected
    unknown_req = ChatRequest(question="Net sales", session_id="s-unk", domain="ecommerce", file_ids=["nonexistent_id"])
    with pytest.raises(HTTPException) as exc:
        chat.validate_chat_scope(unknown_req)
    assert exc.value.status_code == 404

    # Spoofed unregistered path rejected
    spoof = tmp_path / "unregistered_secret.csv"
    spoof.write_text("order_id,sale_amount\n1,999\n", encoding="utf-8")
    spoof_req = ChatRequest(question="Net sales", session_id="s-spoof", domain="ecommerce", source_files=[str(spoof)])
    with pytest.raises(HTTPException) as exc:
        chat.validate_chat_scope(spoof_req)
    assert exc.value.status_code == 404

    # Legacy unverified session file on disk rejected from ecommerce
    sm = SessionManager()
    sm.storage_path = str(tmp_path / "sessions")
    import os
    os.makedirs(sm.storage_path, exist_ok=True)
    legacy_path = os.path.join(sm.storage_path, "legacy-sess.json")
    with open(legacy_path, "w", encoding="utf-8") as f:
        json.dump([{"role": "user", "content": "old pharmacy turn"}], f)
    monkeypatch.setattr(chat, "session_manager", sm)

    with pytest.raises(HTTPException) as exc:
        chat.require_session_domain("legacy-sess", "ecommerce")
    assert exc.value.status_code == 404


def test_ecommerce_vector_collection_partition_and_revision_isolation():
    from app.ingestion.store import KnowledgeBase

    kb = KnowledgeBase()
    assert kb._collection_name_for_domain("ecommerce") != kb._collection_name_for_domain("pharmacy")
    assert kb._collection_name_for_domain("ecommerce").endswith("_ecommerce")


def test_ecommerce_shopify_snapshot_chat_works_offline_after_token_removal(registry, tmp_path, monkeypatch):
    import pandas as pd
    from app.connectors.credentials import delete_shopify_token, has_shopify_token, save_shopify_token
    from app.connectors.shopify import stage_shopify_snapshot
    from app.rag.chat import RAGChat

    monkeypatch.setattr("app.core.config.settings.storage_dir", str(tmp_path / "storage"))
    shop = "offline-chat-shop"
    save_shopify_token(shop, "shpat_secret_token_12345")
    assert has_shopify_token(shop=shop)

    orders_df = pd.DataFrame([
        {
            "record_grain": "order_line",
            "store_id": shop,
            "order_id": "gid://shopify/Order/9001",
            "display_number": "#1001",
            "line_id": "gid://shopify/LineItem/1",
            "order_date": "2026-03-12T10:00:00Z",
            "date": "2026-03-12",
            "payment_status": "paid",
            "fulfillment_status": "fulfilled",
            "currency": "USD",
            "product_sku": "001",
            "product_name": "Merino Tee",
            "quantity": 2,
            "unit_price": 40.0,
            "gross_amount": 80.0,
            "discount_amount": 10.0,
            "sale_amount": 70.0,
            "source_row": 1,
        }
    ])
    stage_shopify_snapshot(shop, "orders", orders_df, publish=True)

    # Remove token and block all network calls (offline mode)
    delete_shopify_token(shop=shop)
    assert not has_shopify_token(shop=shop)
    monkeypatch.setattr("app.rag.chat.llm.is_online_mode", lambda: False, raising=False)
    monkeypatch.setattr("requests.post", Mock(side_effect=AssertionError("Network must not be called during chat")))

    uri = f"shopify://{shop}?resource=orders"
    rec = registry.register_or_update(uri, chunk_count=1, domain="ecommerce", source_type="shopify")

    chat_engine = RAGChat()
    req = ChatRequest(question="What were total net sales in March 2026?", session_id="shopify-offline-1", domain="ecommerce", file_ids=[rec.file_id])
    chat.validate_chat_scope(req)
    res = chat_engine.ask(req)
    assert res.route == "analytics"
    assert res.computed_values["ecommerce_net_sales"]["value"] == 70.0
    assert res.computed_values["ecommerce_net_sales"]["unit"] == "USD"
    assert "shpat_" not in res.answer

