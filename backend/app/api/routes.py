"""Module 1.4 — API routes. Month 2."""
from app.ingestion.domain_scope import require_source_domain as require_source_owner
from fastapi import APIRouter, HTTPException, Query, UploadFile, File, Form
from pydantic import AliasChoices, BaseModel, Field
from typing import Optional, List, Dict, Any
import json
import os
import pandas as pd

from app.core.config import get_default_domain, set_default_domain
from app.connectors.base import detect_connector, source_exists
from app.ingestion.registry import file_registry
_INITIAL_FILE_REGISTRY = file_registry


def _owner_registry():
    from app.ingestion import registry as registry_mod
    return file_registry if file_registry is not _INITIAL_FILE_REGISTRY else registry_mod.file_registry
from app.schema.mapper import suggest_mapping, get_canonical_fields
from app.schema.normalize import apply_mapping, validate_mapping
from app.schema.source_domain import require_source_domain
from app.schema.validate import validate, clean
from app.schema.domain import get_domain_pack
from app.schema.profile import find_profile, save_profile, source_signature, source_identity, compatible_mapping, sql_signature, confirmed_mapping
from app.schema.source_contract import read_frame, save_contract, approved_mapping

router = APIRouter(prefix="/api/sources", tags=["sources"])

def _review_progress(**kwargs):
    existing=file_registry.get_file_by_path(kwargs['file_path'])
    if existing and existing.chunk_count>0:return
    file_registry.set_file_status(**kwargs)

@router.post("/upload")
async def upload_file(file: UploadFile = File(...), domain: Optional[str] = Form(None)):
    """Upload a source before preview and mapping."""
    from app.api.files import store_upload

    return await store_upload(file, domain)


class PreviewRequest(BaseModel):
    file_path: str
    n: int = 5
    sheet_name: Optional[str] = None
    table_or_query: Optional[str] = None
    domain: str = Field(default_factory=get_default_domain, description="Business domain context")
    source_options: Optional[Dict[str, Any]] = None

class MappingConfirmRequest(BaseModel):
    file_path: str
    mapping: Dict[str, str]
    domain: str = Field(default_factory=get_default_domain, description="Business domain context")
    sheet_name: Optional[str] = None
    table_or_query: Optional[str] = None
    keep_extras: bool = True
    save_profile: bool = True
    source_options: Optional[Dict[str, Any]] = None

class NormalizeRequest(BaseModel):
    file_path: str
    sheet_name: Optional[str] = None
    table_or_query: Optional[str] = None
    domain: str = Field(default_factory=get_default_domain, description="Business domain context")
    mapping: Optional[Dict[str, str]] = None
    source_options: Optional[Dict[str, Any]] = None

class ValidateRequest(BaseModel):
    file_path: str
    mapping: Optional[Dict[str, str]] = None
    domain: str = Field(default_factory=get_default_domain, description="Business domain context")
    table_kind: str = "auto"
    sheet_name: Optional[str] = None
    table_or_query: Optional[str] = None
    source_options: Optional[Dict[str, Any]] = None

class CleanRequest(BaseModel):
    file_path: str
    mapping: Optional[Dict[str, str]] = None
    domain: str = Field(default_factory=get_default_domain, description="Business domain context")
    sheet_name: Optional[str] = None
    table_or_query: Optional[str] = None
    options: Optional[Dict[str, Any]] = None
    source_options: Optional[Dict[str, Any]] = None


class AnalyticsReviewRequest(BaseModel):
    database_name: str
    domain: str = Field(default_factory=get_default_domain)
    tables: List[str]
    relations: Dict[str, Any] = Field(default_factory=dict)
    grains: Dict[str, str] = Field(default_factory=dict)
    policies: Dict[str, str] = Field(default_factory=dict)
    preview_token: Optional[str] = None
    meanings_confirmed: bool = False


def _review_engine(database_name, domain):
    from app.connectors.sql import SQLConnector
    from sqlalchemy import create_engine
    record=file_registry.get_db_connection(database_name)
    if record is None or record.domain != domain:
        raise HTTPException(404, 'Database not found in the selected domain.')
    connector=SQLConnector(record.connection_string,db_type=record.db_type)
    engine=connector._get_engine()
    if not hasattr(engine,'dialect'):
        engine.close()
        engine=create_engine('sqlite://',creator=connector._get_engine)
    return engine


@router.post('/analytics-review/schema')
def analytics_review_schema(req: AnalyticsReviewRequest):
    from sqlalchemy import inspect
    from app.schema.relational_review import GRAINS,FIELDS,INHERITABLE,schema_signature,profile_path
    engine=None
    try:
        engine=_review_engine(req.database_name, req.domain);inspector=inspect(engine)
        if not req.tables or not set(req.tables)<=set(inspector.get_table_names()):raise ValueError('Select existing database tables')
        signature=schema_signature(engine,req.database_name,req.tables);saved=profile_path(signature)
        import json
        return dict(grains=GRAINS,fields=FIELDS,inheritance=INHERITABLE,tables={t:[c['name'] for c in inspector.get_columns(t)] for t in req.tables},
                    saved_profile=json.loads(saved.read_text()) if saved.is_file() else None)
    except ValueError as exc:raise HTTPException(400,str(exc))
    finally:
        if engine is not None:engine.dispose()


@router.post('/analytics-review/preview')
def analytics_review_preview(req: AnalyticsReviewRequest):
    from app.schema.relational_review import review
    engine=None
    try:
        engine=_review_engine(req.database_name, req.domain)
        return review(engine,req.database_name,req.tables,req.relations,req.grains,req.policies)
    except ValueError as exc:raise HTTPException(400,str(exc))
    finally:
        if engine is not None:engine.dispose()


@router.post('/analytics-review/confirm')
def analytics_review_confirm(req: AnalyticsReviewRequest):
    from app.schema.relational_review import approve
    engine=None
    try:
        if not req.meanings_confirmed:raise ValueError('Confirm field meanings, record grains and relationship choices before approval')
        engine=_review_engine(req.database_name, req.domain)
        result=approve(engine,req.database_name,req.tables,req.relations,req.grains,req.policies,req.preview_token)
        from app.api.analytics import clear_analytics_cache
        clear_analytics_cache()
        return result
    except ValueError as exc:raise HTTPException(400,str(exc))
    finally:
        if engine is not None:engine.dispose()


@router.post("/preview")
def preview_source(req: PreviewRequest):
    require_source_owner(req.domain, path=req.file_path, file_id=getattr(req, "file_id", None), registry=_owner_registry())
    if not source_exists(req.file_path):
        raise HTTPException(status_code=404, detail="File not found")

    try:
        try:
            _review_progress(
                file_path=req.file_path,
                domain=req.domain,
                status="pending",
                progress=35.0,
                step_text="Preview & Schema Analysis"
            )
        except Exception:
            pass

        connector = detect_connector(req.file_path)

        kwargs = {}
        if req.sheet_name:
            kwargs['sheet_name'] = req.sheet_name
        if req.table_or_query:
            kwargs['table_or_query'] = req.table_or_query

        df = read_frame(
            connector,
            req.file_path,
            req.domain,
            sheet=req.sheet_name,
            query=req.table_or_query,
            preview=req.n,
            options=req.source_options,
        )
        require_source_domain(df, req.domain)
        raw_df_for_review = df.copy()
        df = df.astype(object).where(pd.notnull(df), None)

        columns = list(df.columns)
        sample_rows = df.to_dict(orient="records")
        selected_query = df.attrs.get("selected_query") or req.table_or_query

        sig = source_signature(columns, connector.__class__.__name__, req.domain, source_identity(req.file_path, df.attrs.get('selected_sheet'), selected_query))
        saved_profile = find_profile(sig)
        if saved_profile:
            try:
                saved_profile = dict(saved_profile)
                saved_profile['mapping'] = compatible_mapping(saved_profile['mapping'], columns)
                validate_mapping(df, saved_profile['mapping'], req.domain)
            except (ValueError, KeyError):
                saved_profile = None

        domain_pack = None
        try:
            domain_pack = get_domain_pack(req.domain)
        except ValueError:
            pass

        proposal = suggest_mapping(columns, sample_rows, domain_pack)

        total_rows = df.attrs.get("total_rows") or 0
        try:
            if not total_rows and hasattr(connector, "total_rows"):
                total_rows = connector.total_rows(**kwargs)
            elif not total_rows:
                total_rows = len(sample_rows)
        except Exception:
            total_rows = len(sample_rows)

        sheets: List[str] = []
        try:
            if hasattr(connector, "list_sheets"):
                sheets = connector.list_sheets() or []
            elif isinstance(df.attrs.get("sheets"), list):
                sheets = list(df.attrs["sheets"])
        except Exception:
            sheets = list(df.attrs.get("sheets") or []) if isinstance(df.attrs.get("sheets"), list) else []

        analytics_review = None
        if req.domain == "ecommerce" and not selected_query:
            try:
                from app.schema.file_analytics_review import review_frame
                candidate_map = (
                    saved_profile["mapping"]
                    if saved_profile and saved_profile.get("mapping")
                    else {s.source_column: s.canonical_field for s in proposal.suggestions if s.canonical_field}
                )
                analytics_review = review_frame(raw_df_for_review, candidate_map, req.file_path, domain=req.domain)
            except Exception:
                analytics_review = None

        return {
            "connector_description": connector.describe(),
            "connector_warnings": df.attrs.get("connector_warnings", []),
            "columns": columns,
            "data": sample_rows,
            "total_rows": total_rows,
            "signature": sig,
            "saved_profile": saved_profile,
            "canonical_fields": list(dict.fromkeys(get_canonical_fields(domain_pack))),
            "mapping_proposal": proposal.model_dump(),
            "source_options": df.attrs.get('source_options', {}),
            "selected_sheet": df.attrs.get('selected_sheet'),
            "sheets": sheets,
            "selected_query": selected_query,
            "csv_detected": df.attrs.get("csv_detected"),
            "snapshot_manifest": df.attrs.get("snapshot_manifest"),
            "shopify_meta": df.attrs.get("shopify_meta"),
            "analytics_review": analytics_review,
        }
    except Exception as e:
        from app.connectors.shopify import _scrub_secrets
        tok = getattr(connector, "access_token", None) if "connector" in locals() else None
        raise HTTPException(status_code=400, detail=_scrub_secrets(str(e), tok))

@router.post("/mapping/confirm")
def confirm_mapping(req: MappingConfirmRequest):
    """Confirm a mapping, save profile, and return canonical preview."""
    require_source_owner(req.domain, path=req.file_path, file_id=getattr(req, "file_id", None), registry=_owner_registry())
    if not source_exists(req.file_path):
        raise HTTPException(status_code=404, detail="File not found")

    try:
        try:
            _review_progress(
                file_path=req.file_path,
                domain=req.domain,
                status="pending",
                progress=55.0,
                step_text="Headers Mapped"
            )
        except Exception:
            pass

        connector = detect_connector(req.file_path)
        kwargs = {}
        if req.sheet_name:
            kwargs['sheet_name'] = req.sheet_name
        if req.table_or_query:
            kwargs['table_or_query'] = req.table_or_query

        df = read_frame(connector, req.file_path, req.domain, sheet=req.sheet_name, query=req.table_or_query, options=req.source_options)

        require_source_domain(df, req.domain)
        validate_mapping(df, req.mapping, req.domain)
        canonical_df = apply_mapping(df, req.mapping, req.domain, req.keep_extras)
        from app.schema.file_analytics_review import review_frame
        selected_query = df.attrs.get('selected_query') or req.table_or_query
        analytics_review = review_frame(df, req.mapping, req.file_path, domain=req.domain) if not selected_query else None
        if req.save_profile:
            sig = source_signature(list(df.columns), connector.__class__.__name__, req.domain, source_identity(req.file_path, df.attrs.get('selected_sheet'), selected_query))
            source_label = source_identity(req.file_path).split('::')[0]
            label = f"{connector.__class__.__name__} - {source_label}"
            save_profile(sig, req.mapping, label)
            save_contract(
                req.file_path,
                req.domain,
                df.attrs.get('selected_sheet'),
                sig,
                df.attrs.get('source_options', {}),
                analytics_review,
                query=selected_query,
            )
            from app.api.analytics import clear_analytics_cache
            from app.home.revisions import home_revision_tracker
            clear_analytics_cache()
            home_revision_tracker.advance_source(req.file_path, domain=req.domain)

        canonical_df = canonical_df.astype(object).where(pd.notnull(canonical_df), None)

        return {
            "analytics_review": analytics_review,
            "mapped_columns": list(canonical_df.columns),
            "data_preview": canonical_df.head(10).to_dict(orient="records"),
            "selected_sheet": df.attrs.get('selected_sheet'),
            "selected_query": selected_query,
        }
    except Exception as e:
        from app.connectors.shopify import _scrub_secrets
        tok = getattr(connector, "access_token", None) if "connector" in locals() else None
        raise HTTPException(status_code=400, detail=_scrub_secrets(str(e), tok))


@router.post('/mapping/analytics-preview')
def file_analytics_preview(req: MappingConfirmRequest):
    require_source_owner(req.domain, path=req.file_path, file_id=getattr(req, "file_id", None), registry=_owner_registry())
    from app.schema.file_analytics_review import review_frame
    if req.table_or_query:
        raise HTTPException(400, 'Use database analytics review for relational sources')
    if not source_exists(req.file_path):
        raise HTTPException(404, 'File not found')
    try:
        frame = read_frame(detect_connector(req.file_path), req.file_path, req.domain, sheet=req.sheet_name, options=req.source_options)
        require_source_domain(frame, req.domain)
        validate_mapping(frame, req.mapping, req.domain)
        return review_frame(frame, req.mapping, req.file_path, domain=req.domain)
    except ValueError as exc:
        raise HTTPException(400, str(exc))

@router.post("/sheets")
def list_sheets(file_path: str = Query(...), domain: Optional[str] = None):
    require_source_owner(domain, path=file_path, registry=_owner_registry())
    if not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail="File not found")

    try:
        connector = detect_connector(file_path)
        if not connector.capabilities().get("multi_sheet"):
            return {"sheets": []}

        return {"sheets": connector.list_sheets()}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/normalize")
def normalize_source(req: NormalizeRequest):
    """Legacy normalize endpoint."""
    require_source_owner(req.domain, path=req.file_path, file_id=getattr(req, "file_id", None), registry=_owner_registry())
    if not source_exists(req.file_path):
        raise HTTPException(status_code=404, detail="File not found")

    try:
        try:
            _review_progress(
                file_path=req.file_path,
                domain=req.domain,
                status="pending",
                progress=70.0,
                step_text="Data Normalized"
            )
        except Exception:
            pass

        connector = detect_connector(req.file_path)
        kwargs = {}
        if req.sheet_name:
            kwargs['sheet_name'] = req.sheet_name
        if req.table_or_query:
            kwargs['table_or_query'] = req.table_or_query

        df = read_frame(connector, req.file_path, req.domain, sheet=req.sheet_name, query=req.table_or_query, options=req.source_options)
        require_source_domain(df, req.domain)

        if df.empty:
            return {"columns": [], "data": [], "problems": []}

        mapping = req.mapping
        if mapping is None:
            mapping = approved_mapping(req.file_path, req.domain, connector, df)
            if mapping is None:
                raise ValueError('Review and confirm this source mapping before normalizing data.')

        norm_df = apply_mapping(df, mapping, domain=req.domain, keep_extras=False)
        report = validate(norm_df, domain=req.domain)

        norm_df = norm_df.astype(object).where(pd.notnull(norm_df), None)

        return {
            "connector_warnings": df.attrs.get("connector_warnings", []),
            "mapped_columns": list(norm_df.columns),
            "mapping_used": mapping,
            "data_preview": norm_df.head(10).to_dict(orient="records"),
            "problems": [p.to_dict() for p in report.problems],
            "validation_report": report.to_dict()
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/validate")
def validate_source(req: ValidateRequest):
    """Run mapping + validation on a connected source file and return the ValidationReport."""
    require_source_owner(req.domain, path=req.file_path, file_id=getattr(req, "file_id", None), registry=_owner_registry())
    if not source_exists(req.file_path):
        raise HTTPException(status_code=404, detail="File not found")

    existing = file_registry.get_file_by_path(req.file_path)
    prior_status = "active" if (existing and existing.chunk_count > 0) else "not_ingested"

    try:
        if prior_status != "active":
            try:
                file_registry.set_file_status(
                    file_path=req.file_path,
                    domain=req.domain,
                    status="pending",
                    progress=85.0,
                    step_text="Validating Data Quality"
                )
            except Exception:
                pass

        connector = detect_connector(req.file_path)
        kwargs = {}
        if req.sheet_name:
            kwargs["sheet_name"] = req.sheet_name
        if req.table_or_query:
            kwargs["table_or_query"] = req.table_or_query

        df = read_frame(connector, req.file_path, req.domain, sheet=req.sheet_name, query=req.table_or_query, options=req.source_options)
        require_source_domain(df, req.domain)
        if df.empty:
            from app.schema.validate import ValidationReport
            return ValidationReport(
                total_rows=0, error_rows=0, warning_rows=0, null_counts={}, verdict="not_usable", problems=[]
            ).to_dict()

        mapping = req.mapping
        if mapping is None:
            mapping = approved_mapping(req.file_path, req.domain, connector, df)
            if mapping is None:
                raise ValueError('Review and confirm this source mapping before validating data.')

        canonical_df = apply_mapping(df, mapping, domain=req.domain, keep_extras=True)
        report = validate(canonical_df, domain=req.domain, table_kind=req.table_kind)
        result = report.to_dict()
        result["connector_warnings"] = df.attrs.get("connector_warnings", [])
        return result
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        try:
            file_registry.set_file_status(
                file_path=req.file_path,
                domain=req.domain,
                status=prior_status,
                progress=100.0 if prior_status == "active" else 0.0,
                step_text="Completed" if prior_status == "active" else ""
            )
        except Exception:
            pass

@router.post("/clean")
def clean_source(req: CleanRequest):
    """Run opt-in cleaning pass on a connected source file."""
    require_source_owner(req.domain, path=req.file_path, file_id=getattr(req, "file_id", None), registry=_owner_registry())
    if not source_exists(req.file_path):
        raise HTTPException(status_code=404, detail="File not found")

    try:
        connector = detect_connector(req.file_path)
        df = read_frame(connector, req.file_path, req.domain, sheet=req.sheet_name, query=req.table_or_query, options=req.source_options)
        require_source_domain(df, req.domain)

        mapping = req.mapping
        if mapping is None:
            mapping = approved_mapping(req.file_path, req.domain, connector, df)
            if mapping is None:
                raise ValueError('Review and confirm this source mapping before cleaning data.')

        canonical_df = apply_mapping(df, mapping, domain=req.domain, keep_extras=True)
        cleaned_df, summary = clean(canonical_df, options=req.options)

        cleaned_df = cleaned_df.astype(object).where(pd.notnull(cleaned_df), None)

        return {
            "connector_warnings": df.attrs.get("connector_warnings", []),
            "cleaned_preview": cleaned_df.head(10).to_dict(orient="records"),
            "cleaning_summary": summary.to_dict()
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

class SQLConnectRequest(BaseModel):
    connection_string: str
    db_type: str = "sqlite"
    table_or_query: str
    n: int = 5
    watermark_column: Optional[str] = None
    watermark_value: Optional[Any] = None
    domain: str = Field(default_factory=get_default_domain, description="Business domain context")

class WatcherConfigRequest(BaseModel):
    watch_dir: str
    file_pattern: str = "*.*"
    domain: str = Field(default_factory=get_default_domain, description="Business domain context")

class SetActiveDomainRequest(BaseModel):
    domain: str

@router.get("/domains")
def list_available_domains():
    from app.schema.domain import registry
    return {
        "default_domain": get_default_domain(),
        "active_domain": get_default_domain(),
        "domains": registry.available_domains(),
        "domain_details": registry.get_domain_details(),
    }


@router.get('/schema')
def source_schema(domain: str = Query(default_factory=get_default_domain)):
    try:
        return {'canonical_fields': list(dict.fromkeys(get_canonical_fields(get_domain_pack(domain))))}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

@router.get("/domains/active")
def get_active_domain():
    from app.schema.domain import registry
    return {
        "active_domain": get_default_domain(),
        "available_domains": registry.available_domains(),
    }

@router.post("/domains/active")
def switch_active_domain(req: SetActiveDomainRequest):
    from app.schema.domain import registry
    if req.domain not in registry.available_domains():
        raise HTTPException(
            status_code=400,
            detail=f"Unknown domain '{req.domain}'. Available domains: {registry.available_domains()}"
        )
    set_default_domain(req.domain)
    return {
        "status": "success",
        "active_domain": get_default_domain(),
    }

class SQLDiscoverRequest(BaseModel):
    connection_string: str
    db_type: str = "sqlite"
    domain: str = Field(default_factory=get_default_domain, description="Business domain context")
    sample_n: int = 5

class TallyTestRequest(BaseModel):
    url: Optional[str] = None
    source_path: Optional[str] = None
    table_or_query: Optional[str] = None
    timeout: int = 5
    source_options: Optional[Dict[str, Any]] = None

class ShopifyTestRequest(BaseModel):
    shop_name: str
    access_token: Optional[str] = None
    resource: str = "orders"
    api_version: str = "2026-07"
    record_grain: Optional[str] = None
    review_type: str = Field("product_review", validation_alias=AliasChoices("review_type", "review_metaobject_type"))
    review_mapping: Optional[Dict[str, str]] = None

class ShopifyDisconnectRequest(BaseModel):
    file_path: Optional[str] = None
    connection_id: Optional[str] = None
    shop_name: Optional[str] = None


@router.post("/shopify/connect")
def connect_shopify_source(req: ShopifyTestRequest):
    """Store the token encrypted locally; return a reusable source URI without secrets."""
    from urllib.parse import urlencode
    from app.connectors.shopify import ShopifyConnector
    from app.connectors.credentials import save_shopify_token
    try:
        connector = ShopifyConnector(
            req.shop_name,
            req.access_token,
            req.api_version,
            resource=req.resource,
            review_type=req.review_type,
            review_field_mapping=req.review_mapping,
        )
        identity = save_shopify_token(connector.shop_name, connector.access_token)
        params = {
            "connection_id": identity,
            "resource": req.resource,
            "api_version": req.api_version,
            "review_type": req.review_type,
        }
        if req.review_mapping:
            params["review_mapping"] = json.dumps(req.review_mapping, sort_keys=True)
        query = urlencode(params)
        return {"file_path": f"shopify://{connector.shop_name}?{query}"}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/shopify/disconnect")
def disconnect_shopify_source(req: ShopifyDisconnectRequest):
    """Remove stored Shopify credentials from the encrypted vault while keeping local published snapshots usable."""
    from urllib.parse import urlparse, parse_qs
    from app.connectors.credentials import delete_shopify_token
    from app.connectors.shopify import get_shopify_snapshot_manifest
    try:
        conn_id = req.connection_id
        shop = req.shop_name
        if req.file_path and req.file_path.startswith("shopify://"):
            parsed = urlparse(req.file_path)
            shop = shop or parsed.netloc or parsed.path.lstrip("/")
            qs = parse_qs(parsed.query)
            conn_id = conn_id or (qs.get("connection_id", [None])[0])
        if not conn_id and not shop:
            raise ValueError("Provide file_path, connection_id, or shop_name to disconnect.")
        removed = delete_shopify_token(identity=conn_id, shop=shop)
        manifest = get_shopify_snapshot_manifest(shop) if shop else None
        return {
            "status": "disconnected",
            "credentials_removed": removed,
            "shop_name": shop,
            "snapshot_available": bool(manifest and manifest.get("resources")),
            "snapshot_revision": manifest.get("active_revision") if manifest else None,
            "message": "Shopify credentials removed. Local snapshots remain available for offline analysis.",
        }
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/shopify/status")
def get_shopify_source_status(file_path: str = Query(...)):
    """Return connection and local snapshot status for a Shopify source URI without exposing credentials."""
    from urllib.parse import urlparse, parse_qs
    from app.connectors.credentials import has_shopify_token
    from app.connectors.shopify import get_shopify_snapshot_manifest
    if not file_path.startswith("shopify://"):
        raise HTTPException(status_code=400, detail="Not a Shopify source URI")
    parsed = urlparse(file_path)
    shop = parsed.netloc or parsed.path.lstrip("/")
    qs = parse_qs(parsed.query)
    conn_id = qs.get("connection_id", [None])[0]
    resource = (qs.get("resource", ["orders"])[0] or "orders").lower()
    token_present = has_shopify_token(identity=conn_id, shop=shop)
    manifest = get_shopify_snapshot_manifest(shop)
    res_entry = (manifest.get("resources") or {}).get(resource) if manifest else None
    return {
        "shop_name": shop,
        "resource": resource,
        "token_connected": token_present,
        "snapshot_available": bool(res_entry),
        "snapshot_revision": res_entry.get("revision") if isinstance(res_entry, dict) else None,
        "published_at": res_entry.get("published_at") if isinstance(res_entry, dict) else None,
        "row_count": res_entry.get("row_count") if isinstance(res_entry, dict) else 0,
        "date_min": res_entry.get("date_min") if isinstance(res_entry, dict) else None,
        "date_max": res_entry.get("date_max") if isinstance(res_entry, dict) else None,
        "read_all_orders": res_entry.get("read_all_orders") if isinstance(res_entry, dict) else None,
        "warnings": res_entry.get("warnings", []) if isinstance(res_entry, dict) else [],
    }


@router.get("/tally/odbc-info")
def get_tally_odbc_info():
    """Return discovered ODBC drivers, DSNs, and supported read-only Tally collections."""
    from app.connectors.tally import discover_tally_odbc
    return discover_tally_odbc()


@router.post("/tally/test")
def test_tally_source(req: TallyTestRequest):
    try:
        from app.connectors.tally import TallyConnector
        target = (req.url or req.source_path or "").strip()
        if not target:
            raise ValueError("Provide a Tally HTTP/XML URL or a tally+odbc:// DSN URI.")
        connector = TallyConnector(target, timeout=req.timeout)
        kwargs: Dict[str, Any] = {"n": 5}
        if req.table_or_query:
            kwargs["table_or_query"] = req.table_or_query
        df = connector.preview(**kwargs)
        transport = "odbc" if connector.is_odbc else ("http" if connector.is_http else "xml")
        safe_df = df.astype(object).where(pd.notnull(df), None) if not df.empty else df
        return {
            "status": "success",
            "transport": transport,
            "message": f"Connected to Tally ({transport.upper()}) successfully",
            "total_preview_rows": len(df),
            "row_count": df.attrs.get("total_rows", len(df)),
            "selected_query": df.attrs.get("selected_query") or req.table_or_query,
            "connector_warnings": df.attrs.get("connector_warnings", []),
            "columns": list(df.columns) if not df.empty else [],
            "preview": safe_df.head(5).to_dict(orient="records") if not df.empty else [],
        }
    except Exception as e:
        category = getattr(e, "error_category", None)
        if not category:
            low = str(e).lower()
            if "read-only" in low or "select" in low:
                category = "rejected_query"
            elif "dsn" in low or "im002" in low:
                category = "unavailable_dsn"
            elif "driver" in low or "pyodbc" in low:
                category = "missing_driver"
            else:
                category = "connection_failed"
        raise HTTPException(
            status_code=400,
            detail=str(e),
            headers={"X-Tally-Error-Category": category},
        )

@router.post("/shopify/test")
def test_shopify_source(req: ShopifyTestRequest):
    token = (req.access_token or "").strip()
    try:
        from app.connectors.shopify import ShopifyConnector, _scrub_secrets
        if not token:
            from app.connectors.credentials import read_shopify_token_for_shop
            try:
                token = read_shopify_token_for_shop(req.shop_name) or ""
            except Exception:
                token = ""
        if not token:
            raise ValueError("Please enter a Shopify Admin API Access Token.")
        connector = ShopifyConnector(
            shop_name=req.shop_name,
            access_token=token,
            api_version=req.api_version,
            resource=req.resource,
            review_type=req.review_type,
            review_field_mapping=req.review_mapping,
        )
        df = connector.preview(resource=req.resource, n=5, record_grain=req.record_grain)
        return {
            "status": "success",
            "shop_domain": connector.shop_name,
            "api_version": connector.api_version,
            "message": "Connected to Shopify successfully",
            "total_preview_rows": len(df),
            "connector_warnings": df.attrs.get("connector_warnings", []),
            "columns": list(df.columns) if not df.empty else [],
            "store_currency": df.attrs.get("store_currency"),
            "store_timezone": df.attrs.get("store_timezone"),
            "read_all_orders": df.attrs.get("read_all_orders"),
            "shopify_meta": df.attrs.get("shopify_meta"),
        }
    except Exception as e:
        from app.connectors.shopify import _scrub_secrets
        raise HTTPException(status_code=400, detail=_scrub_secrets(str(e), token))

@router.post("/sql/discover")
def discover_sql_database(req: SQLDiscoverRequest):
    """Auto-discover all tables and schema mappings in a connected SQL database."""
    try:
        from app.connectors.sql import SQLConnector
        connector = SQLConnector(connection_string=req.connection_string, db_type=req.db_type)
        record = file_registry.get_db_connection(connector.extract_db_name())
        if record and record.domain != req.domain:
            raise HTTPException(404, "Database not found in the selected domain.")
        info = connector.inspect_database(sample_n=req.sample_n)

        domain_pack = None
        try:
            domain_pack = get_domain_pack(req.domain)
        except ValueError:
            pass

        for t in info.get("tables", []):
            if t.get("columns") and t.get("sample_rows"):
                try:
                    proposal = suggest_mapping(t["columns"], t["sample_rows"], domain_pack)
                    t["mapping_proposal"] = proposal.dict()
                    t['canonical_fields'] = list(dict.fromkeys(get_canonical_fields(domain_pack)))
                    sample = pd.DataFrame(t['sample_rows'])
                    signature = sql_signature(t['columns'], connector.__class__.__name__, req.domain, req.connection_string, t['table_name'])
                    mapping = confirmed_mapping(signature, sample, req.domain)
                    t['saved_profile'] = {'mapping': mapping} if mapping is not None else None
                except Exception:
                    t["mapping_proposal"] = {"suggestions": [], "confidence": 0.0}
            else:
                t["mapping_proposal"] = {"suggestions": [], "confidence": 0.0}

        return info
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/sql/preview")
def preview_sql_source(req: SQLConnectRequest):
    try:
        from app.connectors.sql import SQLConnector
        connector = SQLConnector(connection_string=req.connection_string, db_type=req.db_type)
        record = file_registry.get_db_connection(connector.extract_db_name())
        if record and record.domain != req.domain:
            raise HTTPException(404, "Database not found in the selected domain.")
        df = connector.preview(n=req.n, table_or_query=req.table_or_query)
        df = df.astype(object).where(pd.notnull(df), None)

        columns = list(df.columns)
        sample_rows = df.to_dict(orient="records")

        domain_pack = None
        try:
            domain_pack = get_domain_pack(req.domain)
        except ValueError:
            pass

        proposal = suggest_mapping(columns, sample_rows, domain_pack)

        return {
            "connector_description": connector.describe(),
            "connector_warnings": df.attrs.get("connector_warnings", []),
            "columns": columns,
            "data": sample_rows,
            "mapping_proposal": proposal.dict(),
            "canonical_fields": list(dict.fromkeys(get_canonical_fields(domain_pack))),
            "saved_profile": ({'mapping': saved} if (saved := confirmed_mapping(sql_signature(columns, connector.__class__.__name__, req.domain, req.connection_string, req.table_or_query), df, req.domain)) is not None else None)
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/watcher/list")
def list_watcher_files(req: WatcherConfigRequest):
    try:
        from app.connectors.watcher import DirectoryWatcherConnector
        watcher = DirectoryWatcherConnector(watch_dir=req.watch_dir, file_pattern=req.file_pattern)
        pending = []
        for path in watcher.list_pending_files():
            try:
                require_source_owner(req.domain, path=path, registry=_owner_registry())
            except HTTPException:
                continue
            pending.append(path)
        detected_sql = watcher.detect_sql_database()
        if detected_sql and detected_sql.get("file_path"):
            try:
                require_source_owner(req.domain, path=detected_sql["file_path"], registry=_owner_registry())
            except HTTPException:
                detected_sql = None
        return {
            "watch_dir": req.watch_dir,
            "pending_files": [f.replace("\\", "/") for f in pending],
            "detected_sql_db": detected_sql
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.get("/sql/local-instances")
def detect_local_sql_instances():
    """Auto-detect running local MS SQL Server instances and databases."""
    try:
        from app.connectors.sql import get_best_odbc_driver, get_local_mssql_instances
        import pyodbc
        driver = get_best_odbc_driver()
        candidates = get_local_mssql_instances()
        detected = []
        seen = set()
        for inst in candidates:
            try:
                conn_str = f"DRIVER={{{driver}}};SERVER={inst};Trusted_Connection=yes;TrustServerCertificate=yes;Encrypt=optional;"
                conn = pyodbc.connect(conn_str, timeout=1)
                cur = conn.cursor()
                cur.execute("SELECT name FROM sys.databases WHERE database_id > 4 AND state_desc = 'ONLINE'")
                dbs = [r[0] for r in cur.fetchall()]
                conn.close()
                for db in dbs:
                    key = (inst.lower(), db.lower())
                    if key not in seen:
                        seen.add(key)
                        detected.append({
                            "database_name": db,
                            "server": inst,
                            "driver": driver,
                            "connection_string": f"{inst}/{db}"
                        })
            except Exception:
                continue
        return {"instances": detected}
    except Exception as e:
        return {"instances": [], "error": str(e)}
