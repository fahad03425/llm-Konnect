"""Opt-in real-engine lifecycle check; never downloads or selects a model."""
import os

import pytest

from app.core.llm import LLMService


@pytest.mark.skipif(os.getenv("KONNECT_TEST_OLLAMA_LIVE") != "1", reason="Opt in with KONNECT_TEST_OLLAMA_LIVE=1")
def test_real_ollama_lifecycle():
    service = LLMService()
    assert service.get_status()["available"], "Start Ollama before running live tests"
    client = service._get_client()
    target = os.getenv("KONNECT_TEST_MODEL", service.model)
    model = service._resolve_model(client, override_model=target)
    running = {item["name"] for item in service.get_running_models()}
    if model in running:
        pytest.skip("Model is already in use; choose an idle model with KONNECT_TEST_MODEL")
    try:
        assert service.load_model(model, keep_alive="1m")["status"] == "loaded"
        assert model in {item["name"] for item in service.get_running_models()}
        answer = service.chat([{"role": "user", "content": "Reply with hello."}],
                              model=model, options={"num_predict": 16})
        assert answer.strip()
    finally:
        service.unload_model(model)
    assert model not in {item["name"] for item in service.get_running_models()}


@pytest.mark.skipif(os.getenv("KONNECT_TEST_OLLAMA_LIVE") != "1", reason="Opt in with KONNECT_TEST_OLLAMA_LIVE=1")
def test_real_pharmacy_and_ecommerce_chat_and_report_check(tmp_path, monkeypatch):
    """Real runtime + weights check across Pharmacy and E-commerce domains for readiness, chat, and report generation."""
    from fastapi.testclient import TestClient
    from app.main import app
    from app.core.config import settings
    from app.core.llm import llm
    from app.analytics.models import KPIResult, Provenance, STATUS_OK, UNIT_CURRENCY
    from app.reporting.models import ReportData
    from app.reporting.narrative import generate_narrative

    orig_storage = settings.storage_dir
    orig_model = llm.model
    monkeypatch.setattr(settings, "storage_dir", str(tmp_path))

    try:
        assert llm.get_status()["available"], "Start Ollama before running live tests"
        target = os.getenv("KONNECT_TEST_MODEL", "qwen2.5:3b")
        llm.set_active_model(target)

        client = TestClient(app)
        for domain in ("pharmacy", "ecommerce"):
            r = client.get(f"/api/models/readiness?domain={domain}")
            assert r.status_code == 200
            body = r.json()
            assert body["ollama"]["available"] is True
            assert body["chat_model"]["ready"] is True
            assert body["chat_model"]["resolved_model"] == llm.model
            assert body["embeddings"]["ready"] is True
            assert body["overall_ready"] is True

            # Real chat inference in domain
            resolved_chat = llm.resolve_chat_model("english", domain=domain)
            assert resolved_chat == llm.model
            chat_reply = llm.chat(
                [
                    {"role": "system", "content": f"You are a concise {domain} business assistant."},
                    {"role": "user", "content": f"In one short sentence, state the domain '{domain}' and total revenue PKR 125,000."},
                ],
                model=resolved_chat,
                options={"num_predict": 48, "temperature": 0.1},
            )
            assert chat_reply.strip()

            # Real report narrative generation in domain
            kpis = {
                "total_revenue": KPIResult(
                    key="total_revenue",
                    name="Total Revenue",
                    value=125000.0,
                    unit=UNIT_CURRENCY,
                    formula="sum(net_sales)",
                    provenance=Provenance(row_count=42),
                    status=STATUS_OK,
                )
            }
            report_data = ReportData(
                kpis=kpis,
                domain=domain,
                business_name=f"Live {domain.title()} Store",
            )
            narrative = generate_narrative(report_data, domain=domain, model=llm.model)
            assert isinstance(narrative, str) and narrative.strip()
            assert "125,000" in narrative or "Total Revenue" in narrative
    finally:
        monkeypatch.setattr(settings, "storage_dir", orig_storage)
        llm.model = orig_model
        settings.llm_model = orig_model
