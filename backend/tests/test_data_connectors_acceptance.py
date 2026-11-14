"""End-to-end acceptance tests for Task 2: Data connectors (Excel, Tally HTTP/ODBC, Shopify)."""
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.connectors.shopify import (
    ShopifyConnector,
    has_published_shopify_snapshot,
    load_published_shopify_snapshot,
)
from app.connectors.tally import TALLY_ODBC_COLLECTIONS, parse_tally_xml


PHARMACY_TALLY_DAYBOOK_XML = b"""<?xml version="1.0" encoding="utf-8"?>
<ENVELOPE>
  <BODY>
    <EXPORTDATA>
      <TALLYMESSAGE>
        <VOUCHER VCHTYPE="Sales" ACTION="Create" REMOTEID="vch-sales-001">
          <DATE>20261005</DATE>
          <VOUCHERTYPENAME>Sales</VOUCHERTYPENAME>
          <VOUCHERNUMBER>SINV-101</VOUCHERNUMBER>
          <PARTYLEDGERNAME>City Care Pharmacy</PARTYLEDGERNAME>
          <NARRATION>OTC and antibiotic sale</NARRATION>
          <ALLINVENTORYENTRIES.LIST>
            <STOCKITEMNAME>Panadol 500mg</STOCKITEMNAME>
            <RATE>20.00/Strip</RATE>
            <BILLEDQTY>10 Strip</BILLEDQTY>
            <AMOUNT>-200.00</AMOUNT>
            <BATCHALLOCATIONS.LIST>
              <BATCHNAME>BAT-101</BATCHNAME>
              <EXPIRYPERIOD>20271231</EXPIRYPERIOD>
            </BATCHALLOCATIONS.LIST>
          </ALLINVENTORYENTRIES.LIST>
          <ALLINVENTORYENTRIES.LIST>
            <STOCKITEMNAME>Augmentin 625mg</STOCKITEMNAME>
            <RATE>150.00/Box</RATE>
            <BILLEDQTY>2 Box</BILLEDQTY>
            <AMOUNT>-300.00</AMOUNT>
            <BATCHALLOCATIONS.LIST>
              <BATCHNAME>BAT-202</BATCHNAME>
              <EXPIRYPERIOD>20270630</EXPIRYPERIOD>
            </BATCHALLOCATIONS.LIST>
          </ALLINVENTORYENTRIES.LIST>
        </VOUCHER>
        <VOUCHER VCHTYPE="Purchase" ACTION="Create" REMOTEID="vch-pur-001">
          <DATE>20261006</DATE>
          <VOUCHERTYPENAME>Purchase</VOUCHERTYPENAME>
          <VOUCHERNUMBER>PINV-501</VOUCHERNUMBER>
          <PARTYLEDGERNAME>MedSource Distributors</PARTYLEDGERNAME>
          <NARRATION>Monthly restock</NARRATION>
          <ALLINVENTORYENTRIES.LIST>
            <STOCKITEMNAME>Panadol 500mg</STOCKITEMNAME>
            <RATE>14.00/Strip</RATE>
            <BILLEDQTY>10 Strip</BILLEDQTY>
            <AMOUNT>140.00</AMOUNT>
            <BATCHALLOCATIONS.LIST>
              <BATCHNAME>BAT-101</BATCHNAME>
              <EXPIRYPERIOD>20271231</EXPIRYPERIOD>
            </BATCHALLOCATIONS.LIST>
          </ALLINVENTORYENTRIES.LIST>
        </VOUCHER>
      </TALLYMESSAGE>
    </EXPORTDATA>
  </BODY>
</ENVELOPE>"""


PHARMACY_TALLY_LEDGER_AND_STOCK_XML = b"""<?xml version="1.0" encoding="utf-8"?>
<ENVELOPE>
  <BODY>
    <DATA>
      <TALLYMESSAGE>
        <LEDGER NAME="City Care Pharmacy" RESERVEDNAME="">
          <PARENT>Sundry Debtors</PARENT>
          <OPENINGBALANCE>-1500.00</OPENINGBALANCE>
          <CLOSINGBALANCE>-2200.00</CLOSINGBALANCE>
        </LEDGER>
        <STOCKITEM NAME="Amoxil 500mg Cap" RESERVEDNAME="">
          <PARENT>Antibiotics</PARENT>
          <BASEUNITS>Box</BASEUNITS>
          <CLOSINGBALANCE>40 Box</CLOSINGBALANCE>
          <CLOSINGRATE>85.00/Box</CLOSINGRATE>
          <CLOSINGVALUE>3400.00</CLOSINGVALUE>
        </STOCKITEM>
      </TALLYMESSAGE>
    </DATA>
  </BODY>
</ENVELOPE>"""


class _MemoryKB:
    """Deterministic in-memory stand-in for Chroma KnowledgeBase so tests avoid model downloads."""

    def __init__(self):
        self.collection_name = "test_acceptance_kb"
        self.frames = []

    def add_dataframe(self, df, **kwargs):
        copy_df = df.copy()
        self.frames.append((copy_df, kwargs))
        return SimpleNamespace(
            total_chunks=len(copy_df),
            model_dump=lambda: {"total_chunks": len(copy_df)},
        )

    def get_dataframe(self, file_ids=None, source_files=None, domain=None):
        if not self.frames:
            return pd.DataFrame()
        return self.frames[-1][0].copy()

    def search(self, query, **kwargs):
        return []


@pytest.fixture
def connector_servers(monkeypatch):
    """Loopback HTTP servers simulating Tally HTTP/XML + paginated Shopify REST/GraphQL."""
    events = []
    fail_shopify = {"mode": None}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send_payload(self, payload, status=200, headers=None):
            body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Content-Type", "text/xml" if isinstance(payload, bytes) else "application/json")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            token = self.headers.get("X-Shopify-Access-Token")
            events.append(("GET", self.path, token))
            if fail_shopify["mode"] == "http_500":
                return self.send_payload({"error": "Shopify upstream error"}, 500)
            if token == "bad-token":
                return self.send_payload({"error": "Unauthorized"}, 401)
            parsed = urlsplit(self.path)
            qs = parse_qs(parsed.query)
            origin = f"http://127.0.0.1:{self.server.server_port}"

            if parsed.path.endswith("orders.json"):
                page2 = "page_info" in qs
                if not page2:
                    orders = [{
                        "id": 1001,
                        "name": "#2001",
                        "created_at": "2026-10-01T10:00:00Z",
                        "currency": "USD",
                        "financial_status": "paid",
                        "total_shipping_price_set": {"shop_money": {"amount": "12.00"}},
                        "total_tax": "5.00",
                        "customer": {"id": 501, "email": "buyer1@example.com"},
                        "refunds": [{
                            "created_at": "2026-10-02T09:00:00Z",
                            "refund_line_items": [{"line_item_id": 11, "subtotal": "10.00"}],
                            "transactions": [{"kind": "refund", "status": "success", "amount": "10.00"}],
                        }],
                        "line_items": [
                            {"id": 11, "product_id": 801, "variant_id": 901, "title": "Denim Jacket", "sku": "00111", "quantity": 1, "price": "100.00", "total_discount": "0.00"},
                            {"id": 12, "product_id": 802, "variant_id": 902, "title": "Canvas Belt", "sku": "00222", "quantity": 2, "price": "25.00", "total_discount": "0.00"},
                        ],
                    }]
                    link = f'<{origin}/admin/api/2026-07/orders.json?page_info=ord_p2>; rel="next"'
                    return self.send_payload({"orders": orders}, headers={"Link": link})
                orders = [{
                    "id": 1002,
                    "name": "#2002",
                    "created_at": "2026-10-03T11:00:00Z",
                    "currency": "USD",
                    "financial_status": "paid",
                    "total_shipping_price_set": {"shop_money": {"amount": "8.00"}},
                    "total_tax": "0.00",
                    "customer": {"id": 502, "email": "buyer2@example.com"},
                    "refunds": [],
                    "line_items": [
                        {"id": 21, "product_id": 803, "variant_id": 903, "title": "Wool Scarf", "sku": "00333", "quantity": 1, "price": "60.00", "total_discount": "5.00"},
                    ],
                }]
                return self.send_payload({"orders": orders})

            if parsed.path.endswith("products.json"):
                page2 = "page_info" in qs
                item = {
                    "id": 802 if page2 else 801,
                    "title": "Canvas Belt" if page2 else "Denim Jacket",
                    "variants": [{
                        "id": 902 if page2 else 901,
                        "inventory_item_id": 702 if page2 else 701,
                        "sku": "00222" if page2 else "00111",
                        "price": "25.00" if page2 else "100.00",
                        "compare_at_price": "35.00" if page2 else "130.00",
                        "inventory_quantity": 15 if page2 else 6,
                    }],
                }
                headers = {} if page2 else {"Link": f'<{origin}/admin/api/2026-07/products.json?page_info=prod_p2>; rel="next"'}
                return self.send_payload({"products": [item]}, headers=headers)

            return self.send_payload({"error": "Not found"}, 404)

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length)
            token = self.headers.get("X-Shopify-Access-Token")
            events.append(("POST", self.path, token, body.decode("utf-8", errors="ignore")))

            if self.path.startswith("/tally"):
                if b"DayBook" in body:
                    return self.send_payload(PHARMACY_TALLY_DAYBOOK_XML)
                return self.send_payload(b"<ENVELOPE><LINEERROR>Unsupported report</LINEERROR></ENVELOPE>")

            if fail_shopify["mode"] == "http_500":
                return self.send_payload({"errors": [{"message": "Internal Shopify error"}]}, 500)

            payload = json.loads(body)
            query_str = payload.get("query", "")
            if token and "no-reviews" in token:
                return self.send_payload({
                    "errors": [{"message": f"Access denied for token {token}: read_metaobjects scope missing"}]
                })
            if "ShopContext" in query_str:
                return self.send_payload({
                    "data": {
                        "shop": {
                            "id": "gid://shopify/Shop/1",
                            "name": "Acceptance Store",
                            "myshopifyDomain": "acceptance-shop.myshopify.com",
                            "currencyCode": "USD",
                            "ianaTimezone": "America/New_York",
                        },
                        "currentAppInstallation": {
                            "accessScopes": [
                                {"handle": "read_orders"},
                                {"handle": "read_all_orders"},
                                {"handle": "read_products"},
                                {"handle": "read_inventory"},
                                {"handle": "read_metaobjects"},
                            ]
                        },
                    }
                })
            if "query Orders" in query_str:
                after = (payload.get("variables") or {}).get("after")
                if not after:
                    edge = {
                        "node": {
                            "id": "gid://shopify/Order/1001",
                            "name": "#2001",
                            "createdAt": "2026-10-01T10:00:00Z",
                            "updatedAt": "2026-10-01T10:05:00Z",
                            "processedAt": "2026-10-01T10:00:00Z",
                            "cancelledAt": None,
                            "cancelReason": None,
                            "displayFinancialStatus": "PAID",
                            "displayFulfillmentStatus": "FULFILLED",
                            "test": False,
                            "currencyCode": "USD",
                            "paymentGatewayNames": ["shopify_payments"],
                            "customer": {"id": "gid://shopify/Customer/501", "numberOfOrders": "2"},
                            "currentTotalPriceSet": {"shopMoney": {"amount": "167.00", "currencyCode": "USD"}},
                            "totalPriceSet": {"shopMoney": {"amount": "167.00", "currencyCode": "USD"}},
                            "subtotalPriceSet": {"shopMoney": {"amount": "150.00", "currencyCode": "USD"}},
                            "totalDiscountsSet": {"shopMoney": {"amount": "0.00", "currencyCode": "USD"}},
                            "totalShippingPriceSet": {"shopMoney": {"amount": "12.00", "currencyCode": "USD"}},
                            "totalTaxSet": {"shopMoney": {"amount": "5.00", "currencyCode": "USD"}},
                            "totalRefundedSet": {"shopMoney": {"amount": "0.00", "currencyCode": "USD"}},
                            "lineItems": {
                                "pageInfo": {"hasNextPage": False, "endCursor": None},
                                "edges": [
                                    {
                                        "node": {
                                            "id": "gid://shopify/LineItem/11",
                                            "name": "Denim Jacket",
                                            "sku": "00111",
                                            "quantity": 1,
                                            "currentQuantity": 1,
                                            "originalUnitPriceSet": {"shopMoney": {"amount": "100.00", "currencyCode": "USD"}},
                                            "discountedUnitPriceSet": {"shopMoney": {"amount": "100.00", "currencyCode": "USD"}},
                                            "originalTotalSet": {"shopMoney": {"amount": "100.00", "currencyCode": "USD"}},
                                            "discountedTotalSet": {"shopMoney": {"amount": "100.00", "currencyCode": "USD"}},
                                            "totalDiscountSet": {"shopMoney": {"amount": "0.00", "currencyCode": "USD"}},
                                            "product": {"id": "gid://shopify/Product/801", "title": "Denim Jacket", "productType": "Apparel", "vendor": "Acceptance", "status": "ACTIVE"},
                                            "variant": {"id": "gid://shopify/ProductVariant/901", "title": "M", "sku": "00111", "inventoryQuantity": 6, "inventoryItem": {"id": "gid://shopify/InventoryItem/701", "unitCost": {"amount": "45.00", "currencyCode": "USD"}}},
                                        }
                                    },
                                    {
                                        "node": {
                                            "id": "gid://shopify/LineItem/12",
                                            "name": "Canvas Belt",
                                            "sku": "00222",
                                            "quantity": 2,
                                            "currentQuantity": 2,
                                            "originalUnitPriceSet": {"shopMoney": {"amount": "25.00", "currencyCode": "USD"}},
                                            "discountedUnitPriceSet": {"shopMoney": {"amount": "25.00", "currencyCode": "USD"}},
                                            "originalTotalSet": {"shopMoney": {"amount": "50.00", "currencyCode": "USD"}},
                                            "discountedTotalSet": {"shopMoney": {"amount": "50.00", "currencyCode": "USD"}},
                                            "totalDiscountSet": {"shopMoney": {"amount": "0.00", "currencyCode": "USD"}},
                                            "product": {"id": "gid://shopify/Product/802", "title": "Canvas Belt", "productType": "Accessories", "vendor": "Acceptance", "status": "ACTIVE"},
                                            "variant": {"id": "gid://shopify/ProductVariant/902", "title": "One Size", "sku": "00222", "inventoryQuantity": 15, "inventoryItem": {"id": "gid://shopify/InventoryItem/702", "unitCost": {"amount": "10.00", "currencyCode": "USD"}}},
                                        }
                                    },
                                ],
                            },
                            "refunds": [],
                        }
                    }
                    return self.send_payload({
                        "data": {
                            "orders": {
                                "pageInfo": {"hasNextPage": True, "endCursor": "ord_p2"},
                                "edges": [edge],
                            }
                        }
                    })
                edge2 = {
                    "node": {
                        "id": "gid://shopify/Order/1002",
                        "name": "#2002",
                        "createdAt": "2026-10-03T11:00:00Z",
                        "updatedAt": "2026-10-03T11:05:00Z",
                        "processedAt": "2026-10-03T11:00:00Z",
                        "cancelledAt": None,
                        "cancelReason": None,
                        "displayFinancialStatus": "PAID",
                        "displayFulfillmentStatus": "FULFILLED",
                        "test": False,
                        "currencyCode": "USD",
                        "paymentGatewayNames": ["shopify_payments"],
                        "customer": {"id": "gid://shopify/Customer/502", "numberOfOrders": "1"},
                        "currentTotalPriceSet": {"shopMoney": {"amount": "63.00", "currencyCode": "USD"}},
                        "totalPriceSet": {"shopMoney": {"amount": "63.00", "currencyCode": "USD"}},
                        "subtotalPriceSet": {"shopMoney": {"amount": "55.00", "currencyCode": "USD"}},
                        "totalDiscountsSet": {"shopMoney": {"amount": "5.00", "currencyCode": "USD"}},
                        "totalShippingPriceSet": {"shopMoney": {"amount": "8.00", "currencyCode": "USD"}},
                        "totalTaxSet": {"shopMoney": {"amount": "0.00", "currencyCode": "USD"}},
                        "totalRefundedSet": {"shopMoney": {"amount": "0.00", "currencyCode": "USD"}},
                        "lineItems": {
                            "pageInfo": {"hasNextPage": False, "endCursor": None},
                            "edges": [
                                {
                                    "node": {
                                        "id": "gid://shopify/LineItem/21",
                                        "name": "Wool Scarf",
                                        "sku": "00333",
                                        "quantity": 1,
                                        "currentQuantity": 1,
                                        "originalUnitPriceSet": {"shopMoney": {"amount": "60.00", "currencyCode": "USD"}},
                                        "discountedUnitPriceSet": {"shopMoney": {"amount": "55.00", "currencyCode": "USD"}},
                                        "originalTotalSet": {"shopMoney": {"amount": "60.00", "currencyCode": "USD"}},
                                        "discountedTotalSet": {"shopMoney": {"amount": "55.00", "currencyCode": "USD"}},
                                        "totalDiscountSet": {"shopMoney": {"amount": "5.00", "currencyCode": "USD"}},
                                        "product": {"id": "gid://shopify/Product/803", "title": "Wool Scarf", "productType": "Accessories", "vendor": "Acceptance", "status": "ACTIVE"},
                                        "variant": {"id": "gid://shopify/ProductVariant/903", "title": "Charcoal", "sku": "00333", "inventoryQuantity": 9, "inventoryItem": {"id": "gid://shopify/InventoryItem/703", "unitCost": {"amount": "22.00", "currencyCode": "USD"}}},
                                    }
                                }
                            ],
                        },
                        "refunds": [],
                    }
                }
                return self.send_payload({
                    "data": {
                        "orders": {
                            "pageInfo": {"hasNextPage": False, "endCursor": "ord_done"},
                            "edges": [edge2],
                        }
                    }
                })
            if "query Products" in query_str:
                after = (payload.get("variables") or {}).get("after")
                node = {
                    "id": "gid://shopify/Product/802" if after else "gid://shopify/Product/801",
                    "legacyResourceId": "802" if after else "801",
                    "title": "Canvas Belt" if after else "Denim Jacket",
                    "handle": "canvas-belt" if after else "denim-jacket",
                    "vendor": "Acceptance",
                    "productType": "Accessories" if after else "Apparel",
                    "tags": ["featured"],
                    "status": "ACTIVE",
                    "createdAt": "2026-09-01T00:00:00Z",
                    "updatedAt": "2026-10-01T00:00:00Z",
                    "variants": {
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                        "nodes": [{
                            "id": "gid://shopify/ProductVariant/902" if after else "gid://shopify/ProductVariant/901",
                            "legacyResourceId": "902" if after else "901",
                            "title": "One Size" if after else "M",
                            "sku": "00222" if after else "00111",
                            "barcode": None,
                            "price": "25.00" if after else "100.00",
                            "compareAtPrice": "35.00" if after else "130.00",
                            "inventoryQuantity": 15 if after else 6,
                            "createdAt": "2026-09-01T00:00:00Z",
                            "updatedAt": "2026-10-01T00:00:00Z",
                            "inventoryItem": {
                                "id": "gid://shopify/InventoryItem/702" if after else "gid://shopify/InventoryItem/701",
                                "legacyResourceId": "702" if after else "701",
                                "tracked": True,
                                "unitCost": {"amount": "10.00" if after else "45.00", "currencyCode": "USD"},
                                "inventoryLevels": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": []},
                            },
                        }],
                    },
                }
                return self.send_payload({
                    "data": {
                        "products": {
                            "pageInfo": {"hasNextPage": not bool(after), "endCursor": "prod_p2" if not after else "prod_done"},
                            "nodes": [node],
                        }
                    }
                })
            if "Costs" in query_str:
                return self.send_payload({
                    "data": {
                        "nodes": [
                            {"legacyResourceId": "701", "unitCost": {"amount": "45.00", "currencyCode": "USD"}},
                            {"legacyResourceId": "702", "unitCost": {"amount": "10.00", "currencyCode": "USD"}},
                        ]
                    }
                })
            if "Reviews" in query_str:
                after = (payload.get("variables") or {}).get("after")
                node = {
                    "fields": [
                        {"key": "product_title", "value": "Canvas Belt" if after else "Denim Jacket"},
                        {"key": "rating", "value": "5" if after else "4"},
                        {"key": "body", "value": "Great quality" if after else "Fits nicely"},
                    ],
                    "updatedAt": "2026-10-04",
                }
                return self.send_payload({
                    "data": {
                        "metaobjects": {
                            "nodes": [node],
                            "pageInfo": {
                                "hasNextPage": not bool(after),
                                "endCursor": "rev_p2" if not after else "done",
                            },
                        }
                    }
                })
            return self.send_payload({"errors": [{"message": "Unknown GraphQL query"}]})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    origin = f"http://127.0.0.1:{server.server_port}"

    orig_init = ShopifyConnector.__init__

    def local_init(self, *args, **kwargs):
        orig_init(self, *args, **kwargs)
        self.base_url = origin + "/admin/api/2026-07"

    monkeypatch.setattr(ShopifyConnector, "__init__", local_init)
    try:
        yield origin, events, fail_shopify
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


@pytest.fixture
def isolated_env(tmp_path, monkeypatch):
    """Isolate registry, encrypted vault, profiles, contracts, snapshots, and KB state in tmp_path."""
    from app.main import app
    from app.api import analytics, kb, routes
    from app.connectors import credentials
    from app.core.config import settings
    from app.ingestion import registry as registry_mod
    from app.ingestion.registry import FileRegistry
    from app.rag.chat import rag_chat

    reg = FileRegistry(str(tmp_path / "registry.db"))
    mem_kb = _MemoryKB()

    monkeypatch.setattr(settings, "storage_dir", str(tmp_path / "storage"))
    monkeypatch.setattr(credentials, "get_vault_key", lambda: b"k" * 32)
    monkeypatch.setattr("app.connectors.shopify._snapshots_root", lambda: tmp_path / "shopify_snapshots")
    monkeypatch.setattr("app.connectors.tally._tally_snapshots_root", lambda: tmp_path / "tally_snapshots")

    monkeypatch.setattr(registry_mod, "file_registry", reg)
    monkeypatch.setattr(routes, "file_registry", reg)
    monkeypatch.setattr(kb, "file_registry", reg)
    monkeypatch.setattr(analytics, "file_registry", reg)
    monkeypatch.setattr(kb, "_kb", mem_kb)
    monkeypatch.setattr(rag_chat, "kb", mem_kb)

    analytics._df_cache.clear()
    yield TestClient(app), reg, mem_kb, tmp_path
    analytics._df_cache.clear()


def _run_wizard(client, file_path, domain, mapping, *, sheet_name=None, table_or_query=None, source_options=None):
    payload = {
        "file_path": file_path,
        "domain": domain,
        "mapping": mapping,
        "save_profile": True,
    }
    if sheet_name:
        payload["sheet_name"] = sheet_name
    if table_or_query:
        payload["table_or_query"] = table_or_query
    if source_options:
        payload["source_options"] = source_options

    for endpoint in ("mapping/confirm", "normalize", "validate", "clean"):
        res = client.post(f"/api/sources/{endpoint}", json=payload)
        assert res.status_code == 200, f"{endpoint} failed: {res.text}"

    ingest_res = client.post("/api/kb/ingest", json=payload)
    assert ingest_res.status_code == 200, f"ingest failed: {ingest_res.text}"
    return ingest_res.json()


def test_excel_multisheet_switching_contract_and_analytics(isolated_env, tmp_path):
    client, registry, _mem_kb, _ = isolated_env
    wb_path = tmp_path / "pharmacy_multisheet.xlsx"

    inv_df = pd.DataFrame([
        {"Medicine Name": "Panadol", "Batch_Code": "B1", "Available Qty": 100, "Stock Cost": 500.0},
    ])
    sales_df = pd.DataFrame([
        {
            "Medicine Name": "Panadol 500mg",
            "Bill Ref": "INV-01",
            "Sale Date": "2026-10-10",
            "Qty Sold": 5,
            "Sale Total": 150.0,
            "Txn Kind": "sale",
            "Customer Name": "Walk-In",
        },
        {
            "Medicine Name": "Brufen 400mg",
            "Bill Ref": "INV-02",
            "Sale Date": "2026-10-11",
            "Qty Sold": 6,
            "Sale Total": 300.0,
            "Txn Kind": "sale",
            "Customer Name": "Sara Khan",
        },
    ])
    with pd.ExcelWriter(wb_path, engine="openpyxl") as writer:
        inv_df.to_excel(writer, sheet_name="Sheet1_Inventory", index=False)
        sales_df.to_excel(writer, sheet_name="Sheet2_Sales", index=False)

    file_str = str(wb_path)
    prev1 = client.post("/api/sources/preview", json={"file_path": file_str, "domain": "pharmacy"})
    assert prev1.status_code == 200, prev1.text
    p1 = prev1.json()
    assert p1["sheets"] == ["Sheet1_Inventory", "Sheet2_Sales"]
    assert p1["selected_sheet"] == "Sheet1_Inventory"
    assert "Batch_Code" in p1["columns"]

    # Switch worksheet -> preview, signature, and mapping proposal refresh to Sheet2_Sales
    prev2 = client.post(
        "/api/sources/preview",
        json={"file_path": file_str, "domain": "pharmacy", "sheet_name": "Sheet2_Sales"},
    )
    assert prev2.status_code == 200, prev2.text
    p2 = prev2.json()
    assert p2["selected_sheet"] == "Sheet2_Sales"
    assert "Sale Total" in p2["columns"]
    assert p2["signature"] != p1["signature"]

    mapping = {
        "Medicine Name": "product_id",
        "Bill Ref": "invoice_id",
        "Sale Date": "date",
        "Qty Sold": "quantity",
        "Sale Total": "amount",
        "Txn Kind": "txn_type",
        "Customer Name": "customer_id",
    }
    ingested = _run_wizard(
        client,
        file_str,
        "pharmacy",
        mapping,
        sheet_name="Sheet2_Sales",
        source_options={"date_format": "iso", "number_format": "dot_decimal"},
    )
    assert ingested["selected_sheet"] == "Sheet2_Sales"
    assert ingested["total_chunks"] == 2
    assert registry.get_file_by_path(file_str).status == "active"

    # Subsequent analytics read without passing sheet_name must honor saved Sheet2_Sales contract
    kpi_res = client.post("/api/analytics/kpis", json={"file_path": file_str, "domain": "pharmacy"})
    assert kpi_res.status_code == 200, kpi_res.text
    kpis = kpi_res.json()["kpis"]
    assert kpis["total_revenue"]["value"] == 450.0


def test_tally_http_xml_pharmacy_daybook_ledger_stock_and_wizard(isolated_env, connector_servers):
    client, registry, _, _ = isolated_env
    origin, events, _ = connector_servers

    # 1. Verify XML parser handles LEDGER & STOCKITEM snapshots with stable source_ref
    meta_df = parse_tally_xml(PHARMACY_TALLY_LEDGER_AND_STOCK_XML)
    assert len(meta_df) == 2
    assert "City Care Pharmacy" in set(meta_df["ledger_name"].dropna())
    assert "Amoxil 500mg Cap" in set(meta_df["product_id"].dropna())
    assert 3400.0 in set(meta_df["stock_value"].dropna())
    assert all(str(ref).startswith("tally_xml:") for ref in meta_df["source_ref"])

    # 2. HTTP/XML test endpoint & full wizard through DayBook with company query parameter
    source_url = f"{origin}/tally?report=DayBook&company=Al-Shifa"
    test_res = client.post("/api/sources/tally/test", json={"source_path": source_url, "timeout": 5})
    assert test_res.status_code == 200, test_res.text
    test_body = test_res.json()
    assert test_body["transport"] == "http"
    assert test_body["total_preview_rows"] == 3
    assert any("Al-Shifa" in ev[3] and "DayBook" in ev[3] for ev in events if ev[0] == "POST")

    mapping = {
        "date": "date",
        "invoice_id": "invoice_id",
        "product_id": "product_id",
        "quantity": "quantity",
        "rate": "unit_price",
        "amount": "amount",
        "txn_type": "txn_type",
        "customer_id": "customer_id",
        "supplier_id": "supplier_id",
        "batch_no": "batch_no",
        "expiry_date": "expiry_date",
        "voucher_type": "voucher_type",
        "source_ref": "source_ref",
    }
    ingested = _run_wizard(client, source_url, "pharmacy", mapping)
    assert ingested["total_chunks"] == 3
    assert registry.get_file_by_path(source_url).status == "active"

    kpi_res = client.post("/api/analytics/kpis", json={"file_path": source_url, "domain": "pharmacy"})
    assert kpi_res.status_code == 200, kpi_res.text
    kpis = kpi_res.json()["kpis"]
    assert kpis["total_revenue"]["value"] == 500.0
    assert kpis["total_expenses"]["value"] == 140.0


def test_tally_odbc_collections_errors_wizard_and_offline_snapshot(isolated_env, monkeypatch):
    client, registry, _, _ = isolated_env

    # 1. Real host ODBC discovery + all 5 curated read-only collections
    info_res = client.get("/api/sources/tally/odbc-info")
    assert info_res.status_code == 200, info_res.text
    info = info_res.json()
    assert info["pyodbc_installed"] is True
    assert {c["key"] for c in info["collections"]} == set(TALLY_ODBC_COLLECTIONS.keys())

    # 2. Fake pyodbc driver covering daybook, ledger, stock_item and error modes
    state = {"mode": "ok", "connect_calls": [], "closed": []}

    class FakeCursor:
        def __init__(self, sql):
            self.sql = sql
            low = sql.lower()
            if "from ledger" in low:
                self.description = [("$Name",), ("$Parent",), ("$OpeningBalance",), ("$ClosingBalance",)]
                self._rows = [("Al-Shifa Debtors", "Sundry Debtors", -500.0, -900.0)]
            elif "from stockitem" in low:
                self.description = [("$Name",), ("$Parent",), ("$ClosingBalance",), ("$ClosingRate",), ("$ClosingValue",), ("$BaseUnits",)]
                self._rows = [("Panadol 500mg", "Analgesics", "40 Box", 20.0, 800.0, "Box")]
            else:
                self.description = [("$Date",), ("$VoucherNumber",), ("$VoucherTypeName",), ("$PartyLedgerName",), ("$Amount",), ("$Narration",)]
                self._rows = [
                    ("2026-10-08", "ODBC-101", "Sales", "Walk-In Patient", -420.0, "Tally ODBC DayBook"),
                    ("2026-10-08", "ODBC-102", "Purchase", "MedLine Suppliers", 120.0, "Restock"),
                ]

        def execute(self, sql):
            return self

        def fetchall(self):
            return self._rows

        def close(self):
            state["closed"].append("cursor")

    class FakeConn:
        def cursor(self):
            return FakeCursor(state["last_sql"])

        def close(self):
            state["closed"].append("conn")

    fake_pyodbc = SimpleNamespace(
        drivers=lambda: ["Tally ODBC Driver64"],
        dataSources=lambda: {"TallyODBC_9000": "Tally ODBC Driver64"},
        connect=None,
    )

    def fake_connect(conn_str, **kwargs):
        state["connect_calls"].append((conn_str, kwargs))
        mode = state["mode"]
        if mode == "missing_driver":
            raise RuntimeError("[IM003] Specified driver could not be loaded")
        if mode == "unavailable_dsn":
            raise RuntimeError("[IM002] Data source name not found and no default driver specified")
        if mode == "connection_failed":
            raise RuntimeError("08001 Unable to connect to Tally ODBC server on port 9000")
        if mode == "offline":
            raise RuntimeError("Tally application is closed")
        conn = FakeConn()
        orig_cursor = conn.cursor

        def wrapping_cursor():
            cur = orig_cursor()
            orig_exec = cur.execute

            def record_exec(sql):
                state["last_sql"] = sql
                if "from ledger" in sql.lower():
                    cur.description = [("$Name",), ("$Parent",), ("$OpeningBalance",), ("$ClosingBalance",)]
                    cur._rows = [("Al-Shifa Debtors", "Sundry Debtors", -500.0, -900.0)]
                elif "from stockitem" in sql.lower():
                    cur.description = [("$Name",), ("$Parent",), ("$ClosingBalance",), ("$ClosingRate",), ("$ClosingValue",), ("$BaseUnits",)]
                    cur._rows = [("Panadol 500mg", "Analgesics", "40 Box", 20.0, 800.0, "Box")]
                else:
                    cur.description = [("$Date",), ("$VoucherNumber",), ("$VoucherTypeName",), ("$PartyLedgerName",), ("$Amount",), ("$Narration",)]
                    cur._rows = [
                        ("2026-10-08", "ODBC-101", "Sales", "Walk-In Patient", -420.0, "Tally ODBC DayBook"),
                        ("2026-10-08", "ODBC-102", "Purchase", "MedLine Suppliers", 120.0, "Restock"),
                    ]
                return orig_exec(sql)

            cur.execute = record_exec
            return cur

        conn.cursor = wrapping_cursor
        return conn

    state["last_sql"] = ""
    fake_pyodbc.connect = fake_connect
    monkeypatch.setitem(sys.modules, "pyodbc", fake_pyodbc)

    odbc_uri = "tally+odbc://TallyODBC_9000"

    # 3. Verify daybook, ledger, and stock_item previews succeed and close connections read-only
    for collection in ("daybook", "ledger", "stock_item"):
        res = client.post("/api/sources/tally/test", json={"source_path": odbc_uri, "table_or_query": collection})
        assert res.status_code == 200, res.text
        assert res.json()["transport"] == "odbc"
        assert res.json()["selected_query"] == collection
    assert all(kwargs.get("readonly") is True for _, kwargs in state["connect_calls"])
    assert state["closed"].count("conn") == 3
    assert state["closed"].count("cursor") == 3

    # 4. Verify classified ODBC errors (and rejected non-SELECT never calls pyodbc.connect)
    before_calls = len(state["connect_calls"])
    bad_sql = client.post(
        "/api/sources/tally/test",
        json={"source_path": odbc_uri, "table_or_query": "DROP TABLE RTSAllVouchers"},
    )
    assert bad_sql.status_code == 400
    assert bad_sql.headers.get("X-Tally-Error-Category") == "rejected_query"
    assert len(state["connect_calls"]) == before_calls

    for mode_name in ("missing_driver", "unavailable_dsn", "connection_failed"):
        state["mode"] = mode_name
        err_res = client.post(
            "/api/sources/tally/test",
            json={"source_path": odbc_uri, "table_or_query": "daybook"},
        )
        assert err_res.status_code == 400
        assert err_res.headers.get("X-Tally-Error-Category") == mode_name

    # 5. Full wizard + KPI analytics for mapped ODBC daybook collection, then offline snapshot fallback
    state["mode"] = "ok"
    odbc_preview = client.post(
        "/api/sources/preview",
        json={"file_path": odbc_uri, "domain": "pharmacy", "table_or_query": "daybook"},
    )
    assert odbc_preview.status_code == 200, odbc_preview.text
    assert odbc_preview.json()["selected_query"] == "daybook"

    odbc_mapping = {
        "Date": "date",
        "VoucherNumber": "invoice_id",
        "VoucherTypeName": "voucher_type",
        "txn_type": "txn_type",
        "PartyLedgerName": "customer_id",
        "Amount": "amount",
        "supplier_id": "supplier_id",
        "source_ref": "source_ref",
    }
    ingested = _run_wizard(client, odbc_uri, "pharmacy", odbc_mapping, table_or_query="daybook")
    assert ingested["total_chunks"] == 2
    assert registry.get_file_by_path(odbc_uri).status == "active"

    kpi_live = client.post(
        "/api/analytics/kpis",
        json={"file_path": odbc_uri, "domain": "pharmacy", "table_or_query": "daybook"},
    )
    assert kpi_live.status_code == 200, kpi_live.text
    assert kpi_live.json()["kpis"]["total_revenue"]["value"] == 420.0

    # Turn ODBC offline and verify cached contract + encrypted Tally snapshot still power analytics
    from app.api import analytics as analytics_mod
    analytics_mod._df_cache.clear()
    state["mode"] = "offline"
    kpi_offline = client.post("/api/analytics/kpis", json={"file_path": odbc_uri, "domain": "pharmacy"})
    assert kpi_offline.status_code == 200, kpi_offline.text
    assert kpi_offline.json()["kpis"]["total_revenue"]["value"] == 420.0


def test_shopify_resources_grains_errors_snapshot_and_offline_surfaces(isolated_env, connector_servers):
    client, _registry, _, _ = isolated_env
    _, _events, fail_shopify = connector_servers
    secret = "shpat_acceptance_secret_98765"

    # 1. Connect & ensure vaulted token does not leak into source URI
    conn_res = client.post("/api/sources/shopify/connect", json={
        "shop_name": "acceptance-shop",
        "access_token": secret,
        "resource": "orders",
    })
    assert conn_res.status_code == 200, conn_res.text
    orders_uri = conn_res.json()["file_path"]
    assert secret not in orders_uri
    assert "access_token" not in orders_uri

    # 2. Preview (max_pages=1) + full multi-page fetch across order_line vs order_header granularity
    line_test = client.post("/api/sources/shopify/test", json={
        "shop_name": "acceptance-shop",
        "resource": "orders",
        "record_grain": "order_line",
    })
    assert line_test.status_code == 200, line_test.text
    assert line_test.json()["shopify_meta"]["record_grain"] == "order_line"
    assert line_test.json()["total_preview_rows"] == 2  # 2 lines on page 1 order #2001

    header_test = client.post("/api/sources/shopify/test", json={
        "shop_name": "acceptance-shop",
        "resource": "orders",
        "record_grain": "order_header",
    })
    assert header_test.status_code == 200, header_test.text
    assert header_test.json()["shopify_meta"]["record_grain"] == "order_header"
    assert header_test.json()["total_preview_rows"] == 1  # page 1 rolled up 1 row per order

    full_header_df = ShopifyConnector("acceptance-shop", secret, resource="orders").fetch(record_grain="order_header")
    assert len(full_header_df) == 2
    assert (full_header_df["record_grain"] == "order_header").all()

    # 3. Products & Reviews (preview + full multi-page fetch) + permission failure + token scrubbing
    prod_test = client.post("/api/sources/shopify/test", json={
        "shop_name": "acceptance-shop",
        "resource": "products",
    })
    assert prod_test.status_code == 200, prod_test.text
    assert prod_test.json()["total_preview_rows"] == 1
    prod_full = ShopifyConnector("acceptance-shop", secret, resource="products").fetch()
    assert len(prod_full) == 2
    assert prod_full["cost_per_item"].tolist() == [45.0, 10.0]

    rev_test = client.post("/api/sources/shopify/test", json={
        "shop_name": "acceptance-shop",
        "resource": "reviews",
    })
    assert rev_test.status_code == 200, rev_test.text
    assert rev_test.json()["total_preview_rows"] == 1
    rev_full = ShopifyConnector("acceptance-shop", secret, resource="reviews").fetch()
    assert len(rev_full) == 2

    leaking_bad_token = "shpat_no-reviews_super_secret_token"
    rev_perm = client.post("/api/sources/shopify/test", json={
        "shop_name": "acceptance-shop",
        "access_token": leaking_bad_token,
        "resource": "reviews",
    })
    assert rev_perm.status_code == 400
    assert "read_metaobjects" in rev_perm.json()["detail"]
    assert "csv/excel" in rev_perm.json()["detail"].lower()
    assert leaking_bad_token not in rev_perm.text

    # 4. Full orders wizard (preview -> confirm -> normalize -> validate -> clean -> ingest)
    prev = client.post("/api/sources/preview", json={"file_path": orders_uri, "domain": "ecommerce"})
    assert prev.status_code == 200, prev.text
    assert prev.json()["shopify_meta"]["record_grain"] == "order_line"

    orders_mapping = {
        "order_id": "order_id",
        "line_id": "line_id",
        "date": "date",
        "product_id": "product_id",
        "product_sku": "product_sku",
        "amount": "amount",
        "quantity": "quantity",
        "txn_type": "txn_type",
        "customer_id": "customer_id",
        "shipping_amount": "shipping_amount",
        "tax_amount": "tax_amount",
        "refund_amount": "refund_amount",
        "net_amount": "net_amount",
        "payment_status": "payment_status",
        "currency": "currency",
    }
    ingested = _run_wizard(client, orders_uri, "ecommerce", orders_mapping)
    assert ingested["total_chunks"] == 3
    assert has_published_shopify_snapshot("acceptance-shop", "orders") is True
    first_snap, _ = load_published_shopify_snapshot("acceptance-shop", "orders")
    first_rev = first_snap.attrs["snapshot_revision"]

    # 5. Failed refresh preserves previous usable snapshot
    fail_shopify["mode"] = "http_500"
    failed_refresh = client.post("/api/sources/shopify/test", json={
        "shop_name": "acceptance-shop",
        "resource": "orders",
    })
    assert failed_refresh.status_code == 400
    assert secret not in failed_refresh.text
    preserved_snap, _ = load_published_shopify_snapshot("acceptance-shop", "orders")
    assert preserved_snap.attrs["snapshot_revision"] == first_rev
    assert len(preserved_snap) == 3

    # 6. Disconnect Shopify & verify dashboard KPIs, chat, and report work with network disabled
    disc = client.post("/api/sources/shopify/disconnect", json={"file_path": orders_uri})
    assert disc.status_code == 200, disc.text
    assert disc.json()["credentials_removed"] >= 1
    assert disc.json()["snapshot_available"] is True

    status_res = client.get("/api/sources/shopify/status", params={"file_path": orders_uri})
    assert status_res.status_code == 200, status_res.text
    assert status_res.json()["token_connected"] is False
    assert status_res.json()["snapshot_available"] is True

    with patch("requests.sessions.Session.request", side_effect=AssertionError("Network disabled")):
        # Dashboard KPIs offline
        kpi_res = client.post("/api/analytics/kpis", json={"file_path": orders_uri, "domain": "ecommerce"})
        assert kpi_res.status_code == 200, kpi_res.text
        assert kpi_res.json()["kpis"]["gmv"]["value"] > 0

        # Chat offline (commerce deterministic analytics path + LLM mocked offline)
        with patch("app.core.llm.llm.generate", side_effect=RuntimeError("Ollama offline")):
            chat_res = client.post("/api/chat", json={
                "session_id": "offline-ecom-accept",
                "question": "What is our total net sales?",
                "domain": "ecommerce",
                "source_files": [orders_uri],
            })
            assert chat_res.status_code == 200, chat_res.text
            chat_body = chat_res.json()
            assert chat_body["answer"]
            assert secret not in chat_body["answer"]

            # Report offline
            rep_res = client.post("/api/report/generate", json={
                "file_path": orders_uri,
                "domain": "ecommerce",
                "business_name": "Acceptance Store",
                "formats": ["html"],
            })
            assert rep_res.status_code == 200, rep_res.text
            rep_body = rep_res.json()
            assert rep_body["report"]["verification_passed"] is True
            assert rep_body.get("download_url_html")
