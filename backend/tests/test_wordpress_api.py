"""
WordPress plugin backend API integration tests.

Validates that the backend API endpoints used by the WordPress plugin
(health, websites, chat, ingest, sources) respond correctly without
requiring PHP or a WordPress runtime, using disposable registry/KB state.
"""
import os
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'backend'))

from app.main import app


@pytest.fixture
def isolated_kb(tmp_path, monkeypatch):
    """Use a disposable FileRegistry and mocked KnowledgeBase writes."""
    from app.api import kb
    from app.ingestion.registry import FileRegistry

    reg = FileRegistry(db_path=str(tmp_path / "registry.sqlite3"))
    monkeypatch.setattr(kb, "file_registry", reg)
    add_df = Mock(return_value=SimpleNamespace(
        total_chunks=2,
        model_dump=lambda: {"total_chunks": 2, "status": "success"},
    ))
    monkeypatch.setattr(kb._kb, "add_dataframe", add_df)
    return reg, add_df


class TestWordPressPluginAPIEndpoints:
    """Tests matching the WordPress plugin's HTTP calls to the backend."""

    def test_health_endpoint(self):
        """Plugin calls GET /api/health on 'Verify and save'."""
        client = TestClient(app)
        resp = client.get("/api/health")
        assert resp.status_code == 200
        data = resp.json()
        assert "status" in data

    def test_sources_list(self, isolated_kb):
        """Plugin reads GET /api/kb/sources to list indexed content."""
        client = TestClient(app)
        resp = client.get("/api/kb/sources")
        assert resp.status_code == 200
        data = resp.json()
        assert "files" in data
        assert isinstance(data["files"], list)

    def test_website_index_rejects_invalid_url(self):
        """Plugin sends POST /api/kb/websites; invalid URL returns 422."""
        client = TestClient(app)
        resp = client.post("/api/kb/websites", json={
            "url": "not-a-url",
            "domain": "ecommerce",
            "refresh": False,
        })
        assert resp.status_code == 422

    def test_website_index_rejects_private_url(self):
        """Plugin sends POST /api/kb/websites; loopback URL rejected."""
        client = TestClient(app)
        resp = client.post("/api/kb/websites", json={
            "url": "http://127.0.0.1:8080/page",
            "domain": "ecommerce",
            "refresh": False,
        })
        assert resp.status_code == 422

    def test_chat_requires_question(self):
        """Plugin sends POST /api/chat; missing question returns 422."""
        client = TestClient(app)
        resp = client.post("/api/chat", json={
            "domain": "ecommerce",
            "session_id": "wp-test-001",
        })
        assert resp.status_code == 422

    def test_ingest_rejects_missing_file(self, isolated_kb):
        """Plugin sends POST /api/kb/ingest with missing file; returns 404."""
        client = TestClient(app)
        resp = client.post("/api/kb/ingest", json={
            "file_path": "/nonexistent/woo-orders.csv",
            "domain": "ecommerce",
            "strategy": "row",
        })
        assert resp.status_code == 404

    def test_ingest_woo_orders_csv_with_mapping(self, tmp_path, isolated_kb):
        """Plugin syncs WooCommerce orders CSV with canonical mapping via /api/kb/ingest."""
        csv_file = tmp_path / "llmk_woo-orders.csv"
        csv_file.write_text(
            "order_id,order_date,customer_name,customer_email,total,currency,status,item_count\n"
            "1001,2026-01-15,John Doe,john@example.com,99.99,USD,completed,2\n"
            "1002,2026-01-16,Jane Smith,jane@example.com,149.50,USD,processing,3\n",
            encoding="utf-8",
        )
        client = TestClient(app)
        resp = client.post("/api/kb/ingest", json={
            "file_path": str(csv_file),
            "domain": "ecommerce",
            "strategy": "row",
            "mapping": {
                "order_id": "order_id",
                "order_date": "order_date",
                "customer_name": "customer_name",
                "customer_email": "customer_email",
                "total": "sale_amount",
                "currency": "currency",
                "status": "fulfillment_status",
                "item_count": "quantity",
            },
        })
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["total_chunks"] == 2
        assert "file_id" in data

    def test_ingest_woo_products_csv_with_mapping(self, tmp_path, isolated_kb):
        """Plugin syncs WooCommerce products CSV with canonical mapping via /api/kb/ingest."""
        csv_file = tmp_path / "llmk_woo-products.csv"
        csv_file.write_text(
            "product_id,product_name,sku,price,regular_price,sale_price,stock_quantity,stock_status,category\n"
            "501,Vitamin C,VIT-C,19.99,24.99,19.99,50,instock,Supplements\n"
            "502,Zinc Tabs,ZNC-1,12.00,12.00,,100,instock,Minerals\n",
            encoding="utf-8",
        )
        client = TestClient(app)
        resp = client.post("/api/kb/ingest", json={
            "file_path": str(csv_file),
            "domain": "ecommerce",
            "strategy": "row",
            "mapping": {
                "product_id": "platform_product_id",
                "product_name": "product_name",
                "sku": "product_sku",
                "price": "unit_price",
                "regular_price": "compare_at_price",
                "stock_quantity": "stock_qty",
                "category": "category",
            },
        })
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["total_chunks"] == 2
        assert "file_id" in data
