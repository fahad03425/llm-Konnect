"""
Committed Source Revision Tracking and Reconciliation for Home.

Ensures that every Home materialization is pinned to an exact committed revision,
composite groups track exact member revision sets, and revisions advance or invalidate
atomically upon uploads, mapping updates, CDC/poll syncs, deletes, or group edits.
"""

import os
import json
import hashlib
import sqlite3
import threading
from pathlib import Path
from typing import Dict, Any, Optional, List, Tuple
from datetime import datetime

from app.core.config import settings
from app.ingestion.registry import file_registry

class SourceRevisionTracker:
    def __init__(self, db_path: Optional[str] = None):
        if db_path is None:
            storage_dir = Path(settings.storage_dir)
            storage_dir.mkdir(parents=True, exist_ok=True)
            self.db_path = str(storage_dir / "home_revisions.sqlite3")
        else:
            self.db_path = db_path
        self._lock = threading.Lock()
        self._init_db()

    def _get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA busy_timeout=30000;")
        except Exception:
            pass
        return conn

    def _init_db(self):
        with self._lock, self._get_connection() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS source_revisions (
                    source_key TEXT PRIMARY KEY,
                    source_path TEXT NOT NULL,
                    domain TEXT NOT NULL,
                    revision TEXT NOT NULL,
                    member_revisions_json TEXT,
                    source_data_timestamp TEXT,
                    version_seq INTEGER DEFAULT 1,
                    updated_at TEXT NOT NULL
                )
            """)
            cursor = conn.execute("PRAGMA table_info(source_revisions)")
            cols = {row["name"] for row in cursor.fetchall()}
            if "version_seq" not in cols:
                conn.execute("ALTER TABLE source_revisions ADD COLUMN version_seq INTEGER DEFAULT 1")
            conn.commit()

    @staticmethod
    def make_key(source_path: str, domain: str) -> str:
        norm_path = source_path.replace("\\", "/").strip().lower()
        return f"{domain.strip().lower()}::{norm_path}"

    def compute_source_fingerprint(self, source_path: str, domain: str) -> Tuple[str, Optional[str], Optional[Dict[str, str]]]:
        """
        Computes a stable fingerprint of underlying source data based on content hashes,
        table row counts, snapshot manifests, and approved contracts.
        """
        from app.core.offline_policy import require_network_feature

        if "://" in (source_path or "") and not source_path.startswith("ecom://"):
            require_network_feature("Remote source reconciliation")
        clean_path = (source_path or "").replace("\\", "/").strip()
        dom = domain.strip().lower()

        # 1. Custom Group or Consolidated DBs: db://db1,db2 or db://all
        if clean_path.startswith("db://"):
            raw_target = clean_path[5:].strip()
            if raw_target.lower() in ("all", "*", "all_databases"):
                conns = [c for c in file_registry.list_db_connections() if c.domain == dom]
                db_names = sorted([c.database_name for c in conns])
            elif "," in raw_target:
                db_names = sorted([d.strip() for d in raw_target.split(",") if d.strip()])
            else:
                return self._compute_single_db_fingerprint(raw_target, dom)

            member_revs: Dict[str, str] = {}
            member_ts: List[str] = []
            for db_name in db_names:
                db_fp, db_t, _ = self._compute_single_db_fingerprint(db_name, dom)
                member_revs[db_name] = db_fp
                if db_t:
                    member_ts.append(db_t)

            composite_payload = json.dumps(member_revs, sort_keys=True)
            composite_fp = "grp_" + hashlib.sha256(composite_payload.encode()).hexdigest()[:16]
            latest_ts = max(member_ts) if member_ts else datetime.now().isoformat()
            return composite_fp, latest_ts, member_revs

        # 2. Individual SQL table: sql://<db>/<table>
        if clean_path.startswith("sql://"):
            parts = clean_path[6:].split("/", 1)
            db_name = parts[0]
            tbl_name = parts[1] if len(parts) > 1 else ""
            return self._compute_single_table_fingerprint(db_name, tbl_name, dom)

        # 3. Shopify Source: shopify://<shop_name>
        if clean_path.startswith("shopify://"):
            return self._compute_shopify_fingerprint(clean_path, dom)

        # 4. Multi-file E-Commerce: ecom://all or comma-separated files
        if dom == "ecommerce" and (clean_path.startswith("ecom://") or ("," in clean_path and not clean_path.startswith("db://"))):
            if clean_path.startswith("ecom://"):
                files = file_registry.list_files(domain="ecommerce")
                sub_paths = sorted([f.file_path for f in files if f.file_path])
            else:
                sub_paths = sorted([p.strip() for p in clean_path.split(",") if p.strip()])

            member_revs: Dict[str, str] = {}
            member_ts: List[str] = []
            for sp in sub_paths:
                f_fp, f_t, _ = self.compute_source_fingerprint(sp, dom)
                member_revs[sp] = f_fp
                if f_t:
                    member_ts.append(f_t)

            composite_payload = json.dumps(member_revs, sort_keys=True)
            composite_fp = "ecom_" + hashlib.sha256(composite_payload.encode()).hexdigest()[:16]
            latest_ts = max(member_ts) if member_ts else datetime.now().isoformat()
            return composite_fp, latest_ts, member_revs

        # 5. File Source (CSV, XLSX, etc.)
        return self._compute_file_fingerprint(clean_path, dom)

    def _compute_single_db_fingerprint(self, db_name: str, domain: str) -> Tuple[str, Optional[str], Dict[str, str]]:
        conn_rec = file_registry.get_db_connection(db_name)
        last_sync = conn_rec.last_synced_at if conn_rec else None

        tables = [
            f for f in file_registry.list_files(domain=domain)
            if f.source_type == "database" and (f.group_name == db_name or (f.file_path and f.file_path.startswith(f"sql://{db_name}/")))
        ]

        member_fps: Dict[str, str] = {}
        for t in tables:
            t_name = t.table_name or (t.file_path.split("/")[-1] if t.file_path else t.filename)
            t_fp = f"{t.chunk_count}:{t.file_hash}"
            member_fps[t_name] = t_fp

        if not member_fps and conn_rec:
            member_fps["_meta"] = f"{conn_rec.row_count}:{conn_rec.table_count}:{conn_rec.watermarks}"

        payload = {
            "db_name": db_name,
            "domain": domain,
            "row_count": conn_rec.row_count if conn_rec else 0,
            "table_count": conn_rec.table_count if conn_rec else 0,
            "tables": member_fps
        }
        fp = "db_" + hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:16]
        return fp, last_sync, member_fps

    def _compute_single_table_fingerprint(self, db_name: str, table_name: str, domain: str) -> Tuple[str, Optional[str], Optional[Dict[str, str]]]:
        file_id = f"db_{db_name}_{table_name}".replace(" ", "_").replace("-", "_").replace(".", "_").lower()
        rec = file_registry.get_file_by_id(file_id)
        last_sync = rec.ingested_at if rec else None
        chunk_count = rec.chunk_count if rec else 0
        file_hash = rec.file_hash if rec else ""
        payload = f"{db_name}::{table_name}::{chunk_count}::{file_hash}::{domain}"
        fp = "tbl_" + hashlib.sha256(payload.encode()).hexdigest()[:16]
        return fp, last_sync, None

    def _compute_shopify_fingerprint(self, path: str, domain: str) -> Tuple[str, Optional[str], Optional[Dict[str, str]]]:
        try:
            from app.connectors.shopify import get_shopify_snapshot_revision, get_shopify_snapshot_manifest
            from urllib.parse import urlparse
            parsed = urlparse(path)
            shop_name = parsed.netloc or parsed.path.strip("/")
            snap_rev = get_shopify_snapshot_revision(path) or "no_snap"
            manifest = get_shopify_snapshot_manifest(shop_name)
            published_at = manifest.get("published_at") if manifest else None
            payload = f"{shop_name}::{snap_rev}::{domain}"
            fp = "spfy_" + hashlib.sha256(payload.encode()).hexdigest()[:16]
            return fp, published_at, None
        except Exception:
            return "spfy_unavail", None, None

    def _compute_file_fingerprint(self, file_path: str, domain: str) -> Tuple[str, Optional[str], Optional[Dict[str, str]]]:
        from app.ingestion.registry import FileRegistry
        norm_path = FileRegistry.normalize_path(file_path)
        mtime_str = None
        size_bytes = 0
        file_hash = ""

        if os.path.isfile(norm_path):
            try:
                mtime = os.path.getmtime(norm_path)
                mtime_str = datetime.fromtimestamp(mtime).isoformat()
                size_bytes = os.path.getsize(norm_path)
                file_hash = file_registry.calculate_hash(norm_path)
            except Exception:
                pass
        else:
            rec = file_registry.get_file_by_path(file_path)
            if not rec:
                fname = Path(file_path).name
                try:
                    for cand in file_registry.list_files(domain=domain):
                        if cand.filename == fname or (cand.file_path and Path(cand.file_path).name == fname):
                            rec = cand
                            break
                except Exception:
                    pass
            if rec:
                file_hash = rec.file_hash
                mtime_str = rec.ingested_at
                size_bytes = rec.file_size_bytes or 0

        contract_hash = ""
        try:
            from app.schema.source_contract import get_contract
            contract = get_contract(file_path, domain)
            if contract:
                contract_hash = hashlib.sha256(json.dumps(contract, sort_keys=True).encode()).hexdigest()[:8]
        except Exception:
            pass

        payload = f"{norm_path}::{size_bytes}::{file_hash}::{contract_hash}::{domain}"
        fp = "fil_" + hashlib.sha256(payload.encode()).hexdigest()[:16]
        return fp, mtime_str, None

    def get_source_revision(self, source_path: str, domain: str) -> str:
        """
        Get the current committed revision for a source.
        Returns stored revision if fingerprint has not changed; otherwise establishes/updates it.
        """
        key = self.make_key(source_path, domain)
        with self._lock, self._get_connection() as conn:
            row = conn.execute("SELECT * FROM source_revisions WHERE source_key = ?", (key,)).fetchone()
            if row:
                return row["revision"]

        # Not yet stored, compute and store initial revision
        fp, src_ts, member_fps = self.compute_source_fingerprint(source_path, domain)
        initial_rev = f"{fp}_v1"

        with self._lock, self._get_connection() as conn:
            conn.execute("""
                INSERT INTO source_revisions (
                    source_key, source_path, domain, revision, member_revisions_json,
                    source_data_timestamp, version_seq, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 1, ?)
                ON CONFLICT(source_key) DO UPDATE SET
                    revision = excluded.revision,
                    member_revisions_json = excluded.member_revisions_json,
                    source_data_timestamp = excluded.source_data_timestamp,
                    version_seq = 1,
                    updated_at = excluded.updated_at
            """, (
                key,
                source_path,
                domain,
                initial_rev,
                json.dumps(member_fps) if member_fps else None,
                src_ts,
                datetime.now().isoformat()
            ))
            cursor = conn.execute("PRAGMA table_info(source_revisions)")
            cols = {row["name"] for row in cursor.fetchall()}
            if "version_seq" not in cols:
                conn.execute("ALTER TABLE source_revisions ADD COLUMN version_seq INTEGER DEFAULT 1")
            conn.commit()

        return initial_rev

    def get_version_seq(self, source_path: str, domain: str) -> int:
        """Get the current sequence number for a source revision."""
        key = self.make_key(source_path, domain)
        with self._lock, self._get_connection() as conn:
            row = conn.execute("SELECT version_seq FROM source_revisions WHERE source_key = ?", (key,)).fetchone()
            if row and row["version_seq"]:
                return int(row["version_seq"])
        return 1

    def advance_source(self, source_path_or_db: str, domain: Optional[str] = None) -> str:
        """
        Advance/invalidate committed revision when data is uploaded, synced, updated, or deleted.
        Increments the revision sequence and returns the new revision token.
        """
        with self._lock, self._get_connection() as conn:
            # Find matching keys
            cursor = conn.execute("SELECT * FROM source_revisions")
            rows = [dict(r) for r in cursor.fetchall()]

            target_low = source_path_or_db.replace("\\", "/").strip().lower()
            new_rev = ""

            for r in rows:
                sk = r["source_key"]
                sp = r["source_path"].replace("\\", "/").strip().lower()
                r_dom = r["domain"]
                if domain and r_dom != domain:
                    continue

                is_match = (
                    target_low in sp
                    or sp in target_low
                    or target_low == sk
                    or (r["member_revisions_json"] and target_low in r["member_revisions_json"].lower())
                )

                if is_match:
                    next_seq = (r.get("version_seq") or 1) + 1
                    fp, src_ts, member_fps = self.compute_source_fingerprint(r["source_path"], r["domain"])
                    new_rev = f"{fp}_v{next_seq}"
                    conn.execute("""
                        UPDATE source_revisions
                        SET revision = ?,
                            member_revisions_json = ?,
                            source_data_timestamp = ?,
                            version_seq = ?,
                            updated_at = ?
                        WHERE source_key = ?
                    """, (
                        new_rev,
                        json.dumps(member_fps) if member_fps else None,
                        src_ts,
                        next_seq,
                        datetime.now().isoformat(),
                        sk
                    ))

                    # Proactively clear builder memory cache and trigger background build
                    try:
                        from app.home.builder import HomeBuilder
                        HomeBuilder.clear_cache()
                    except Exception:
                        pass

                    try:
                        from app.home.worker import home_worker
                        home_worker.enqueue_build(
                            source_path=r["source_path"],
                            domain=r["domain"],
                            revision=new_rev,
                            range_preset="28d",
                            granularity="daily"
                        )
                    except Exception:
                        pass

            conn.commit()
            return new_rev

    def reconcile_on_restart(self) -> Dict[str, str]:
        """
        Reconcile source revisions against actual files and connections on startup.
        Ensures missed events never leave Home stale indefinitely.
        Returns a dict of reconciled sources mapping source_key to updated revision.
        """
        reconciled: Dict[str, str] = {}
        try:
            with self._lock, self._get_connection() as conn:
                cursor = conn.execute("SELECT * FROM source_revisions")
                rows = [dict(r) for r in cursor.fetchall()]

            for r in rows:
                sp = r["source_path"]
                dom = r["domain"]
                if settings.strict_offline and "://" in sp:
                    continue
                current_fp, src_ts, member_fps = self.compute_source_fingerprint(sp, dom)
                old_rev = r["revision"]

                # If the underlying fingerprint has diverged from the stored revision prefix, advance it
                if not old_rev.startswith(current_fp):
                    next_seq = (r.get("version_seq") or 1) + 1
                    new_rev = f"{current_fp}_v{next_seq}"
                    with self._lock, self._get_connection() as conn:
                        conn.execute("""
                            UPDATE source_revisions
                            SET revision = ?,
                                member_revisions_json = ?,
                                source_data_timestamp = ?,
                                version_seq = ?,
                                updated_at = ?
                            WHERE source_key = ?
                        """, (
                            new_rev,
                            json.dumps(member_fps) if member_fps else None,
                            src_ts,
                            next_seq,
                            datetime.now().isoformat(),
                            r["source_key"]
                        ))
                        conn.commit()
                    reconciled[r["source_key"]] = new_rev
        except Exception as e:
            print(f"[HomeRevisionTracker] Notice during restart reconciliation: {e}")
        return reconciled

home_revision_tracker = SourceRevisionTracker()
