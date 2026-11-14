"""
FastAPI Routes for Home / Executive Overview Pipeline v2.

Endpoints:
- GET /api/home/catalog: Lightweight source catalog for Home.
- GET /api/home/overview: Published overview read with conditional ETag & fast serving.
- POST /api/home/refresh: Bounded refresh request.
- GET /api/home/status: Active job and build status check.
"""

from typing import Optional, Dict, Any
from fastapi import APIRouter, HTTPException, Query, Header, Response, status
from pydantic import BaseModel, Field

from app.core.config import get_default_domain
from app.home.config import is_home_redesign_enabled
from app.home.service import home_service

router = APIRouter(prefix="/api/home", tags=["home"])

class HomeRefreshRequest(BaseModel):
    source_path: str = Field(..., description="Target source path, db:// or shopify:// URI")
    domain: str = Field(default_factory=get_default_domain, description="Active business domain")
    range_preset: str = Field("28d", description="'7d', '28d', '6m', or 'all'")
    granularity: str = Field("daily", description="'daily' or 'monthly'")
    force: bool = Field(False, description="Force advance revision and rebuild")


@router.get("/catalog")
def get_catalog(domain: Optional[str] = Query(None, description="Business domain")):
    if not is_home_redesign_enabled():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Home redesign path is currently disabled. Use legacy analytics endpoints."
        )
    eff_domain = domain or get_default_domain()
    return home_service.get_catalog(eff_domain)


@router.get("/overview")
def get_overview(
    source_path: str = Query(..., description="Source path or URI"),
    domain: Optional[str] = Query(None, description="Active business domain"),
    range_preset: str = Query("28d", description="'7d', '28d', '6m', or 'all'"),
    granularity: str = Query("daily", description="'daily' or 'monthly'"),
    revision: Optional[str] = Query(None, description="Client-cached revision for conditional read"),
    if_none_match: Optional[str] = Header(None, description="ETag matching"),
    response: Response = None
):
    if not is_home_redesign_enabled():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Home redesign path is currently disabled. Use legacy analytics endpoints."
        )
    eff_domain = domain or get_default_domain()
    client_rev = revision or (if_none_match.strip('"') if if_none_match else None)

    try:
        data = home_service.get_overview(
            source_path=source_path,
            domain=eff_domain,
            range_preset=range_preset,
            granularity=granularity,
            client_revision=client_rev
        )

        # Handle conditional read (unchanged)
        if data.get("status") == "unchanged":
            if response:
                response.status_code = status.HTTP_304_NOT_MODIFIED
            return {"status": "unchanged", "revision": data.get("revision")}

        if response:
            rev = data.get("revision")
            if rev:
                response.headers["ETag"] = f'"{rev}_{range_preset}_{granularity}"'
            if data.get("status") == "preparing":
                retry_after = str(data.get("retry_after", 2))
                response.headers["Retry-After"] = retry_after
                response.status_code = status.HTTP_202_ACCEPTED

        return data

    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/refresh")
def refresh_overview(req: HomeRefreshRequest, response: Response = None):
    try:
        data = home_service.refresh(
            source_path=req.source_path,
            domain=req.domain,
            range_preset=req.range_preset,
            granularity=req.granularity,
            force=req.force
        )
        if response and data.get("retry_after"):
            response.headers["Retry-After"] = str(data.get("retry_after", 2))
            response.status_code = status.HTTP_202_ACCEPTED
        return data
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/status")
def get_build_status(
    source_path: str = Query(..., description="Target source path"),
    domain: Optional[str] = Query(None, description="Active business domain"),
    job_id: Optional[str] = Query(None, description="Active job ID")
):
    eff_domain = domain or get_default_domain()
    try:
        return home_service.get_status(source_path=source_path, domain=eff_domain, job_id=job_id)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))

