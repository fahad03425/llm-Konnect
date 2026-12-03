"""
End-to-end verification suite for the Anomaly Review workflow (Dashboard, Pro Anomalies,
Shared Detail Drawer, Grounded Local AI Explainer, and Weekly/Standard Reports).

Runs 100% offline with isolated temp storage/reports directories and mocked Ollama.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from app.analytics.filters import KPIFilters
from app.anomaly.detectors import detect_all_anomalies
from app.anomaly.models import AnomalyType
from app.anomaly.service import (
    _MEMORY_SCAN_CACHE,
    get_live_source_revision,
    run_unified_anomaly_scan,
)
from app.api import analytics, anomaly as anomaly_api, files as files_api, report as report_api, routes as routes_api
from app.connectors.base import detect_connector
from app.core.config import settings
from app.home.builder import HomeBuilder
from app.ingestion.registry import FileRegistry
from app.main import app
from app.reporting.report import gather_report_data, generate_report
from app.schema.domain import get_domain_pack
from app.schema.mapper import suggest_mapping
from app.schema.source_contract import read_frame


def _confirm_source(client: TestClient, reg: FileRegistry, csv_path: Path, domain: str) -> None:
    reg.set_file_status(str(csv_path), "ingested", domain=domain)
    conn = detect_connector(str(csv_path))
    df = read_frame(conn, str(csv_path), domain)
    pack = get_domain_pack(domain)
    prop = suggest_mapping(list(df.columns), df.head(5).to_dict(orient="records"), pack)
    mapping = {}
    used_targets = set()
    for s in prop.suggestions:
        if s.canonical_field and s.canonical_field not in used_targets:
            mapping[s.source_column] = s.canonical_field
            used_targets.add(s.canonical_field)
    res = client.post("/api/sources/mapping/confirm", json={
        "file_path": str(csv_path),
        "domain": domain,
        "mapping": mapping,
        "save_profile": True,
        "keep_extras": True,
    })
    assert res.status_code == 200, res.text


@pytest.fixture
def isolated_env(tmp_path, monkeypatch):
    storage = tmp_path / "storage"
    reports = tmp_path / "reports"
    uploads = tmp_path / "uploads"
    storage.mkdir(parents=True, exist_ok=True)
    reports.mkdir(parents=True, exist_ok=True)
    uploads.mkdir(parents=True, exist_ok=True)

    reg = FileRegistry(str(tmp_path / "registry.sqlite3"))
    monkeypatch.setattr(settings, "storage_dir", str(storage))
    monkeypatch.setattr(settings, "reports_dir", str(reports))
    monkeypatch.setattr("app.ingestion.registry.file_registry", reg)
    for mod in (analytics, files_api, routes_api, report_api):
        if hasattr(mod, "file_registry"):
            monkeypatch.setattr(mod, "file_registry", reg)

    analytics._df_cache.clear()
    _MEMORY_SCAN_CACHE.clear()
    return {
        "tmp_path": tmp_path,
        "storage": storage,
        "reports": reports,
        "uploads": uploads,
        "registry": reg,
    }


@pytest.fixture
def client():
    return TestClient(app)


def _write_pharmacy_csv(path: Path, extra_spike_amount: float = 9500.0) -> None:
    rows = [
        # Normal multiline invoice INV-MULTI: two distinct products, same invoice header
        {"invoice_id": "INV-MULTI", "date": "2026-02-01", "customer_id": "C-10", "product_id": "MED-A", "product_name": "Amoxil 500mg", "quantity": 2, "unit_price": 60.0, "amount": 120.0, "txn_type": "sale"},
        {"invoice_id": "INV-MULTI", "date": "2026-02-01", "customer_id": "C-10", "product_id": "MED-B", "product_name": "Panadol Extra", "quantity": 1, "unit_price": 80.0, "amount": 80.0, "txn_type": "sale"},
        # Exact duplicate line item row (INV-DUP appears twice verbatim)
        {"invoice_id": "INV-DUP", "date": "2026-02-02", "customer_id": "C-11", "product_id": "MED-C", "product_name": "Augmentin 625mg", "quantity": 1, "unit_price": 210.0, "amount": 210.0, "txn_type": "sale"},
        {"invoice_id": "INV-DUP", "date": "2026-02-02", "customer_id": "C-11", "product_id": "MED-C", "product_name": "Augmentin 625mg", "quantity": 1, "unit_price": 210.0, "amount": 210.0, "txn_type": "sale"},
        # Conflicting invoice header (same invoice_id, different customer and date)
        {"invoice_id": "INV-CONFLICT", "date": "2026-02-03", "customer_id": "C-12", "product_id": "MED-D", "product_name": "Brufen 400mg", "quantity": 2, "unit_price": 50.0, "amount": 100.0, "txn_type": "sale"},
        {"invoice_id": "INV-CONFLICT", "date": "2026-02-08", "customer_id": "C-99", "product_id": "MED-E", "product_name": "Calpol Syrup", "quantity": 1, "unit_price": 110.0, "amount": 110.0, "txn_type": "sale"},
    ]
    # Normal baseline invoices so spike detector has sufficient baseline data
    for i in range(1, 13):
        rows.append({
            "invoice_id": f"INV-NORM-{i:02d}",
            "date": f"2026-02-{min(28, 3 + i):02d}",
            "customer_id": f"C-N{i:02d}",
            "product_id": f"MED-N{i:02d}",
            "product_name": f"Essential Med {i}",
            "quantity": 1,
            "unit_price": 100.0 + (i % 4) * 5.0,
            "amount": 100.0 + (i % 4) * 5.0,
            "txn_type": "sale",
        })
    # Extreme transaction spike row
    rows.append({
        "invoice_id": "INV-SPIKE",
        "date": "2026-02-18",
        "customer_id": "C-SPIKE",
        "product_id": "MED-INSULIN",
        "product_name": "Specialty Vial",
        "quantity": 1,
        "unit_price": extra_spike_amount,
        "amount": extra_spike_amount,
        "txn_type": "sale",
    })
    pd.DataFrame(rows).to_csv(path, index=False)


# ---------------------------------------------------------------------------
# 1. Pharmacy Multiline vs Duplicate vs Conflicting Header Detection
# ---------------------------------------------------------------------------

def test_pharmacy_multiline_vs_duplicate_vs_conflicting_header(isolated_env):
    csv_path = isolated_env["uploads"] / "pharmacy_sales.csv"
    _write_pharmacy_csv(csv_path)
    df = pd.read_csv(csv_path)
    df["source_row"] = df.index + 2
    df.attrs["source_path"] = str(csv_path)
    df.attrs["source_type"] = "file"

    scan = detect_all_anomalies(df, domain="pharmacy")
    by_type = {}
    for a in scan.anomalies:
        by_type.setdefault(a.anomaly_type, []).append(a)

    dups = by_type.get(AnomalyType.DUPLICATE_INVOICE, [])
    conflicts = by_type.get(AnomalyType.CONFLICTING_INVOICE_HEADER, [])

    # Multiline INV-MULTI must not be flagged as duplicate or header conflict
    for a in dups + conflicts:
        meta_ids = json.dumps({"meta": a.metadata, "refs": [r.to_dict() for r in a.affected_records]})
        assert "INV-MULTI" not in meta_ids

    # Exact duplicate INV-DUP must be flagged cleanly with affected_count >= 2
    assert any(a.metadata.get("invoice_id") == "INV-DUP" and a.affected_count >= 2 for a in dups)

    # Conflicting header INV-CONFLICT must be grouped with conflicting header details
    conflict_hit = next((a for a in conflicts if a.metadata.get("invoice_id") == "INV-CONFLICT"), None)
    assert conflict_hit is not None
    assert conflict_hit.is_grouped is True
    assert conflict_hit.affected_count >= 2
    assert len(conflict_hit.affected_records) >= 2
    assert all(r.source_file and r.source_row is not None for r in conflict_hit.affected_records)


# ---------------------------------------------------------------------------
# 2. E-Commerce Order Grain, Indicator-Only Refund Surge, Multi-Store Isolation
# ---------------------------------------------------------------------------

def test_ecommerce_order_grain_indicator_refunds_and_store_isolation(isolated_env, client):
    csv_path = isolated_env["uploads"] / "shopify_orders.csv"
    rows = [
        # Multi-line normal order ORD-MULTI (3 line items summing to 150) — NOT header conflict
        {"order_id": "ORD-MULTI", "date": "2026-03-01", "store_id": "store-alpha", "customer_id": "EC-1", "product_sku": "SKU-1", "product_name": "Tee", "quantity": 1, "sale_amount": 50.0, "is_returned": False},
        {"order_id": "ORD-MULTI", "date": "2026-03-01", "store_id": "store-alpha", "customer_id": "EC-1", "product_sku": "SKU-2", "product_name": "Cap", "quantity": 1, "sale_amount": 50.0, "is_returned": False},
        {"order_id": "ORD-MULTI", "date": "2026-03-01", "store_id": "store-alpha", "customer_id": "EC-1", "product_sku": "SKU-3", "product_name": "Socks", "quantity": 1, "sale_amount": 50.0, "is_returned": False},
        # Return-indicator-only surge on SKU-DEFECT (NO refund_amount column!)
        {"order_id": "ORD-RET-1", "date": "2026-03-02", "store_id": "store-alpha", "customer_id": "EC-2", "product_sku": "SKU-DEFECT", "product_name": "Broken Blender", "quantity": 1, "sale_amount": 120.0, "is_returned": True},
        {"order_id": "ORD-RET-2", "date": "2026-03-03", "store_id": "store-alpha", "customer_id": "EC-3", "product_sku": "SKU-DEFECT", "product_name": "Broken Blender", "quantity": 1, "sale_amount": 120.0, "is_returned": True},
        {"order_id": "ORD-RET-3", "date": "2026-03-04", "store_id": "store-alpha", "customer_id": "EC-4", "product_sku": "SKU-DEFECT", "product_name": "Broken Blender", "quantity": 1, "sale_amount": 120.0, "is_returned": False},
        # Store-beta separate orders that should be excluded when store-alpha is filtered
        {"order_id": "ORD-BETA-1", "date": "2026-03-04", "store_id": "store-beta", "customer_id": "EB-1", "product_sku": "SKU-BETA", "product_name": "Beta Mug", "quantity": 1, "sale_amount": 18000.0, "is_returned": True},
    ]
    for i in range(1, 10):
        rows.append({
            "order_id": f"ORD-ALPHA-{i}",
            "date": f"2026-03-{5 + i:02d}",
            "store_id": "store-alpha",
            "customer_id": f"EC-N{i}",
            "product_sku": "SKU-STD",
            "product_name": "Standard Bottle",
            "quantity": 1,
            "sale_amount": 45.0,
            "is_returned": False,
        })
    pd.DataFrame(rows).to_csv(csv_path, index=False)
    _confirm_source(client, isolated_env["registry"], csv_path, "ecommerce")

    res = client.post("/api/anomaly/scan", json={
        "file_path": str(csv_path),
        "domain": "ecommerce",
        "range_preset": "all",
        "filters": {"store_id": "store-alpha"},
    })
    assert res.status_code == 200, res.text
    data = res.json()

    # Multi-store isolation: store-beta's 18,000 spike and SKU-BETA must NOT appear
    dumped = json.dumps(data)
    assert "ORD-BETA-1" not in dumped
    assert "SKU-BETA" not in dumped
    # Multiline order ORD-MULTI must not be treated as duplicate/header-conflict
    assert not any(a["anomaly_type"] == "conflicting_invoice_header" for a in data["anomalies"])

    # Indicator-only refund surge must report % return count with NO invented currency
    refund_flags = [a for a in data["anomalies"] if a["anomaly_type"] == "refund_surge"]
    assert len(refund_flags) >= 1
    rf = refund_flags[0]
    assert rf["unit"] == "percent"
    assert rf["metadata"].get("refund_amount_available") is False
    text_to_check = f"{rf.get('explanation', '')} {rf.get('rule_reason', '')}"
    assert not any(tok in text_to_check for tok in ("$", "PKR", "Rs", "USD"))


# ---------------------------------------------------------------------------
# 3. Insufficient Data & Partial Coverage States
# ---------------------------------------------------------------------------

def test_insufficient_data_and_partial_coverage(isolated_env, client):
    tiny_csv = isolated_env["uploads"] / "tiny.csv"
    pd.DataFrame([
        {"invoice_id": "T-1", "date": "2026-04-01", "product_name": "Paracetamol 500mg", "amount": 50.0, "txn_type": "sale"},
        {"invoice_id": "T-2", "date": "2026-04-02", "product_name": "Amoxicillin 500mg", "amount": 55.0, "txn_type": "sale"},
    ]).to_csv(tiny_csv, index=False)
    _confirm_source(client, isolated_env["registry"], tiny_csv, "pharmacy")

    res = client.post("/api/anomaly/scan", json={
        "file_path": str(tiny_csv),
        "domain": "pharmacy",
        "range_preset": "all",
    })
    assert res.status_code == 200
    body = res.json()
    assert body["scan_status"] in ("insufficient_data", "partial_coverage")
    assert body["skipped_types_count"] >= 1
    assert len(body["coverage"]) >= 1
    assert any(c["status"] != "checked" for c in body["coverage"])
    assert len(body["insufficient_data_reasons"]) >= 1


# ---------------------------------------------------------------------------
# 4. Dashboard, Pro Scan API, and Report Pipeline Parity
# ---------------------------------------------------------------------------

def test_dashboard_pro_scan_and_report_parity(isolated_env, client):
    csv_path = isolated_env["uploads"] / "parity_pharmacy.csv"
    _write_pharmacy_csv(csv_path)
    _confirm_source(client, isolated_env["registry"], csv_path, "pharmacy")
    live_rev = get_live_source_revision(str(csv_path), "pharmacy")

    # 1) Dashboard (HomeBuilder)
    home_art = HomeBuilder.build_artifact(
        str(csv_path),
        domain="pharmacy",
        pinned_revision=live_rev,
        range_preset="28d",
    )
    home_scan = home_art["figures"]["anomaly_scan"]
    home_ids = sorted(a["id"] for a in home_scan["anomalies"])

    # 2) Pro Anomalies API (must also ignore use_llm_explanations=True during scan/list)
    with patch("app.core.llm.llm.chat", side_effect=AssertionError("LLM must not be called on /scan")):
        api_res = client.post("/api/anomaly/scan", json={
            "file_path": str(csv_path),
            "domain": "pharmacy",
            "range_preset": "28d",
            "use_llm_explanations": True,
        })
    assert api_res.status_code == 200
    api_scan = api_res.json()
    api_ids = sorted(a["id"] for a in api_scan["anomalies"])

    # 3) Verified Report Generator data pipeline + /api/report/generate endpoint
    canonical_df, _, _ = HomeBuilder.load_canonical_data(str(csv_path), "pharmacy")
    bounds = home_art["resolved_date_bounds"]
    rep_filters = KPIFilters(date_from=bounds.get("date_from"), date_to=bounds.get("date_to"))
    rep_data = gather_report_data(
        canonical_df,
        domain="pharmacy",
        business_name="Parity Pharmacy",
        filters=rep_filters,
    )
    rep_ids = sorted(a["id"] for a in rep_data.anomalies)

    with patch("app.reporting.narrative.llm.chat", return_value="Parity summary verified."), \
         patch("app.core.llm.llm.is_ollama_alive", return_value=False):
        gen_res = client.post("/api/report/generate", json={
            "file_path": str(csv_path),
            "domain": "pharmacy",
            "business_name": "Parity Pharmacy",
            "range_preset": "28d",
            "formats": ["html"],
        })
    assert gen_res.status_code == 200, gen_res.text
    gen_stem = Path(gen_res.json()["download_url_html"]).stem
    gen_meta = client.get(f"/api/report/{gen_stem}/meta", params={"domain": "pharmacy"}).json()
    gen_ids = sorted(a["id"] for a in gen_meta["anomalies"])

    assert len(home_ids) >= 3
    assert home_scan["total_anomalies"] == api_scan["total_anomalies"] == len(rep_data.anomalies) == len(gen_ids)
    assert home_ids == api_ids == rep_ids == gen_ids


# ---------------------------------------------------------------------------
# 5. Detail Pagination, Stale Revision, Archived Report Restoration & Domain Guards
# ---------------------------------------------------------------------------

def test_detail_pagination_stale_revision_report_scope_and_domain_guards(isolated_env, client):
    csv_path = isolated_env["uploads"] / "detail_pharmacy.csv"
    _write_pharmacy_csv(csv_path, extra_spike_amount=9500.0)
    _confirm_source(client, isolated_env["registry"], csv_path, "pharmacy")

    # Initial scan to populate archive and get finding ID + revision
    scan1 = client.post("/api/anomaly/scan", json={
        "file_path": str(csv_path),
        "domain": "pharmacy",
        "range_preset": "all",
    }).json()
    initial_rev = scan1["revision"]
    grouped_finding = next(a for a in scan1["anomalies"] if a.get("affected_count", 1) >= 2)
    finding_id = grouped_finding["id"]

    # 5a) Pagination across affected_records
    p1 = client.post("/api/anomaly/detail", json={
        "finding_id": finding_id,
        "domain": "pharmacy",
        "source_path": str(csv_path),
        "revision": initial_rev,
        "range_preset": "all",
        "page": 1,
        "page_size": 1,
    })
    assert p1.status_code == 200
    d1 = p1.json()
    assert d1["pagination"]["total_affected"] >= 2
    assert d1["pagination"]["has_next"] is True
    assert len(d1["finding"]["affected_records"]) == 1
    assert d1["is_stale"] is False

    p2 = client.get(f"/api/anomaly/findings/{finding_id}", params={
        "domain": "pharmacy",
        "source_path": str(csv_path),
        "revision": initial_rev,
        "range_preset": "all",
        "page": 2,
        "page_size": 1,
    })
    assert p2.status_code == 200
    assert p2.json()["finding"]["affected_records"] != d1["finding"]["affected_records"]

    # 5b) Generate and save a report + metadata BEFORE changing source data
    with patch("app.reporting.narrative.llm.chat", return_value="Revenue reached Rs 12000 across invoices."), \
         patch("app.core.llm.llm.is_ollama_alive", return_value=False):
        gen = client.post("/api/report/generate", json={
            "file_path": str(csv_path),
            "domain": "pharmacy",
            "business_name": "Snapshot Pharmacy",
            "formats": ["html"],
        })
    assert gen.status_code == 200, gen.text
    gen_body = gen.json()
    stem = Path(gen_body["download_url_html"]).stem

    # 5c) Cross-domain rejection on source & report
    cross_src = client.post("/api/anomaly/scan", json={
        "file_path": str(csv_path),
        "domain": "ecommerce",
    })
    assert cross_src.status_code in (403, 404)

    cross_rep = client.get(f"/api/report/{stem}/meta", params={"domain": "ecommerce"})
    assert cross_rep.status_code in (403, 404)

    # 5d) Mutate live file on disk -> live revision changes!
    _write_pharmacy_csv(csv_path, extra_spike_amount=22500.0)
    analytics._df_cache.clear()
    new_rev = get_live_source_revision(str(csv_path), "pharmacy")
    assert new_rev != initial_rev

    # Unknown stale revision returns HTTP 409 STALE_SCAN_REVISION
    stale_409 = client.post("/api/anomaly/detail", json={
        "finding_id": finding_id,
        "domain": "pharmacy",
        "source_path": str(csv_path),
        "revision": "nonexistent-stale-rev",
    })
    assert stale_409.status_code == 409
    assert stale_409.json()["detail"]["code"] == "STALE_SCAN_REVISION"

    # Archived revision returns saved evidence flagged as stale (never silently overwrites with new rows)
    archived_resp = client.post("/api/anomaly/detail", json={
        "finding_id": finding_id,
        "domain": "pharmacy",
        "source_path": str(csv_path),
        "revision": initial_rev,
        "range_preset": "all",
    })
    assert archived_resp.status_code == 200
    assert archived_resp.json()["is_stale"] is True

    # Report detail returns saved report evidence marked is_stale=True after source mutation
    rep_detail = client.post("/api/anomaly/detail", json={
        "finding_id": finding_id,
        "domain": "pharmacy",
        "report_id": stem,
    })
    assert rep_detail.status_code == 200
    assert rep_detail.json()["is_stale"] is True
    assert rep_detail.json()["report_id"] == stem

    # 5e) Legacy report meta compatibility (minimal fields, no anomaly_scan)
    legacy_stem = "legacy_pharmacy_report_20250101"
    (isolated_env["reports"] / f"{legacy_stem}.html").write_text("<html><body>Legacy</body></html>", encoding="utf-8")
    (isolated_env["reports"] / f"{legacy_stem}.meta.json").write_text(json.dumps({
        "stem": legacy_stem,
        "domain": "pharmacy",
        "business_name": "Legacy Pharmacy",
        "source_file": "legacy.csv",
        "anomalies": [{
            "id": "leg_flag_1",
            "anomaly_type": "duplicate_invoice",
            "severity": "high",
            "explanation": "Legacy duplicate invoice INV-99",
            "row_index": 4,
        }],
    }), encoding="utf-8")
    leg_meta = client.get(f"/api/report/{legacy_stem}/meta", params={"domain": "pharmacy"})
    assert leg_meta.status_code == 200
    assert leg_meta.json()["anomalies"][0]["id"] == "leg_flag_1"
    leg_det = client.post("/api/anomaly/detail", json={
        "finding_id": "leg_flag_1",
        "domain": "pharmacy",
        "report_id": legacy_stem,
    })
    assert leg_det.status_code == 200
    assert "not archived" in (leg_det.json()["finding"].get("unavailable_references_reason") or "").lower()


# ---------------------------------------------------------------------------
# 6. Grounded Local AI Explanation & Anti-Hallucination / Failure Fallbacks
# ---------------------------------------------------------------------------

def test_explain_grounded_llm_fallback_and_forged_client_payload_ignored(isolated_env, client):
    csv_path = isolated_env["uploads"] / "explain_pharmacy.csv"
    _write_pharmacy_csv(csv_path, extra_spike_amount=9500.0)
    _confirm_source(client, isolated_env["registry"], csv_path, "pharmacy")

    scan = client.post("/api/anomaly/scan", json={
        "file_path": str(csv_path),
        "domain": "pharmacy",
        "range_preset": "all",
    }).json()
    spike = next(a for a in scan["anomalies"] if a["anomaly_type"] == "transaction_spike")
    finding_id = spike["id"]
    true_val = float(spike["observed_value"])

    # 6a) Forged client numbers with use_llm=False + finding_id must ignore forged payload
    forged_res = client.post("/api/anomaly/explain", json={
        "finding_id": finding_id,
        "domain": "pharmacy",
        "source_path": str(csv_path),
        "revision": scan["revision"],
        "range_preset": "all",
        "use_llm": False,
        "anomaly": {
            "id": finding_id,
            "anomaly_type": "transaction_spike",
            "severity": "high",
            "observed_value": 9999999.0,
            "explanation": "FORGED_BY_CLIENT",
        },
    })
    assert forged_res.status_code == 200
    forged_body = forged_res.json()
    assert "9999999" not in forged_body["explanation"]
    assert "FORGED_BY_CLIENT" not in forged_body["explanation"]

    # 6b) Grounded LLM response citing real observed value -> accepted & labeled
    grounded_text = (
        f"Invoice INV-SPIKE recorded {int(true_val):,} which is an unusual high-value outlier "
        f"compared with the expected range ({spike['expected_range']})."
    )
    with patch("app.core.llm.llm.is_ollama_alive", return_value=True), \
         patch("app.core.llm.llm.model", "phi4-mini"), \
         patch("app.core.llm.llm.resolve_chat_model", return_value="phi4-mini"), \
         patch("app.core.llm.llm.chat", return_value=grounded_text):
        ok_res = client.post("/api/anomaly/explain", json={
            "finding_id": finding_id,
            "domain": "pharmacy",
            "source_path": str(csv_path),
            "revision": scan["revision"],
            "range_preset": "all",
            "use_llm": True,
        })
    assert ok_res.status_code == 200
    ok_body = ok_res.json()
    assert ok_body["status"] == "llm_generated"
    assert ok_body["used_llm"] is True
    assert ok_body["verified"] is True
    assert ok_body["label"] == "Local AI explanation"
    assert ok_body["model"] == "phi4-mini"

    # 6c) Hallucinated number -> rejected by verifier -> rule-based fallback
    with patch("app.core.llm.llm.is_ollama_alive", return_value=True), \
         patch("app.core.llm.llm.resolve_chat_model", return_value="phi4-mini"), \
         patch("app.core.llm.llm.chat", return_value="This spike caused $777,888.00 in losses across 42 stores."):
        hall_res = client.post("/api/anomaly/explain", json={
            "finding_id": finding_id,
            "domain": "pharmacy",
            "source_path": str(csv_path),
            "revision": scan["revision"],
            "range_preset": "all",
            "use_llm": True,
        })
    assert hall_res.status_code == 200
    hall_body = hall_res.json()
    assert hall_body["status"] == "rule_based_fallback"
    assert hall_body["used_llm"] is False
    assert "777,888" not in hall_body["explanation"]
    assert hall_body["rule_based_explanation"]

    # 6d) Ollama offline or error -> rule-based fallback without 500
    with patch("app.core.llm.llm.is_ollama_alive", return_value=False):
        off_res = client.post("/api/anomaly/explain", json={
            "finding_id": finding_id,
            "domain": "pharmacy",
            "source_path": str(csv_path),
            "revision": scan["revision"],
            "range_preset": "all",
            "use_llm": True,
        })
    assert off_res.status_code == 200
    assert off_res.json()["status"] == "rule_based_fallback"
    assert off_res.json()["used_llm"] is False


# ---------------------------------------------------------------------------
# 7. HTML/PDF Exports & /api/report/{stem}/meta
# ---------------------------------------------------------------------------

def test_html_pdf_report_anomaly_rendering_and_meta(isolated_env, client):
    csv_path = isolated_env["uploads"] / "ecom_report.csv"
    rows = [
        {"order_id": f"E-{i}", "date": f"2026-05-{min(28, i):02d}", "customer_id": f"EC-{i}", "product_sku": "SKU-X", "product_name": "Smart Watch", "quantity": 1, "unit_price": 100.0, "cost_per_item": 60.0, "sale_amount": 100.0}
        for i in range(1, 12)
    ]
    rows.append({"order_id": "E-LOSS", "date": "2026-05-20", "customer_id": "EC-L", "product_sku": "SKU-LOSS", "product_name": "Damaged Watch", "quantity": 1, "unit_price": 20.0, "cost_per_item": 85.0, "sale_amount": 20.0})
    pd.DataFrame(rows).to_csv(csv_path, index=False)
    _confirm_source(client, isolated_env["registry"], csv_path, "ecommerce")

    with patch("app.reporting.narrative.llm.chat", return_value="Store summary verified."), \
         patch("app.core.llm.llm.is_ollama_alive", return_value=False):
        res = client.post("/api/report/generate", json={
            "file_path": str(csv_path),
            "domain": "ecommerce",
            "business_name": "Atlas Shop",
            "report_type": "standard",
            "formats": ["html", "pdf"],
        })
    assert res.status_code == 200, res.text
    body = res.json()
    stem = Path(body["download_url_html"]).stem

    html_content = (isolated_env["reports"] / f"{stem}.html").read_text(encoding="utf-8")
    pdf_bytes = (isolated_env["reports"] / f"{stem}.pdf").read_bytes()
    assert "flagged anomalies" in html_content.lower()
    assert "data-finding-id=" in html_content
    assert pdf_bytes.startswith(b"%PDF-")

    meta_res = client.get(f"/api/report/{stem}/meta", params={"domain": "ecommerce"})
    assert meta_res.status_code == 200
    meta_json = meta_res.json()
    assert meta_json["source_path"] == str(csv_path)
    assert meta_json["source_revision"]
    assert len(meta_json["anomalies"]) >= 1

    list_res = client.get("/api/report/list", params={"domain": "ecommerce"})
    assert list_res.status_code == 200
    listed = next(r for r in list_res.json()["reports"] if r["stem"] == stem)
    assert listed["anomaly_count"] == len(meta_json["anomalies"])


# ---------------------------------------------------------------------------
# 8. Whole-Database Home Facts & Undated Inventory Anomaly Scans
# ---------------------------------------------------------------------------

def test_whole_database_home_facts_and_inventory_scan(isolated_env, client, monkeypatch):
    from app.home.store import StructuredFactsStore

    facts_store = StructuredFactsStore(str(isolated_env["uploads"] / "facts"))
    monkeypatch.setattr("app.home.store.home_facts_store", facts_store)
    monkeypatch.setattr("app.home.builder.home_facts_store", facts_store)

    reg = isolated_env["registry"]
    reg.save_db_connection(
        database_name="TestPOS",
        connection_string="sqlite:///:memory:",
        db_type="sqlite",
        domain="pharmacy",
    )
    reg.save_db_connection(
        database_name="TestInventory",
        connection_string="sqlite:///:memory:",
        db_type="sqlite",
        domain="pharmacy",
    )

    # Complete sales header + detail tables (with a clear spike on INV-SPIKE)
    sales_headers = [
        {"InvoiceNumber": f"INV-{i}", "InvoiceDate": f"2026-06-{i:02d}", "CustomerID": f"C-{i}", "NetPayable": 100.0 + i, "source_row": i}
        for i in range(1, 8)
    ]
    sales_headers.append({
        "InvoiceNumber": "INV-SPIKE", "InvoiceDate": "2026-06-10", "CustomerID": "C-99", "NetPayable": 9500.0, "source_row": 8,
    })
    sales_details = [
        {"InvoiceNumber": f"INV-{i}", "ProductName": f"Med {i}", "Quantity": 1, "UnitPrice": 100.0 + i, "TotalAmount": 100.0 + i, "source_row": i}
        for i in range(1, 8)
    ]
    sales_details.append({
        "InvoiceNumber": "INV-SPIKE", "ProductName": "Expensive Vial", "Quantity": 1, "UnitPrice": 9500.0, "TotalAmount": 9500.0, "source_row": 8,
    })

    # Multi-line purchase invoice where each detail row has its own TotalAmount (should NOT trigger header conflict)
    purch_headers = [
        {"TransactionNumber": "PO-100", "InvoiceNumber": "PINV-100", "InvoiceDate": "2026-06-05", "SupplierName": "Acme Pharma", "NetPayable": 800.0, "source_row": 1},
    ]
    purch_details = [
        {"TransactionNumber": "PO-100", "ProductName": "Med 1", "Quantity": 10, "PurchasePrice": 30.0, "TotalAmount": 300.0, "source_row": 1},
        {"TransactionNumber": "PO-100", "ProductName": "Med 2", "Quantity": 10, "PurchasePrice": 50.0, "TotalAmount": 500.0, "source_row": 2},
    ]

    facts_store.save_table("TestPOS", "tbl_SalesHeader", pd.DataFrame(sales_headers))
    facts_store.save_table("TestPOS", "tbl_SalesDetails", pd.DataFrame(sales_details))
    facts_store.save_table("TestPOS", "tbl_PurchaseHeader", pd.DataFrame(purch_headers))
    facts_store.save_table("TestPOS", "tbl_PurchaseDetails", pd.DataFrame(purch_details))

    # Inventory-only database (expiry_date present, no transaction date column)
    inv_batches = [
        {"ProductCode": "P-1", "ProductName": "Med 1", "BatchNumber": "B-1", "Quantity": 25, "Cost": 10.0, "ExpiryDate": "2027-01-01", "source_row": 1},
        {"ProductCode": "P-2", "ProductName": "Med 2", "BatchNumber": "B-2", "Quantity": 15, "Cost": 20.0, "ExpiryDate": "2026-12-01", "source_row": 2},
    ]
    facts_store.save_table("TestInventory", "tbl_Batches", pd.DataFrame(inv_batches))

    pos_res = client.post("/api/anomaly/scan", json={
        "file_path": "db://TestPOS",
        "domain": "pharmacy",
        "range_preset": "28d",
    })
    assert pos_res.status_code == 200, pos_res.text
    pos_data = pos_res.json()
    assert pos_data["scan_status"] != "error"
    assert pos_data["by_type"].get("transaction_spike", 0) >= 1
    assert not any(
        a["anomaly_type"] == "conflicting_invoice_header" and a.get("metadata", {}).get("invoice_id") == "PINV-100"
        for a in pos_data["anomalies"]
    )

    inv_res = client.post("/api/anomaly/scan", json={
        "file_path": "db://TestInventory",
        "domain": "pharmacy",
        "range_preset": "28d",
    })
    assert inv_res.status_code == 200, inv_res.text
    assert inv_res.json()["scan_status"] in ("partial_coverage", "insufficient_data", "completed")


