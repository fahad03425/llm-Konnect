"""Local Database Auto-Discovery (Windows / Cross-Platform).

Discovers readable local databases for one-click connection in Connect Source:
  1. Local MS SQL Server / SQL Express / LocalDB instances via ODBC (`pyodbc`)
  2. Local SQLite / POS database files (`.db`, `.sqlite`, `.sqlite3`, `.stardb`)
     across bundled samples, user folders (Desktop/Documents/Downloads), and
     standard POS / Pharmacy install directories on Windows
  3. Local PostgreSQL (`127.0.0.1:5432`) and MySQL/MariaDB (`127.0.0.1:3306`)
     when listening locally with accessible credentials

Prioritizes likely pharmacy / POS databases first while filtering out browser,
OS, IDE, and LLM-Konnect internal metadata databases.
"""
from __future__ import annotations

import os
import re
import socket
import sqlite3
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from app.core.config import PROJECT_ROOT

_SQLITE_MAGIC = b"SQLite format 3\x00"
_SQLITE_EXTS = {".db", ".sqlite", ".sqlite3", ".stardb"}

_IGNORED_DIR_NAMES = {
    ".git", ".hg", ".svn", ".venv", "venv", "node_modules", "__pycache__",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", ".test-tmp", "target",
    "dist", "build", "site-packages", "windows", "winsxs", "$recycle.bin",
    "system volume information", "appdata", "google", "microsoft", "mozilla",
    "edge", "chrome", "brave", "vscode", "code", "discord", "slack", "spotify",
    "steam", "nvidia", "intel", "amd", "lenovo", "dell", "hp", "asus", "acer",
    "udc", "telemetry", "comfyui", "wondershare", "chroma", "speech", "regulatory", "seed",
}

_UUID_PREFIX_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-", re.IGNORECASE)

_IGNORED_FILENAMES = {
    "thumbs.db", "desktop.ini", "file_registry.sqlite3", "chroma.sqlite3",
    "drap_seed.sqlite3", "drap_cache.sqlite3", "home_v2.sqlite3",
    "cookies", "history", "web data", "login data", "favicons", "places.sqlite",
    "cache.db", "beatdetection.db",
}

_SYSTEM_MSSQL_DBS = {"master", "tempdb", "model", "msdb"}
_SYSTEM_PG_DBS = {"postgres", "template0", "template1"}
_SYSTEM_MYSQL_DBS = {"information_schema", "mysql", "performance_schema", "sys"}

_PHARMACY_NAME_RE = re.compile(
    r"(?:pharma\w*|med(?:icine|ical|s)?|drug|chemist|dispensar|rx|clinic|"
    r"asaan|pos|retail|inventory|sales|stock|ledger|billing|batch|expir)",
    re.IGNORECASE,
)

_PHARMACY_TABLE_HINTS = {
    "medicine", "medicines", "drug", "drugs", "pharmacy", "batch", "batches",
    "expiry", "prescription", "prescriptions", "doctor", "doctors", "patient",
    "patients", "supplier", "suppliers", "vendor", "vendors", "stock",
    "inventory", "sales", "invoice", "invoices", "tbl_21", "tbl_22", "tbl_10",
    "tbl_8", "tbl_5", "tbl_14", "tbl_salesheader", "tbl_salesdetails",
    "tbl_products", "tbl_batches", "products", "purchases", "orders",
}


def _score_pharmacy_match(name: str, path_or_server: str, tables: Sequence[str]) -> Tuple[bool, Optional[str]]:
    """Return `(is_pharmacy, match_reason)` based on DB name, path, and table names."""
    name_low = (name or "").lower()
    path_low = (path_or_server or "").lower()
    table_lows = {str(t).strip().lower() for t in tables if t}

    if any(k in name_low for k in ("pharma", "med", "drug", "chemist", "asaan", "clinic", "rx")):
        return True, f"Database name '{name}' matches pharmacy/POS pattern"
    if any(k in path_low for k in ("pharma", "asaan", "pos", "medical", "chemist", "clinic")):
        return True, "Located in a pharmacy/POS directory"

    matched_tables = sorted(
        t for t in table_lows
        if t in _PHARMACY_TABLE_HINTS or any(h in t for h in ("pharma", "med", "drug", "batch", "expir", "rx", "pos", "stock", "inv", "sale"))
    )
    if matched_tables:
        if any(h in " ".join(matched_tables) for h in ("pharma", "med", "drug", "batch", "expir", "rx", "tbl_21", "tbl_10", "inventory", "sales", "product")):
            sample = ", ".join(matched_tables[:3])
            return True, f"Contains POS/pharmacy tables ({sample})"
    if _PHARMACY_NAME_RE.search(name_low):
        return True, f"Matches retail/POS naming ('{name}')"
    return False, None


def _is_port_open(host: str, port: int, timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _is_valid_sqlite_file(path: Path) -> bool:
    try:
        if not path.is_file() or path.stat().st_size < 100:
            return False
        with path.open("rb") as fh:
            return fh.read(16) == _SQLITE_MAGIC
    except OSError:
        return False


def _inspect_sqlite_tables(path: Path) -> Optional[List[str]]:
    """Open SQLite read-only and return non-internal table names (or None if unreadable)."""
    try:
        uri = f"file:{urllib.parse.quote(str(path.resolve()))}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=1.0)
        try:
            rows = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' LIMIT 40"
            ).fetchall()
            return [str(r[0]) for r in rows if r and r[0]]
        finally:
            conn.close()
    except Exception:
        return None


def _candidate_sqlite_roots() -> List[Tuple[Path, int]]:
    """Return `(directory, max_depth)` pairs to scan quickly for SQLite/POS databases."""
    roots: List[Tuple[Path, int]] = []
    seen: Set[str] = set()

    def _add(p: Path, depth: int) -> None:
        try:
            if not p.is_dir():
                return
            key = os.path.normcase(str(p.resolve()))
            if key not in seen:
                seen.add(key)
                roots.append((p, depth))
        except OSError:
            pass

    # 1. Project bundled samples first
    _add(Path(PROJECT_ROOT) / "data" / "samples", 2)

    # 2. User workspace folders (Desktop, Documents, Downloads, OneDrive)
    #    and POS/pharmacy directories directly under the user's home folder (e.g. ~/AsaanPOS)
    home = Path.home()
    for sub in ("Desktop", "Documents", "Downloads", "OneDrive"):
        _add(home / sub, 3)
    try:
        for entry in home.iterdir():
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            low = entry.name.lower()
            if any(k in low for k in ("asaan", "starcode", "pos", "pharma", "med", "chemist", "clinic", "retail", "store", "db", "database")):
                _add(entry, 3)
    except OSError:
        pass

    # 3. Common Windows POS / Pharmacy install directories
    if os.name == "nt":
        for drive in ("C:", "D:", "E:"):
            drive_root = Path(f"{drive}\\")
            if not drive_root.is_dir():
                continue
            try:
                for entry in drive_root.iterdir():
                    if not entry.is_dir():
                        continue
                    low = entry.name.lower()
                    if any(k in low for k in ("pos", "pharma", "asaan", "med", "chemist", "clinic", "retail", "store", "db", "database", "data")):
                        _add(entry, 3)
            except OSError:
                pass
            for prog_dir in ("ProgramData", "Program Files", "Program Files (x86)"):
                base = drive_root / prog_dir
                if not base.is_dir():
                    continue
                try:
                    for entry in base.iterdir():
                        if not entry.is_dir():
                            continue
                        low = entry.name.lower()
                        if any(k in low for k in ("pos", "pharma", "asaan", "med", "chemist", "clinic", "tally", "retail")):
                            _add(entry, 3)
                except OSError:
                    pass

    return roots


def _discover_sqlite_files(max_files: int = 25) -> List[Dict[str, Any]]:
    found: List[Dict[str, Any]] = []
    seen_paths: Set[str] = set()
    internal_data = os.path.normcase(str((Path(PROJECT_ROOT) / "data").resolve()))
    samples_dir = os.path.normcase(str((Path(PROJECT_ROOT) / "data" / "samples").resolve()))

    for root, max_depth in _candidate_sqlite_roots():
        root_depth = len(root.parts)
        for dirpath, dirnames, filenames in os.walk(root, topdown=True):
            cur_path = Path(dirpath)
            cur_norm = os.path.normcase(str(cur_path))

            # Skip LLM-Konnect's own internal data folders (except data/samples)
            if cur_norm.startswith(internal_data) and not cur_norm.startswith(samples_dir):
                dirnames[:] = []
                continue

            depth = len(cur_path.parts) - root_depth
            if depth >= max_depth:
                dirnames[:] = []
            else:
                dirnames[:] = [
                    d for d in dirnames
                    if d.lower() not in _IGNORED_DIR_NAMES and not d.startswith(".")
                ]

            for fname in filenames:
                low_name = fname.lower()
                if low_name in _IGNORED_FILENAMES or _UUID_PREFIX_RE.match(fname):
                    continue
                ext = Path(fname).suffix.lower()
                if ext not in _SQLITE_EXTS:
                    continue
                full = cur_path / fname
                norm_full = os.path.normcase(str(full))
                if norm_full in seen_paths:
                    continue
                # Skip duplicate sample_pharmacy.db copies from other cloned folders
                if low_name == "sample_pharmacy.db" and not cur_norm.startswith(samples_dir):
                    continue
                if not _is_valid_sqlite_file(full):
                    continue
                tables = _inspect_sqlite_tables(full)
                if not tables:
                    continue

                seen_paths.add(norm_full)
                resolved_str = str(full.resolve()).replace("\\", "/")
                is_pharma, reason = _score_pharmacy_match(full.stem, resolved_str, tables)
                found.append({
                    "database_name": full.stem,
                    "db_type": "sqlite",
                    "server": str(full.parent).replace("\\", "/"),
                    "driver": "sqlite3",
                    "connection_string": resolved_str,
                    "is_pharmacy": is_pharma,
                    "match_reason": reason,
                    "table_count": len(tables),
                })
                if len(found) >= max_files:
                    return found
    return found


def _discover_mssql_databases() -> List[Dict[str, Any]]:
    try:
        import pyodbc
    except ImportError:
        return []

    from app.connectors.sql import get_local_mssql_instances

    drivers = [
        d for d in (pyodbc.drivers() or [])
        if "sql server" in d.lower()
    ]
    if not drivers:
        return []
    # Prefer newest ODBC Driver for SQL Server
    drivers.sort(
        key=lambda d: (
            "18" in d, "17" in d, "13" in d, "native client" in d.lower(), "odbc driver" in d.lower()
        ),
        reverse=True,
    )
    driver = drivers[0]

    instances = list(dict.fromkeys(get_local_mssql_instances()))
    found: List[Dict[str, Any]] = []
    seen: Set[Tuple[str, str]] = set()

    def _probe_instance(server: str) -> List[Dict[str, Any]]:
        local_hits: List[Dict[str, Any]] = []
        conn = None
        try:
            conn_str = (
                f"DRIVER={{{driver}}};SERVER={server};DATABASE=master;"
                "Trusted_Connection=yes;TrustServerCertificate=yes;Connection Timeout=1;"
            )
            conn = pyodbc.connect(conn_str, timeout=1)
            cur = conn.cursor()
            cur.execute("SELECT name FROM sys.databases WHERE state = 0 ORDER BY name")
            db_names = [str(row[0]) for row in cur.fetchall() if row and row[0]]
            for db_name in db_names:
                if db_name.lower() in _SYSTEM_MSSQL_DBS:
                    continue
                tables: List[str] = []
                try:
                    safe_db = db_name.replace("]", "]]")
                    cur.execute(
                        f"SELECT TOP 30 TABLE_NAME FROM [{safe_db}].INFORMATION_SCHEMA.TABLES "
                        "WHERE TABLE_TYPE = 'BASE TABLE'"
                    )
                    tables = [str(r[0]) for r in cur.fetchall() if r and r[0]]
                except Exception:
                    pass

                is_pharma, reason = _score_pharmacy_match(db_name, server, tables)
                enc_driver = urllib.parse.quote_plus(driver)
                # SQLAlchemy decodes database names, but leaves the host as written.
                enc_db = urllib.parse.quote(db_name, safe="")
                sa_url = (
                    f"mssql+pyodbc://{server}/{enc_db}"
                    f"?driver={enc_driver}&TrustServerCertificate=yes"
                )
                local_hits.append({
                    "database_name": db_name,
                    "db_type": "mssql",
                    "server": server,
                    "driver": driver,
                    "connection_string": sa_url,
                    "is_pharmacy": is_pharma,
                    "match_reason": reason,
                    "table_count": len(tables),
                })
        except Exception:
            pass
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
        return local_hits

    with ThreadPoolExecutor(max_workers=min(4, max(1, len(instances)))) as pool:
        futures = [pool.submit(_probe_instance, srv) for srv in instances]
        for fut in as_completed(futures):
            for item in fut.result():
                key = (item["server"].lower(), item["database_name"].lower())
                if key not in seen:
                    seen.add(key)
                    found.append(item)
    return found


def _discover_postgresql_databases() -> List[Dict[str, Any]]:
    if not _is_port_open("127.0.0.1", 5432, timeout=0.25):
        return []
    try:
        import psycopg
    except ImportError:
        return []

    found: List[Dict[str, Any]] = []
    for user in ("postgres", os.environ.get("USERNAME") or os.environ.get("USER") or ""):
        if not user:
            continue
        try:
            with psycopg.connect(host="127.0.0.1", port=5432, dbname="postgres", user=user, connect_timeout=1) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT datname FROM pg_database WHERE datistemplate = false ORDER BY datname")
                    for (db_name,) in cur.fetchall():
                        if str(db_name).lower() in _SYSTEM_PG_DBS:
                            continue
                        is_pharma, reason = _score_pharmacy_match(str(db_name), "localhost:5432", [])
                        found.append({
                            "database_name": str(db_name),
                            "db_type": "postgresql",
                            "server": "localhost:5432",
                            "driver": "psycopg",
                            "connection_string": f"postgresql+psycopg://{user}@localhost:5432/{db_name}",
                            "is_pharmacy": is_pharma,
                            "match_reason": reason,
                        })
            break
        except Exception:
            continue
    return found


def _discover_mysql_databases() -> List[Dict[str, Any]]:
    if not _is_port_open("127.0.0.1", 3306, timeout=0.25):
        return []
    try:
        import pymysql
    except ImportError:
        return []

    found: List[Dict[str, Any]] = []
    try:
        conn = pymysql.connect(host="127.0.0.1", port=3306, user="root", password="", connect_timeout=1)
        try:
            with conn.cursor() as cur:
                cur.execute("SHOW DATABASES")
                for (db_name,) in cur.fetchall():
                    if str(db_name).lower() in _SYSTEM_MYSQL_DBS:
                        continue
                    is_pharma, reason = _score_pharmacy_match(str(db_name), "localhost:3306", [])
                    found.append({
                        "database_name": str(db_name),
                        "db_type": "mysql",
                        "server": "localhost:3306",
                        "driver": "pymysql",
                        "connection_string": f"mysql+pymysql://root@localhost:3306/{db_name}",
                        "is_pharmacy": is_pharma,
                        "match_reason": reason,
                    })
        finally:
            conn.close()
    except Exception:
        pass
    return found


def discover_local_databases() -> List[Dict[str, Any]]:
    """Discover readable local MS SQL Server, SQLite, PostgreSQL, and MySQL databases.

    Likely pharmacy/POS databases are ranked first.
    """
    results: List[Dict[str, Any]] = []
    results.extend(_discover_mssql_databases())
    results.extend(_discover_sqlite_files())
    results.extend(_discover_postgresql_databases())
    results.extend(_discover_mysql_databases())

    # Deduplicate by (db_type, normalized connection_string)
    deduped: List[Dict[str, Any]] = []
    seen: Set[Tuple[str, str]] = set()
    for item in results:
        key = (str(item.get("db_type", "")).lower(), str(item.get("connection_string", "")).lower())
        if key not in seen:
            seen.add(key)
            deduped.append(item)

    engine_rank = {"mssql": 0, "sqlite": 1, "postgresql": 2, "mysql": 3}
    deduped.sort(
        key=lambda d: (
            0 if d.get("is_pharmacy") else 1,
            engine_rank.get(str(d.get("db_type", "")), 9),
            str(d.get("database_name", "")).lower(),
        )
    )
    # Keep all likely pharmacy databases plus at most 4 other local DBs so the UI stays clean
    pharmacy_hits = [d for d in deduped if d.get("is_pharmacy")]
    other_hits = [d for d in deduped if not d.get("is_pharmacy")][:4]
    return pharmacy_hits + other_hits
