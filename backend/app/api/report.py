"""
Module 6.8 — API endpoints for the Verified Report Generator.

Exposes the orchestrator from `app.reporting.report` over HTTP.
Supports dual-format HTML and PDF generation and secure download.
"""

from pathlib import Path
from threading import Lock
import time
from typing import List, Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import Field

from app.api.analytics import (
    KPIRequest,
    _envelope,
    _filters,
    _load_canonical,
    _sanitize_json,
)
from app.core.config import settings, get_default_domain
from app.reporting.report import generate_report

router = APIRouter(prefix="/api/report", tags=["report"])

_progress_lock = Lock()
_generation_progress = {}


def _set_progress(generation_id: Optional[str], progress: int, stage: str, status: str = "running", *, domain: str) -> None:
    if not generation_id:
        return
    key = (domain, generation_id)
    with _progress_lock:
        cutoff = time.time() - 3600
        for expired in [key for key, value in _generation_progress.items() if value["updated_at"] < cutoff]:
            _generation_progress.pop(expired, None)
        previous = _generation_progress.get(key)
        if previous and previous["status"] == "running":
            progress = max(progress, previous["progress"])
        _generation_progress[key] = {
            "generation_id": generation_id,
            "progress": min(100, max(0, int(progress))),
            "stage": stage,
            "status": status,
            "updated_at": time.time(),
        }


class ReportRequest(KPIRequest):
    """Payload for generating an executive verified analytics report."""
    business_name: Optional[str] = None
    max_regeneration_attempts: int = Field(
        1, description="Retry attempts if verification fails. 0 to disable retry."
    )
    formats: List[str] = Field(
        default_factory=lambda: ["html", "pdf"],
        description="Target report formats: ['html', 'pdf']"
    )
    report_type: Optional[str] = Field(
        "dynamic", description="Report variant: 'dynamic', 'standard', 'weekly_pharmacy', or 'weekly_ecommerce'"
    )
    report_focus: Optional[str] = Field(
        "auto",
        description="Dynamic report lens: 'auto', 'executive_overview', 'inventory_working_capital', 'profitability_margins', or 'risk_audit'",
    )
    custom_instructions: Optional[str] = Field(
        None,
        description="Optional owner focus question / custom guidance used by Online AI Dynamic Mode",
    )
    generation_id: Optional[str] = Field(None, description="Client-generated ID used to poll report progress")


@router.post("/generate")
def generate(req: ReportRequest, report_type: Optional[str] = None):
    """
    Generate a verified HTML and PDF analytics report.
    Returns the KPI snapshot, verification status, dynamic blueprint metadata, and download URLs.
    """
    try:
        _set_progress(req.generation_id, 2, "Starting report generation", domain=req.domain)
        effective_report_type = report_type if report_type is not None else (req.report_type or "dynamic")

        # 1. Load canonical data using existing analytics pipeline
        _set_progress(req.generation_id, 5, "Reading selected data source and mapping columns", domain=req.domain)
        canonical, mapping, raw = _load_canonical(req, include_raw=True)
        _set_progress(req.generation_id, 18, "Source loaded; starting calculations", domain=req.domain)

        # 2. Run full report generation pipeline
        from app.home.contention import foreground_tracker
        with foreground_tracker.track_report():
            resolved_filters = _filters(req, canonical)
            report_result = generate_report(
                source_df=canonical,
                raw_df=raw,
                domain=req.domain,
                filters=resolved_filters,
                business_name=req.business_name,
                max_regeneration_attempts=req.max_regeneration_attempts,
                formats=tuple(req.formats),
                report_type=effective_report_type,
                source_name=req.file_path,
                progress_callback=lambda pct, stage: _set_progress(req.generation_id, pct, stage, domain=req.domain),
                report_focus=req.report_focus or "auto",
                range_preset=req.range_preset,
                custom_instructions=req.custom_instructions,
            )

        # 3. Wrap with metadata envelope
        # This response only needs report metadata. Running a second validation
        # scan over every cell is unnecessary for an 89 MB workbook.
        body = _envelope(req, canonical, mapping, include_validation=False)

        # 4. Attach report output
        body["report"] = report_result.to_dict()

        # 5. Expose download URLs for generated formats
        # 5. Expose download URLs for generated formats
        if report_result.html_path:
            html_fn = Path(report_result.html_path).name
            body["download_url_html"] = f"/api/report/download/{html_fn}"
            body["download_url"] = f"/api/report/download/{html_fn}"  # backward compatibility

        if report_result.pdf_path:
            pdf_fn = Path(report_result.pdf_path).name
            body["download_url_pdf"] = f"/api/report/download/{pdf_fn}"

        # 6. Save companion metadata file for disk history
        try:
            import json
            meta_path = None
            if report_result.html_path:
                meta_path = Path(report_result.html_path).with_suffix(".meta.json")
            elif report_result.pdf_path:
                meta_path = Path(report_result.pdf_path).with_suffix(".meta.json")

            if meta_path:
                raw_fp = str(req.file_path or "")
                if raw_fp.startswith("shopify://"):
                    source_name = f"Shopify ({raw_fp[10:].replace('/', ' - ')})"
                elif raw_fp.startswith("db://"):
                    source_name = f"{raw_fp[5:]} (Database)"
                elif raw_fp.startswith("ecom://"):
                    source_name = f"E-Commerce ({raw_fp[7:]})"
                elif raw_fp:
                    source_name = Path(raw_fp).name
                else:
                    source_name = "dataset"
                meta_payload = {
                    "source_file": source_name,
                    "source_path": raw_fp or report_result.source_path,
                    "source_revision": report_result.source_revision,
                    "business_name": req.business_name or "Analytics Report",
                    "domain": req.domain or "pharmacy",
                    "report_type": effective_report_type,
                    "report_focus": report_result.report_focus,
                    "generation_mode": report_result.generation_mode,
                    "model_used": report_result.model_used,
                    "provider_used": report_result.provider_used,
                    "executive_headline": report_result.executive_headline,
                    "sections_included": list(report_result.sections_included or []),
                    "period": report_result.period,
                    "filters": report_result.filters or {},
                    "range_preset": req.range_preset or report_result.range_preset or "all",
                    "anomalies": report_result.anomalies or [],
                    "anomaly_scan": report_result.anomaly_scan,
                    "verification_passed": report_result.verification_passed,
                    "verified_count": getattr(report_result.verification, "verified_count", 0),
                    "source_data_complete": getattr(report_result, "source_data_complete", True),
                    "warnings": list(getattr(report_result, "warnings", []) or []),
                }
                snapshot_keys = (
                    ("ecommerce_net_sales", "total_orders", "refund_rate_pct_ecom", "gmv")
                    if req.domain == "ecommerce"
                    else (
                        ("total_income", "total_expenses", "operating_balance", "ebitda", "net_savings", "savings_rate")
                        if req.domain in ("finance", "home_finance")
                        else ("total_revenue", "transaction_count", "gross_margin_pct", "near_expiry_item_count", "near_expiry_total")
                    )
                )
                meta_payload["kpi_snapshot"] = {
                    key: {field: result.get(field) for field in ("value", "unit", "status")}
                    for key, result in (report_result.kpi_snapshot or {}).items()
                    if key in snapshot_keys
                }
                if getattr(report_result, "charts", None):
                    first_chart = next(iter(report_result.charts.values()), None)
                    if first_chart:
                        meta_payload["chart_dir"] = str(Path(first_chart).parent)
                meta_path.write_text(json.dumps(_sanitize_json(meta_payload), indent=2), encoding="utf-8")
        except Exception:
            pass

        for key in ("download_url", "download_url_html", "download_url_pdf"):
            if body.get(key):
                separator = "&" if "?" in body[key] else "?"
                body[key] = f"{body[key]}{separator}domain={req.domain}"
        result = _sanitize_json(body)
        _set_progress(req.generation_id, 100, "Report ready", "complete", domain=req.domain)
        return result

    except HTTPException as exc:
        _set_progress(req.generation_id, 100, f"Report failed: {exc.detail}", "error", domain=req.domain)
        raise
    except Exception as exc:
        _set_progress(req.generation_id, 100, f"Report failed: {exc}", "error", domain=req.domain)
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/progress/{generation_id}")
def report_progress(generation_id: str, domain: Optional[str] = None):
    """Return the latest server-reported stage for an active report request."""
    with _progress_lock:
        state = _generation_progress.get((domain or get_default_domain(), generation_id))
    if state is None:
        raise HTTPException(status_code=404, detail="Report generation progress not found.")
    return state


@router.get("/list")
def list_reports(domain: Optional[str] = None):
    """List all available generated reports on disk, grouped by report session."""
    reports_dir = Path(settings.reports_dir).resolve()
    if not reports_dir.exists():
        return {"reports": []}

    import json
    from datetime import datetime
    from typing import Dict, Any

    domain = domain or get_default_domain()
    grouped: Dict[str, Dict[str, Any]] = {}
    for f in sorted(reports_dir.glob("report_*"), key=lambda p: p.stat().st_mtime, reverse=True):
        if not f.is_file():
            continue
        ext = f.suffix.lower()
        if ext not in [".html", ".pdf"]:
            continue

        stem = f.stem
        if stem not in grouped:
            mtime = f.stat().st_mtime
            try:
                ts_str = datetime.fromtimestamp(mtime).strftime("%b %d, %Y %I:%M %p")
            except Exception:
                ts_str = stem

            meta_file = reports_dir / f"{stem}.meta.json"
            meta_data: Dict[str, Any] = {}
            if meta_file.is_file():
                try:
                    meta_data = json.loads(meta_file.read_text(encoding="utf-8"))
                except Exception:
                    meta_data = {}

            report_domain = meta_data.get("domain") or (
                report_domain_from_name(stem) if not meta_file.is_file() else None
            )
            if not isinstance(report_domain, str) or report_domain.lower() != domain.strip().lower():
                continue

            grouped[stem] = {
                "id": stem,
                "stem": stem,
                "created_at": mtime,
                "created_formatted": ts_str,
                "filename_base": stem,
                "business_name": meta_data.get("business_name") or "Analytics Report",
                "source_file": meta_data.get("source_file") or "Uploaded Dataset",
                "source_path": meta_data.get("source_path"),
                "source_revision": meta_data.get("source_revision"),
                "domain": report_domain,
                "report_type": meta_data.get("report_type") or "standard",
                "report_focus": meta_data.get("report_focus") or "auto",
                "generation_mode": meta_data.get("generation_mode") or "offline_standard",
                "model_used": meta_data.get("model_used"),
                "provider_used": meta_data.get("provider_used"),
                "executive_headline": meta_data.get("executive_headline"),
                "sections_included": meta_data.get("sections_included") or [],
                "period": meta_data.get("period"),
                "filters": meta_data.get("filters") or {},
                "anomaly_count": len(meta_data.get("anomalies") or []) if isinstance(meta_data.get("anomalies"), list) else None,
                "verification_passed": bool(meta_data.get("verification_passed", False)),
                "verified_count": int(meta_data.get("verified_count", 0) or 0),
                "download_url_html": None,
                "download_url_pdf": None,
                "has_html": False,
                "has_pdf": False,
                "formats": [],
            }

        if ext == ".html":
            grouped[stem]["download_url_html"] = f"/api/report/download/{f.name}?domain={domain}"
            grouped[stem]["has_html"] = True
            grouped[stem]["html_size"] = f"{f.stat().st_size / 1024:.1f} KB"
            grouped[stem]["formats"].append("HTML")
        elif ext == ".pdf":
            grouped[stem]["download_url_pdf"] = f"/api/report/download/{f.name}?domain={domain}"
            grouped[stem]["has_pdf"] = True
            grouped[stem]["pdf_size"] = f"{f.stat().st_size / 1024:.1f} KB"
            grouped[stem]["formats"].append("PDF")

    reports_list = sorted(grouped.values(), key=lambda r: r["created_at"], reverse=True)
    return {"reports": reports_list}


@router.get("/{report_id}/meta")
def get_report_meta(report_id: str, domain: Optional[str] = None):
    """
    Return saved report metadata (domain, source, revision, filters, period, and anomalies),
    gracefully degrading for older reports whose metadata lacks anomaly scan fields.
    """
    if "/" in report_id or "\\" in report_id or ".." in report_id:
        raise HTTPException(status_code=400, detail="Invalid report identifier.")

    import json
    from app.anomaly.service import get_live_source_revision

    reports_dir = Path(settings.reports_dir).resolve()
    stem = Path(report_id).stem
    require_report_domain(reports_dir, stem, domain)

    html_exists = (reports_dir / f"{stem}.html").is_file()
    pdf_exists = (reports_dir / f"{stem}.pdf").is_file()
    meta_file = reports_dir / f"{stem}.meta.json"
    if not meta_file.is_file() and not html_exists and not pdf_exists:
        raise HTTPException(status_code=404, detail="Report not found.")

    meta_data = {}
    legacy_metadata = not meta_file.is_file()
    if meta_file.is_file():
        try:
            meta_data = json.loads(meta_file.read_text(encoding="utf-8"))
        except Exception:
            legacy_metadata = True
            meta_data = {}

    eff_domain = (meta_data.get("domain") or domain or get_default_domain()).strip().lower()
    src_path = meta_data.get("source_path") or meta_data.get("source_file")
    src_rev = meta_data.get("source_revision")
    current_rev = ""
    source_stale = False
    if src_path and isinstance(src_path, str):
        try:
            current_rev = get_live_source_revision(src_path, eff_domain)
        except Exception:
            current_rev = ""
        if src_rev and current_rev and src_rev != current_rev:
            source_stale = True

    anomalies = meta_data.get("anomalies") if isinstance(meta_data.get("anomalies"), list) else []
    if "anomalies" not in meta_data and "anomaly_scan" not in meta_data:
        legacy_metadata = True

    return _sanitize_json({
        "id": stem,
        "stem": stem,
        "domain": eff_domain,
        "business_name": meta_data.get("business_name") or "Analytics Report",
        **({"kpi_snapshot": meta_data.get("kpi_snapshot") or {}} if eff_domain == "ecommerce" else {}),
        "report_type": meta_data.get("report_type") or "standard",
        "report_focus": meta_data.get("report_focus") or "auto",
        "generation_mode": meta_data.get("generation_mode") or "offline_standard",
        "model_used": meta_data.get("model_used"),
        "provider_used": meta_data.get("provider_used"),
        "executive_headline": meta_data.get("executive_headline"),
        "sections_included": meta_data.get("sections_included") or [],
        "source_file": meta_data.get("source_file") or "Uploaded Dataset",
        "source_path": meta_data.get("source_path"),
        "source_revision": src_rev,
        "current_source_revision": current_rev or None,
        "source_stale": source_stale,
        "period": meta_data.get("period"),
        "filters": meta_data.get("filters") or {},
        "range_preset": meta_data.get("range_preset") or "all",
        "anomalies": anomalies,
        "anomaly_scan": meta_data.get("anomaly_scan"),
        "warnings": meta_data.get("warnings") or [],
        "legacy_metadata": legacy_metadata,
        "download_url_html": f"/api/report/download/{stem}.html?domain={eff_domain}" if html_exists else None,
        "download_url_pdf": f"/api/report/download/{stem}.pdf?domain={eff_domain}" if pdf_exists else None,
    })


def report_domain_from_name(stem: str) -> Optional[str]:
    return next((domain for domain in ("pharmacy", "ecommerce", "home_finance", "finance")
                 if stem.startswith(f"report_{domain}_")), None)


def require_report_domain(directory: Path, stem: str, domain: Optional[str]):
    import json

    metadata = directory / f"{stem}.meta.json"
    try:
        owner = (json.loads(metadata.read_text(encoding="utf-8")).get("domain")
                 if metadata.is_file() else report_domain_from_name(stem))
    except (OSError, ValueError, AttributeError):
        raise HTTPException(404, "Report not found in the selected domain.")
    if owner != (domain or get_default_domain()):
        raise HTTPException(404, "Report not found in the selected domain.")


@router.delete("/{filename}")
def delete_report(filename: str, domain: Optional[str] = None):
    """Delete a report file (and its companion format sibling) safely."""
    if "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(status_code=400, detail="Invalid filename format.")

    reports_dir = Path(settings.reports_dir).resolve()
    if Path(filename).suffix.lower() not in ("", ".html", ".pdf"):
        raise HTTPException(404, "Report not found in the selected domain.")
    stem = Path(filename).stem
    require_report_domain(reports_dir, stem, domain)
    deleted = []

    # Delete both siblings if present
    for ext in [".html", ".pdf"]:
        p = reports_dir / f"{stem}{ext}"
        if p.is_file():
            p.unlink()
            deleted.append(p.name)

    # Also check exact filename if not already deleted
    direct = reports_dir / filename
    if direct.is_file() and direct.name not in deleted:
        direct.unlink()
        deleted.append(direct.name)

    # Delete companion metadata and report-scoped chart directory if present
    meta_file = reports_dir / f"{stem}.meta.json"
    if meta_file.is_file():
        try:
            meta_obj = json.loads(meta_file.read_text(encoding="utf-8"))
            cdir_str = meta_obj.get("chart_dir")
            if cdir_str:
                cdir = Path(cdir_str).resolve()
                charts_root = (reports_dir / "charts").resolve()
                if cdir.is_dir() and charts_root in cdir.parents:
                    import shutil
                    shutil.rmtree(cdir, ignore_errors=True)
        except Exception:
            pass
        try:
            meta_file.unlink()
            deleted.append(meta_file.name)
        except Exception:
            pass

    if not deleted:
        raise HTTPException(status_code=404, detail="Report file not found on disk.")

    return {"status": "ok", "deleted_files": deleted}


@router.get("/download/{filename}")
def download_report(filename: str, download: bool = False, domain: Optional[str] = None):
    """Serve a previously generated HTML or PDF report safely."""
    if "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(status_code=400, detail="Invalid filename format.")

    reports_dir = Path(settings.reports_dir).resolve()
    if Path(filename).suffix.lower() not in (".html", ".pdf"):
        raise HTTPException(404, "Report not found in the selected domain.")
    file_path = (reports_dir / filename).resolve()
    require_report_domain(reports_dir, file_path.stem, domain)

    if file_path.parent != reports_dir:
        raise HTTPException(status_code=400, detail="Path traversal attempt blocked.")

    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="Report file not found on disk.")

    media_type = "application/pdf" if filename.lower().endswith(".pdf") else "text/html; charset=utf-8"
    disposition = "attachment" if download else "inline"

    headers = {
        "X-Content-Type-Options": "nosniff",
    }

    return FileResponse(
        path=file_path,
        media_type=media_type,
        filename=filename,
        content_disposition_type=disposition,
        headers=headers,
    )
