"""
LLM-Konnect Unified Local Database Inspector (Read-Only)

Browse all local databases in one place:
- Plain SQLite databases (registry, DRAP, revisions, artifacts, samples)
- AES-256-GCM encrypted SQLite caches (.sqlite3.enc) hydrated in-memory only
- ChromaDB vector store collections & documents
- Registered external SQL database connections (credentials masked)

Strictly read-only and bound to 127.0.0.1.
"""

from __future__ import annotations

import os
import re
import sqlite3
import sys
import threading
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
import uvicorn

from app.security.crypto import open_readonly_sqlite, is_encrypted_file

app = FastAPI(title="LLM-Konnect Unified DB Inspector (Read-Only)")

# ---------------------------------------------------------------------------
# Database Discovery
# ---------------------------------------------------------------------------

def _safe_id(rel_path: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "__", rel_path.replace("\\", "/"))


def discover_databases() -> List[Dict[str, Any]]:
    """Discover all plain & encrypted SQLite databases in the workspace."""
    candidates: List[tuple[str, str, Path]] = [
        ("App Metadata", "File Registry & Connections", PROJECT_ROOT / "data" / "file_registry.sqlite3"),
        ("App Metadata", "Home Revisions", BACKEND_DIR / "data" / "storage" / "home_revisions.sqlite3"),
        ("App Metadata", "Cached Artifacts Meta", BACKEND_DIR / "data" / "storage" / "home_artifacts" / "artifacts_meta.sqlite3"),
        ("Regulatory (DRAP)", "DRAP Recalls & MRP", PROJECT_ROOT / "data" / "regulatory" / "drap.sqlite3"),
        ("Regulatory (DRAP)", "DRAP Seed DB", BACKEND_DIR / "app" / "regulatory" / "seed" / "drap_seed.sqlite3"),
        ("Vector Store (ChromaDB)", "ChromaDB SQLite Backend", BACKEND_DIR / "chroma" / "chroma.sqlite3"),
        ("Samples", "Sample Pharmacy DB", PROJECT_ROOT / "data" / "samples" / "sample_pharmacy.db"),
    ]

    # Discover encrypted (and any plaintext) POS fact caches
    home_facts_dir = BACKEND_DIR / "data" / "storage" / "home_facts"
    if home_facts_dir.exists():
        for p in sorted(home_facts_dir.glob("*.sqlite3*")):
            if p.is_file():
                label = p.name.replace(".sqlite3.enc", "").replace(".sqlite3", "")
                candidates.append(("Encrypted POS Caches", label, p))
        tab_dir = home_facts_dir / "_tabular_cache"
        if tab_dir.exists():
            for p in sorted(tab_dir.glob("*.sqlite3*")):
                if p.is_file():
                    label = p.name.replace(".sqlite3.enc", "").replace(".sqlite3", "")
                    if len(label) > 36:
                        label = label[:33] + "..."
                    candidates.append(("Encrypted Tabular Caches", label, p))

    seen_paths = set()
    results: List[Dict[str, Any]] = []
    for group, label, path in candidates:
        if not path.exists() or not path.is_file():
            continue
        resolved = str(path.resolve())
        if resolved in seen_paths:
            continue
        seen_paths.add(resolved)
        rel = str(path.relative_to(PROJECT_ROOT)).replace("\\", "/")
        enc = is_encrypted_file(str(path))
        size_kb = round(path.stat().st_size / 1024.0, 1)
        results.append(
            {
                "id": _safe_id(rel),
                "group": group,
                "label": label,
                "rel_path": rel,
                "abs_path": resolved,
                "encrypted": enc,
                "size_kb": size_kb,
            }
        )
    return results


def _get_db_entry(db_id: str) -> Dict[str, Any]:
    for entry in discover_databases():
        if entry["id"] == db_id:
            return entry
    raise HTTPException(status_code=404, detail=f"Database '{db_id}' not found")


def _mask_connection_string(raw: str) -> str:
    if not raw:
        return ""
    if str(raw).startswith("enc:"):
        return "[Encrypted credential — stored safely in file_registry]"
    return re.sub(r"://([^:/@]+):([^@]+)@", r"://\1:****@", str(raw))


def _serialize_cell(val: Any) -> Any:
    if val is None or isinstance(val, (int, float, bool)):
        return val
    if isinstance(val, bytes):
        return f"<BLOB {len(val)} bytes>"
    s = str(val)
    if len(s) > 400:
        return s[:400] + "…"
    return s


# ---------------------------------------------------------------------------
# API Endpoints (Strictly Read-Only)
# ---------------------------------------------------------------------------

@app.get("/api/databases")
def list_databases() -> Dict[str, Any]:
    dbs = discover_databases()
    external_connections: List[Dict[str, Any]] = []
    reg_path = PROJECT_ROOT / "data" / "file_registry.sqlite3"
    if reg_path.exists():
        try:
            conn = open_readonly_sqlite(reg_path)
            try:
                cur = conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='db_connections'"
                )
                if cur.fetchone():
                    rows = conn.execute("SELECT * FROM db_connections").fetchall()
                    cols = [d[0] for d in conn.execute("SELECT * FROM db_connections LIMIT 0").description]
                    for r in rows:
                        rec = dict(zip(cols, r))
                        if "connection_string" in rec:
                            rec["connection_string"] = _mask_connection_string(rec["connection_string"])
                        external_connections.append({k: _serialize_cell(v) for k, v in rec.items()})
            finally:
                conn.close()
        except Exception as exc:
            external_connections.append({"error": str(exc)})

    # ChromaDB collections summary (read-only from chroma.sqlite3)
    chroma_collections: List[Dict[str, Any]] = []
    chroma_path = BACKEND_DIR / "chroma" / "chroma.sqlite3"
    if chroma_path.exists():
        try:
            conn = open_readonly_sqlite(chroma_path)
            try:
                rows = conn.execute(
                    """
                    SELECT c.id, c.name, COUNT(e.id) AS doc_count
                    FROM collections c
                    LEFT JOIN segments s ON s.collection = c.id AND s.scope = 'METADATA'
                    LEFT JOIN embeddings e ON e.segment_id = s.id
                    GROUP BY c.id, c.name
                    ORDER BY doc_count DESC, c.name ASC
                    """
                ).fetchall()
                for cid, cname, cnt in rows:
                    chroma_collections.append({"id": cid, "name": cname, "count": int(cnt or 0)})
            finally:
                conn.close()
        except Exception as exc:
            chroma_collections.append({"id": "err", "name": f"Chroma read error: {exc}", "count": 0})

    return {
        "databases": dbs,
        "external_connections": external_connections,
        "chroma_collections": chroma_collections,
    }


@app.get("/api/databases/{db_id}/tables")
def list_tables(db_id: str) -> Dict[str, Any]:
    entry = _get_db_entry(db_id)
    try:
        conn = open_readonly_sqlite(entry["abs_path"])
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to open database: {exc}") from exc

    tables: List[Dict[str, Any]] = []
    try:
        rows = conn.execute(
            "SELECT name, type FROM sqlite_master WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
        for tname, ttype in rows:
            quoted = '"' + str(tname).replace('"', '""') + '"'
            try:
                cnt = conn.execute(f"SELECT COUNT(*) FROM {quoted}").fetchone()[0]
            except Exception:
                cnt = None
            tables.append({"name": tname, "type": ttype, "row_count": cnt})
    finally:
        conn.close()

    return {"database": entry, "tables": tables}


@app.get("/api/databases/{db_id}/tables/{table_name}")
def read_table_rows(
    db_id: str,
    table_name: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    search: str = Query(""),
) -> Dict[str, Any]:
    entry = _get_db_entry(db_id)
    conn = open_readonly_sqlite(entry["abs_path"])
    try:
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type IN ('table', 'view') AND name = ?",
            (table_name,),
        ).fetchone()
        if not exists:
            raise HTTPException(status_code=404, detail=f"Table '{table_name}' not found")

        quoted = '"' + table_name.replace('"', '""') + '"'
        col_info = conn.execute(f"PRAGMA table_info({quoted})").fetchall()
        columns = [c[1] for c in col_info]
        col_types = {c[1]: c[2] for c in col_info}

        where_clause = ""
        params: List[Any] = []
        if search.strip() and columns:
            like_val = f"%{search.strip()}%"
            conds = []
            for col in columns:
                qcol = '"' + col.replace('"', '""') + '"'
                conds.append(f"CAST({qcol} AS TEXT) LIKE ?")
                params.append(like_val)
            where_clause = " WHERE " + " OR ".join(conds)

        total = conn.execute(f"SELECT COUNT(*) FROM {quoted}{where_clause}", params).fetchone()[0]
        offset = (page - 1) * page_size
        cur = conn.execute(
            f"SELECT * FROM {quoted}{where_clause} LIMIT ? OFFSET ?",
            [*params, page_size, offset],
        )
        rows = [[_serialize_cell(v) for v in row] for row in cur.fetchall()]
    finally:
        conn.close()

    return {
        "database": entry,
        "table": table_name,
        "columns": columns,
        "column_types": col_types,
        "total_rows": total,
        "page": page,
        "page_size": page_size,
        "rows": rows,
    }


@app.get("/api/chroma/collections/{collection_id}")
def read_chroma_collection(
    collection_id: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    search: str = Query(""),
) -> Dict[str, Any]:
    chroma_path = BACKEND_DIR / "chroma" / "chroma.sqlite3"
    if not chroma_path.exists():
        raise HTTPException(status_code=404, detail="ChromaDB file not found")

    conn = open_readonly_sqlite(chroma_path)
    try:
        col_row = conn.execute(
            "SELECT id, name FROM collections WHERE id = ?", (collection_id,)
        ).fetchone()
        if not col_row:
            raise HTTPException(status_code=404, detail="Collection not found")

        seg_row = conn.execute(
            "SELECT id FROM segments WHERE collection = ? AND scope = 'METADATA' LIMIT 1",
            (collection_id,),
        ).fetchone()
        if not seg_row:
            return {"collection": col_row[1], "total_rows": 0, "page": page, "page_size": page_size, "columns": ["embedding_id", "document", "metadata"], "rows": []}

        seg_id = seg_row[0]
        params: List[Any] = [seg_id]
        search_sql = ""
        if search.strip():
            search_sql = """
                AND EXISTS (
                    SELECT 1 FROM embedding_metadata ems
                    WHERE ems.id = e.id AND CAST(ems.string_value AS TEXT) LIKE ?
                )
            """
            params.append(f"%{search.strip()}%")

        total = conn.execute(
            f"SELECT COUNT(*) FROM embeddings e WHERE e.segment_id = ? {search_sql}",
            params,
        ).fetchone()[0]

        offset = (page - 1) * page_size
        emb_rows = conn.execute(
            f"SELECT e.id, e.embedding_id FROM embeddings e WHERE e.segment_id = ? {search_sql} ORDER BY e.id DESC LIMIT ? OFFSET ?",
            [*params, page_size, offset],
        ).fetchall()

        result_rows = []
        for internal_id, ext_id in emb_rows:
            meta_rows = conn.execute(
                "SELECT key, string_value, int_value, float_value, bool_value FROM embedding_metadata WHERE id = ?",
                (internal_id,),
            ).fetchall()
            doc_text = ""
            meta_parts = []
            for k, sv, iv, fv, bv in meta_rows:
                val = sv if sv is not None else (iv if iv is not None else (fv if fv is not None else bv))
                if k == "chroma:document":
                    doc_text = _serialize_cell(val)
                else:
                    meta_parts.append(f"{k}={val}")
            result_rows.append([ext_id, doc_text, " · ".join(meta_parts)])
    finally:
        conn.close()

    return {
        "collection": col_row[1],
        "total_rows": total,
        "page": page,
        "page_size": page_size,
        "columns": ["embedding_id", "document", "metadata"],
        "rows": result_rows,
    }


class SqlQueryRequest(BaseModel):
    sql: str


@app.post("/api/databases/{db_id}/query")
def run_readonly_query(db_id: str, req: SqlQueryRequest) -> Dict[str, Any]:
    sql = (req.sql or "").strip()
    if not sql:
        raise HTTPException(status_code=400, detail="Query is empty")
    first_word = re.split(r"\s+", sql.lstrip("("))[0].upper()
    if first_word not in {"SELECT", "PRAGMA", "WITH", "EXPLAIN"}:
        raise HTTPException(status_code=400, detail="Only read-only SELECT / WITH / PRAGMA queries are allowed.")

    entry = _get_db_entry(db_id)
    conn = open_readonly_sqlite(entry["abs_path"])
    try:
        conn.execute("PRAGMA query_only = ON")
        cur = conn.execute(sql)
        cols = [d[0] for d in (cur.description or [])]
        fetched = cur.fetchmany(201)
        truncated = len(fetched) > 200
        rows = [[_serialize_cell(v) for v in r] for r in fetched[:200]]
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        conn.close()

    return {"columns": cols, "rows": rows, "truncated": truncated}


# ---------------------------------------------------------------------------
# Single-Page Local Inspector UI
# ---------------------------------------------------------------------------

HTML_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>LLM-Konnect — Unified Local DB Inspector</title>
<style>
  :root {
    --bg: #eef4f1;
    --surface: #ffffff;
    --subtle: #f5f9f7;
    --border: #d9e4de;
    --ink: #142b26;
    --muted: #4d655e;
    --accent: #0f9d58;
    --accent-bg: #e6f4ea;
    --accent-border: #a8dab5;
    --amber-bg: #fef7e0;
    --amber-ink: #92400e;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; font-family: 'Segoe UI', system-ui, -apple-system, sans-serif;
    background: var(--bg); color: var(--ink); height: 100vh; display: flex; flex-direction: column;
  }
  header {
    background: var(--surface); border-bottom: 1px solid var(--border);
    padding: 12px 20px; display: flex; align-items: center; justify-content: space-between; gap: 12px;
  }
  header h1 { margin: 0; font-size: 1.08rem; display: flex; align-items: center; gap: 8px; }
  .badge {
    font-size: 0.72rem; font-weight: 700; padding: 2px 8px; border-radius: 999px;
    background: var(--accent-bg); color: var(--accent); border: 1px solid var(--accent-border);
  }
  .badge.enc { background: var(--amber-bg); color: var(--amber-ink); border-color: #fdd663; }
  .layout { display: flex; flex: 1; min-height: 0; }
  aside {
    width: 310px; background: var(--surface); border-right: 1px solid var(--border);
    overflow-y: auto; padding: 14px; flex-shrink: 0;
  }
  .group-title {
    font-size: 0.72rem; font-weight: 700; text-transform: uppercase; letter-spacing: 0.05em;
    color: var(--muted); margin: 14px 0 6px; padding-left: 6px;
  }
  .group-title:first-child { margin-top: 0; }
  .db-item {
    width: 100%; text-align: left; border: 1px solid transparent; background: transparent;
    padding: 8px 10px; border-radius: 10px; cursor: pointer; display: flex; flex-direction: column; gap: 3px;
    margin-bottom: 4px; color: var(--ink);
  }
  .db-item:hover { background: var(--subtle); }
  .db-item.active { background: var(--accent-bg); border-color: var(--accent-border); }
  .db-item-top { display: flex; align-items: center; justify-content: space-between; gap: 6px; font-weight: 600; font-size: 0.88rem; }
  .db-item-meta { font-size: 0.75rem; color: var(--muted); }
  main { flex: 1; display: flex; flex-direction: column; min-width: 0; overflow: hidden; padding: 16px 20px; gap: 14px; }
  .card {
    background: var(--surface); border: 1px solid var(--border); border-radius: 14px;
    padding: 14px 16px; box-shadow: 0 1px 3px rgba(0,0,0,0.04);
  }
  .tables-bar { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }
  .table-chip {
    border: 1px solid var(--border); background: var(--subtle); color: var(--ink);
    padding: 6px 11px; border-radius: 999px; font-size: 0.84rem; font-weight: 600; cursor: pointer;
    display: inline-flex; align-items: center; gap: 6px;
  }
  .table-chip:hover { border-color: var(--accent-border); }
  .table-chip.active { background: var(--accent); color: #fff; border-color: var(--accent); }
  .table-chip .cnt { font-size: 0.75rem; opacity: 0.8; }
  .toolbar { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; margin-bottom: 10px; }
  input[type="search"], textarea {
    border: 1px solid var(--border); border-radius: 8px; padding: 7px 11px;
    font-family: inherit; font-size: 0.88rem; color: var(--ink); background: var(--surface);
  }
  input[type="search"] { min-width: 260px; }
  .btn {
    border: 1px solid var(--border); background: var(--surface); color: var(--ink);
    padding: 6px 12px; border-radius: 8px; font-size: 0.84rem; font-weight: 600; cursor: pointer;
  }
  .btn.primary { background: var(--accent); color: #fff; border-color: var(--accent); }
  .btn:disabled { opacity: 0.5; cursor: not-allowed; }
  .data-card { flex: 1; display: flex; flex-direction: column; min-height: 0; }
  .table-wrap { flex: 1; overflow: auto; border: 1px solid var(--border); border-radius: 10px; }
  table { width: 100%; border-collapse: collapse; font-size: 0.85rem; }
  th, td { padding: 8px 10px; border-bottom: 1px solid var(--border); text-align: left; vertical-align: top; }
  th { position: sticky; top: 0; background: var(--subtle); font-weight: 700; white-space: nowrap; }
  tr:hover td { background: #fafdfb; }
  .sql-box { display: flex; gap: 8px; margin-top: 10px; align-items: flex-start; }
  .sql-box textarea { flex: 1; min-height: 42px; max-height: 110px; font-family: Consolas, monospace; font-size: 0.84rem; }
  .error { color: #b91c1c; background: #fef2f2; border: 1px solid #fecaca; padding: 8px 12px; border-radius: 8px; font-size: 0.86rem; }
  .empty { color: var(--muted); padding: 24px; text-align: center; font-size: 0.92rem; }
</style>
</head>
<body>
<header>
  <h1>
    LLM-Konnect Unified DB Inspector
    <span class="badge">Read-Only · Local</span>
  </h1>
  <button class="btn" onclick="loadCatalog()">Refresh Databases</button>
</header>
<div class="layout">
  <aside id="sidebar"><div class="empty">Loading databases…</div></aside>
  <main>
    <div class="card" id="headerCard">
      <div class="empty">Select any SQLite database, encrypted .enc cache, ChromaDB collection, or external connection on the left.</div>
    </div>
    <div class="card data-card" id="dataCard" style="display:none;">
      <div class="toolbar">
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
          <strong id="activeTitle"></strong>
          <span id="rowMeta" style="font-size:0.82rem;color:var(--muted);"></span>
        </div>
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
          <input type="search" id="searchInput" placeholder="Filter rows…" oninput="onSearchInput()" />
          <button class="btn" id="prevBtn" onclick="changePage(-1)">Prev</button>
          <span id="pageMeta" style="font-size:0.82rem;color:var(--muted);"></span>
          <button class="btn" id="nextBtn" onclick="changePage(1)">Next</button>
        </div>
      </div>
      <div id="errorBox" class="error" style="display:none;margin-bottom:8px;"></div>
      <div class="table-wrap" id="tableWrap"></div>
      <div class="sql-box" id="sqlBox" style="display:none;">
        <textarea id="sqlInput" placeholder="Run read-only SQL (SELECT ... LIMIT 50)"></textarea>
        <button class="btn primary" onclick="runSql()">Run SELECT</button>
      </div>
    </div>
  </main>
</div>

<script>
let catalog = null;
let currentMode = null; // 'sqlite' | 'chroma' | 'external'
let currentDb = null;
let currentTable = null;
let currentCollection = null;
let currentPage = 1;
const pageSize = 50;
let totalRows = 0;
let searchTimer = null;

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

async function loadCatalog() {
  const res = await fetch('/api/databases');
  catalog = await res.json();
  renderSidebar();
}

function renderSidebar() {
  const sb = document.getElementById('sidebar');
  const groups = {};
  for (const db of catalog.databases || []) {
    (groups[db.group] = groups[db.group] || []).push(db);
  }
  let html = '';
  for (const [gname, items] of Object.entries(groups)) {
    html += `<div class="group-title">${esc(gname)}</div>`;
    for (const db of items) {
      const active = currentMode === 'sqlite' && currentDb && currentDb.id === db.id ? 'active' : '';
      const encBadge = db.encrypted ? `<span class="badge enc">ENC</span>` : '';
      html += `
        <button class="db-item ${active}" onclick="selectDb('${esc(db.id)}')">
          <div class="db-item-top"><span>${esc(db.label)}</span>${encBadge}</div>
          <div class="db-item-meta">${esc(db.size_kb)} KB · ${esc(db.rel_path)}</div>
        </button>`;
    }
  }

  if ((catalog.chroma_collections || []).length > 0) {
    html += `<div class="group-title">ChromaDB Collections</div>`;
    for (const col of catalog.chroma_collections) {
      const active = currentMode === 'chroma' && currentCollection && currentCollection.id === col.id ? 'active' : '';
      html += `
        <button class="db-item ${active}" onclick="selectChroma('${esc(col.id)}', '${esc(col.name)}')">
          <div class="db-item-top"><span>${esc(col.name)}</span><span class="badge">${col.count} docs</span></div>
          <div class="db-item-meta">Vector Knowledge Base</div>
        </button>`;
    }
  }

  html += `<div class="group-title">External SQL Connections</div>`;
  const extActive = currentMode === 'external' ? 'active' : '';
  html += `
    <button class="db-item ${extActive}" onclick="selectExternal()">
      <div class="db-item-top"><span>Registered POS / SQL DBs</span><span class="badge">${(catalog.external_connections || []).length}</span></div>
      <div class="db-item-meta">Credentials masked for safety</div>
    </button>`;

  sb.innerHTML = html;
}

async function selectDb(dbId) {
  currentMode = 'sqlite';
  currentCollection = null;
  currentTable = null;
  currentPage = 1;
  document.getElementById('searchInput').value = '';
  document.getElementById('errorBox').style.display = 'none';

  const res = await fetch(`/api/databases/${encodeURIComponent(dbId)}/tables`);
  const data = await res.json();
  currentDb = data.database;
  renderSidebar();

  const encBadge = currentDb.encrypted ? `<span class="badge enc">AES-256-GCM Encrypted (RAM-only)</span>` : `<span class="badge">SQLite Read-Only</span>`;
  let chips = '';
  for (const t of data.tables || []) {
    chips += `<button class="table-chip" id="tchip-${esc(t.name)}" onclick="selectTable('${esc(t.name)}')">${esc(t.name)} <span class="cnt">(${t.row_count ?? '?'})</span></button>`;
  }
  document.getElementById('headerCard').innerHTML = `
    <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;">
      <div>
        <strong style="font-size:1.02rem;">${esc(currentDb.label)}</strong> ${encBadge}
        <div style="font-size:0.8rem;color:var(--muted);margin-top:2px;">${esc(currentDb.rel_path)} · ${currentDb.size_kb} KB</div>
      </div>
    </div>
    <div class="tables-bar">${chips || '<span style="color:var(--muted);font-size:0.85rem;">No tables in this database.</span>'}</div>
  `;

  if (data.tables && data.tables.length > 0) {
    selectTable(data.tables[0].name);
  } else {
    document.getElementById('dataCard').style.display = 'none';
  }
}

async function selectTable(tableName) {
  currentTable = tableName;
  currentPage = 1;
  document.querySelectorAll('.table-chip').forEach(el => el.classList.remove('active'));
  const chip = document.getElementById(`tchip-${tableName}`);
  if (chip) chip.classList.add('active');
  document.getElementById('sqlBox').style.display = 'flex';
  document.getElementById('sqlInput').value = `SELECT * FROM "${tableName}" LIMIT 50;`;
  await loadTablePage();
}

async function loadTablePage() {
  const q = encodeURIComponent(document.getElementById('searchInput').value.trim());
  const res = await fetch(`/api/databases/${encodeURIComponent(currentDb.id)}/tables/${encodeURIComponent(currentTable)}?page=${currentPage}&page_size=${pageSize}&search=${q}`);
  const data = await res.json();
  document.getElementById('dataCard').style.display = 'flex';
  document.getElementById('errorBox').style.display = 'none';
  document.getElementById('activeTitle').textContent = data.table;
  totalRows = data.total_rows || 0;
  document.getElementById('rowMeta').textContent = `${totalRows.toLocaleString()} rows`;
  renderGrid(data.columns, data.rows);
  updatePagination();
}

async function selectChroma(colId, colName) {
  currentMode = 'chroma';
  currentDb = null;
  currentTable = null;
  currentCollection = { id: colId, name: colName };
  currentPage = 1;
  document.getElementById('searchInput').value = '';
  renderSidebar();

  document.getElementById('headerCard').innerHTML = `
    <div>
      <strong style="font-size:1.02rem;">ChromaDB Collection: ${esc(colName)}</strong>
      <span class="badge">Vector Store</span>
      <div style="font-size:0.8rem;color:var(--muted);margin-top:2px;">backend/chroma/chroma.sqlite3</div>
    </div>`;
  document.getElementById('sqlBox').style.display = 'none';
  await loadChromaPage();
}

async function loadChromaPage() {
  const q = encodeURIComponent(document.getElementById('searchInput').value.trim());
  const res = await fetch(`/api/chroma/collections/${encodeURIComponent(currentCollection.id)}?page=${currentPage}&page_size=${pageSize}&search=${q}`);
  const data = await res.json();
  document.getElementById('dataCard').style.display = 'flex';
  document.getElementById('errorBox').style.display = 'none';
  document.getElementById('activeTitle').textContent = data.collection;
  totalRows = data.total_rows || 0;
  document.getElementById('rowMeta').textContent = `${totalRows.toLocaleString()} embedded chunks`;
  renderGrid(data.columns, data.rows);
  updatePagination();
}

function selectExternal() {
  currentMode = 'external';
  currentDb = null;
  currentCollection = null;
  renderSidebar();
  document.getElementById('headerCard').innerHTML = `
    <div>
      <strong style="font-size:1.02rem;">Registered External SQL Databases</strong>
      <span class="badge">file_registry.sqlite3 → db_connections</span>
      <div style="font-size:0.8rem;color:var(--muted);margin-top:2px;">Passwords and encrypted connection strings are masked.</div>
    </div>`;
  document.getElementById('sqlBox').style.display = 'none';
  document.getElementById('dataCard').style.display = 'flex';
  const rows = catalog.external_connections || [];
  const cols = rows.length ? Object.keys(rows[0]) : ['Info'];
  const gridRows = rows.length ? rows.map(r => cols.map(c => r[c])) : [['No external SQL databases registered yet.']];
  totalRows = rows.length;
  document.getElementById('activeTitle').textContent = 'db_connections';
  document.getElementById('rowMeta').textContent = `${rows.length} connection(s)`;
  renderGrid(cols, gridRows);
  updatePagination();
}

function renderGrid(columns, rows) {
  const wrap = document.getElementById('tableWrap');
  if (!rows || rows.length === 0) {
    wrap.innerHTML = '<div class="empty">No rows found.</div>';
    return;
  }
  let html = '<table><thead><tr>';
  for (const c of columns) html += `<th>${esc(c)}</th>`;
  html += '</tr></thead><tbody>';
  for (const r of rows) {
    html += '<tr>';
    for (const v of r) html += `<td>${esc(v === null || v === undefined ? '' : v)}</td>`;
    html += '</tr>';
  }
  html += '</tbody></table>';
  wrap.innerHTML = html;
}

function updatePagination() {
  const totalPages = Math.max(1, Math.ceil(totalRows / pageSize));
  document.getElementById('pageMeta').textContent = `Page ${currentPage} of ${totalPages}`;
  document.getElementById('prevBtn').disabled = currentPage <= 1 || currentMode === 'external';
  document.getElementById('nextBtn').disabled = currentPage >= totalPages || currentMode === 'external';
}

function changePage(delta) {
  currentPage = Math.max(1, currentPage + delta);
  if (currentMode === 'sqlite') loadTablePage();
  else if (currentMode === 'chroma') loadChromaPage();
}

function onSearchInput() {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    currentPage = 1;
    if (currentMode === 'sqlite') loadTablePage();
    else if (currentMode === 'chroma') loadChromaPage();
  }, 250);
}

async function runSql() {
  if (!currentDb) return;
  const sql = document.getElementById('sqlInput').value;
  const errBox = document.getElementById('errorBox');
  errBox.style.display = 'none';
  const res = await fetch(`/api/databases/${encodeURIComponent(currentDb.id)}/query`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ sql }),
  });
  const data = await res.json();
  if (!res.ok) {
    errBox.textContent = data.detail || 'SQL error';
    errBox.style.display = 'block';
    return;
  }
  document.getElementById('activeTitle').textContent = 'SQL Query Result';
  document.getElementById('rowMeta').textContent = `${data.rows.length} rows${data.truncated ? ' (capped at 200)' : ''}`;
  renderGrid(data.columns, data.rows);
}

loadCatalog();
</script>
</body>
</html>
"""


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return HTML_PAGE


def main() -> None:
    port = int(os.environ.get("DB_INSPECTOR_PORT", "8765"))
    url = f"http://127.0.0.1:{port}"
    print(f"LLM-Konnect Unified DB Inspector running at {url} (read-only, local only)")
    if os.environ.get("DB_INSPECTOR_NO_BROWSER") != "1":
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
