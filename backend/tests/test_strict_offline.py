from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import sys

import pandas as pd
import pytest

from app.core.config import settings
from app.core.offline_policy import OfflinePolicyError, require_ollama_endpoint
from app.core import llm as llm_module
from app.ingestion import store


@pytest.fixture(autouse=True)
def strict(monkeypatch):
    monkeypatch.setattr(settings, "strict_offline", True)


def test_loopback_ollama():
    for url in ("http://127.0.0.1:11434", "http://localhost:11434", "http://[::1]:11434"):
        require_ollama_endpoint(url)


def test_remote_ollama():
    for url in ("https://example.invalid", "http://localhost.example.invalid", "http://127.0.0.1@example.invalid"):
        with pytest.raises(OfflinePolicyError, match="loopback"):
            require_ollama_endpoint(url)


def test_cloud_blocked():
    cloud = llm_module.llm._online
    with pytest.raises(OfflinePolicyError):
        cloud.chat([])
    with pytest.raises(OfflinePolicyError):
        next(cloud.chat_stream([]))
    with pytest.raises(OfflinePolicyError):
        cloud.test_connection()


def test_no_cloud_fallback(monkeypatch):
    llm = llm_module.llm
    cloud = Mock(side_effect=AssertionError("unexpected cloud call"))
    monkeypatch.setattr(llm._online, "is_online", lambda: True)
    monkeypatch.setattr(llm._online, "chat", cloud)
    monkeypatch.setattr(llm, "_get_client", Mock(side_effect=RuntimeError("local unavailable")))
    with pytest.raises(RuntimeError, match="local unavailable"):
        llm.chat([])
    cloud.assert_not_called()


def test_downloads_blocked():
    llm = llm_module.llm
    with pytest.raises(OfflinePolicyError):
        llm.pull_model("example")
    with pytest.raises(OfflinePolicyError):
        next(llm.pull_model_stream("example"))


def test_complete_embedding_is_local_only(monkeypatch, tmp_path):
    for name in ("config.json", "model.safetensors", "tokenizer.json"):
        (tmp_path / name).write_text("test")
    monkeypatch.setattr(settings, "embedding_model_path", str(tmp_path))
    model = Mock()
    monkeypatch.setitem(sys.modules, "sentence_transformers", SimpleNamespace(SentenceTransformer=model))
    monkeypatch.setattr(store, "_global_embedders", {})
    store._get_global_embedder("strict-test")
    assert model.call_args.kwargs["local_files_only"] is True


def test_model_missing():
    with pytest.raises(ValueError, match="not installed"):
        llm_module.llm._resolve_model(None, "missing:latest", installed=[])


def test_embedding_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "embedding_model_path", str(tmp_path))
    monkeypatch.setattr(store, "_global_embedders", {})
    with pytest.raises(ValueError, match="KONNECT_EMBEDDING_MODEL_PATH"):
        store._get_global_embedder("missing-embeddings")


def test_readiness_passive(monkeypatch):
    from app.api import models
    start = Mock()
    monkeypatch.setattr(models.llm, "ensure_ollama_running", start)
    expected = {"mode": "offline"}
    monkeypatch.setattr(models.llm, "get_readiness", Mock(return_value=expected))
    assert models.get_readiness_info(SimpleNamespace(app=None), domain=None, refresh=False, autostart=True) == {**expected, "strict_offline": True}
    start.assert_not_called()


def test_explicit_start(monkeypatch):
    from app.api import models
    start = Mock(return_value=True)
    monkeypatch.setattr(models.llm, "ensure_ollama_running", start)
    assert models.start_ollama() == {"status": "ok"}
    start.assert_called_once()


def test_remote_sync_worker_blocked():
    from app.ingestion.sync_worker import sync_worker
    assert sync_worker.poll_registered_databases()["status"] == "blocked"
    assert sync_worker.sync_database_now("remote")["status"] == "blocked"


def test_external_connectors_blocked():
    from app.connectors.shopify import ShopifyConnector
    from app.connectors.tally import TallyConnector
    from app.connectors.sql import SQLConnector
    from app.regulatory.drap_sync import sync_drap_data
    for operation in (
        lambda: ShopifyConnector._request(None, "GET", "https://example.invalid"),
        lambda: TallyConnector("https://example.invalid")._fetch_from_http(),
        lambda: SQLConnector("mssql://example.invalid/db", "mssql")._get_engine(),
        sync_drap_data,
    ):
        with pytest.raises(OfflinePolicyError):
            operation()


def test_local_analytics():
    from app.analytics.tabular_query import answer_tabular_question
    frame = pd.DataFrame({"invoice_id": ["INV-31"], "product_id": ["Folder"], "quantity": [4], "source_row": [2]})
    assert answer_tabular_question("What quantity was recorded on invoice INV-31?", frame)["source_rows"] == [2]


def test_local_files(tmp_path):
    from app.connectors.csv_excel import CSVConnector
    p = tmp_path / "orders.csv"
    p.write_text("product_id,quantity\\nTray,4\\n".replace("\\n", "\n"))
    assert CSVConnector(str(p)).fetch().iloc[0]["product_id"] == "Tray"


def test_online_mode_retains_provider_dispatch(monkeypatch):
    monkeypatch.setattr(settings, "strict_offline", False)
    require_ollama_endpoint("https://example.invalid")
    llm = llm_module.llm
    monkeypatch.setattr(llm._online, "is_online", lambda: True)
    mock = Mock(return_value="online reply")
    monkeypatch.setattr(llm._online, "chat", mock)
    assert llm.chat([]) == "online reply"
    mock.assert_called_once()
