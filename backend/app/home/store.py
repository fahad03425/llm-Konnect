"""
Store for Home Structured Facts and Published Dashboard Artifacts.

Provides:
1. Structured Facts Store: High-speed local SQLite cache of structured database tables,
   enabling Home canonical construction without Chroma dependency.
2. Published Artifact Store: Atomic storage and retrieval of published Home overviews,
   with local encryption at rest, ETag/conditional read support, and last-verified preservation.
"""

import os
import json
import sqlite3
import hashlib
import tempfile
import threading
from pathlib import Path
from typing import Dict, Any, Optional, List, Tuple
from datetime import datetime
import pandas as pd

from app.core.config import settings
from app.security.crypto import (
    encrypt_bytes,
    decrypt_bytes,
    is_encrypted_file,
    open_readonly_sqlite,
    invalidate_sqlite_cache,
)
from app.home.revisions import home_revision_tracker

class StructuredFactsStore:
    """Stores structured tables for SQL databases locally in AES-256-GCM encrypted SQLite files outside Chroma."""

    def __init__(self, root_dir: Optional[str] = None):
        if root_dir is None:
            base = Path(settings.storage_dir) / "home_facts"
        else:
            base = Path(root_dir)
        base.mkdir(parents=True, exist_ok=True)
        self.root_dir = base
        self._lock = threading.Lock()

    def _safe_name(self, db_name: str) -> str:
        return "".join(c for c in db_name if c.isalnum() or c in ("_", "-")).lower()

    def _enc_db_file(self, db_name: str) -> Path:
        return self.root_dir / f"{self._safe_name(db_name)}.sqlite3.enc"

    def _plain_db_file(self, db_name: str) -> Path:
        return self.root_dir / f"{self._safe_name(db_name)}.sqlite3"

    def _db_file(self, db_name: str) -> Path:
        """Return the active on-disk path for `db_name` (preferring encrypted `.sqlite3.enc`)."""
        enc = self._enc_db_file(db_name)
        if enc.is_file():
            return enc
        plain = self._plain_db_file(db_name)
        if plain.is_file():
            return plain
        return enc if getattr(settings, "encryption_enabled", True) else plain

    resolve_db_path = _db_file

    def _remove_plaintext_sidecars(self, plain_path: Path) -> None:
        for p in (plain_path, Path(f"{plain_path}-wal"), Path(f"{plain_path}-shm")):
            if p.is_file():
                try:
                    p.unlink()
                except OSError:
                    pass

    def _write_encrypted_conn(self, db_name: str, conn: sqlite3.Connection) -> Path:
        """Serialize an in-memory SQLite DB, encrypt with AES-256-GCM, and atomically write `.sqlite3.enc`."""
        raw_bytes = conn.serialize()
        enc_bytes = encrypt_bytes(raw_bytes)
        target = self._enc_db_file(db_name)
        fd, tmp_path = tempfile.mkstemp(dir=str(self.root_dir), suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(enc_bytes)
            os.replace(tmp_path, str(target))
        finally:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
        invalidate_sqlite_cache(target)
        plain = self._plain_db_file(db_name)
        if plain.is_file():
            invalidate_sqlite_cache(plain)
            self._remove_plaintext_sidecars(plain)
        return target

    def has_db_facts(self, db_name: str) -> bool:
        return self._enc_db_file(db_name).is_file() or self._plain_db_file(db_name).is_file()

    def list_tables(self, db_name: str) -> List[str]:
        path = self._db_file(db_name)
        if not path.is_file():
            return []
        try:
            conn = open_readonly_sqlite(path, timeout=10.0)
            try:
                cursor = conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
                return [r[0] for r in cursor.fetchall()]
            finally:
                conn.close()
        except Exception:
            return []

    def save_table(self, db_name: str, table_name: str, df: pd.DataFrame):
        """Save a single structured table into the local encrypted facts database."""
        if df.empty:
            return
        use_enc = bool(getattr(settings, "encryption_enabled", True))
        with self._lock:
            if not use_enc:
                path = self._plain_db_file(db_name)
                conn = sqlite3.connect(str(path), timeout=30.0)
                try:
                    conn.execute("PRAGMA journal_mode=WAL;")
                    df.to_sql(table_name, conn, if_exists="replace", index=False)
                    conn.commit()
                finally:
                    conn.close()
                invalidate_sqlite_cache(path)
                return

            # Hydrate any existing encrypted or legacy plaintext DB into memory,
            # update the table, and write an encrypted `.sqlite3.enc` atomically.
            mem = sqlite3.connect(":memory:", timeout=30.0)
            try:
                existing = self._db_file(db_name)
                if existing.is_file():
                    if is_encrypted_file(str(existing)):
                        raw = decrypt_bytes(existing.read_bytes(), allow_passthrough=False)
                        mem.deserialize(raw)
                    else:
                        disk_conn = sqlite3.connect(str(existing), timeout=15.0)
                        try:
                            disk_conn.backup(mem)
                        finally:
                            disk_conn.close()
                df.to_sql(table_name, mem, if_exists="replace", index=False)
                mem.commit()
                self._write_encrypted_conn(db_name, mem)
            finally:
                mem.close()

    def read_table(self, db_name: str, table_name: str) -> Optional[pd.DataFrame]:
        path = self._db_file(db_name)
        if not path.is_file():
            return None
        try:
            conn = open_readonly_sqlite(path, timeout=15.0)
            try:
                return pd.read_sql(f'SELECT * FROM "{table_name}"', conn)
            finally:
                conn.close()
        except Exception:
            return None

    load_table = read_table

    def read_all_tables(self, db_name: str) -> Dict[str, pd.DataFrame]:
        path = self._db_file(db_name)
        if not path.is_file():
            return {}
        tables = self.list_tables(db_name)
        result: Dict[str, pd.DataFrame] = {}
        try:
            conn = open_readonly_sqlite(path, timeout=30.0)
            try:
                for tbl in tables:
                    try:
                        result[tbl] = pd.read_sql(f'SELECT * FROM "{tbl}"', conn)
                    except Exception:
                        pass
            finally:
                conn.close()
        except Exception:
            pass
        return result

    def migrate_plaintext_dbs(self) -> Dict[str, Any]:
        """Encrypt any legacy plaintext `.sqlite3` files in `home_facts` and clean up plaintext caches."""
        migrated: List[str] = []
        errors: List[str] = []
        with self._lock:
            for p in sorted(self.root_dir.glob("*.sqlite3")):
                if not p.is_file():
                    continue
                if is_encrypted_file(str(p)):
                    continue
                db_name = p.stem
                try:
                    mem = sqlite3.connect(":memory:", timeout=30.0)
                    try:
                        disk_conn = sqlite3.connect(str(p), timeout=15.0)
                        try:
                            disk_conn.backup(mem)
                        finally:
                            disk_conn.close()
                        self._write_encrypted_conn(db_name, mem)
                    finally:
                        mem.close()
                    migrated.append(p.name)
                except Exception as exc:
                    errors.append(f"{p.name}: {exc}")

            # Remove any stale plaintext tabular SQLite caches (now written as .sqlite3.enc)
            tab_cache = self.root_dir / "_tabular_cache"
            if tab_cache.is_dir():
                for p in sorted(tab_cache.glob("*.sqlite3")):
                    if p.is_file() and not is_encrypted_file(str(p)):
                        try:
                            invalidate_sqlite_cache(p)
                            p.unlink()
                            migrated.append(f"_tabular_cache/{p.name}")
                        except OSError as exc:
                            errors.append(f"_tabular_cache/{p.name}: {exc}")
        return {"migrated": migrated, "errors": errors}

    def get_encryption_stats(self) -> Dict[str, int]:
        """Inspect actual files on disk inside `home_facts` (including `_tabular_cache`)."""
        enc = 0
        unenc = 0
        for p in self.root_dir.rglob("*.sqlite3*"):
            if not p.is_file():
                continue
            if p.name.endswith(("-wal", "-shm", ".tmp")):
                continue
            if is_encrypted_file(str(p)):
                enc += 1
            else:
                unenc += 1
        return {"encrypted": enc, "unencrypted": unenc}

    def backfill_db_facts(self, db_name: str) -> bool:
        """
        Lazily backfill structured facts for a registered database connector.
        Reads tables using SQLConnector and populates the local facts SQLite.
        """
        from app.ingestion.registry import file_registry
        from app.connectors.sql import SQLConnector

        conn_rec = file_registry.get_db_connection(db_name)
        if not conn_rec:
            return False

        try:
            connector = SQLConnector(conn_rec.connection_string, db_type=conn_rec.db_type)
            tables = connector.list_tables()
            for tbl in tables:
                df = connector.fetch(table_or_query=tbl)
                if df is not None and not df.empty:
                    self.save_table(db_name, tbl, df)
            return True
        except Exception as e:
            print(f"[StructuredFactsStore] Backfill error for {db_name}: {e}")
            return False


class PublishedArtifactStore:
    """Stores and serves atomic published Home overview artifacts."""

    def __init__(self, root_dir: Optional[str] = None):
        if root_dir is None:
            base = Path(settings.storage_dir) / "home_artifacts"
        else:
            base = Path(root_dir)
        base.mkdir(parents=True, exist_ok=True)
        self.root_dir = base
        self._lock = threading.Lock()
        self._mem_cache: Dict[str, Dict[str, Any]] = {}
        self.meta_db_path = str(self.root_dir / "artifacts_meta.sqlite3")
        self._init_meta_db()

    def _init_meta_db(self):
        with self._lock, sqlite3.connect(self.meta_db_path) as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("""
                CREATE TABLE IF NOT EXISTS published_artifacts (
                    artifact_key TEXT PRIMARY KEY,
                    source_path TEXT NOT NULL,
                    domain TEXT NOT NULL,
                    revision TEXT NOT NULL,
                    range_preset TEXT NOT NULL,
                    granularity TEXT NOT NULL,
                    artifact_file TEXT NOT NULL,
                    source_data_timestamp TEXT,
                    published_at TEXT NOT NULL,
                    total_revenue REAL,
                    is_valid INTEGER DEFAULT 1
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS last_verified_artifacts (
                    source_domain_key TEXT PRIMARY KEY,
                    artifact_key TEXT NOT NULL,
                    source_path TEXT NOT NULL,
                    domain TEXT NOT NULL,
                    revision TEXT NOT NULL,
                    published_at TEXT NOT NULL
                )
            """)
            conn.commit()

    @staticmethod
    def make_key(domain: str, source_path: str, revision: str, range_preset: str, granularity: str) -> str:
        clean_path = (source_path or "").replace("\\", "/").strip().lower()
        raw = f"{domain.strip().lower()}::{clean_path}::{revision}::{range_preset}::{granularity}"
        return hashlib.sha256(raw.encode()).hexdigest()

    @staticmethod
    def make_source_domain_key(domain: str, source_path: str, range_preset: str = "28d", granularity: str = "daily") -> str:
        clean_path = (source_path or "").replace("\\", "/").strip().lower()
        return f"{domain.strip().lower()}::{clean_path}::{range_preset}::{granularity}"

    @staticmethod
    def compute_etag(artifact: Dict[str, Any]) -> str:
        rev = artifact.get("revision") or ""
        range_preset = artifact.get("range_preset") or "28d"
        granularity = artifact.get("granularity") or "daily"
        return f'"{rev}_{range_preset}_{granularity}"'

    def get_published(self, domain: str, source_path: str, revision: str, range_preset: str = "28d", granularity: str = "daily") -> Optional[Dict[str, Any]]:
        """Retrieve the exact published artifact for this pinned revision and range."""
        key = self.make_key(domain, source_path, revision, range_preset, granularity)
        with self._lock:
            cached = self._mem_cache.get(key)
            if cached is not None:
                return dict(cached)

        with self._lock, sqlite3.connect(self.meta_db_path) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT artifact_file FROM published_artifacts WHERE artifact_key = ?", (key,)).fetchone()
            if not row:
                return None
            artifact_file = self.root_dir / row["artifact_file"]

        if not artifact_file.is_file():
            return None

        try:
            raw_bytes = artifact_file.read_bytes()
            if getattr(settings, "encryption_enabled", True):
                try:
                    raw_bytes = decrypt_bytes(raw_bytes)
                except Exception:
                    pass  # Fallback to plain if not encrypted
            data = json.loads(raw_bytes.decode("utf-8"))
            data["status"] = "published"
            data["is_stale"] = False
            with self._lock:
                self._mem_cache[key] = data
            return data
        except Exception:
            return None

    def get_last_verified(self, domain: str, source_path: str, range_preset: str = "28d", granularity: str = "daily") -> Optional[Dict[str, Any]]:
        """Retrieve the most recent verified published artifact for this source and range preset."""
        src_key = self.make_source_domain_key(domain, source_path, range_preset, granularity)
        with self._lock, sqlite3.connect(self.meta_db_path) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT artifact_key FROM last_verified_artifacts WHERE source_domain_key = ?", (src_key,)).fetchone()
            if not row:
                return None
            art_key = row["artifact_key"]

            row_art = conn.execute("SELECT artifact_file FROM published_artifacts WHERE artifact_key = ?", (art_key,)).fetchone()
            if not row_art:
                return None
            artifact_file = self.root_dir / row_art["artifact_file"]

        if not artifact_file.is_file():
            return None

        try:
            raw_bytes = artifact_file.read_bytes()
            if getattr(settings, "encryption_enabled", True):
                try:
                    raw_bytes = decrypt_bytes(raw_bytes)
                except Exception:
                    pass
            data = json.loads(raw_bytes.decode("utf-8"))
            data["is_stale"] = True
            return data
        except Exception:
            return None

    def publish_artifact(
        self,
        domain: str,
        source_path: str,
        pinned_revision: str,
        range_preset: str,
        granularity: str,
        artifact_data: Dict[str, Any]
    ) -> bool:
        """
        Atomically publish a verified artifact for the pinned revision.
        Rejects publication if the source has been modified (current revision != pinned_revision).
        """
        current_rev = home_revision_tracker.get_source_revision(source_path, domain)
        if current_rev != pinned_revision:
            # Revision changed while building; reject stale publication!
            return False

        key = self.make_key(domain, source_path, pinned_revision, range_preset, granularity)
        filename = f"{key}.artifact.json"
        target_path = self.root_dir / filename

        # Ensure metadata is in artifact
        artifact_data["revision"] = pinned_revision
        artifact_data["domain"] = domain
        artifact_data["source_path"] = source_path
        artifact_data["range_preset"] = range_preset
        artifact_data["granularity"] = granularity
        published_at = datetime.now().isoformat()
        artifact_data["published_at"] = published_at

        # Serialize and optionally encrypt
        json_bytes = json.dumps(artifact_data, indent=2).encode("utf-8")
        if getattr(settings, "encryption_enabled", True):
            write_bytes = encrypt_bytes(json_bytes)
        else:
            write_bytes = json_bytes

        # Atomic file write via temp file + replace
        fd, tmp_path = tempfile.mkstemp(dir=str(self.root_dir), suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(write_bytes)
            os.replace(tmp_path, str(target_path))
        finally:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass

        # Update metadata database
        src_ts = artifact_data.get("source_data_timestamp")
        tot_rev = artifact_data.get("figures", {}).get("kpis", {}).get("total_revenue", {}).get("value")
        src_key = self.make_source_domain_key(domain, source_path, range_preset, granularity)

        with self._lock, sqlite3.connect(self.meta_db_path) as conn:
            conn.execute("""
                INSERT INTO published_artifacts (
                    artifact_key, source_path, domain, revision, range_preset, granularity,
                    artifact_file, source_data_timestamp, published_at, total_revenue, is_valid
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                ON CONFLICT(artifact_key) DO UPDATE SET
                    artifact_file = excluded.artifact_file,
                    source_data_timestamp = excluded.source_data_timestamp,
                    published_at = excluded.published_at,
                    total_revenue = excluded.total_revenue,
                    is_valid = 1
            """, (key, source_path, domain, pinned_revision, range_preset, granularity, filename, src_ts, published_at, tot_rev))

            conn.execute("""
                INSERT INTO last_verified_artifacts (
                    source_domain_key, artifact_key, source_path, domain, revision, published_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_domain_key) DO UPDATE SET
                    artifact_key = excluded.artifact_key,
                    revision = excluded.revision,
                    published_at = excluded.published_at
            """, (src_key, key, source_path, domain, pinned_revision, published_at))

            conn.commit()

        with self._lock:
            self._mem_cache[key] = dict(artifact_data)

        return True

    publish = publish_artifact


home_facts_store = StructuredFactsStore()
home_artifact_store = PublishedArtifactStore()

