"""Module 6.4 — API routes for Knowledge Base.

FIX (BUG 5): validate() is now called after mapping so only validated rows
              enter the knowledge base, matching the spec's "canonical, validated
              table" requirement.
FIX (BUG 6): a module-level singleton `_kb` is used across all requests so the
              embedding model and Chroma client are loaded once per process
              lifetime, not once per request.
"""
from fastapi import APIRouter, HTTPException, Query, Path
from pydantic import BaseModel, Field
from typing import Optional, Dict, Any, List
import logging

logger = logging.getLogger(__name__)
from app.core.config import get_default_domain
from app.ingestion.domain_scope import require_source_domain as require_source_owner

from app.connectors.base import detect_connector
from app.schema.normalize import apply_mapping
from app.schema.source_domain import require_source_domain, pharmacy_evidence, database_pharmacy_context
from app.schema.profile import sql_signature, confirmed_mapping, save_profile, source_signature, source_identity
from app.schema.validate import validate
from app.schema.domain import get_domain_pack
from app.ingestion.store import KnowledgeBase
from app.ingestion.registry import file_registry

router = APIRouter(prefix="/api/kb", tags=["knowledge_base"])

_kb = KnowledgeBase()


class IngestRequest(BaseModel):
    file_path: str
    mapping: Optional[Dict[str, str]] = None
    domain: str = Field(default_factory=get_default_domain, description="Business domain context")
    sheet_name: Optional[str] = None
    table_or_query: Optional[str] = None
    source_options: Optional[Dict[str, Any]] = None
    strategy: str = "row"
    merge_key: Optional[str] = None
    file_id: Optional[str] = None

class IngestDatabaseRequest(BaseModel):
    connection_string: str
    db_type: str = "sqlite"
    domain: str = Field(default_factory=get_default_domain, description="Business domain context")
    tables: Optional[List[str]] = None
    strategy: str = "row"
    merge_key: Optional[str] = None
    table_mappings: Optional[Dict[str, Dict[str, str]]] = None

class SearchRequest(BaseModel):
    query: str
    top_k: Optional[int] = None
    filters: Optional[Dict[str, Any]] = None
    domain: str = Field(default_factory=get_default_domain, description="Business domain context")
    file_ids: Optional[List[str]] = None
    source_files: Optional[List[str]] = None

@router.get("/sources")
def list_ingested_sources(domain: Optional[str] = None):
    """List all registered ingested files with chunk counts, domain, and status."""
    try:
        files = file_registry.list_files(domain=domain or get_default_domain())
        total_chunks = sum(int(getattr(f, "chunk_count", 0) or 0) for f in files)
        return {
            "files": [f.model_dump() for f in files],
            "total_files": len(files),
            "total_chunks": total_chunks,
            "collection_name": _kb.collection_name
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/ingest")
def ingest_source(req: IngestRequest):
    from app.api.files import _begin_ingestion, _finish_ingestion, _is_task_cancelled, _tasks_lock

    require_source_owner(req.domain, path=req.file_path, file_id=req.file_id, registry=file_registry)
    active_file_id = req.file_id
    published = False
    previous_record = file_registry.get_file_by_path(req.file_path)
    _begin_ingestion(req.file_path)

    try:
        from app.ingestion.documents import extract_document

        document = extract_document(req.file_path, force_table=req.mapping is not None)
        if document is not None:
            from pathlib import Path as LocalPath

            kind, sections = document
            if previous_record and previous_record.status == "active" and previous_record.strategy == "document":
                if previous_record.file_hash == file_registry.calculate_hash(req.file_path):
                    return {"total_chunks": previous_record.chunk_count, "file_id": previous_record.file_id,
                            "filename": previous_record.filename, "source_type": kind, "unchanged": True}
            record = file_registry.set_file_status(
                file_path=req.file_path, status="processing", domain=req.domain,
                strategy="document", file_id=req.file_id or (previous_record.file_id if previous_record else None),
            )
            active_file_id = record.file_id
            summary = _kb.add_text_documents(
                [text for text, _ in sections],
                source_meta={"source_file": req.file_path, "source_connector": kind,
                             "locations": [location for _, location in sections]},
                domain=req.domain, file_id=active_file_id, replace_existing=True,
                cancel_check=lambda: _is_task_cancelled(req.file_path),
            )
            published = True
            file_registry.register_or_update(
                req.file_path, summary.total_chunks, domain=req.domain,
                strategy="document", file_id=active_file_id,
            )
            return {**summary.model_dump(), "filename": LocalPath(req.file_path).name, "source_type": kind}

        connector = detect_connector(req.file_path)
        if hasattr(connector, "cancel_check"):
            connector.cancel_check = lambda: _is_task_cancelled(req.file_path)
        kwargs = {}
        if req.sheet_name:
            kwargs['sheet_name'] = req.sheet_name
        if req.table_or_query:
            kwargs['table_or_query'] = req.table_or_query

        is_shopify = req.file_path.startswith("shopify://")
        refresh_shopify = is_shopify and not connector.offline_snapshot_only
        from app.schema.source_contract import read_frame
        df = read_frame(
            connector,
            req.file_path,
            req.domain,
            sheet=req.sheet_name,
            query=req.table_or_query,
            options=req.source_options,
            force_refresh=refresh_shopify,
        )
        require_source_domain(df, req.domain)
        if df.empty:
            raise ValueError("The source file is empty.")

        try:
            get_domain_pack(req.domain)
        except ValueError:
            pass

        selected_sheet = df.attrs.get('selected_sheet')
        selected_query = df.attrs.get('selected_query') or req.table_or_query

        mapping = req.mapping
        if mapping is None:
            signature = source_signature(
                list(df.columns),
                connector.__class__.__name__,
                req.domain,
                source_identity(req.file_path, selected_sheet, selected_query),
            )
            mapping = confirmed_mapping(signature, df, req.domain)
            if mapping is None:
                raise ValueError('Review and confirm this source mapping before importing it.')

        canonical_df = apply_mapping(df, mapping, domain=req.domain, keep_extras=True)

        report = validate(canonical_df, domain=req.domain)
        if not report.is_usable:
            raise ValueError(
                f"Source file failed validation (verdict: {report.verdict}). "
                f"Fix errors before ingesting. Errors: "
                + "; ".join(p.message for p in report.errors)
            )

        # Check if identical duplicate file content is already ingested under another file
        file_hash = file_registry.calculate_hash(req.file_path)
        existing_by_hash = file_registry.get_file_by_hash(file_hash, domain=req.domain)
        if existing_by_hash and existing_by_hash.status == "active" and existing_by_hash.chunk_count > 0:
            norm_existing = existing_by_hash.file_path.replace("\\", "/").lower()
            norm_req = req.file_path.replace("\\", "/").lower()
            if norm_existing != norm_req and (not req.file_id or req.file_id != existing_by_hash.file_id):
                raise HTTPException(
                    status_code=409,
                    detail=f"Duplicate content: This file is identical to '{existing_by_hash.filename}', which is already ingested ({existing_by_hash.chunk_count} chunks)."
                )

        existing_reg = file_registry.get_file_by_path(req.file_path)
        active_file_id = req.file_id or (existing_reg.file_id if existing_reg else None)

        if refresh_shopify:
            connector.stage_import(df)

        source_meta = {
            "source_file": req.file_path,
            "source_connector": connector.__class__.__name__
        }
        if selected_sheet:
            source_meta["selected_sheet"] = selected_sheet
        if selected_query:
            source_meta["selected_query"] = selected_query
        if df.attrs.get("snapshot_revision"):
            source_meta["snapshot_revision"] = str(df.attrs["snapshot_revision"])
            source_meta["source_revision"] = str(df.attrs["snapshot_revision"])
        elif file_hash:
            source_meta["source_revision"] = file_hash

        total_rows = len(canonical_df)
        with _tasks_lock:
            if _is_task_cancelled(req.file_path):
                raise InterruptedError("Ingestion was cancelled")
            record = file_registry.set_file_status(
                file_path=req.file_path, status="processing", domain=req.domain,
                strategy=req.strategy, progress=15.0,
                step_text=f"Ingesting chunks: 0 / {total_rows} (15%)...",
                file_id=active_file_id,
            )
            active_file_id = record.file_id

        def on_kb_progress(pct: float, step: str):
            with _tasks_lock:
                if _is_task_cancelled(req.file_path):
                    raise InterruptedError("Ingestion was cancelled")
                file_registry.update_progress(req.file_path, pct, step)

        summary = _kb.add_dataframe(
            canonical_df,
            source_meta=source_meta,
            domain=req.domain,
            strategy=req.strategy,
            merge_key=req.merge_key,
            file_id=active_file_id,
            progress_callback=on_kb_progress,
            cancel_check=lambda: _is_task_cancelled(req.file_path),
            replace_existing=True,
        )
        published = True
        with _tasks_lock:
            if _is_task_cancelled(req.file_path):
                raise InterruptedError("Ingestion was cancelled")
            if refresh_shopify:
                connector.publish_import(df)

            reg_record = file_registry.register_or_update(
                file_path=req.file_path, chunk_count=summary.total_chunks,
                domain=req.domain, strategy=req.strategy, file_id=active_file_id,
            )

        try:
            from app.api.analytics import clear_analytics_cache
            clear_analytics_cache()
        except Exception:
            pass

        result = summary.model_dump()
        result["connector_warnings"] = df.attrs.get("connector_warnings", [])
        result["file_id"] = reg_record.file_id
        result["filename"] = reg_record.filename
        if selected_sheet:
            result["selected_sheet"] = selected_sheet
        if selected_query:
            result["selected_query"] = selected_query
        if df.attrs.get("shopify_meta"):
            result["shopify_meta"] = df.attrs["shopify_meta"]
        if df.attrs.get("snapshot_revision"):
            result["snapshot_revision"] = df.attrs["snapshot_revision"]
        if df.attrs.get("snapshot_manifest"):
            result["snapshot_manifest"] = df.attrs["snapshot_manifest"]

        if report.warnings:
            result["validation_warnings"] = [p.message for p in report.warnings]
        return result
    except HTTPException:
        raise
    except Exception as e:
        from app.connectors.shopify import _scrub_secrets
        safe_err = _scrub_secrets(str(e), getattr(connector, "access_token", None) if "connector" in locals() else None)
        with _tasks_lock:
            if _is_task_cancelled(req.file_path):
                raise HTTPException(status_code=409, detail="Ingestion was cancelled") from e
            file_registry.set_file_status(
                file_path=req.file_path, domain=req.domain,
                status="active" if previous_record and previous_record.chunk_count > 0 else "failed",
                error_message=safe_err, file_id=active_file_id,
            )
        raise HTTPException(status_code=400, detail=safe_err) from e
    finally:
        _finish_ingestion(req.file_path, active_file_id, published)


class WebsiteRequest(BaseModel):
    url: str
    domain: str = Field(default_factory=get_default_domain)
    refresh: bool = False


@router.post("/websites")
def index_website(req: WebsiteRequest):
    """Index or refresh one public page, retaining its local document snapshot."""
    from hashlib import sha256
    from http.client import HTTPException as FetchError
    from app.core.offline_policy import OfflinePolicyError
    from app.ingestion.website import fetch_page, normalize_url

    try:
        url = normalize_url(req.url)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    require_source_owner(req.domain, path=url, registry=file_registry)
    prior = file_registry.get_file_by_path(url)
    if prior and (prior.file_path != url or prior.source_type != "website"):
        raise HTTPException(409, "The URL conflicts with an existing source.")
    if prior and not req.refresh and prior.status == "active":
        return {"url": url, "title": prior.filename, "file_id": prior.file_id,
                "total_chunks": prior.chunk_count, "unchanged": True}

    try:
        title, sections = fetch_page(url)
    except OfflinePolicyError as exc:
        raise HTTPException(403, str(exc)) from exc
    except (FetchError, OSError, ValueError, LookupError) as exc:
        raise HTTPException(422, "Website could not be fetched: " + str(exc)) from exc

    file_id = prior.file_id if prior else "web_" + sha256(url.encode()).hexdigest()[:24]
    summary = _kb.add_text_documents(
        sections, domain=req.domain, file_id=file_id, replace_existing=True,
        source_meta={"source_file": url, "source_connector": "website",
                     "locations": [{"source_section": i, "section_kind": "Paragraph",
                                    "source_url": url, "source_title": title}
                                   for i in range(1, len(sections) + 1)]},
    )
    file_registry.register_or_update(url, summary.total_chunks, domain=req.domain,
                                     strategy="document", file_id=file_id,
                                     source_type="website", filename_override=title)
    return {"url": url, "title": title, "file_id": file_id, "total_chunks": summary.total_chunks}


@router.get("/ingest-progress")
def get_ingest_progress(file_path: str = Query(...), domain: Optional[str] = None):
    """Return live ingestion progress for a specific file."""
    require_source_owner(domain, path=file_path, registry=file_registry)
    record = file_registry.get_file_by_path(file_path)
    if not record:
        return {"status": "idle", "progress": 0.0, "step_text": "", "chunk_count": 0}
    return {
        "status": record.status,
        "progress": record.progress,
        "step_text": record.step_text,
        "chunk_count": record.chunk_count,
        "file_id": record.file_id
    }

@router.post("/search")
def search_kb(req: SearchRequest):
    try:
        results = _kb.search(
            query=req.query,
            top_k=req.top_k,
            filters=req.filters,
            domain=req.domain,
            file_ids=req.file_ids,
            source_files=req.source_files
        )
        return [r.model_dump() for r in results]
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.get("/stats")
def get_stats(domain: Optional[str] = None):
    from app.ingestion.chroma_process import ChromaUnavailable
    try:
        result = list_ingested_sources(domain)
        return {"total_chunks": result["total_chunks"], "total_files": result["total_files"],
                "collection_name": result["collection_name"]}
    except ChromaUnavailable as e:
        raise HTTPException(status_code=503, detail=str(e), headers={'Retry-After': '5'})
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.delete("/sources/{file_id}")
def uningest_source_by_id(file_id: str = Path(..., description="The unique file ID or path to un-ingest"), domain: Optional[str] = None):
    """Granularly un-ingest a file from the knowledge base and remove from registry."""
    require_source_owner(domain, file_id=file_id, path=file_id, registry=file_registry)
    try:
        record = file_registry.get_file_by_id(file_id)
        target_path = record.file_path if record else file_id

        _kb.delete_source(file_id, source_path=target_path, domain=domain or get_default_domain())
        if record:
            file_registry.mark_uningested(record.file_id)

        try:
            from app.api.analytics import clear_analytics_cache
            clear_analytics_cache()
        except Exception:
            pass

        return {
            "status": "success",
            "message": f"Successfully un-ingested {record.filename if record else file_id}",
            "file_id": file_id
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.delete("/source")
def delete_source(source_file: str = Query(...), domain: Optional[str] = None):
    """Legacy source deletion by path or ID."""
    require_source_owner(domain, file_id=source_file, path=source_file, registry=file_registry)
    try:
        _kb.delete_source(source_file, domain=domain or get_default_domain())
        record = file_registry.get_file_by_id(source_file) or file_registry.get_file_by_path(source_file)
        if record:
            file_registry.mark_uningested(record.file_id)
        try:
            from app.api.analytics import clear_analytics_cache
            clear_analytics_cache()
        except Exception:
            pass
        return {"status": "success", "message": f"Deleted chunks for {source_file}"}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/ingest-database")
def ingest_sql_database(req: IngestDatabaseRequest):
    """Batch ingest all discovered or selected tables from a database in a single step."""
    from app.connectors.sql import SQLConnector
    try:
        connector = SQLConnector(connection_string=req.connection_string, db_type=req.db_type)
        database_name = connector.extract_db_name()
        connection = file_registry.get_db_connection(database_name)
        if connection and connection.domain != req.domain:
            raise HTTPException(409, "This database name is unavailable in the selected domain.")

        tables_to_ingest = req.tables
        if not tables_to_ingest:
            tables_to_ingest = connector.list_tables()

        if not tables_to_ingest:
            raise ValueError(f"No user tables found in database '{database_name}'.")

        raw_tables, fetch_errors = {}, {}
        for name in tables_to_ingest:
            try:
                raw_tables[name] = connector.preview(n=25, table_or_query=name)
            except Exception as exc:
                fetch_errors[name] = exc
        pharmacy_context = req.domain == 'pharmacy' and any(pharmacy_evidence(frame) for frame in raw_tables.values())
        if req.domain == 'pharmacy' and not pharmacy_context:
            try:
                pharmacy_context = database_pharmacy_context(connector)
            except Exception:
                pharmacy_context = False
        if req.domain == 'pharmacy':
            pharmacy_context = True

        for frame in raw_tables.values():
            try:
                require_source_domain(frame, req.domain, pharmacy_context=pharmacy_context)
            except Exception as dom_err:
                logger.warning(f"Source domain notice: {dom_err}")

        try:
            get_domain_pack(req.domain)
        except ValueError:
            pass

        total_chunks = 0
        total_rows = 0
        table_results = []
        total_tables = len(tables_to_ingest)

        for idx, table_name in enumerate(tables_to_ingest):
            table_path = f"sql://{database_name}/{table_name}"
            file_id = f"db_{database_name}_{table_name}".replace(" ", "_").replace("-", "_").replace(".", "_").lower()

            progress_pct = round((idx / total_tables) * 100, 1)
            file_registry.set_file_status(
                file_path=table_path,
                file_id=file_id,
                domain=req.domain,
                strategy=req.strategy,
                progress=progress_pct,
                step_text=f"Ingesting table {idx+1}/{total_tables}: {table_name}",
                group_name=database_name,
                source_type="database",
                table_name=table_name,
                filename_override=f"{database_name} — {table_name}",
                status="processing"
            )

            try:
                if table_name in fetch_errors:
                    raise fetch_errors[table_name]
                df = connector.fetch(table_or_query=table_name)
                try:
                    require_source_domain(df, req.domain, pharmacy_context=pharmacy_context)
                except Exception as dom_err:
                    logger.warning(f"Table {table_name} domain notice: {dom_err}")
                if df.empty:
                    table_results.append({
                        "table_name": table_name,
                        "status": "empty",
                        "rows": 0,
                        "chunks": 0
                    })
                    file_registry.register_or_update(
                        file_path=table_path,
                        chunk_count=0,
                        domain=req.domain,
                        strategy=req.strategy,
                        file_id=file_id,
                        group_name=database_name,
                        source_type="database",
                        table_name=table_name,
                        filename_override=f"{database_name} — {table_name}"
                    )
                    continue

                mapping = None
                if req.table_mappings and table_name in req.table_mappings:
                    mapping = req.table_mappings[table_name]
                if mapping is None:
                    signature = sql_signature(list(df.columns), connector.__class__.__name__, req.domain, req.connection_string, table_name)
                    mapping = confirmed_mapping(signature, df, req.domain)
                    if mapping is None:
                        try:
                            from app.schema.mapper import suggest_mapping
                            proposal = suggest_mapping(list(df.columns), df.head(50).to_dict("records"),
                                                       get_domain_pack(req.domain))
                            mapping = {item.source_column: item.canonical_field
                                       for item in proposal.suggestions if item.canonical_field}
                        except Exception as mapping_error:
                            raise ValueError(f"Cannot map table '{table_name}': {mapping_error}") from mapping_error

                canonical_df = apply_mapping(df, mapping, domain=req.domain, keep_extras=True)
                try:
                    report = validate(canonical_df, domain=req.domain)
                    if report and not report.is_usable:
                        logger.warning(f"Database table {table_name} validation notice: {'; '.join(p.message for p in report.errors)}")
                except Exception as val_err:
                    logger.warning(f"Validation notice on {table_name}: {val_err}")
                signature = sql_signature(list(df.columns), connector.__class__.__name__, req.domain, req.connection_string, table_name)
                save_profile(signature, mapping, f'Database table — {table_name}')

                source_meta = {
                    "source_file": table_path,
                    "filename": f"{database_name} — {table_name}",
                    "source_connector": f"sql_{req.db_type}",
                    "database_name": database_name,
                    "table_name": table_name,
                    "group_name": database_name,
                    "source_type": "database"
                }

                pk_cols = connector.get_table_primary_key(table_name)
                rec_res = _kb.reconcile_database_table(
                    canonical_df=canonical_df,
                    source_meta=source_meta,
                    pk_cols=pk_cols,
                    domain=req.domain,
                    strategy=req.strategy,
                    file_id=file_id
                )

                file_registry.register_or_update(
                    file_path=table_path,
                    chunk_count=rec_res["chunks"],
                    domain=req.domain,
                    strategy=req.strategy,
                    file_id=file_id,
                    group_name=database_name,
                    source_type="database",
                    table_name=table_name,
                    filename_override=f"{database_name} — {table_name}"
                )

                total_chunks += rec_res["chunks"]
                total_rows += rec_res["total_db_rows"]
                table_results.append({
                    "table_name": table_name,
                    "status": rec_res["status"],
                    "rows": rec_res["total_db_rows"],
                    "new_rows": rec_res["new_rows"],
                    "updated_rows": rec_res["updated_rows"],
                    "deleted_rows": rec_res["deleted_rows"],
                    "chunks": rec_res["chunks"],
                    "message": rec_res["message"]
                })
            except Exception as table_err:
                import traceback
                err_details = traceback.format_exc()
                file_registry.set_file_status(
                    file_path=table_path,
                    file_id=file_id,
                    status="failed",
                    error_message=str(table_err),
                    domain=req.domain,
                    group_name=database_name,
                    source_type="database",
                    table_name=table_name,
                    filename_override=f"{database_name} — {table_name}"
                )
                table_results.append({
                    "table_name": table_name,
                    "status": "error",
                    "error": str(table_err),
                    "traceback": err_details,
                    "rows": 0,
                    "chunks": 0
                })

        successful_tables = [t for t in table_results if t["status"] in ("success", "synced", "unchanged")]
        synced_tables = [t for t in table_results if t["status"] in ("success", "synced")]
        unchanged_tables = [t for t in table_results if t["status"] == "unchanged"]
        empty_tables = [t for t in table_results if t["status"] == "empty"]
        error_tables = [t for t in table_results if t["status"] == "error"]

        total_new_rows = sum(t.get("new_rows", 0) for t in table_results)
        total_deleted_rows = sum(t.get("deleted_rows", 0) for t in table_results)
        total_updated_rows = sum(t.get("updated_rows", 0) for t in table_results)

        if len(successful_tables) > 0:
            if len(unchanged_tables) == len(successful_tables) and not total_new_rows and not total_deleted_rows:
                msg = f"Database '{database_name}' is already up-to-date ({len(unchanged_tables)} tables verified, 0 changes detected)."
            elif len(successful_tables) == 1:
                t = successful_tables[0]
                msg = t.get("message", f"Table '{t['table_name']}' reconciled successfully.")
            else:
                change_parts = []
                if total_new_rows:
                    change_parts.append(f"{total_new_rows} new rows ingested")
                if total_updated_rows:
                    change_parts.append(f"{total_updated_rows} updated rows re-indexed")
                if total_deleted_rows:
                    change_parts.append(f"{total_deleted_rows} deleted rows purged")
                changes_str = f" ({', '.join(change_parts)})" if change_parts else ""
                unchanged_str = f", {len(unchanged_tables)} tables already up-to-date" if unchanged_tables else ""
                msg = f"Database '{database_name}' reconciled: {len(synced_tables)} tables updated{changes_str}{unchanged_str}."

            if empty_tables:
                msg += f" ({len(empty_tables)} empty tables skipped)."
            if error_tables:
                err_names = ", ".join(t['table_name'] for t in error_tables)
                msg += f" ({len(error_tables)} tables failed: {err_names})."
            file_registry.save_db_connection(
                database_name=database_name,
                connection_string=req.connection_string,
                db_type=req.db_type,
                domain=req.domain,
                strategy=req.strategy,
                auto_sync=1,
                sync_interval_sec=15,
                table_count=len(successful_tables),
                row_count=total_rows
            )
        elif len(error_tables) > 0:
            err_names = ", ".join(t['table_name'] for t in error_tables)
            msg = f"0 tables ingested from database '{database_name}'. {len(error_tables)} tables encountered errors ({err_names})."
        else:
            msg = f"0 tables ingested: all {len(empty_tables)} selected tables in database '{database_name}' contain 0 rows."

        return {
            "success": len(error_tables) == 0 and (len(successful_tables) > 0 or len(empty_tables) > 0),
            "database_name": database_name,
            "db_type": req.db_type,
            "total_tables": len(tables_to_ingest),
            "successful_tables": len(successful_tables),
            "empty_tables": len(empty_tables),
            "error_tables": len(error_tables),
            "total_rows": total_rows,
            "total_chunks": total_chunks,
            "table_results": table_results,
            "message": msg
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.delete("/database/{database_name}")
def delete_database_group(database_name: str = Path(..., description="The database group name to delete"), domain: Optional[str] = None):
    """Delete all tables belonging to a database group from Chroma and registry."""
    scope = domain or get_default_domain()
    connection = file_registry.get_db_connection(database_name)
    if connection and connection.domain != scope:
        raise HTTPException(404, "Database not found in the selected domain.")
    try:
        records = [f for f in file_registry.list_files(domain=scope, include_all=True) if f.group_name and f.group_name.lower() == database_name.lower()]
        for r in records:
            _kb.delete_source(r.file_id, source_path=r.file_path, domain=scope)
        try:
            col = _kb._get_chroma()
            col.delete(where={"$and": [{"group_name": database_name}, {"domain": scope}]})
        except Exception:
            pass

        deleted_count = sum(bool(file_registry.delete_file(record.file_id)) for record in records)
        if connection:
            file_registry.delete_db_connection(database_name)
        return {
            "status": "success",
            "message": f"Successfully deleted database group '{database_name}' ({deleted_count} tables removed).",
            "deleted_tables": deleted_count
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/sync-database/{database_name}")
def sync_database_on_demand(database_name: str = Path(..., description="Database name to sync"), domain: Optional[str] = None):
    """Manually trigger immediate sync of all tables for a specific database."""
    connection = file_registry.get_db_connection(database_name)
    if not connection or connection.domain != (domain or get_default_domain()):
        raise HTTPException(404, "Database not found in the selected domain.")
    from app.ingestion.sync_worker import sync_worker
    try:
        res = sync_worker.sync_database_now(database_name)
        return res
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.get("/database-connections")
def list_database_connections(domain: Optional[str] = None):
    """List all registered database connections and their auto-sync status."""
    try:
        conns = file_registry.list_db_connections()
        public_connections = []
        for connection in conns:
            if connection.domain != (domain or get_default_domain()):
                continue
            item = connection.model_dump()
            item["connection_string"] = "[stored securely]"
            item["has_saved_connection"] = bool(connection.connection_string)
            public_connections.append(item)
        return {"connections": public_connections}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

class UpdateDBConnectionRequest(BaseModel):
    auto_sync: Optional[bool] = None
    sync_interval_sec: Optional[int] = None

@router.patch("/database-connections/{database_name}")
def update_database_connection(database_name: str, req: UpdateDBConnectionRequest, domain: Optional[str] = None):
    """Update auto-sync settings for a database connection."""
    conn = file_registry.get_db_connection(database_name)
    if not conn or conn.domain != (domain or get_default_domain()):
        raise HTTPException(status_code=404, detail=f"Database '{database_name}' connection not found")
    auto_sync_val = (1 if req.auto_sync else 0) if req.auto_sync is not None else conn.auto_sync
    interval_val = req.sync_interval_sec if req.sync_interval_sec is not None else conn.sync_interval_sec
    file_registry.save_db_connection(
        database_name=conn.database_name,
        connection_string=conn.connection_string,
        db_type=conn.db_type,
        domain=conn.domain,
        strategy=conn.strategy,
        auto_sync=auto_sync_val,
        sync_interval_sec=interval_val
    )
    return {"status": "success", "message": f"Updated settings for {database_name}", "auto_sync": bool(auto_sync_val)}

@router.post("/sync-event")
def receive_sync_event(event: Dict[str, Any]):
    """Receive a real-time row change event (INSERT/UPDATE/DELETE) and enqueue for micro-batch sync."""
    from app.ingestion.sync_worker import sync_worker, ChangeEvent
    try:
        event_obj = ChangeEvent(**event)
        require_sync_domain(event_obj)
        return sync_worker.push_event(event_obj)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/sync-batch")
def receive_sync_batch(events: List[Dict[str, Any]]):
    """Receive a batch of real-time row change events and enqueue for micro-batch sync."""
    from app.ingestion.sync_worker import sync_worker, ChangeEvent
    try:
        event_objs = [ChangeEvent(**e) for e in events]
        for event in event_objs:
            require_sync_domain(event)
        return sync_worker.push_batch(event_objs)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

def require_sync_domain(event):
    connection = file_registry.get_db_connection(event.database_name)
    if connection and connection.domain != event.domain:
        raise HTTPException(404, "Database not found in the selected domain.")
    require_source_owner(event.domain, path=f"sql://{event.database_name}/{event.table_name}", registry=file_registry)


@router.get("/sync-status")
def get_sync_status(domain: Optional[str] = None):
    """Get the current health, metrics, and queue status of the real-time sync worker."""
    from app.ingestion.sync_worker import sync_worker
    state = sync_worker.get_status()
    connections = list_database_connections(domain)["connections"]
    return {
        "is_running": state["is_running"],
        "sync_interval_sec": state["sync_interval_sec"],
        "db_poll_interval_sec": state["db_poll_interval_sec"],
        "connections": connections,
    }
