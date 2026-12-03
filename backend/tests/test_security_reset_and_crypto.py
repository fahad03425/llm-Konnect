from pathlib import Path
from app.api import security as security_api


def test_reset_application_data_wipes_local_app_data_and_preserves_samples_and_code(tmp_path):
    project_root = tmp_path / "project"
    uploads = project_root / "data" / "uploads"
    samples = project_root / "data" / "samples"
    root_storage = project_root / "data" / "storage"
    backend_storage = project_root / "backend" / "data" / "storage"
    sessions_dir = backend_storage / "sessions"
    creds_dir = backend_storage / "source_credentials"
    chroma_dir = project_root / "backend" / "chroma"
    reports_dir = project_root / "backend" / "reports"
    src_dir = project_root / "backend" / "app"
    external_db = tmp_path / "external_pos.sqlite3"

    for d in (uploads, samples, root_storage, sessions_dir, creds_dir, chroma_dir, reports_dir, src_dir):
        d.mkdir(parents=True, exist_ok=True)

    (uploads / "sales.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    (samples / "sample.csv").write_text("sample", encoding="utf-8")
    (project_root / "data" / "file_registry.sqlite3").write_bytes(b"sqlite")
    (project_root / "data" / ".vault_key").write_bytes(b"k" * 32)
    (root_storage / "model_settings.json").write_text("{}", encoding="utf-8")
    (sessions_dir / "chat_1.json").write_text("{}", encoding="utf-8")
    (creds_dir / "shopify.json").write_text("{}", encoding="utf-8")
    (backend_storage / "online_llm_settings.json").write_text("{}", encoding="utf-8")
    (chroma_dir / "chroma.sqlite3").write_bytes(b"chroma")
    (reports_dir / "weekly.html").write_text("<html></html>", encoding="utf-8")
    (src_dir / "main.py").write_text("# source code", encoding="utf-8")
    external_db.write_bytes(b"external")

    result = security_api.reset_application_data(
        project_root=str(project_root),
        storage_dir=str(backend_storage),
        chroma_dir=str(chroma_dir),
        reports_dir=str(reports_dir),
        vault_key_path=str(project_root / "data" / ".vault_key"),
        reinit_singletons=False,
    )

    assert result["status"] == "ok"
    assert result["errors"] == []
    assert list(uploads.iterdir()) == []
    assert list(root_storage.iterdir()) == []
    assert list(backend_storage.iterdir()) == []
    assert list(chroma_dir.iterdir()) == []
    assert list(reports_dir.iterdir()) == []
    assert not (project_root / "data" / "file_registry.sqlite3").exists()
    assert not (project_root / "data" / ".vault_key").exists()

    # Preserved: samples, source code, external DB
    assert (samples / "sample.csv").exists()
    assert (src_dir / "main.py").exists()
    assert external_db.exists()


def test_reset_application_endpoint_returns_ok(monkeypatch):
    called = {}

    def fake_reset():
        called["ok"] = True
        return {
            "status": "ok",
            "message": "Application data reset to initial state.",
            "cleared_count": 3,
            "cleared_paths": ["a", "b", "c"],
            "errors": [],
        }

    monkeypatch.setattr(security_api, "reset_application_data", fake_reset)
    routes = {r.path: r.methods for r in security_api.router.routes}
    assert "/api/security/reset-application" in routes
    assert "POST" in routes["/api/security/reset-application"]
    resp = security_api.reset_application_endpoint()
    assert resp["status"] == "ok"
    assert called.get("ok") is True
