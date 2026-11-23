"""API endpoints for DRAP (dra.gov.pk) regulatory cache status and incremental sync."""
from fastapi import APIRouter
from app.regulatory.drap_store import get_drap_status
from app.regulatory.drap_sync import (
    get_drap_sync_job_state,
    start_drap_sync_background,
    sync_drap_data,
)

router = APIRouter(prefix="/api/regulatory", tags=["regulatory"])


@router.get("/drap/status")
async def drap_status():
    """Return freshness timestamp, record counts, and background sync progress."""
    status = get_drap_status()
    status["sync_job"] = get_drap_sync_job_state()
    return status


@router.post("/drap/sync")
async def drap_sync(
    max_wp_pages: int = 25,
    max_price_pages: int = 1200,
    extract_pdfs: bool = True,
    background: bool = True,
):
    """Sync DRAP recalls (with PDF/OCR extraction), safety alerts, and full MRP catalog."""
    if background:
        return start_drap_sync_background(
            max_wp_pages=max_wp_pages,
            max_price_pages=max_price_pages,
            extract_pdfs=extract_pdfs,
        )
    res = sync_drap_data(
        max_wp_pages=max_wp_pages,
        max_price_pages=max_price_pages,
        extract_pdfs=extract_pdfs,
    )
    res["sync_job"] = get_drap_sync_job_state()
    return res
