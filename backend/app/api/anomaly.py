"""
Module 6.7 (Statistical Anomaly Detection) — API Routes.

Endpoints:
- POST /api/anomaly/scan: Run unified deterministic anomaly detection across a file, SQL/ODBC source, or Shopify store.
- POST /api/anomaly/detail: Retrieve full or paginated evidence and provenance for a finding (or report finding).
- GET /api/anomaly/findings/{finding_id}: Query-parameter variant of finding detail lookup.
- POST /api/anomaly/explain: Generate grounded rule-based or Local AI explanation for a backend-resolved finding.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.analytics.filters import KPIFilters
from app.anomaly.explainer import generate_verified_ai_explanation
from app.anomaly.models import AnomalyRecord, AnomalyType, Severity
from app.anomaly.service import (
    _sanitize_for_json,
    apply_display_filters_to_anomalies,
    apply_triage_to_finding,
    finding_dict_to_record,
    get_live_source_revision,
    load_triage_map,
    resolve_default_source_path,
    resolve_finding_detail,
    run_unified_anomaly_scan,
    save_finding_triage,
    truncate_finding_records_for_list,
)
from app.core.config import get_default_domain

router = APIRouter(prefix="/api/anomaly", tags=["anomaly"])


class AnomalyScanRequest(BaseModel):
    file_path: Optional[str] = Field(None, description="Path to file, shopify:// store, sql:// table, or db:// database")
    source_path: Optional[str] = Field(None, description="Alias for file_path")
    file_id: Optional[str] = Field(None, description="Registry file ID")
    domain: str = Field(default_factory=get_default_domain, description="Domain pack name (defaults to active domain)")
    filters: Optional[Dict[str, Any]] = Field(None, description="Date and business dimension scan-scope filters")
    range_preset: Optional[str] = Field(None, description="Time window preset ('7d', '28d', '6m', 'all')")
    sheet_name: Optional[str] = Field(None, description="Optional Excel worksheet selection")
    table_or_query: Optional[str] = Field(None, description="Optional SQL/ODBC table or query selection")
    revision: Optional[str] = Field(None, description="Optional expected source revision token")
    severity: Optional[str] = Field(None, description="Display filter: 'high', 'medium', 'low', or 'all'")
    anomaly_type: Optional[str] = Field(None, description="Display filter: anomaly type key or 'all'")
    search: Optional[str] = Field(None, description="Display filter: free-text search over findings")
    page: int = Field(1, ge=1, description="1-based page index for displayed findings")
    page_size: int = Field(50, ge=1, le=200, description="Number of findings per page")
    max_records_per_finding: int = Field(10, ge=1, le=100, description="Inline affected records preview limit")
    include_explanations: bool = Field(True, description="Attach deterministic rule-based explanations")
    use_llm_explanations: bool = Field(False, description="Ignored on scan/list paths to prevent model calls during rendering")


class AnomalyDetailRequest(BaseModel):
    finding_id: str = Field(..., description="Opaque finding identifier")
    domain: Optional[str] = Field(None, description="Active business domain")
    source_path: Optional[str] = Field(None, description="Source path identifier")
    file_path: Optional[str] = Field(None, description="Alias for source_path")
    file_id: Optional[str] = Field(None, description="Registry file ID")
    revision: Optional[str] = Field(None, description="Scan revision associated with this finding")
    range_preset: Optional[str] = Field(None, description="Date range preset used when scanning")
    filters: Optional[Dict[str, Any]] = Field(None, description="Filters used when scanning")
    report_id: Optional[str] = Field(None, description="Optional report stem/ID when opening from a report preview")
    page: int = Field(1, ge=1, description="1-based page for paginated affected_records")
    page_size: int = Field(25, ge=1, le=100, description="Records per page in affected_records")


class AnomalyExplainRequest(BaseModel):
    finding_id: Optional[str] = Field(None, description="Opaque backend finding identifier")
    domain: Optional[str] = Field(None, description="Business domain")
    source_path: Optional[str] = Field(None, description="Source path")
    file_path: Optional[str] = Field(None, description="Alias for source_path")
    file_id: Optional[str] = Field(None, description="Registry file ID")
    revision: Optional[str] = Field(None, description="Scan revision token")
    range_preset: Optional[str] = Field(None, description="Date range preset")
    filters: Optional[Dict[str, Any]] = Field(None, description="Scan filters")
    report_id: Optional[str] = Field(None, description="Report stem/ID when explaining from a report preview")
    anomaly: Optional[Dict[str, Any]] = Field(
        None,
        description="Optional legacy template payload (only used when use_llm=False and no finding/source scope is supplied)",
    )
    use_llm: bool = Field(True, description="Whether to request grounded local AI narration or deterministic explanation")


@router.post("/scan")
def scan_anomalies(req: AnomalyScanRequest):
    """
    Run deterministic statistical anomaly detection across a dataset using the
    unified scan pipeline shared with Home Dashboard and Reports.
    """
    from app.api.analytics import AnalyticsFilters, KPIRequest, _filters, _load_canonical
    from app.ingestion.domain_scope import require_source_domain

    eff_domain = (req.domain or get_default_domain()).strip().lower()
    raw_source = req.source_path or req.file_path
    require_source_domain(eff_domain, path=raw_source, file_id=req.file_id)

    target_path = resolve_default_source_path(domain=eff_domain, file_path=raw_source, file_id=req.file_id)
    if not target_path:
        raise HTTPException(status_code=400, detail="No data source specified and no active files found in registry.")

    require_source_domain(eff_domain, path=target_path, file_id=req.file_id)

    try:
        af = AnalyticsFilters(**req.filters) if isinstance(req.filters, dict) else None
        kpi_req = KPIRequest(
            file_path=target_path,
            domain=eff_domain,
            filters=af,
            range_preset=req.range_preset,
            sheet_name=req.sheet_name,
            table_or_query=req.table_or_query,
        )
        df, _ = _load_canonical(kpi_req)
        live_rev = get_live_source_revision(target_path, eff_domain)
        try:
            kpi_filters: KPIFilters = _filters(kpi_req, df) if df is not None and not df.empty else KPIFilters.from_dict(req.filters)
        except ValueError:
            from app.home.builder import HomeBuilder

            filter_dict = dict(req.filters) if isinstance(req.filters, dict) else {}
            if df is not None and not df.empty and not filter_dict.get("date_from"):
                d_from, d_to, _ = HomeBuilder.resolve_date_bounds(df, req.range_preset)
                if d_from:
                    filter_dict["date_from"] = d_from
                if d_to:
                    filter_dict["date_to"] = d_to
            kpi_filters = KPIFilters.from_dict(filter_dict if filter_dict else None)

        scan_result = run_unified_anomaly_scan(
            df,
            domain=eff_domain,
            source_path=target_path,
            revision=live_rev,
            filters=kpi_filters,
            range_preset=req.range_preset,
            include_explanations=req.include_explanations,
        )

        scan_dict = truncate_finding_records_for_list(
            scan_result.to_dict(),
            max_records_per_finding=req.max_records_per_finding,
        )

        # Preserve full-scan totals & coverage before applying display filters / pagination
        all_items: List[Dict[str, Any]] = list(scan_dict.get("anomalies") or [])
        filtered_items = apply_display_filters_to_anomalies(
            all_items,
            severity=req.severity,
            anomaly_type=req.anomaly_type,
            search=req.search,
        )

        filtered_total = len(filtered_items)
        total_pages = max(1, math.ceil(filtered_total / req.page_size)) if filtered_total else 1
        eff_page = min(req.page, total_pages)
        start = (eff_page - 1) * req.page_size
        end = start + req.page_size

        scan_dict["anomalies"] = filtered_items[start:end]
        scan_dict["filtered_total"] = filtered_total
        scan_dict["page"] = eff_page
        scan_dict["page_size"] = req.page_size
        scan_dict["total_pages"] = total_pages
        scan_dict["source"] = target_path
        scan_dict["revision"] = (scan_dict.get("scope") or {}).get("revision") or live_rev
        scan_dict["available_types"] = sorted({str(a.get("anomaly_type")) for a in all_items if a.get("anomaly_type")})
        return _sanitize_for_json(scan_dict)

    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Error executing anomaly detection scan: {str(exc)}")


@router.post("/detail")
def get_anomaly_detail(req: AnomalyDetailRequest):
    """Retrieve full/paginated finding evidence scoped to source revision or saved report."""
    return resolve_finding_detail(
        finding_id=req.finding_id,
        domain=req.domain,
        source_path=req.source_path,
        file_path=req.file_path,
        file_id=req.file_id,
        revision=req.revision,
        range_preset=req.range_preset,
        filters=req.filters,
        report_id=req.report_id,
        page=req.page,
        page_size=req.page_size,
    )


@router.get("/findings/{finding_id}")
def get_anomaly_detail_get(
    finding_id: str,
    domain: Optional[str] = Query(None),
    source_path: Optional[str] = Query(None),
    file_path: Optional[str] = Query(None),
    file_id: Optional[str] = Query(None),
    revision: Optional[str] = Query(None),
    range_preset: Optional[str] = Query(None),
    report_id: Optional[str] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
):
    """Query-parameter route for fetching single finding evidence & pagination."""
    return resolve_finding_detail(
        finding_id=finding_id,
        domain=domain,
        source_path=source_path,
        file_path=file_path,
        file_id=file_id,
        revision=revision,
        range_preset=range_preset,
        report_id=report_id,
        page=page,
        page_size=page_size,
    )


@router.post("/explain")
def explain_single_anomaly(req: AnomalyExplainRequest):
    """
    Generate a grounded plain-language explanation for a pre-flagged anomaly finding.

    When any backend reference (`finding_id`, `source_path`, `file_path`, `file_id`,
    `report_id`, `revision`) is provided OR `use_llm=True`, this endpoint resolves
    the authoritative finding on the server and never trusts client-supplied numeric
    values or thresholds.
    """
    eff_domain = (req.domain or get_default_domain()).strip().lower()
    raw_source = req.source_path or req.file_path
    has_scope_ref = any(
        bool(v)
        for v in (req.finding_id, raw_source, req.file_id, req.report_id, req.revision)
    )

    if has_scope_ref or req.use_llm:
        eff_finding_id = req.finding_id or (
            str((req.anomaly or {}).get("id") or "") if isinstance(req.anomaly, dict) else ""
        )
        if not eff_finding_id:
            raise HTTPException(
                status_code=400,
                detail="A valid finding_id or report/source reference is required for grounded explanation.",
            )

        detail_res = resolve_finding_detail(
            finding_id=eff_finding_id,
            domain=eff_domain,
            source_path=req.source_path,
            file_path=req.file_path,
            file_id=req.file_id,
            revision=req.revision,
            range_preset=req.range_preset,
            filters=req.filters,
            report_id=req.report_id,
            page=1,
            page_size=50,
        )
        finding_dict = detail_res["finding"]
        rec = finding_dict_to_record(finding_dict)
        result = generate_verified_ai_explanation(rec, domain=eff_domain, use_llm=req.use_llm)
        result["is_stale"] = bool(detail_res.get("is_stale"))
        result["stale_reason"] = detail_res.get("stale_reason")
        result["scope"] = detail_res.get("scope") or finding_dict.get("scope") or {}
        return _sanitize_for_json(result)

    # Legacy offline deterministic formatting helper when no scope reference and use_llm=False
    if not isinstance(req.anomaly, dict):
        raise HTTPException(status_code=400, detail="Either finding_id or anomaly payload is required.")

    try:
        d = req.anomaly
        rec = AnomalyRecord(
            id=str(d.get("id") or "anom_custom"),
            anomaly_type=AnomalyType(d.get("anomaly_type", AnomalyType.TRANSACTION_SPIKE.value)),
            severity=Severity(str(d.get("severity", Severity.MEDIUM.value)).lower()),
            metric_name=d.get("metric_name", "value"),
            observed_value=d.get("observed_value"),
            expected_range=d.get("expected_range"),
            statistical_score=d.get("statistical_score"),
            method=d.get("method", "code_statistical"),
            source_row=d.get("source_row"),
            source_file=d.get("source_file"),
            metadata=d.get("metadata", {}),
        )
        result = generate_verified_ai_explanation(rec, domain=eff_domain, use_llm=False)
        return _sanitize_for_json(result)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to generate explanation: {str(exc)}")


class AnomalyTriageRequest(BaseModel):
    finding_id: str = Field(..., description="Opaque finding identifier")
    domain: str = Field(default_factory=get_default_domain, description="Active business domain")
    status: str = Field(..., description="'open' | 'acknowledged' | 'dismissed' | 'resolved'")
    note: Optional[str] = Field(None, description="Optional reviewer note")


@router.post("/triage")
def update_anomaly_triage(req: AnomalyTriageRequest):
    """Persist encrypted triage/review state (open/acknowledged/dismissed/resolved) for an anomaly finding."""
    try:
        entry = save_finding_triage(
            finding_id=req.finding_id,
            domain=req.domain,
            status=req.status,
            note=req.note,
        )
        return _sanitize_for_json({"status": "ok", "triage": entry})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to save triage status: {str(exc)}")


@router.get("/triage")
def list_anomaly_triage(domain: Optional[str] = Query(None)):
    """List persisted triage states for a domain."""
    return _sanitize_for_json({"triage": load_triage_map(domain)})
