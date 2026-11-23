import hashlib
import os
import threading
from datetime import datetime
from typing import Optional, List, Dict, Any
from fastapi import APIRouter, HTTPException, UploadFile, File, Form, Query
from pydantic import BaseModel, Field

from app.ingestion.domain_scope import legacy_file_domain, require_source_domain, source_domain
from app.core.config import get_default_domain
from app.ingestion.registry import file_registry, FileRecord
from app.ingestion.store import KnowledgeBase
from app.connectors.base import detect_connector, source_exists, is_network_or_custom_source
from app.schema.normalize import apply_mapping
from app.schema.validate import validate
from app.schema.domain import get_domain_pack
from app.security.crypto import is_encrypted_file
from app.schema.source_contract import read_frame, approved_mapping

router = APIRouter(prefix="/api/files", tags=["files"])
_kb = KnowledgeBase()

_active_tasks: Dict[str, Dict[str, Any]] = {}
_tasks_lock = threading.RLock()
_ingesting_paths: set[str] = set()
_deleted_ingests: Dict[str, bool] = {}

_cancelled_tasks: set = set()
_cancelled_tasks_lock = threading.Lock()

def _norm_key(path: str) -> str:
    return path.replace("\\", "/").lower()

def _is_task_cancelled(file_path: str) -> bool:
    key = _norm_key(file_path)
    with _cancelled_tasks_lock:
        return key in _cancelled_tasks

def _set_task_cancelled(file_path: str):
    key = _norm_key(file_path)
    with _cancelled_tasks_lock:
        _cancelled_tasks.add(key)

def _clear_task_cancelled(file_path: str):
    key = _norm_key(file_path)
    with _cancelled_tasks_lock:
        _cancelled_tasks.discard(key)

def _begin_ingestion(file_path: str) -> None:
    key = _norm_key(file_path)
    with _tasks_lock:
        if key in _ingesting_paths:
            raise HTTPException(status_code=409, detail="This file is already processing or stopping.")
        if not source_exists(file_path):
            raise HTTPException(status_code=404, detail="File not found")
        _clear_task_cancelled(file_path)
        _ingesting_paths.add(key)


def _finish_ingestion(file_path: str, file_id: Optional[str], published: bool) -> None:
    key = _norm_key(file_path)
    with _tasks_lock:
        clean_index = key in _deleted_ingests and (_deleted_ingests[key] or published)
        if not clean_index:
            _ingesting_paths.discard(key)
            _deleted_ingests.pop(key, None)
            _active_tasks.pop(key, None)
            _clear_task_cancelled(file_path)
            return
    try:
        _kb.delete_source(file_id or file_path, source_path=file_path)
    finally:
        with _tasks_lock:
            _ingesting_paths.discard(key)
            _deleted_ingests.pop(key, None)
            _active_tasks.pop(key, None)
            _clear_task_cancelled(file_path)


def _update_task(
    file_path: str,
    file_id: Optional[str],
    progress: float,
    step_text: str,
    status: str = "processing",
    error_message: Optional[str] = None
):
    key = _norm_key(file_path)
    with _tasks_lock:
        if _is_task_cancelled(file_path):
            return
        _active_tasks[key] = {
            "file_path": file_path,
            "file_id": file_id,
            "progress": progress,
            "step_text": step_text,
            "status": status,
            "error_message": error_message or "",
            "updated_at": datetime.now().isoformat()
        }

        file_registry.update_progress(file_path, progress, step_text, status, error_message)


def get_base_dirs():
    base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    upload_dir = os.path.join(base_dir, "data", "uploads")
    samples_dir = os.path.join(base_dir, "data", "samples")
    storage_dir = os.path.join(base_dir, "data", "storage")
    os.makedirs(upload_dir, exist_ok=True)
    return base_dir, upload_dir, samples_dir, storage_dir

def format_bytes(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    elif size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    elif size < 1024 * 1024 * 1024:
        return f"{size / (1024 * 1024):.1f} MB"
    else:
        return f"{size / (1024 * 1024 * 1024):.2f} GB"

class FileItem(BaseModel):
    file_id: Optional[str] = None
    filename: str
    file_path: str
    file_size_bytes: int
    file_size_formatted: str
    extension: str
    dir_type: Optional[str] = "upload"
    modified_at: Optional[str] = None
    is_ingested: bool
    is_processing: Optional[bool] = False
    is_duplicate_of: Optional[str] = None
    chunk_count: int = 0
    domain: Optional[str] = "pharmacy"
    strategy: Optional[str] = "row"
    status: Optional[str] = "not_ingested"
    progress: Optional[float] = 0.0
    step_text: Optional[str] = ""
    error_message: Optional[str] = None
    ingested_at: Optional[str] = None
    group_name: Optional[str] = None
    source_type: Optional[str] = "file"
    table_name: Optional[str] = None

class QuickIngestRequest(BaseModel):
    file_path: str
    domain: str = Field(default_factory=get_default_domain, description="Business domain context")
    strategy: str = "row"
    file_id: Optional[str] = None

class CancelIngestRequest(BaseModel):
    file_path: Optional[str] = None
    file_id: Optional[str] = None
    filename: Optional[str] = None

class UningestRequest(BaseModel):
    domain: str = Field(default_factory=get_default_domain)
    file_id: Optional[str] = None
    file_path: Optional[str] = None

@router.get("", response_model=Dict[str, Any])
@router.get("/list", response_model=Dict[str, Any])
def list_all_files(domain: Optional[str] = Query(None, description="Optional business domain filter (e.g. pharmacy, ecommerce, finance)")):
    """List all uploaded and sample dataset files with ingestion status, real-time progress, and duplicate detection."""
    _, upload_dir, samples_dir, storage_dir = get_base_dirs()

    domain = domain.strip().lower() if isinstance(domain, str) and domain.strip() else get_default_domain()
    all_registered = file_registry.list_files(include_all=True)
    registered_files: Dict[str, FileRecord] = {}
    for record in all_registered:
        key = file_registry.normalize_path(record.file_path).lower()
        registered_files.setdefault(key, record)

    with _tasks_lock:
        active_tasks_copy = dict(_active_tasks)

    items: List[Dict[str, Any]] = []
    seen_paths = set()

    scan_dirs = [(upload_dir, "upload", None), (samples_dir, "sample", None)]
    if os.path.isdir(upload_dir):
        scan_dirs.extend((entry.path, "upload", entry.name) for entry in os.scandir(upload_dir)
                         if entry.is_dir() and not entry.name.startswith(".")
                         and (not isinstance(domain, str) or entry.name == domain))

    for directory, dir_type, directory_domain in scan_dirs:
        if not os.path.exists(directory):
            continue
        for fname in os.listdir(directory):
            if fname.startswith("."):
                continue
            fpath = os.path.join(directory, fname)
            if not os.path.isfile(fpath):
                continue
            canonical_path = os.path.abspath(fpath).replace("\\", "/")
            path_key = canonical_path.lower()
            if path_key in seen_paths:
                continue
            seen_paths.add(path_key)

            size_bytes = os.path.getsize(fpath)
            ext = os.path.splitext(fname)[1].lower()
            mtime = datetime.fromtimestamp(os.path.getmtime(fpath)).isoformat()

            reg = registered_files.get(path_key)
            if reg is None and directory_domain is None and dir_type == "upload":
                continue
            owner = reg.domain if reg else (directory_domain or legacy_file_domain(fname))
            if isinstance(domain, str) and owner != domain:
                continue
            active_task = active_tasks_copy.get(path_key)

            if active_task and active_task.get("status") == "processing":
                is_processing = True
                status = "processing"
                progress = float(active_task.get("progress", 10.0))
                step_text = active_task.get("step_text", "Processing...")
                err_msg = None
                is_ingested = False
            elif reg and reg.status == "processing":
                is_processing = True
                status = "processing"
                progress = float(reg.progress or 10.0)
                step_text = reg.step_text or "Processing..."
                err_msg = None
                is_ingested = False
            elif reg and reg.status == "failed":
                is_processing = False
                status = "failed"
                progress = 0.0
                step_text = "Failed"
                err_msg = reg.error_message
                is_ingested = False
            elif reg and (reg.status == "active" or (reg.chunk_count and reg.chunk_count > 0)) and reg.chunk_count > 0:
                is_processing = False
                status = "active"
                progress = 100.0
                step_text = "Completed"
                err_msg = None
                is_ingested = True
            else:
                is_processing = False
                status = "not_ingested"
                progress = 0.0
                step_text = ""
                err_msg = None
                is_ingested = False

            items.append({
                "file_id": reg.file_id if reg else (active_task.get("file_id") if active_task else None),
                "filename": fname,
                "file_path": canonical_path,
                "file_size_bytes": size_bytes,
                "file_size_formatted": format_bytes(size_bytes),
                "extension": ext,
                "dir_type": dir_type,
                "modified_at": mtime,
                "is_ingested": is_ingested,
                "is_encrypted": is_encrypted_file(fpath),
                "is_processing": is_processing,
                "is_duplicate_of": None,
                "chunk_count": reg.chunk_count if reg else 0,
                "domain": owner,
                "strategy": reg.strategy if reg else "row",
                "status": status,
                "progress": progress,
                "step_text": step_text,
                "error_message": err_msg,
                "ingested_at": reg.ingested_at if reg else None,
                "group_name": reg.group_name if reg else None,
                "source_type": reg.source_type if reg else ("database" if "sql://" in canonical_path else "file"),
                "table_name": reg.table_name if reg else None
            })

    # Include registered files in external paths, databases, or Shopify/network snapshots
    for reg in all_registered:
        if reg.filename.startswith("."):
            continue
        norm = file_registry.normalize_path(reg.file_path).lower()
        if norm in seen_paths:
            continue
        is_shopify = reg.file_path.startswith("shopify://")
        is_virtual_db = (
            reg.file_path.startswith("sql://")
            or reg.file_path.startswith("db://")
            or is_shopify
            or is_network_or_custom_source(reg.file_path)
            or reg.source_type == "database"
        )

        real_path = reg.file_path
        if not is_virtual_db:
            if os.path.exists(reg.file_path):
                real_path = reg.file_path
            elif os.path.exists(os.path.join(upload_dir, reg.filename)):
                real_path = os.path.join(upload_dir, reg.filename)
            elif os.path.exists(os.path.join(samples_dir, reg.filename)):
                real_path = os.path.join(samples_dir, reg.filename)
            else:
                if reg.status not in ("processing", "failed", "active"):
                    continue
                real_path = reg.file_path

        real_norm = file_registry.normalize_path(real_path).lower()
        if real_norm in seen_paths:
            continue
        seen_paths.add(norm)
        seen_paths.add(real_norm)
        exists = os.path.exists(real_path) if not is_virtual_db else True
        size_bytes = os.path.getsize(real_path) if (not is_virtual_db and exists) else reg.file_size_bytes or 0
        active_task = active_tasks_copy.get(norm) or active_tasks_copy.get(real_norm)

        if active_task and active_task.get("status") == "processing":
            is_proc = True
            stat = "processing"
            prog = float(active_task.get("progress", 10.0))
            step = active_task.get("step_text", "Processing...")
            err = None
            is_ing = False
        elif reg.status == "processing":
            if reg.chunk_count and reg.chunk_count > 0:
                is_proc = False
                stat = "active"
                prog = 100.0
                step = "Completed"
                err = None
                is_ing = True
            else:
                is_proc = True
                stat = "processing"
                prog = float(reg.progress or 10.0)
                step = reg.step_text or "Processing..."
                err = None
                is_ing = False
        elif reg.status == "failed":
            is_proc = False
            stat = "failed"
            prog = 0.0
            step = "Failed"
            err = reg.error_message
            is_ing = False
        elif reg.status == "active" and reg.chunk_count > 0:
            is_proc = False
            stat = "active"
            prog = 100.0
            step = "Completed"
            err = None
            is_ing = True
        else:
            is_proc = False
            stat = "not_ingested"
            prog = 0.0
            step = ""
            err = None
            is_ing = False

        shopify_meta = {}
        is_enc = False
        display_name = reg.filename
        if is_shopify:
            from urllib.parse import urlparse, parse_qs
            from app.connectors.shopify import get_shopify_snapshot_manifest
            parsed = urlparse(reg.file_path)
            shop_slug = parsed.netloc or parsed.path.lstrip("/")
            qs = parse_qs(parsed.query)
            res_name = (qs.get("resource", ["orders"])[0] or "orders").lower()
            display_name = f"Shopify ({shop_slug}) — {res_name.capitalize()}"
            manifest = get_shopify_snapshot_manifest(shop_slug)
            if manifest and isinstance(manifest.get("resources"), dict) and res_name in manifest["resources"]:
                is_enc = True
                res_entry = manifest["resources"][res_name]
                shopify_meta = {
                    "snapshot_revision": res_entry.get("revision"),
                    "date_min": res_entry.get("date_min"),
                    "date_max": res_entry.get("date_max"),
                    "row_count": res_entry.get("row_count"),
                }
        elif os.path.exists(reg.file_path):
            is_enc = is_encrypted_file(reg.file_path)

        items.append({
            "file_id": reg.file_id,
            "filename": reg.filename,
            "file_path": reg.file_path.replace("\\", "/"),
            "file_size_bytes": size_bytes,
            "file_size_formatted": format_bytes(size_bytes),
            "extension": os.path.splitext(reg.filename)[1].lower() or "db",
            "dir_type": "database" if (reg.source_type == "database" or "sql://" in reg.file_path) else "external",
            "modified_at": reg.ingested_at,
            "is_ingested": is_ing,
            "is_encrypted": is_enc,
            "is_processing": is_proc,
            "is_duplicate_of": None,
            "chunk_count": reg.chunk_count,
            "domain": reg.domain,
            "strategy": reg.strategy,
            "status": stat,
            "progress": prog,
            "step_text": step,
            "error_message": err,
            "ingested_at": reg.ingested_at,
            "group_name": reg.group_name,
            "source_type": reg.source_type or ("database" if "sql://" in reg.file_path else "file"),
            "table_name": reg.table_name
        })
        if is_shopify:
            items[-1].update({
                "filename": display_name,
                "extension": "shopify",
                "dir_type": "shopify",
                "source_type": "shopify",
                **shopify_meta,
            })

    items = [item for item in items if item.get("domain") == domain]

    total_chunks = sum(i["chunk_count"] for i in items)
    ingested_count = sum(1 for i in items if i["is_ingested"])
    total_bytes = sum(i["file_size_bytes"] for i in items)

    sorted_files = sorted(
        items,
        key=lambda x: (not x.get("is_processing", False), not x["is_ingested"], -x["file_size_bytes"], x["filename"].lower())
    )

    return {
        "files": sorted_files,
        "total_files": len(items),
        "total_ingested_files": ingested_count,
        "total_chunks": total_chunks,
        "total_size_formatted": format_bytes(total_bytes)
    }

@router.post("/upload")
async def upload_file(file: UploadFile = File(...), domain: Optional[str] = Form(None)):
    return await store_upload(file, domain)


async def store_upload(file: UploadFile, domain: Optional[str]):
    """Store an encrypted upload or reuse identical un-ingested contents."""
    _, upload_dir, _, _ = get_base_dirs()
    active_domain = (domain or get_default_domain()).strip().lower()
    try:
        get_domain_pack(active_domain)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    safe_filename = (file.filename or "").replace("/", "").replace("\\", "").strip()
    if not safe_filename or safe_filename.startswith(".") or ":" in safe_filename:
        raise HTTPException(status_code=400, detail="Invalid filename")
    contents = await file.read()
    if not contents:
        raise HTTPException(status_code=400, detail="Uploaded file is empty")

    upload_hash = hashlib.sha256(contents).hexdigest()
    with _tasks_lock:
        scoped_dir = os.path.join(upload_dir, active_domain)
        os.makedirs(scoped_dir, exist_ok=True)
        file_path = os.path.join(scoped_dir, safe_filename)
        record = None
        resumed = False
        for candidate in file_registry.list_files(domain=active_domain, include_all=True):
            if candidate.source_type != "file":
                continue
            same_name = candidate.filename.casefold() == safe_filename.casefold()
            same_content = candidate.file_hash == upload_hash
            if not (same_name or same_content):
                continue
            if same_content and not candidate.chunk_count and os.path.isfile(candidate.file_path):
                file_path, record, resumed = candidate.file_path, candidate, True
                break
            detail = ("This upload is already ingested in the selected domain." if candidate.chunk_count
                      else "An upload with this name or content already exists in the selected domain.")
            raise HTTPException(409, detail)

        if not resumed:
            from app.security.crypto import encrypt_bytes

            try:
                with open(file_path, "xb") as buffer:
                    buffer.write(encrypt_bytes(contents))
            except FileExistsError:
                if file_registry.calculate_hash(file_path) != upload_hash:
                    raise HTTPException(409, "An upload with this name already exists in the selected domain.")
                resumed = True
        normalized_path = file_registry.normalize_path(file_path)
        if record is None:
            record = file_registry.set_file_status(
                file_path=normalized_path, domain=active_domain, status="pending",
                progress=0.0, step_text="Uploaded (Pending Ingestion)",
            )
        safe_filename = os.path.basename(file_path)
    size_bytes = os.path.getsize(file_path)
    return {
        "message": "Existing upload ready to resume" if resumed else "File uploaded successfully",
        "filename": safe_filename,
        "file_path": normalized_path,
        "file_id": record.file_id,
        "file_size_bytes": size_bytes,
        "file_size_formatted": format_bytes(size_bytes),
        "is_ingested": False,
        "is_encrypted": is_encrypted_file(file_path),
        "progress": 0.0,
        "status": "not_ingested",
    }


def _run_ingest_background(file_path: str, domain: str, strategy: str, file_id: Optional[str]):
    """Execute ingestion in background thread with live stage reporting and cancellation support."""
    from app.home.contention import foreground_tracker
    with foreground_tracker.track_ingestion():
        active_file_id = file_id
        published = False
        previous_record = file_registry.get_file_by_path(file_path)
        try:
            if _is_task_cancelled(file_path):
                raise InterruptedError("Ingestion was cancelled before start")

            _update_task(file_path, file_id, 10.0, "Reading dataset & detecting format...", status="processing")
            connector = detect_connector(file_path)
            if hasattr(connector, "cancel_check"):
                connector.cancel_check = lambda: _is_task_cancelled(file_path)
            is_shopify = file_path.startswith("shopify://")
            refresh_shopify = is_shopify and not connector.offline_snapshot_only
            df = read_frame(
                connector,
                file_path,
                domain,
                force_refresh=refresh_shopify,
            )

            if _is_task_cancelled(file_path):
                raise InterruptedError("Ingestion was cancelled")

            if df.empty:
                _update_task(file_path, file_id, 0.0, "File is empty", status="failed", error_message="Source file contains no data rows.")
                return

            _update_task(file_path, file_id, 25.0, "Auto-mapping domain schema...", status="processing")
            from app.schema.source_domain import require_source_domain
            require_source_domain(df, domain)
            mapping = approved_mapping(file_path, domain, connector, df)
            if mapping is None:
                raise ValueError('Review and confirm the source mapping in Connect Source before importing it.')
            canonical_df = apply_mapping(df, mapping, domain=domain, keep_extras=True)

            if _is_task_cancelled(file_path):
                raise InterruptedError("Ingestion was cancelled")

            _update_task(file_path, file_id, 35.0, "Validating canonical records...", status="processing")
            report = validate(canonical_df, domain=domain)
            if not report.is_usable:
                raise ValueError('; '.join(p.message for p in report.errors) or 'Dataset failed validation')

            existing_reg = file_registry.get_file_by_path(file_path)
            active_file_id = file_id or (existing_reg.file_id if existing_reg else None)

            if refresh_shopify:
                connector.stage_import(df)

            source_meta = {
                "source_file": file_path,
                "source_connector": connector.__class__.__name__,
            }
            if df.attrs.get("snapshot_revision"):
                source_meta["snapshot_revision"] = str(df.attrs["snapshot_revision"])
                source_meta["source_revision"] = str(df.attrs["snapshot_revision"])
            else:
                file_hash = file_registry.calculate_hash(file_path)
                if file_hash:
                    source_meta["source_revision"] = file_hash

            def on_kb_progress(pct: float, step: str):
                if _is_task_cancelled(file_path):
                    raise InterruptedError("Ingestion was cancelled")
                _update_task(file_path, active_file_id, pct, step, status="processing")

            summary = _kb.add_dataframe(
                canonical_df,
                source_meta=source_meta,
                domain=domain,
                strategy=strategy,
                file_id=active_file_id,
                progress_callback=on_kb_progress,
                replace_existing=True,
                cancel_check=lambda: _is_task_cancelled(file_path)
            )

            published = True
            with _tasks_lock:
                if _is_task_cancelled(file_path):
                    raise InterruptedError("Ingestion was cancelled")
                if refresh_shopify:
                    connector.publish_import(df)

                _update_task(file_path, active_file_id, 98.0, "Registering in Knowledge Base...", status="processing")

                file_registry.register_or_update(
                    file_path=file_path,
                    chunk_count=summary.total_chunks,
                    domain=domain,
                    strategy=strategy,
                    file_id=active_file_id
                )

                _update_task(file_path, active_file_id, 100.0, f"Completed ({summary.total_chunks} chunks)", status="active")

            try:
                from app.api.analytics import clear_analytics_cache
                from app.home.revisions import home_revision_tracker
                clear_analytics_cache()
                home_revision_tracker.advance_source(file_path, domain=domain)
            except Exception:
                pass

        except Exception as exc:
            cancelled = isinstance(exc, InterruptedError) or _is_task_cancelled(file_path)
            if not cancelled:
                _update_task(
                    file_path, active_file_id, 0.0, "Ingestion failed",
                    status="active" if previous_record and previous_record.chunk_count else "failed",
                    error_message=str(exc),
                )
        finally:
            _finish_ingestion(file_path, active_file_id, published)


@router.post("/quick-ingest")
def quick_ingest_file(req: QuickIngestRequest):
    """Start background ingestion with strict duplicate checking and live progress tracking."""
    if not os.path.exists(req.file_path):
        if not source_exists(req.file_path):
            raise HTTPException(status_code=404, detail="File not found")

    require_source_domain(req.domain, path=req.file_path, file_id=req.file_id, registry=file_registry)
    file_hash = file_registry.calculate_hash(req.file_path)
    existing_by_hash = file_registry.get_file_by_hash(file_hash, domain=req.domain)
    if req.file_path.startswith("shopify://"):
        existing_by_hash = None

    if existing_by_hash and existing_by_hash.status == "active" and existing_by_hash.chunk_count > 0:
        norm_existing = existing_by_hash.file_path.replace("\\", "/").lower()
        norm_req = req.file_path.replace("\\", "/").lower()
        if norm_existing == norm_req:
            raise HTTPException(
                status_code=409,
                detail=f"File '{existing_by_hash.filename}' is already ingested ({existing_by_hash.chunk_count} chunks). Un-ingest first if you wish to re-index."
            )
        else:
            raise HTTPException(
                status_code=409,
                detail=f"Duplicate content: This file is identical to '{existing_by_hash.filename}', which is already ingested ({existing_by_hash.chunk_count} chunks)."
            )

    norm_path = _norm_key(req.file_path)
    with _tasks_lock:
        in_memory_task = _active_tasks.get(norm_path)
        if in_memory_task and in_memory_task.get("status") == "processing":
            raise HTTPException(
                status_code=409,
                detail=f"File '{os.path.basename(req.file_path)}' is already currently processing."
            )

    if existing_by_hash and existing_by_hash.status == "processing":
        norm_hash_path = _norm_key(existing_by_hash.file_path)
        with _tasks_lock:
            if norm_hash_path in _active_tasks and _active_tasks[norm_hash_path].get("status") == "processing":
                raise HTTPException(
                    status_code=409,
                    detail=f"File '{existing_by_hash.filename}' is already currently processing."
                )

    from app.schema.source_domain import require_source_domain as require_frame_domain
    try:
        connector = detect_connector(req.file_path)
        preview = read_frame(connector, req.file_path, req.domain, preview=25)
        require_frame_domain(preview, req.domain)
        if approved_mapping(req.file_path, req.domain, connector, preview) is None:
            return {
                'status': 'mapping_required',
                'file_path': req.file_path,
                'message': 'Review and confirm this source mapping in Connect Source before importing.',
            }
    except Exception as exc:
        msg = str(exc)
        if 'InvalidTag' in type(exc).__name__ or 'decrypt' in msg.lower():
            msg = 'This file was encrypted with a different vault key or is corrupted. Please re-upload the file.'
        raise HTTPException(status_code=400, detail=msg)

    with _tasks_lock:
        _begin_ingestion(req.file_path)
        try:
            reg = file_registry.set_file_status(
                file_path=req.file_path,
                status="processing",
                file_id=req.file_id,
                domain=req.domain,
                strategy=req.strategy,
                progress=5.0,
                step_text="Starting ingestion..."
            )

            _active_tasks[norm_path] = {
                "file_path": req.file_path,
                "file_id": reg.file_id,
                "progress": 5.0,
                "step_text": "Starting ingestion...",
                "status": "processing",
                "error_message": "",
                "updated_at": datetime.now().isoformat()
            }

            t = threading.Thread(
                target=_run_ingest_background,
                args=(req.file_path, req.domain, req.strategy, reg.file_id),
                daemon=True
            )
            t.start()

        except Exception:
            _finish_ingestion(req.file_path, req.file_id, False)
            raise

    return {
        "status": "processing",
        "message": f"Ingestion started in background for {reg.filename}",
        "file_id": reg.file_id,
        "filename": reg.filename,
        "file_path": req.file_path,
        "progress": 5.0,
        "step_text": "Starting ingestion..."
    }

@router.post("/cancel-ingest")
def cancel_ingest_file(
    req: Optional[CancelIngestRequest] = None,
    file_path: Optional[str] = Query(None),
    file_id: Optional[str] = Query(None),
    filename: Optional[str] = Query(None),
    domain: Optional[str] = None,
):
    """Cancel an active background ingestion task and reset file state."""
    target_path = (req.file_path if req else None) or file_path
    target_id = (req.file_id if req else None) or file_id
    target_fname = (req.filename if req else None) or filename

    if not target_path and target_id:
        reg = file_registry.get_file_by_id(target_id)
        if reg:
            target_path = reg.file_path

    if not target_path and target_fname:
        _, upload_dir, samples_dir, _ = get_base_dirs()
        if os.path.basename(target_fname) != target_fname or target_fname in {".", ".."} or ":" in target_fname:
            raise HTTPException(400, "Invalid filename")
        scoped = os.path.join(upload_dir, source_domain(domain), target_fname)
        cand1 = scoped if os.path.isfile(scoped) else os.path.join(upload_dir, target_fname)
        cand2 = os.path.join(samples_dir, target_fname)
        if os.path.exists(cand1):
            target_path = cand1
        elif os.path.exists(cand2):
            target_path = cand2

    if not target_path and not target_id and not target_fname:
        raise HTTPException(status_code=400, detail="file_path, file_id, or filename is required to cancel ingestion.")

    require_source_domain(domain, path=target_path, file_id=target_id, registry=file_registry)
    norm_path = target_path.replace("\\", "/") if target_path else (target_id or target_fname or "")
    key = _norm_key(norm_path)

    with _tasks_lock:
        if key in _ingesting_paths:
            _set_task_cancelled(norm_path)
        _active_tasks.pop(key, None)
        previous = file_registry.get_file_by_path(target_path) if target_path else None
        if previous:
            indexed = bool(previous.chunk_count)
            if not indexed and key in _ingesting_paths:
                _deleted_ingests.setdefault(key, False)
            file_registry.update_progress(
                previous.file_path, 100.0 if indexed else 0.0,
                "Ingestion cancelled", status="active" if indexed else "pending",
            )

    return {
        "status": "cancelled",
        "message": f"Ingestion cancelled for {os.path.basename(norm_path) if norm_path else 'file'}",
        "file_path": norm_path,
        "file_id": target_id
    }

@router.post("/un-ingest")
def uningest_file(req: UningestRequest):
    """Un-ingest a file from Chroma and registry, keeping the physical file."""
    require_source_domain(req.domain, path=req.file_path, file_id=req.file_id, registry=file_registry)
    try:
        file_id = req.file_id
        file_path = req.file_path

        record = file_registry.get_file_by_id(file_id) if file_id else None
        if record is None and file_path:
            record = file_registry.get_file_by_path(file_path)
        if record:
            if file_path and _norm_key(file_path) != _norm_key(record.file_path):
                raise HTTPException(400, "File ID and path refer to different sources.")
            file_id, file_path = record.file_id, record.file_path

        if file_path:
            with _tasks_lock:
                _active_tasks.pop(_norm_key(file_path), None)
        if file_id or file_path:
            _kb.delete_source(file_id or file_path, source_path=file_path, domain=req.domain)
        if record:
            file_registry.mark_uningested(record.file_id)

        try:
            from app.api.analytics import clear_analytics_cache
            from app.home.revisions import home_revision_tracker
            clear_analytics_cache()
            if file_path:
                home_revision_tracker.advance_source(file_path, domain=req.domain)
        except Exception:
            pass

        return {
            "status": "success",
            "message": "File successfully un-ingested from Knowledge Base",
            "file_id": file_id,
            "file_path": file_path
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.delete("")
def delete_file_and_source(
    file_path: Optional[str] = Query(None),
    file_id: Optional[str] = Query(None),
    filename: Optional[str] = Query(None),
    domain: Optional[str] = None,
):
    """Delete the physical file from disk AND un-ingest from Chroma/registry."""
    try:
        eff_file_id = file_id if isinstance(file_id, str) and file_id.strip() else None
        eff_file_path = file_path if isinstance(file_path, str) and file_path.strip() else None
        eff_filename = filename if isinstance(filename, str) and filename.strip() else None

        target_path = eff_file_path
        reg = None
        if eff_file_id:
            reg = file_registry.get_file_by_id(eff_file_id)
            if reg and not target_path:
                target_path = reg.file_path

        if not target_path and eff_filename:
            if eff_filename in {".", ".."} or "/" in eff_filename or "\\" in eff_filename or ":" in eff_filename:
                raise HTTPException(status_code=400, detail="Invalid filename")
            _, upload_dir, samples_dir, _ = get_base_dirs()
            scoped = os.path.join(upload_dir, source_domain(domain), eff_filename)
            candidate1 = scoped if os.path.isfile(scoped) else os.path.join(upload_dir, eff_filename)
            candidate2 = os.path.join(samples_dir, eff_filename)
            if os.path.exists(candidate1):
                target_path = candidate1
            elif os.path.exists(candidate2):
                target_path = candidate2

        if not reg and target_path:
            reg = file_registry.get_file_by_path(target_path)

        if not target_path:
            raise HTTPException(status_code=404, detail="File not found")
        if reg and _norm_key(reg.file_path) != _norm_key(target_path):
            raise HTTPException(status_code=400, detail="File ID and path refer to different sources")

        require_source_domain(domain, path=target_path, file_id=eff_file_id, registry=file_registry)
        norm = _norm_key(target_path)
        with _tasks_lock:
            current = file_registry.get_file_by_path(target_path)
            if eff_file_id and current and current.file_id != eff_file_id:
                raise HTTPException(status_code=409, detail="This upload changed. Refresh the file list and try again.")
            reg = current or reg
            # Unlink one exact source. A pending file has no published vectors.
            deleted_from_disk = False
            if os.path.isfile(target_path):
                os.remove(target_path)
                deleted_from_disk = True
            elif target_path.startswith("shopify://"):
                from urllib.parse import urlparse, parse_qs
                from app.connectors.shopify import delete_shopify_snapshot
                from app.connectors.credentials import delete_shopify_token

                parsed = urlparse(target_path)
                shop = parsed.netloc or parsed.path.lstrip("/")
                query = parse_qs(parsed.query)
                delete_shopify_snapshot(shop, query.get("resource", ["orders"])[0])
                if connection_id := query.get("connection_id", [None])[0]:
                    delete_shopify_token(identity=connection_id, shop=shop)
                deleted_from_disk = True

            has_index = bool(reg and reg.chunk_count)
            in_flight = norm in _ingesting_paths
            if in_flight:
                _set_task_cancelled(target_path)
                _deleted_ingests[norm] = _deleted_ingests.get(norm, False) or has_index
            elif has_index:
                _kb.delete_source(reg.file_id, source_path=target_path, domain=reg.domain)

            if reg:
                file_registry.delete_file(reg.file_id)
            _active_tasks.pop(norm, None)

        try:
            from app.api.analytics import clear_analytics_cache
            from app.home.revisions import home_revision_tracker
            clear_analytics_cache()
            if target_path:
                home_revision_tracker.advance_source(target_path, domain=domain)
        except Exception:
            pass

        return {
            "status": "success",
            "message": "Successfully deleted file.",
            "deleted_from_disk": deleted_from_disk,
            "target_path": target_path
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))
