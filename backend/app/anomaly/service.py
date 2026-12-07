"""
Unified Anomaly Detection Service & Evidence Store.

Routes Home Dashboard, Pro Anomalies page, Detail Drawer, Explain endpoint,
and Verified Reports through the exact same deterministic scan logic, filter
resolution, revision tracking, and evidence archiving.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import threading
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import pandas as pd
from fastapi import HTTPException

from app.analytics.filters import KPIFilters, apply_filters
from app.anomaly.detectors import detect_all_anomalies
from app.anomaly.explainer import explain_all, generate_template_explanation
from app.anomaly.models import (
    AnomalyCheckCoverage,
    AnomalyRecord,
    AnomalyRecordReference,
    AnomalyScanResult,
    AnomalyScanScope,
    AnomalyType,
    Severity,
)
from app.core.config import get_default_domain, settings

_CACHE_LOCK = threading.Lock()
_MEMORY_SCAN_CACHE: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()
_MAX_MEMORY_CACHE_ITEMS = 48


def _cache_dir() -> Path:
    base = Path(settings.storage_dir)
    if not base.is_absolute():
        base = Path(__file__).resolve().parents[2] / base
    path = base / "anomaly_cache"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _sanitize_for_json(obj: Any) -> Any:
    if isinstance(obj, float):
        if math.isnan(obj) or math.isinf(obj):
            return None
        return obj
    if isinstance(obj, dict):
        return {k: _sanitize_for_json(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize_for_json(v) for v in obj]
    return obj


def _coerce_kpi_filters(filters: Optional[Any]) -> KPIFilters:
    if filters is None:
        return KPIFilters()
    if isinstance(filters, KPIFilters):
        return filters
    if hasattr(filters, "model_dump"):
        return KPIFilters.from_dict(filters.model_dump())
    if hasattr(filters, "dict"):
        return KPIFilters.from_dict(filters.dict())
    if isinstance(filters, dict):
        return KPIFilters.from_dict(filters)
    return KPIFilters()


def resolve_date_bounds_for_df(df: Optional[pd.DataFrame], range_preset: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    """Resolve preset date bounds identically to HomeBuilder.resolve_date_bounds."""
    preset = (range_preset or "all").strip().lower()
    if preset in ("", "all") or df is None or df.empty:
        return None, None

    sales = df
    if "txn_type" in df.columns:
        sales_mask = df["txn_type"].astype(str).str.casefold().eq("sale")
        if sales_mask.any():
            sales = df[sales_mask]

    if "date" not in sales.columns:
        if "date" not in df.columns:
            return None, None
        sales = df

    valid_dates = pd.to_datetime(sales["date"], errors="coerce").dropna()
    if valid_dates.empty and "date" in df.columns:
        valid_dates = pd.to_datetime(df["date"], errors="coerce").dropna()
    if valid_dates.empty:
        return None, None

    max_date = valid_dates.max()
    date_to = max_date.strftime("%Y-%m-%d")
    date_from: Optional[str] = None
    if preset in ("7d", "7_days", "last_7_days"):
        date_from = (max_date - pd.Timedelta(days=6)).strftime("%Y-%m-%d")
    elif preset in ("28d", "28_days", "last_28_days"):
        date_from = (max_date - pd.Timedelta(days=27)).strftime("%Y-%m-%d")
    elif preset in ("6m", "6_months", "last_6_months"):
        date_from = (max_date - pd.DateOffset(months=6)).strftime("%Y-%m-%d")
    return date_from, date_to


def get_live_source_revision(source_path: Optional[str], domain: str) -> str:
    """
    Return active revision for a source, reconciling disk/snapshot changes without
    side effects on background workers.
    """
    if not source_path:
        return ""
    try:
        from app.home.revisions import home_revision_tracker

        rev = home_revision_tracker.get_source_revision(source_path, domain)
        fp, _, _ = home_revision_tracker.compute_source_fingerprint(source_path, domain)
        if fp and rev and not rev.startswith(fp):
            return f"{rev}::{fp}"
        return rev or fp or ""
    except Exception:
        return hashlib.sha256(f"{domain}::{source_path}".encode()).hexdigest()[:16]


def resolve_source_metadata(
    source_path: Optional[str],
    domain: str,
    df: Optional[pd.DataFrame] = None,
    revision: Optional[str] = None,
) -> Dict[str, Any]:
    """Infer structured source provenance metadata for files, SQL/ODBC tables, and Shopify stores."""
    attrs = dict(getattr(df, "attrs", {}) or {}) if df is not None else {}
    clean_path = (source_path or attrs.get("source_path") or "").strip()

    source_type = str(attrs.get("source_type") or "").strip().lower()
    sheet_name = attrs.get("sheet_name") or attrs.get("selected_sheet") or attrs.get("worksheet")
    table_or_query = attrs.get("table_name")
    store_id = attrs.get("store_id") or attrs.get("shop") or attrs.get("shop_domain")
    source_label = clean_path

    if clean_path.startswith("shopify://"):
        source_type = "shopify"
        parsed = urlparse(clean_path)
        store_id = store_id or parsed.netloc or parsed.path.strip("/")
        source_label = f"Shopify · {store_id}" if store_id else "Shopify"
    elif clean_path.startswith("sql://"):
        source_type = "database"
        parts = clean_path[6:].split("/", 1)
        db_name = parts[0] if parts else ""
        tbl_name = parts[1] if len(parts) > 1 else table_or_query
        table_or_query = tbl_name
        source_label = f"{db_name} · {tbl_name}" if (db_name and tbl_name) else clean_path
    elif clean_path.startswith("db://"):
        source_type = "database"
        db_parts = [d.strip() for d in clean_path[5:].split(",") if d.strip()]
        if len(db_parts) > 1:
            source_label = f"Grouped Database · {' + '.join(db_parts)}"
        else:
            db_name = db_parts[0] if db_parts else ""
            source_label = f"Database · {db_name}" if db_name else clean_path
    elif clean_path.startswith("ecom://"):
        source_type = "file"
        source_label = "Combined E-Commerce Sources"
    else:
        source_type = source_type or "file"
        if "#sheet=" in clean_path and not sheet_name:
            sheet_name = clean_path.split("#sheet=", 1)[1].strip()
        if clean_path:
            base = clean_path.split("#sheet=", 1)[0]
            source_label = os.path.basename(base) or clean_path

    if not sheet_name and clean_path and os.path.isfile(clean_path.split("#sheet=", 1)[0]):
        try:
            from app.ingestion.registry import file_registry
            from app.schema.source_contract import get_contract

            contract = get_contract(clean_path, domain) or {}
            sheet_name = contract.get("sheet_name") or contract.get("worksheet") or sheet_name
            if not sheet_name:
                rec = file_registry.get_file_by_path(clean_path)
                if rec and getattr(rec, "sheet_name", None):
                    sheet_name = rec.sheet_name
        except Exception:
            pass

    eff_rev = revision or (get_live_source_revision(clean_path, domain) if clean_path else "")

    return {
        "source_path": clean_path or None,
        "source_label": source_label or None,
        "source_type": source_type,
        "sheet_name": sheet_name,
        "table_or_query": table_or_query,
        "store_id": store_id,
        "revision": eff_rev,
    }


def _scope_cache_key(
    domain: str,
    source_path: Optional[str],
    revision: Optional[str],
    range_preset: Optional[str],
    filter_dict: Dict[str, Any],
) -> str:
    payload = {
        "domain": (domain or "pharmacy").strip().lower(),
        "source_path": (source_path or "").strip(),
        "revision": (revision or "").strip(),
        "range_preset": (range_preset or "all").strip().lower(),
        "filters": {k: v for k, v in sorted((filter_dict or {}).items()) if v is not None},
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:24]


def _record_from_dict(raw: Dict[str, Any], default_scope: Optional[AnomalyScanScope] = None) -> AnomalyRecord:
    """Rehydrate full or legacy/partial finding dictionaries into an AnomalyRecord safely."""
    raw_type = str(raw.get("anomaly_type") or AnomalyType.TRANSACTION_SPIKE.value)
    try:
        anom_type = AnomalyType(raw_type)
    except ValueError:
        anom_type = AnomalyType.TRANSACTION_SPIKE

    raw_sev = str(raw.get("severity") or Severity.MEDIUM.value).lower()
    try:
        sev = Severity(raw_sev)
    except ValueError:
        sev = Severity.MEDIUM

    refs: List[AnomalyRecordReference] = []
    for ref_raw in raw.get("affected_records") or []:
        if isinstance(ref_raw, AnomalyRecordReference):
            refs.append(ref_raw)
        elif isinstance(ref_raw, dict):
            refs.append(
                AnomalyRecordReference(
                    record_id=ref_raw.get("record_id"),
                    source_type=ref_raw.get("source_type") or "file",
                    source_file=ref_raw.get("source_file"),
                    sheet_name=ref_raw.get("sheet_name"),
                    source_row=ref_raw.get("source_row"),
                    table_name=ref_raw.get("table_name"),
                    record_key=ref_raw.get("record_key"),
                    store_id=ref_raw.get("store_id"),
                    order_id=ref_raw.get("order_id"),
                    invoice_id=ref_raw.get("invoice_id"),
                    product_id=ref_raw.get("product_id"),
                    review_id=ref_raw.get("review_id"),
                    date=ref_raw.get("date"),
                    observed_value=ref_raw.get("observed_value"),
                    unit=ref_raw.get("unit"),
                    summary=ref_raw.get("summary"),
                    fields=ref_raw.get("fields") or {},
                )
            )

    scope_obj = default_scope
    raw_scope = raw.get("scope")
    if isinstance(raw_scope, dict):
        scope_obj = AnomalyScanScope(
            domain=raw_scope.get("domain") or (default_scope.domain if default_scope else get_default_domain()),
            source_path=raw_scope.get("source_path"),
            source_label=raw_scope.get("source_label"),
            source_type=raw_scope.get("source_type"),
            sheet_name=raw_scope.get("sheet_name"),
            table_or_query=raw_scope.get("table_or_query"),
            store_id=raw_scope.get("store_id"),
            revision=raw_scope.get("revision"),
            range_preset=raw_scope.get("range_preset"),
            date_from=raw_scope.get("date_from"),
            date_to=raw_scope.get("date_to"),
            business_filters=raw_scope.get("business_filters") or {},
        )

    obs = raw.get("observed_value")
    if obs is None and raw.get("metric_value") is not None:
        obs = raw.get("metric_value")

    score = raw.get("statistical_score")
    if score is None and raw.get("threshold") is not None:
        try:
            score = float(raw.get("threshold"))
        except (TypeError, ValueError):
            score = None

    row_val = raw.get("source_row") if raw.get("source_row") is not None else raw.get("row_index")
    meta = raw.get("metadata") if isinstance(raw.get("metadata"), dict) else (
        raw.get("record") if isinstance(raw.get("record"), dict) else {}
    )
    explanation = raw.get("explanation") or ""

    rec = AnomalyRecord(
        id=str(raw.get("id") or raw.get("finding_id") or f"anom_legacy_{hashlib.sha256(json.dumps(raw, sort_keys=True, default=str).encode()).hexdigest()[:10]}"),
        anomaly_type=anom_type,
        severity=sev,
        metric_name=str(raw.get("metric_name") or anom_type.value),
        observed_value=obs,
        expected_range=raw.get("expected_range"),
        statistical_score=score,
        method=str(raw.get("method") or raw.get("detector") or "rule_based"),
        source_row=row_val,
        source_file=raw.get("source_file"),
        metadata=meta,
        explanation=explanation,
        title=raw.get("title") or f"{anom_type.value.replace('_', ' ').title()}",
        description=raw.get("description") or explanation,
        rule_reason=raw.get("rule_reason") or explanation,
        detector=raw.get("detector") or raw.get("method") or "rule_based",
        unit=raw.get("unit"),
        reference_value=raw.get("reference_value"),
        threshold=raw.get("threshold"),
        metric_value=raw.get("metric_value") if isinstance(raw.get("metric_value"), (int, float)) else None,
        row_index=row_val,
        row_ref=raw.get("row_ref"),
        record=meta,
        is_grouped=bool(raw.get("is_grouped", False)),
        affected_count=int(raw.get("affected_count") or len(refs) or 1),
        affected_records=refs,
        affected_records_truncated=bool(raw.get("affected_records_truncated", False)),
        unavailable_references_reason=raw.get("unavailable_references_reason"),
        source_summary=raw.get("source_summary"),
        scope=scope_obj,
    )
    if not rec.explanation:
        rec.explanation = generate_template_explanation(rec)
    if not rec.rule_reason:
        rec.rule_reason = rec.explanation
    if not rec.description:
        rec.description = rec.explanation
    return rec


_MAX_DISK_CACHE_ITEMS = 64
_VALID_TRIAGE_STATUSES = frozenset({"open", "acknowledged", "dismissed", "resolved"})


def _triage_file_path() -> Path:
    d = _cache_dir().parent
    d.mkdir(parents=True, exist_ok=True)
    return d / "anomaly_triage.enc.json"


def load_triage_map(domain: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    """Load persisted encrypted anomaly triage statuses (open/acknowledged/dismissed/resolved)."""
    path = _triage_file_path()
    if not path.is_file():
        return {}
    try:
        from app.security.crypto import decrypt_bytes
        raw = decrypt_bytes(path.read_bytes(), allow_passthrough=True)
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            return {}
        if domain:
            eff = str(domain).strip().lower()
            return {k: v for k, v in data.items() if isinstance(v, dict) and str(v.get("domain") or "").lower() in ("", eff)}
        return data
    except Exception:
        return {}


def save_finding_triage(
    *,
    finding_id: str,
    domain: str,
    status: str,
    note: Optional[str] = None,
) -> Dict[str, Any]:
    """Persist review/triage status for a finding encrypted at rest."""
    eff_status = str(status or "open").strip().lower()
    if eff_status not in _VALID_TRIAGE_STATUSES:
        raise ValueError(f"Invalid triage status '{status}'. Must be one of: {sorted(_VALID_TRIAGE_STATUSES)}")
    eff_domain = str(domain or get_default_domain()).strip().lower()
    now_iso = datetime.now(timezone.utc).isoformat()
    with _CACHE_LOCK:
        all_triage = load_triage_map()
        entry = {
            "finding_id": str(finding_id),
            "domain": eff_domain,
            "triage_status": eff_status,
            "triage_note": str(note).strip() if note is not None else None,
            "triage_updated_at": now_iso,
        }
        if eff_status == "open" and not entry["triage_note"]:
            all_triage.pop(str(finding_id), None)
        else:
            all_triage[str(finding_id)] = entry
        try:
            from app.security.crypto import encrypt_bytes
            from app.core.config import settings as _cfg
            raw_bytes = json.dumps(all_triage, ensure_ascii=False).encode("utf-8")
            payload = encrypt_bytes(raw_bytes) if getattr(_cfg, "encryption_enabled", True) else raw_bytes
            _triage_file_path().write_bytes(payload)
        except Exception:
            pass
    return entry


def apply_triage_to_finding(finding: Dict[str, Any], triage_map: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    fid = str(finding.get("id") or "")
    entry = triage_map.get(fid)
    if entry:
        finding["triage_status"] = entry.get("triage_status", "open")
        finding["triage_note"] = entry.get("triage_note")
        finding["triage_updated_at"] = entry.get("triage_updated_at")
    else:
        finding.setdefault("triage_status", "open")
    return finding


def _save_scan_to_archive(cache_key: str, scan_dict: Dict[str, Any]) -> None:
    clean = _sanitize_for_json(scan_dict)
    with _CACHE_LOCK:
        _MEMORY_SCAN_CACHE[cache_key] = clean
        _MEMORY_SCAN_CACHE.move_to_end(cache_key)
        while len(_MEMORY_SCAN_CACHE) > _MAX_MEMORY_CACHE_ITEMS:
            _MEMORY_SCAN_CACHE.popitem(last=False)

    try:
        from app.security.crypto import encrypt_bytes
        from app.core.config import settings as _cfg
        cdir = _cache_dir()
        fpath = cdir / f"{cache_key}.json"
        raw_bytes = json.dumps(clean).encode("utf-8")
        to_write = encrypt_bytes(raw_bytes) if getattr(_cfg, "encryption_enabled", True) else raw_bytes
        fpath.write_bytes(to_write)
        # Bound disk cache size to prevent unbounded growth
        files = sorted(cdir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        for stale_file in files[_MAX_DISK_CACHE_ITEMS:]:
            try:
                stale_file.unlink(missing_ok=True)
            except Exception:
                pass
    except Exception:
        pass


def _load_scan_from_archive(cache_key: str) -> Optional[Dict[str, Any]]:
    with _CACHE_LOCK:
        if cache_key in _MEMORY_SCAN_CACHE:
            _MEMORY_SCAN_CACHE.move_to_end(cache_key)
            return _MEMORY_SCAN_CACHE[cache_key]
    fpath = _cache_dir() / f"{cache_key}.json"
    if fpath.is_file():
        try:
            from app.security.crypto import decrypt_bytes
            raw = decrypt_bytes(fpath.read_bytes(), allow_passthrough=True)
            data = json.loads(raw.decode("utf-8"))
            with _CACHE_LOCK:
                _MEMORY_SCAN_CACHE[cache_key] = data
            return data
        except Exception:
            return None
    return None


def _find_in_archived_revision(
    *,
    domain: str,
    source_path: Optional[str],
    revision: Optional[str],
    finding_id: str,
) -> Optional[Dict[str, Any]]:
    """Search memory and disk archives for an archived finding matching domain/source/revision."""
    eff_domain = (domain or "").strip().lower()
    with _CACHE_LOCK:
        mem_items = list(reversed(_MEMORY_SCAN_CACHE.values()))

    candidates: List[Dict[str, Any]] = list(mem_items)
    try:
        from app.security.crypto import decrypt_bytes
        files = sorted(_cache_dir().glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        for p in files[:40]:
            try:
                raw = decrypt_bytes(p.read_bytes(), allow_passthrough=True)
                candidates.append(json.loads(raw.decode("utf-8")))
            except Exception:
                continue
    except Exception:
        pass

    for scan in candidates:
        scope = scan.get("scope") or {}
        if str(scope.get("domain") or scan.get("domain") or "").lower() != eff_domain:
            continue
        if source_path and scope.get("source_path") and str(scope.get("source_path")) != str(source_path):
            continue
        if revision and str(scope.get("revision") or "") != str(revision):
            continue
        for anom in scan.get("anomalies") or []:
            if str(anom.get("id") or "") == str(finding_id):
                return {"scan": scan, "finding": anom}
    return None


def run_unified_anomaly_scan(
    df: Optional[pd.DataFrame],
    *,
    domain: str,
    source_path: Optional[str] = None,
    revision: Optional[str] = None,
    filters: Optional[Any] = None,
    range_preset: Optional[str] = None,
    already_filtered: bool = False,
    include_explanations: bool = True,
) -> AnomalyScanResult:
    """
    Canonical anomaly scan entrypoint used by Dashboard, Pro Anomalies page, and Reports.
    """
    eff_domain = (domain or get_default_domain()).strip().lower()
    meta = resolve_source_metadata(source_path, eff_domain, df=df, revision=revision)
    base_filters = _coerce_kpi_filters(filters)

    # Resolve range_preset date bounds when explicit date filters are absent
    eff_date_from = base_filters.date_from
    eff_date_to = base_filters.date_to
    if (
        not already_filtered
        and range_preset
        and str(range_preset).strip().lower() not in ("", "all")
        and eff_date_from is None
        and eff_date_to is None
        and base_filters.month is None
        and base_filters.day is None
        and base_filters.year is None
    ):
        r_from, r_to = resolve_date_bounds_for_df(df, range_preset)
        eff_date_from = r_from
        eff_date_to = r_to
        if eff_date_from or eff_date_to:
            f_dict = base_filters.as_dict()
            if eff_date_from:
                f_dict["date_from"] = eff_date_from
            if eff_date_to:
                f_dict["date_to"] = eff_date_to
            base_filters = KPIFilters.from_dict(f_dict)

    biz_filters = {
        k: v
        for k, v in base_filters.as_dict().items()
        if k not in ("date_from", "date_to", "options")
    }
    scope = AnomalyScanScope(
        domain=eff_domain,
        source_path=meta["source_path"],
        source_label=meta["source_label"],
        source_type=meta["source_type"],
        sheet_name=meta["sheet_name"],
        table_or_query=meta["table_or_query"],
        store_id=meta["store_id"],
        revision=meta["revision"],
        range_preset=(range_preset or "all"),
        date_from=eff_date_from,
        date_to=eff_date_to,
        business_filters=biz_filters,
    )

    if df is None or df.empty:
        scan_res = detect_all_anomalies(pd.DataFrame(), domain=eff_domain)
        scan_res.scope = scope
        _save_scan_to_archive(_scope_cache_key(eff_domain, meta["source_path"], meta["revision"], scope.range_preset, base_filters.as_dict()), scan_res.to_dict())
        return scan_res

    work_df = df.copy()
    attrs = dict(getattr(df, "attrs", {}) or {})
    if meta["source_path"] and "source_path" not in attrs:
        attrs["source_path"] = meta["source_path"]
    if meta["source_type"] and "source_type" not in attrs:
        attrs["source_type"] = meta["source_type"]
    if meta["sheet_name"] and "sheet_name" not in attrs:
        attrs["sheet_name"] = meta["sheet_name"]
    if meta["table_or_query"] and "table_name" not in attrs:
        attrs["table_name"] = meta["table_or_query"]
    if meta["store_id"] and "store_id" not in attrs:
        attrs["store_id"] = meta["store_id"]
    attrs["domain"] = eff_domain
    work_df.attrs = attrs

    if not already_filtered and not base_filters.is_empty():
        # Preserve dateless inventory/stock snapshot rows when date filters are active
        # so relational POS stock anomalies aren't dropped by default 28d/7d presets.
        dateless_inv = None
        has_date_bound = any(
            getattr(base_filters, attr, None) is not None
            for attr in ("date_from", "date_to", "month", "year", "day")
        )
        if has_date_bound and "txn_type" in work_df.columns and "date" in work_df.columns:
            t_low = work_df["txn_type"].fillna("").astype(str).str.strip().str.casefold()
            inv_mask = t_low.isin({"inventory", "stock", "opening_stock", "closing_stock"}) & pd.to_datetime(work_df["date"], errors="coerce").isna()
            if inv_mask.any():
                dateless_inv = work_df.loc[inv_mask].copy()
        work_df, _ = apply_filters(work_df, base_filters)
        if dateless_inv is not None and not dateless_inv.empty:
            work_df = pd.concat([work_df, dateless_inv], ignore_index=True)
        work_df = work_df.copy()
        work_df.attrs = attrs

    scan_res = detect_all_anomalies(work_df, domain=eff_domain)
    scan_res.scope = scope
    triage_map = load_triage_map(eff_domain)
    for rec in scan_res.anomalies:
        rec.scope = scope
        t_entry = triage_map.get(str(rec.id))
        if t_entry:
            rec.triage_status = t_entry.get("triage_status", "open")
            rec.triage_note = t_entry.get("triage_note")
            rec.triage_updated_at = t_entry.get("triage_updated_at")

    if include_explanations and scan_res.anomalies:
        explain_all(scan_res.anomalies, max_items=max(50, len(scan_res.anomalies)), use_llm=False)

    scan_payload = scan_res.to_dict()
    cache_key = _scope_cache_key(
        eff_domain,
        meta["source_path"],
        meta["revision"],
        scope.range_preset,
        base_filters.as_dict(),
    )
    _save_scan_to_archive(cache_key, scan_payload)
    # Also index under business_filters (pre-range-resolution) so Detail Drawer lookups hit O(1) cache!
    alt_key = _scope_cache_key(
        eff_domain,
        meta["source_path"],
        meta["revision"],
        scope.range_preset,
        biz_filters,
    )
    if alt_key != cache_key:
        with _CACHE_LOCK:
            _MEMORY_SCAN_CACHE[alt_key] = _sanitize_for_json(scan_payload)
            _MEMORY_SCAN_CACHE.move_to_end(alt_key)
    return scan_res


def apply_display_filters_to_anomalies(
    anomalies: List[Dict[str, Any]],
    *,
    severity: Optional[str] = None,
    anomaly_type: Optional[str] = None,
    search: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Filter already-detected findings for display without altering scan coverage or IDs."""
    items = list(anomalies)
    if severity and severity.strip().lower() not in ("", "all"):
        sev_low = severity.strip().lower()
        items = [a for a in items if str(a.get("severity") or "").lower() == sev_low]
    if anomaly_type and anomaly_type.strip().lower() not in ("", "all"):
        type_low = anomaly_type.strip().lower()
        items = [a for a in items if str(a.get("anomaly_type") or "").lower() == type_low]
    if search and search.strip():
        q = search.strip().lower()
        filtered: List[Dict[str, Any]] = []
        for a in items:
            haystack = " ".join([
                str(a.get("title") or ""),
                str(a.get("description") or ""),
                str(a.get("rule_reason") or ""),
                str(a.get("explanation") or ""),
                str(a.get("source_summary") or ""),
                str(a.get("metric_name") or ""),
                str(a.get("observed_value") or ""),
                json.dumps(a.get("metadata") or {}, default=str),
            ]).lower()
            if q in haystack:
                filtered.append(a)
        items = filtered
    return items


def truncate_finding_records_for_list(
    scan_dict: Dict[str, Any],
    max_records_per_finding: int = 10,
) -> Dict[str, Any]:
    """Keep list payloads lightweight while indicating when full evidence requires pagination."""
    out = dict(scan_dict)
    slimmed: List[Dict[str, Any]] = []
    for item in out.get("anomalies") or []:
        rec = dict(item)
        refs = list(rec.get("affected_records") or [])
        total_refs = max(int(rec.get("affected_count") or len(refs)), len(refs))
        if len(refs) > max_records_per_finding:
            rec["affected_records"] = refs[:max_records_per_finding]
            rec["affected_records_truncated"] = True
        rec["affected_count"] = total_refs
        slimmed.append(rec)
    out["anomalies"] = slimmed
    return out


def _paginate_finding_dict(
    finding_dict: Dict[str, Any],
    *,
    page: int = 1,
    page_size: int = 25,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    refs = list(finding_dict.get("affected_records") or [])
    total_affected = max(int(finding_dict.get("affected_count") or len(refs)), len(refs))
    eff_page = max(1, int(page or 1))
    eff_size = max(1, min(100, int(page_size or 25)))
    total_pages = max(1, math.ceil(len(refs) / eff_size)) if refs else 1
    if eff_page > total_pages:
        eff_page = total_pages
    start = (eff_page - 1) * eff_size
    end = start + eff_size
    page_refs = refs[start:end]

    out = dict(finding_dict)
    out["affected_records"] = page_refs
    out["affected_count"] = total_affected
    out["affected_records_truncated"] = total_affected > len(page_refs)
    if not refs and total_affected > 0 and not out.get("unavailable_references_reason"):
        out["unavailable_references_reason"] = (
            "Individual record references were not archived for this legacy finding."
        )

    pagination = {
        "page": eff_page,
        "page_size": eff_size,
        "total_items": len(refs),
        "total_affected": total_affected,
        "total_pages": total_pages,
        "has_next": eff_page < total_pages,
        "has_prev": eff_page > 1,
    }
    return out, pagination


def resolve_default_source_path(
    *,
    domain: str,
    file_path: Optional[str] = None,
    file_id: Optional[str] = None,
) -> Optional[str]:
    from app.ingestion.registry import file_registry

    if file_path and file_path.strip():
        return file_path.strip()
    if file_id:
        rec = file_registry.get_file_by_id(file_id)
        if rec and rec.file_path:
            return rec.file_path
    conns = [c for c in file_registry.list_db_connections() if (c.domain or "").lower() == domain.lower()]
    if conns:
        return f"db://{conns[0].database_name}"
    files = file_registry.list_files(domain=domain)
    if files:
        return files[0].file_path
    return None


def _load_source_df(source_path: str, domain: str) -> pd.DataFrame:
    from app.api.analytics import KPIRequest, _load_canonical
    from app.ingestion.domain_scope import require_source_domain

    clean = (source_path or "").strip()
    if clean.startswith(("db://", "sql://")):
        require_source_domain(domain, path=clean)
        try:
            from app.home.builder import HomeBuilder

            hdf, _, _ = HomeBuilder.load_canonical_data(clean, domain)
            if hdf is not None and not hdf.empty:
                return hdf
        except Exception:
            pass

    req = KPIRequest(file_path=source_path, domain=domain)
    df, _ = _load_canonical(req)
    return df if df is not None else pd.DataFrame()


def _resolve_report_meta_finding(report_id: str, domain: str, finding_id: str) -> Tuple[Dict[str, Any], Dict[str, Any], bool, Optional[str]]:
    from app.api.report import require_report_domain

    reports_dir = Path(settings.reports_dir).resolve()
    stem = Path(report_id).stem
    require_report_domain(reports_dir, stem, domain)
    meta_path = reports_dir / f"{stem}.meta.json"
    if not meta_path.is_file():
        raise HTTPException(status_code=404, detail=f"Report '{report_id}' metadata was not found.")

    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to read report metadata: {exc}")

    rep_domain = str(meta.get("domain") or domain).strip().lower()
    if rep_domain != domain.strip().lower():
        raise HTTPException(
            status_code=403,
            detail=f"Report '{report_id}' belongs to domain '{rep_domain}', not '{domain}'.",
        )

    rep_source = meta.get("source_path") or meta.get("source_file")
    rep_rev = meta.get("source_revision")
    rep_filters = meta.get("filters") if isinstance(meta.get("filters"), dict) else {}
    saved_scan = meta.get("anomaly_scan") if isinstance(meta.get("anomaly_scan"), dict) else {}
    saved_anoms = meta.get("anomalies") if isinstance(meta.get("anomalies"), list) else []
    if not saved_anoms and isinstance(saved_scan.get("anomalies"), list):
        saved_anoms = saved_scan.get("anomalies") or []

    # Check whether saved scan or archive already holds the finding
    matched = next((a for a in saved_anoms if str(a.get("id") or "") == str(finding_id)), None)
    archived = _find_in_archived_revision(
        domain=rep_domain,
        source_path=rep_source,
        revision=rep_rev,
        finding_id=finding_id,
    )
    if archived and (not matched or len(archived["finding"].get("affected_records") or []) >= len(matched.get("affected_records") or [])):
        matched = archived["finding"]

    # Check whether the live source still matches the report revision
    live_rev = ""
    is_stale = False
    stale_reason: Optional[str] = None
    if rep_source:
        try:
            live_rev = get_live_source_revision(rep_source, rep_domain)
        except Exception:
            live_rev = ""
        if rep_rev and live_rev and live_rev != rep_rev:
            is_stale = True
            stale_reason = "Source data changed since this report was generated; showing saved report evidence."
    else:
        is_stale = True

    if matched:
        default_scope = AnomalyScanScope(
            domain=rep_domain,
            source_path=rep_source,
            source_label=meta.get("source_file") or rep_source,
            revision=rep_rev,
            range_preset=(saved_scan.get("scope") or {}).get("range_preset"),
            date_from=(meta.get("period") or {}).get("start") or (meta.get("period") or {}).get("date_from"),
            date_to=(meta.get("period") or {}).get("end") or (meta.get("period") or {}).get("date_to"),
            business_filters=rep_filters,
        )
        rec = _record_from_dict(matched, default_scope=default_scope)
        rec_dict = rec.to_dict()
        if is_stale and not rec_dict.get("affected_records"):
            rec_dict["unavailable_references_reason"] = (
                "Source data changed or was removed after report generation, so underlying row references cannot be re-queried."
            )
        return rec_dict, meta, is_stale, stale_reason

    # If live source still exists at matching revision, rescan report scope
    if rep_source and not is_stale:
        try:
            df = _load_source_df(rep_source, rep_domain)
            scan_res = run_unified_anomaly_scan(
                df,
                domain=rep_domain,
                source_path=rep_source,
                revision=live_rev,
                filters=rep_filters,
            )
            for rec in scan_res.anomalies:
                if str(rec.id) == str(finding_id):
                    return rec.to_dict(), meta, False, None
        except Exception:
            pass

    raise HTTPException(
        status_code=404,
        detail=f"Finding '{finding_id}' was not found in report '{report_id}'.",
    )


def resolve_finding_detail(
    *,
    finding_id: str,
    domain: Optional[str] = None,
    source_path: Optional[str] = None,
    file_path: Optional[str] = None,
    file_id: Optional[str] = None,
    revision: Optional[str] = None,
    range_preset: Optional[str] = None,
    filters: Optional[Dict[str, Any]] = None,
    report_id: Optional[str] = None,
    page: int = 1,
    page_size: int = 25,
) -> Dict[str, Any]:
    """
    Resolve a single finding's authoritative evidence, enforcing domain ownership,
    report scope restoration, stale-revision detection, and reference pagination.
    """
    from app.ingestion.domain_scope import require_source_domain

    eff_domain = (domain or get_default_domain()).strip().lower()
    raw_source = source_path or file_path
    if raw_source or file_id:
        require_source_domain(eff_domain, path=raw_source, file_id=file_id)

    if report_id:
        rec_dict, rep_meta, is_stale, stale_reason = _resolve_report_meta_finding(report_id, eff_domain, finding_id)
        paged_rec, pagination = _paginate_finding_dict(rec_dict, page=page, page_size=page_size)
        return _sanitize_for_json({
            "finding": paged_rec,
            "pagination": pagination,
            "scope": rec_dict.get("scope") or {},
            "is_stale": is_stale,
            "stale_reason": stale_reason,
            "current_revision": get_live_source_revision(rep_meta.get("source_path") or rep_meta.get("source_file"), eff_domain),
            "report_id": report_id,
        })

    target_path = resolve_default_source_path(domain=eff_domain, file_path=raw_source, file_id=file_id)
    if not target_path:
        raise HTTPException(status_code=400, detail="No source specified or active for this domain.")

    require_source_domain(eff_domain, path=target_path, file_id=file_id)
    live_rev = get_live_source_revision(target_path, eff_domain)
    kpi_filters = _coerce_kpi_filters(filters)

    # Stale revision handling: prefer saved archive evidence with explicit stale banner; else 409
    if revision and live_rev and revision != live_rev:
        cache_key = _scope_cache_key(eff_domain, target_path, revision, range_preset, kpi_filters.as_dict())
        archived_scan = _load_scan_from_archive(cache_key)
        archived_hit = None
        if archived_scan:
            found = next((a for a in archived_scan.get("anomalies") or [] if str(a.get("id") or "") == str(finding_id)), None)
            if found:
                archived_hit = {"scan": archived_scan, "finding": found}
        if not archived_hit:
            archived_hit = _find_in_archived_revision(
                domain=eff_domain,
                source_path=target_path,
                revision=revision,
                finding_id=finding_id,
            )
        if archived_hit:
            paged_rec, pagination = _paginate_finding_dict(archived_hit["finding"], page=page, page_size=page_size)
            return _sanitize_for_json({
                "finding": paged_rec,
                "pagination": pagination,
                "scope": archived_hit["finding"].get("scope") or archived_hit["scan"].get("scope") or {},
                "is_stale": True,
                "stale_reason": "Source data changed since this scan; showing saved scan evidence. Rescan to update.",
                "requested_revision": revision,
                "current_revision": live_rev,
            })
        raise HTTPException(
            status_code=409,
            detail={
                "code": "STALE_SCAN_REVISION",
                "message": "Source data has changed since this finding was scanned. Rescan the source to refresh findings.",
                "requested_revision": revision,
                "current_revision": live_rev,
            },
        )

    # Check live cache first to avoid rescanning when opening drawer or paginating evidence
    cache_key = _scope_cache_key(eff_domain, target_path, live_rev, range_preset, kpi_filters.as_dict())
    cached_scan = _load_scan_from_archive(cache_key)
    matched: Optional[Dict[str, Any]] = None
    scan_scope: Dict[str, Any] = {}
    if cached_scan:
        scan_scope = cached_scan.get("scope") or {}
        matched = next((a for a in cached_scan.get("anomalies") or [] if str(a.get("id") or "") == str(finding_id)), None)

    if matched is None:
        # Fallback to archived scan matching live revision before rescanning
        archived_hit = _find_in_archived_revision(
            domain=eff_domain,
            source_path=target_path,
            revision=live_rev,
            finding_id=finding_id,
        )
        if archived_hit:
            matched = archived_hit["finding"]
            scan_scope = matched.get("scope") or archived_hit["scan"].get("scope") or {}

    if matched is None:
        df = _load_source_df(target_path, eff_domain)
        scan_res = run_unified_anomaly_scan(
            df,
            domain=eff_domain,
            source_path=target_path,
            revision=live_rev,
            filters=kpi_filters,
            range_preset=range_preset,
        )
        scan_dict = scan_res.to_dict()
        scan_scope = scan_dict.get("scope") or {}
        matched = next((a for a in scan_dict.get("anomalies") or [] if str(a.get("id") or "") == str(finding_id)), None)

    if matched is None:
        raise HTTPException(
            status_code=404,
            detail=f"Anomaly finding '{finding_id}' was not found in domain '{eff_domain}' for source '{target_path}'.",
        )

    matched = apply_triage_to_finding(dict(matched), load_triage_map(eff_domain))
    paged_rec, pagination = _paginate_finding_dict(matched, page=page, page_size=page_size)
    return _sanitize_for_json({
        "finding": paged_rec,
        "pagination": pagination,
        "scope": matched.get("scope") or scan_scope,
        "is_stale": False,
        "stale_reason": None,
        "current_revision": live_rev,
    })


def finding_dict_to_record(finding_dict: Dict[str, Any], default_scope: Optional[AnomalyScanScope] = None) -> AnomalyRecord:
    """Public wrapper rehydrating a finding dict into an AnomalyRecord."""
    return _record_from_dict(finding_dict, default_scope=default_scope)
