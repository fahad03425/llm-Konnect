"""Isolated SQLite + FTS5 store for DRAP (dra.gov.pk) regulatory reference data."""
import logging
import os
from pathlib import Path
import shutil
import sqlite3
import threading
from typing import Any, Dict, Iterable, List, Optional

from app.core.config import PROJECT_ROOT
from app.regulatory.normalization import normalize_batch, normalize_drug_name

logger = logging.getLogger(__name__)

DRAP_DB_PATH = PROJECT_ROOT / "data" / "regulatory" / "drap.sqlite3"
DRAP_SEED_PATH = Path(__file__).resolve().parent / "seed" / "drap_seed.sqlite3"
_SEED_LOCK = threading.Lock()


def _is_db_empty(db_path: Path) -> bool:
    if not db_path.exists() or db_path.stat().st_size == 0:
        return True
    try:
        with sqlite3.connect(str(db_path), timeout=5) as conn:
            tables = {
                r[0]
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            if not {"drap_documents", "drap_mrp_index", "drap_recalls"}.issubset(tables):
                return True
            total = (
                conn.execute("SELECT COUNT(*) FROM drap_documents").fetchone()[0]
                + conn.execute("SELECT COUNT(*) FROM drap_mrp_index").fetchone()[0]
                + conn.execute("SELECT COUNT(*) FROM drap_recalls").fetchone()[0]
            )
            return total == 0
    except sqlite3.Error:
        return False


def ensure_drap_seeded(
    db_path: Path = DRAP_DB_PATH,
    seed_path: Path = DRAP_SEED_PATH,
) -> bool:
    """
    On first run (when the default DRAP DB is missing or empty), atomically copy
    the bundled seed database so offline installs work immediately with zero internet.
    """
    if db_path != DRAP_DB_PATH or not seed_path.exists():
        return False
    with _SEED_LOCK:
        if not _is_db_empty(db_path):
            return False
        try:
            db_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = db_path.with_suffix(".sqlite3.seed.tmp")
            shutil.copy2(seed_path, tmp_path)
            os.replace(tmp_path, db_path)
            logger.info("Seeded local DRAP cache from %s -> %s", seed_path, db_path)
            return True
        except Exception as exc:
            logger.warning("Could not seed DRAP database from %s: %s", seed_path, exc)
            return False


def get_drap_connection(db_path: Path = DRAP_DB_PATH) -> sqlite3.Connection:
    """Open a thread-safe SQLite connection to the isolated DRAP reference DB."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn


def init_drap_schema(db_path: Path = DRAP_DB_PATH) -> None:
    """Initialize DRAP tables, B-tree indexes, and FTS5 full-text index."""
    ensure_drap_seeded(db_path)
    with get_drap_connection(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS drap_sync_meta (
                source_key TEXT PRIMARY KEY,
                url TEXT NOT NULL,
                etag TEXT,
                last_modified TEXT,
                content_hash TEXT,
                last_synced_at TEXT,
                record_count INTEGER DEFAULT 0,
                status TEXT DEFAULT 'idle'
            );

            CREATE TABLE IF NOT EXISTS drap_recalls (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                doc_id TEXT NOT NULL,
                product_name TEXT NOT NULL,
                norm_product_name TEXT NOT NULL,
                batch_no TEXT NOT NULL,
                norm_batch_no TEXT NOT NULL,
                recall_class TEXT DEFAULT 'Alert',
                alert_date TEXT,
                title TEXT NOT NULL,
                summary TEXT,
                source_url TEXT NOT NULL,
                UNIQUE(doc_id, norm_batch_no)
            );
            CREATE INDEX IF NOT EXISTS idx_drap_recalls_batch ON drap_recalls(norm_batch_no);
            CREATE INDEX IF NOT EXISTS idx_drap_recalls_prod ON drap_recalls(norm_product_name);

            CREATE TABLE IF NOT EXISTS drap_mrp_index (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_name TEXT NOT NULL,
                norm_product_name TEXT NOT NULL,
                reg_no TEXT,
                manufacturer TEXT,
                category TEXT,
                pack_size TEXT,
                mrp_pkr REAL,
                mrp_raw TEXT,
                effective_from TEXT,
                source_url TEXT NOT NULL,
                UNIQUE(product_name, reg_no, pack_size)
            );
            CREATE INDEX IF NOT EXISTS idx_drap_mrp_name ON drap_mrp_index(norm_product_name);
            CREATE INDEX IF NOT EXISTS idx_drap_mrp_reg ON drap_mrp_index(reg_no);

            CREATE TABLE IF NOT EXISTS drap_documents (
                doc_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                category TEXT NOT NULL,
                published_date TEXT,
                modified_date TEXT,
                url TEXT NOT NULL,
                sha256 TEXT NOT NULL,
                content_text TEXT NOT NULL
            );

            CREATE VIRTUAL TABLE IF NOT EXISTS drap_documents_fts USING fts5(
                doc_id UNINDEXED,
                title,
                category UNINDEXED,
                content_text,
                tokenize='porter unicode61'
            );
            """
        )


def get_drap_status(db_path: Path = DRAP_DB_PATH) -> Dict[str, Any]:
    """Return freshness metadata and record counts for the DRAP reference store."""
    init_drap_schema(db_path)
    with get_drap_connection(db_path) as conn:
        recalls = conn.execute("SELECT COUNT(*) FROM drap_recalls").fetchone()[0]
        mrps = conn.execute("SELECT COUNT(*) FROM drap_mrp_index").fetchone()[0]
        docs = conn.execute("SELECT COUNT(*) FROM drap_documents").fetchone()[0]
        sync_row = conn.execute(
            "SELECT MAX(last_synced_at) AS last_synced_at FROM drap_sync_meta WHERE status = 'ok'"
        ).fetchone()
        last_synced_at = sync_row["last_synced_at"] if sync_row else None
        sources = [
            dict(r)
            for r in conn.execute(
                "SELECT source_key, url, last_synced_at, record_count, status FROM drap_sync_meta ORDER BY source_key"
            ).fetchall()
        ]
    return {
        "available": (recalls + mrps + docs) > 0,
        "last_synced_at": last_synced_at,
        "recall_count": recalls,
        "mrp_count": mrps,
        "document_count": docs,
        "sources": sources,
    }


def get_doc_sync_markers(db_path: Path = DRAP_DB_PATH) -> Dict[str, tuple]:
    """Return {doc_id: (modified_date, has_extracted_attachment)} for fast incremental PDF skipping."""
    init_drap_schema(db_path)
    with get_drap_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT doc_id, modified_date,
                   (content_text LIKE '%[PDF Attachment:%' OR content_text LIKE '%[Image Notice:%') AS has_att
            FROM drap_documents
            """
        ).fetchall()
    return {str(r["doc_id"]): (str(r["modified_date"] or ""), bool(r["has_att"])) for r in rows}


def upsert_document(
    doc_id: str,
    title: str,
    category: str,
    published_date: str,
    modified_date: str,
    url: str,
    sha256: str,
    content_text: str,
    db_path: Path = DRAP_DB_PATH,
) -> bool:
    """Insert or update a DRAP document only if its sha256 changed. Returns True if updated."""
    init_drap_schema(db_path)
    with get_drap_connection(db_path) as conn:
        existing = conn.execute(
            "SELECT sha256 FROM drap_documents WHERE doc_id = ?", (doc_id,)
        ).fetchone()
        if existing and existing["sha256"] == sha256:
            return False
        conn.execute(
            """
            INSERT INTO drap_documents (doc_id, title, category, published_date, modified_date, url, sha256, content_text)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(doc_id) DO UPDATE SET
                title=excluded.title,
                category=excluded.category,
                published_date=excluded.published_date,
                modified_date=excluded.modified_date,
                url=excluded.url,
                sha256=excluded.sha256,
                content_text=excluded.content_text
            """,
            (doc_id, title, category, published_date, modified_date, url, sha256, content_text),
        )
        conn.execute("DELETE FROM drap_documents_fts WHERE doc_id = ?", (doc_id,))
        conn.execute(
            "INSERT INTO drap_documents_fts (doc_id, title, category, content_text) VALUES (?, ?, ?, ?)",
            (doc_id, title, category, content_text),
        )
    return True


def upsert_recalls(rows: Iterable[Dict[str, Any]], db_path: Path = DRAP_DB_PATH) -> int:
    """Store parsed DRAP batch recalls deterministically."""
    init_drap_schema(db_path)
    inserted = 0
    with get_drap_connection(db_path) as conn:
        for row in rows:
            norm_b = normalize_batch(row.get("batch_no", ""))
            norm_p = normalize_drug_name(row.get("product_name", ""))
            if not norm_b:
                continue
            conn.execute(
                """
                INSERT INTO drap_recalls (
                    doc_id, product_name, norm_product_name, batch_no, norm_batch_no,
                    recall_class, alert_date, title, summary, source_url
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(doc_id, norm_batch_no) DO UPDATE SET
                    product_name=excluded.product_name,
                    norm_product_name=excluded.norm_product_name,
                    recall_class=excluded.recall_class,
                    alert_date=excluded.alert_date,
                    title=excluded.title,
                    summary=excluded.summary,
                    source_url=excluded.source_url
                """,
                (
                    row["doc_id"],
                    row["product_name"],
                    norm_p,
                    row["batch_no"],
                    norm_b,
                    row.get("recall_class", "Alert"),
                    row.get("alert_date", ""),
                    row["title"],
                    row.get("summary", ""),
                    row["source_url"],
                ),
            )
            inserted += 1
    return inserted


def upsert_mrp_rows(rows: Iterable[Dict[str, Any]], db_path: Path = DRAP_DB_PATH) -> int:
    """Store parsed DRAP MRP entries deterministically."""
    init_drap_schema(db_path)
    inserted = 0
    with get_drap_connection(db_path) as conn:
        for row in rows:
            pname = str(row.get("product_name") or "").strip()
            if not pname:
                continue
            norm_p = normalize_drug_name(pname)
            conn.execute(
                """
                INSERT INTO drap_mrp_index (
                    product_name, norm_product_name, reg_no, manufacturer,
                    category, pack_size, mrp_pkr, mrp_raw, effective_from, source_url
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(product_name, reg_no, pack_size) DO UPDATE SET
                    norm_product_name=excluded.norm_product_name,
                    manufacturer=excluded.manufacturer,
                    category=excluded.category,
                    mrp_pkr=excluded.mrp_pkr,
                    mrp_raw=excluded.mrp_raw,
                    effective_from=excluded.effective_from,
                    source_url=excluded.source_url
                """,
                (
                    pname,
                    norm_p,
                    str(row.get("reg_no") or "").strip(),
                    str(row.get("manufacturer") or "").strip(),
                    str(row.get("category") or "").strip(),
                    str(row.get("pack_size") or "").strip(),
                    row.get("mrp_pkr"),
                    str(row.get("mrp_raw") or "").strip(),
                    str(row.get("effective_from") or "").strip(),
                    row.get("source_url", "https://e.dra.gov.pk/public/price"),
                ),
            )
            inserted += 1
    return inserted


def record_sync_meta(
    source_key: str,
    url: str,
    record_count: int,
    status: str,
    last_synced_at: str,
    etag: Optional[str] = None,
    last_modified: Optional[str] = None,
    content_hash: Optional[str] = None,
    db_path: Path = DRAP_DB_PATH,
) -> None:
    """Persist incremental sync state."""
    init_drap_schema(db_path)
    with get_drap_connection(db_path) as conn:
        conn.execute(
            """
            INSERT INTO drap_sync_meta (source_key, url, etag, last_modified, content_hash, last_synced_at, record_count, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_key) DO UPDATE SET
                url=excluded.url,
                etag=COALESCE(excluded.etag, drap_sync_meta.etag),
                last_modified=COALESCE(excluded.last_modified, drap_sync_meta.last_modified),
                content_hash=COALESCE(excluded.content_hash, drap_sync_meta.content_hash),
                last_synced_at=excluded.last_synced_at,
                record_count=excluded.record_count,
                status=excluded.status
            """,
            (source_key, url, etag, last_modified, content_hash, last_synced_at, record_count, status),
        )


def find_recalls_by_batches(batches: List[str], db_path: Path = DRAP_DB_PATH) -> List[Dict[str, Any]]:
    """Fast <5ms deterministic lookup of normalized batch numbers."""
    norms = [normalize_batch(b) for b in batches if normalize_batch(b)]
    if not norms:
        return []
    init_drap_schema(db_path)
    placeholders = ",".join("?" for _ in norms)
    with get_drap_connection(db_path) as conn:
        rows = conn.execute(
            f"SELECT * FROM drap_recalls WHERE norm_batch_no IN ({placeholders}) ORDER BY alert_date DESC",
            norms,
        ).fetchall()
    return [dict(r) for r in rows]


def search_recalls_by_text(query: str, limit: int = 8, db_path: Path = DRAP_DB_PATH) -> List[Dict[str, Any]]:
    """Search recall alerts by product name or batch token."""
    init_drap_schema(db_path)
    norm_q = normalize_drug_name(query)
    batch_q = normalize_batch(query)
    tokens = [t for t in norm_q.split() if len(t) >= 3]
    with get_drap_connection(db_path) as conn:
        if batch_q and any(c.isdigit() for c in batch_q):
            by_batch = conn.execute(
                "SELECT * FROM drap_recalls WHERE norm_batch_no = ? LIMIT ?", (batch_q, limit)
            ).fetchall()
            if by_batch:
                return [dict(r) for r in by_batch]
        if tokens:
            like_clauses = " OR ".join("norm_product_name LIKE ? OR LOWER(title) LIKE ?" for _ in tokens)
            params: List[Any] = []
            for tok in tokens:
                params.extend([f"%{tok}%", f"%{tok}%"])
            params.append(limit)
            rows = conn.execute(
                f"SELECT * FROM drap_recalls WHERE {like_clauses} ORDER BY alert_date DESC LIMIT ?",
                params,
            ).fetchall()
            if rows:
                return [dict(r) for r in rows]
        rows = conn.execute(
            "SELECT * FROM drap_recalls ORDER BY alert_date DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


_QUERY_STOPWORDS = frozenset(
    {
        "what", "which", "who", "when", "where", "how", "are", "was", "were", "has", "have",
        "had", "can", "could", "does", "did", "the", "for", "and", "with", "from", "this",
        "that", "these", "those", "about", "into", "over", "under", "check", "tell", "give",
        "show", "find", "list", "please", "official", "drap", "mrp", "price", "prices",
        "approved", "maximum", "retail", "latest", "recent", "current", "recall", "recalled",
        "recalls", "batch", "batches", "lot", "status", "alert", "alerts", "notice", "notices",
        "drug", "drugs", "medicine", "medicines", "product", "products", "sro", "guideline",
        "guidelines", "summarize", "summary", "there", "been", "say", "says",
        "vial", "pack", "bottle", "ampoule", "syringe", "box", "strip",
    }
)


def _extract_query_tokens(query: str) -> List[str]:
    norm_q = normalize_drug_name(query)
    return [t for t in norm_q.split() if len(t) >= 3 and t not in _QUERY_STOPWORDS]


def search_mrp(query: str, limit: int = 10, db_path: Path = DRAP_DB_PATH) -> List[Dict[str, Any]]:
    """Search official DRAP MRP records by medicine name or registration number."""
    init_drap_schema(db_path)
    tokens = _extract_query_tokens(query)
    haystack = "(norm_product_name || ' ' || LOWER(COALESCE(pack_size, '')))"
    with get_drap_connection(db_path) as conn:
        if tokens:
            like_clauses = " AND ".join(f"{haystack} LIKE ?" for _ in tokens)
            params: List[Any] = [f"%{t}%" for t in tokens] + [limit]
            rows = conn.execute(
                f"SELECT * FROM drap_mrp_index WHERE {like_clauses} ORDER BY product_name LIMIT ?",
                params,
            ).fetchall()
            if rows:
                return [dict(r) for r in rows]
            score_expr = " + ".join(
                f"(CASE WHEN {haystack} LIKE ? THEN 1 ELSE 0 END)" for _ in tokens
            )
            or_clauses = " OR ".join(f"{haystack} LIKE ?" for _ in tokens)
            params = [f"%{t}%" for t in tokens] + [f"%{t}%" for t in tokens] + [limit]
            rows = conn.execute(
                f"SELECT *, ({score_expr}) AS match_score FROM drap_mrp_index WHERE {or_clauses} ORDER BY match_score DESC, product_name LIMIT ?",
                params,
            ).fetchall()
            if rows:
                return [dict(r) for r in rows]
        rows = conn.execute(
            "SELECT * FROM drap_mrp_index ORDER BY effective_from DESC, product_name LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


def search_documents(query: str, limit: int = 5, db_path: Path = DRAP_DB_PATH) -> List[Dict[str, Any]]:
    """Full-text BM25 search over cached DRAP alerts, SROs, and guidelines."""
    init_drap_schema(db_path)
    tokens = _extract_query_tokens(query)
    with get_drap_connection(db_path) as conn:
        if tokens:
            fts_query = " OR ".join(f'"{t}"' for t in tokens[:8])
            try:
                rows = conn.execute(
                    """
                    SELECT d.doc_id, d.title, d.category, d.published_date, d.url, d.content_text
                    FROM drap_documents_fts f
                    JOIN drap_documents d ON d.doc_id = f.doc_id
                    WHERE drap_documents_fts MATCH ?
                    ORDER BY rank
                    LIMIT ?
                    """,
                    (fts_query, limit),
                ).fetchall()
                if rows:
                    return [dict(r) for r in rows]
            except sqlite3.OperationalError:
                pass
        rows = conn.execute(
            "SELECT doc_id, title, category, published_date, url, content_text FROM drap_documents ORDER BY published_date DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]
