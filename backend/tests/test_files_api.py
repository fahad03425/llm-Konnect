import os
import tempfile
import pytest
from fastapi.testclient import TestClient
from unittest.mock import patch, MagicMock

from app.main import app
from app.ingestion.registry import file_registry, FileRegistry
from app.ingestion.store import KnowledgeBase

client = TestClient(app)

@pytest.fixture
def mock_kb():
    with patch("app.api.files._kb") as mock:
        yield mock

def test_list_files():
    res = client.get("/api/files")
    assert res.status_code == 200
    data = res.json()
    assert "files" in data
    assert "total_files" in data
    assert "total_ingested_files" in data
    assert isinstance(data["files"], list)

def test_upload_and_delete_file():
    test_content = b"product_name,batch,expiry_date,price,quantity\nPanadol,B1,2026-12-31,50.0,100\n"
    uploaded_path = None
    try:
        # 1. Upload a temporary csv file
        res = client.post("/api/files/upload", files={"file": ("test_upload_lifecycle.csv", test_content, "text/csv")})
        assert res.status_code == 200
        data = res.json()
        assert data["filename"] == "test_upload_lifecycle.csv"
        uploaded_path = data["file_path"]
        assert os.path.exists(uploaded_path)

        # 2. An identical pending upload reuses the same file.
        dup_res = client.post("/api/files/upload", files={"file": ("test_upload_lifecycle.csv", test_content, "text/csv")})
        assert dup_res.status_code == 200
        assert dup_res.json()["file_id"] == data["file_id"]

        # 3. Reuse identical pending contents even when uploaded under a new name.
        dup_content_res = client.post("/api/files/upload", files={"file": ("renamed_duplicate.csv", test_content, "text/csv")})
        assert dup_content_res.status_code == 200
        assert dup_content_res.json()["file_path"] == uploaded_path

        # 4. Verify file appears in /api/files
        list_res = client.get("/api/files")
        filenames = [f["filename"] for f in list_res.json()["files"]]
        assert "test_upload_lifecycle.csv" in filenames
    finally:
        # 5. Clean up files cleanly
        client.delete("/api/files?filename=test_upload_lifecycle.csv")
        if uploaded_path and os.path.exists(uploaded_path):
            try:
                os.remove(uploaded_path)
            except Exception:
                pass

def test_un_ingest_endpoint(mock_kb):
    res = client.post("/api/files/un-ingest", json={"file_id": "file_test123", "file_path": "data/uploads/sample.csv"})
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "success"

def test_processing_status_persists_on_refresh():
    # Simulate a file set to 'processing' with live progress
    mock_file = "data/uploads/test_mock_processing.csv"
    rec = file_registry.set_file_status(
        file_path=mock_file,
        status="processing",
        domain="pharmacy",
        strategy="row",
        progress=45.0,
        step_text="Generating embeddings..."
    )

    try:
        res = client.get("/api/files")
        assert res.status_code == 200
        files = res.json()["files"]
        sample_file = next((f for f in files if "test_mock_processing.csv" in f["filename"]), None)
        assert sample_file is not None
        assert sample_file["is_processing"] is True
        assert sample_file["status"] == "processing"
        assert sample_file["progress"] >= 45.0
        assert "Generating embeddings" in sample_file["step_text"]
    finally:
        # Clean up test status cleanly
        file_registry.delete_file(rec.file_id)
        file_registry.delete_file(mock_file)

def test_failed_status_with_error_message():
    # Simulate a failed ingestion with error message
    mock_file = "data/uploads/test_mock_failed.csv"
    rec = file_registry.set_file_status(
        file_path=mock_file,
        status="failed",
        domain="pharmacy",
        strategy="row",
        progress=0.0,
        step_text="Failed",
        error_message="Invalid column format"
    )

    try:
        res = client.get("/api/files")
        assert res.status_code == 200
        files = res.json()["files"]
        sample_file = next((f for f in files if "test_mock_failed.csv" in f["filename"]), None)
        assert sample_file is not None
        assert sample_file["is_processing"] is False
        assert sample_file["status"] == "failed"
        assert sample_file["error_message"] == "Invalid column format"
    finally:
        # Clean up cleanly
        file_registry.delete_file(rec.file_id)
        file_registry.delete_file(mock_file)


def test_pending_source_upload_resumes_only_within_its_domain(tmp_path, monkeypatch):
    import asyncio
    import io
    from pathlib import Path

    from fastapi import HTTPException, UploadFile

    from app.api import files, routes

    uploads = tmp_path / "data" / "uploads"
    uploads.mkdir(parents=True)
    registry = FileRegistry(str(tmp_path / "registry.sqlite3"))
    monkeypatch.setattr("app.ingestion.registry.PROJECT_ROOT", str(tmp_path))
    monkeypatch.setattr(files, "get_base_dirs", lambda: (
        str(tmp_path), str(uploads), str(tmp_path / "samples"), str(tmp_path / "storage"),
    ))
    monkeypatch.setattr(files, "file_registry", registry)
    data = b"Order ID,Sale Amount\n0001,40.00\n"

    def upload(domain, content=data, filename="orders.csv", endpoint=routes.upload_file):
        return asyncio.run(endpoint(UploadFile(io.BytesIO(content), filename=filename), domain))

    original = upload("pharmacy")
    original_bytes = Path(original["file_path"]).read_bytes()
    resumed = upload("ecommerce")
    registry.set_file_status(resumed["file_path"], status="pending", step_text="Previewed")

    assert resumed["file_id"] != original["file_id"]
    assert resumed["file_path"] != original["file_path"]
    assert Path(original["file_path"]).read_bytes() == original_bytes
    assert [item["filename"] for item in files.list_all_files("ecommerce")["files"]] == ["orders.csv"]
    assert [item["file_id"] for item in files.list_all_files("pharmacy")["files"]] == [original["file_id"]]

    alias = upload("ecommerce", filename="renamed.csv", endpoint=files.upload_file)
    assert alias["file_id"] == resumed["file_id"]
    assert not (uploads / "ecommerce" / "renamed.csv").exists()

    with pytest.raises(HTTPException) as error:
        files.quick_ingest_file(files.QuickIngestRequest(file_path=resumed["file_path"], domain="pharmacy"))
    assert error.value.status_code == 404
    with pytest.raises(HTTPException) as error:
        files.delete_file_and_source(resumed["file_path"], resumed["file_id"], domain="pharmacy")
    assert error.value.status_code == 404
    assert Path(resumed["file_path"]).exists()

    registry.register_or_update(resumed["file_path"], chunk_count=2, domain="ecommerce")
    with pytest.raises(HTTPException) as error:
        upload("ecommerce")
    assert error.value.status_code == 409
    assert "already ingested" in error.value.detail

    with pytest.raises(HTTPException) as error:
        upload("ecommerce", b"different data")
    assert error.value.status_code == 409



@pytest.mark.parametrize("processing", [False, True])
def test_unindexed_delete_skips_chroma_and_preserves_other_paths(tmp_path, monkeypatch, processing):
    from unittest.mock import Mock

    from app.api import files

    upload = tmp_path / "upload" / "orders.csv"
    sample = tmp_path / "sample" / "orders.csv"
    for path in (upload, sample):
        path.parent.mkdir()
        path.write_text("Order ID,Amount\n001,40\n", encoding="utf-8")

    registry = FileRegistry(str(tmp_path / "registry.sqlite3"))
    kb = Mock()
    monkeypatch.setattr(files, "file_registry", registry)
    monkeypatch.setattr(files, "_kb", kb)
    record = registry.set_file_status(str(upload), "processing" if processing else "pending", domain="ecommerce")
    registry.set_file_status(str(sample), "pending", domain="ecommerce")

    if processing:
        files._begin_ingestion(str(upload))
    try:
        deleted = files.delete_file_and_source(str(upload), record.file_id, upload.name, domain="ecommerce")
        assert deleted["deleted_from_disk"] is True
        assert not upload.exists()
        assert sample.exists()
        assert registry.get_file_by_id(record.file_id) is None
        kb.delete_source.assert_not_called()
        if processing:
            assert files._is_task_cancelled(str(upload))
            files._update_task(str(upload), record.file_id, 50, "Late worker progress")
            assert registry.get_file_by_id(record.file_id) is None
    finally:
        if processing:
            files._finish_ingestion(str(upload), record.file_id, published=True)
    if processing:
        kb.delete_source.assert_called_once_with(record.file_id, source_path=str(upload))
