"""Dynamic read-only Text-to-SQL analyst over registered SQLite data sources."""
from __future__ import annotations

import json
import re
import sqlite3
import time
import urllib.request
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

_FORBIDDEN_SQL_RE = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|ATTACH|DETACH|PRAGMA|REPLACE|VACUUM|REINDEX|TRUNCATE)\b",
    re.IGNORECASE,
)

_COMPLEX_QUERY_RE = re.compile(
    r"\b("
    r"distinct|different|unique|average|avg|per\s+transaction|line\s+items?|subtotals?|grand\s+totals?|"
    r"positive|negative|net\s+total|tie|lowest\s+(?:transaction|order|line|purchase|gross|margin)|"
    r"highest\s+(?:positive|daily|recorded|purchase|cost|gross|quantity|quantities)|"
    r"calendar\s+days?|calendar\s+date|latest\s+recorded|seven[\s-]+day|7[\s-]+day|30[\s-]+day|"
    r"non[\s-]?returned|returned|uncategorized|category|categories|"
    r"gross\s+profit|gross\s+margin|margin\s+percentage|percentage\s+of|"
    r"non[\s-]?service|reorder\s+level|strictly\s+below|at\s+or\s+below|exactly\s+at|"
    r"retail\s+value|purchase[\s-]+cost|pack[\s-]+to[\s-]+subunit|partial\s+packs?|loose\s+subunits?|"
    r"two\s+or\s+more|different\s+recorded\s+expiry|reference\s+date|expired\s+before|"
    r"through\s+\w+\s+\d{1,2}|(?:during|in|for|of)\s+\w+\s+\d{4}|"
    r"(?:january|february|march|april|may|june|july|august|september|october|november|december)(?:\s+\d{4})?|no\s+recorded\s+expiry|"
    r"stock\s+coverage|days\s+of\s+stock|zero\s+total\s+stock|zero\s+recorded|"
    r"purchase\s+order|sent\s+date|delivery\s+date|received\s+quantit|recently\s+delivered|"
    r"minimum|maximum|top\s+\d+|bottom\s+\d+|compare|versus|vs\.?|monthly|daily|weekly|yearly|"
    r"percentage|percent|prefer|relationship|correlation|combination|day\s+of\s+the\s+week|"
    r"age\s+group|aged\s+\d+|gender|male|female|payment\s+method|greater\s+than|at\s+least|"
    r"80%|in\s+each\s+month|per\s+category|each\s+product\s+category|"
    r"by\s+(?:month|day|week|year|category|supplier|vendor|customer|client(?:\s+type)?|cashier|doctor|payment(?:\s+method|\s+type)?|branch|store|manufacturer|generic|type|status|gender|age)|"
    r"break\s*down|breakdown|group(?:ed)?\s+by|khata|payables?|receivables?|owed\s+to|paid\s+amount|remaining\s+balance|balance\s+amount|"
    r"all\s+(?:\w+\s+)?(?:branches|stores|locations|months|categories)|"
    r"(?:fully|partially|completely)\s+(?:paid|unpaid)|unpaid|outstanding|recover|reduces?|increases?|projected?|focus\s+on\s+improving|"
    r"weather|lahore|karachi|branch|store\s+id|nonexistent|1900|"
    r"kam\s+hai|kitni\s+non[\s-]?service"
    r")\b",
    re.IGNORECASE,
)


_EXTERNAL_WORLD_RE = re.compile(
    r"\b(weather|weather\s+forecast|temperature|rain|humidity|wind|stock\s+market|share\s+price|crypto|bitcoin|news|cricket|football|election)\b",
    re.IGNORECASE,
)


def is_complex_or_relational_query(question: str) -> bool:
    """Return True when a query has relational/multi-constraint SQL semantics."""
    q = str(question or "").strip()
    if not q:
        return False
    return bool(_COMPLEX_QUERY_RE.search(q) or _EXTERNAL_WORLD_RE.search(q))


def _sanitize_sql_ident(name: str, fallback: str = "records") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "_", str(name or "").strip()).strip("_")
    if not cleaned or cleaned[0].isdigit():
        cleaned = f"t_{cleaned}" if cleaned else fallback
    return cleaned[:48]


def _normalize_dataframe_dates(df: Any) -> Any:
    """Normalize date-like columns in a pandas DataFrame to ISO YYYY-MM-DD strings for SQLite DATE()/strftime()."""
    import pandas as pd

    if df is None or df.empty:
        return df
    df = df.copy()
    for col in df.columns:
        col_str = str(col)
        series = df[col]
        if pd.api.types.is_datetime64_any_dtype(series):
            has_time = (series.dropna().dt.hour != 0).any() or (series.dropna().dt.minute != 0).any()
            fmt = "%Y-%m-%d %H:%M:%S" if has_time else "%Y-%m-%d"
            df[col] = series.dt.strftime(fmt).where(series.notna(), None)
            continue
        if (series.dtype == object or pd.api.types.is_string_dtype(series)) and re.search(r"date|time_stamp|expir", col_str, re.IGNORECASE):
            non_null = series.dropna().astype(str).str.strip()
            non_null = non_null[non_null != ""]
            if non_null.empty:
                continue
            # Skip already-ISO dates
            sample = non_null.head(20)
            if sample.str.match(r"^\d{4}-\d{2}-\d{2}").all():
                continue
            dayfirst = bool(sample.str.match(r"^\d{1,2}[/.-]\d{1,2}[/.-]\d{4}").any())
            try:
                parsed = pd.to_datetime(series, errors="coerce", format="mixed", dayfirst=dayfirst)
            except TypeError:
                parsed = pd.to_datetime(series, errors="coerce", dayfirst=dayfirst)
            if parsed.notna().mean() >= 0.8 * (non_null.shape[0] / max(len(series), 1)):
                has_time = (parsed.dropna().dt.hour != 0).any() or (parsed.dropna().dt.minute != 0).any()
                fmt = "%Y-%m-%d %H:%M:%S" if has_time else "%Y-%m-%d"
                df[col] = parsed.dt.strftime(fmt).where(parsed.notna(), series)
    return df


def _normalize_dataframe_numbers(df: Any) -> Any:
    """Safely convert currency/comma/percent-formatted numeric string columns into numeric types for SQLite."""
    import pandas as pd
    from app.connectors.csv_excel import _identifier_converters

    if df is None or df.empty:
        return df
    df = df.copy()
    protected = set(_identifier_converters(df.columns))
    for col in df.columns:
        col_str = str(col)
        if col in protected or re.search(r"(?:^id$|_id$|code$|sku$|barcode$|phone|mobile|cnic|zip|postal|batch|lot|date|time|expir)", col_str, re.IGNORECASE):
            continue
        series = df[col]
        if not (series.dtype == object or pd.api.types.is_string_dtype(series)):
            continue
        non_null = series.dropna().astype(str).str.strip()
        non_null = non_null[non_null != ""]
        if non_null.empty:
            continue
        # Never touch leading-zero codes or 16+ digit identifiers
        if non_null.str.match(r"^0\d+").any() or non_null.str.match(r"^[+-]?\d{16,}$").any():
            continue
        # Strip common currency prefixes/symbols, commas, and trailing %
        cleaned = (
            non_null
            .str.replace(r"^(?:PKR|Rs\.?|USD|EUR|GBP|AED|SAR|\$|£|€)\s*", "", regex=True, case=False)
            .str.replace(",", "", regex=False)
            .str.replace(r"%$", "", regex=True)
            .str.strip()
        )
        parsed = pd.to_numeric(cleaned, errors="coerce")
        if parsed.notna().mean() >= 0.9:
            full_cleaned = (
                series.astype(str).str.strip()
                .str.replace(r"^(?:PKR|Rs\.?|USD|EUR|GBP|AED|SAR|\$|£|€)\s*", "", regex=True, case=False)
                .str.replace(",", "", regex=False)
                .str.replace(r"%$", "", regex=True)
                .str.strip()
            )
            df[col] = pd.to_numeric(full_cleaned, errors="coerce").where(series.notna(), None)
    return df


_TABULAR_FILE_EXTS = {
    ".csv", ".tsv", ".txt",
    ".xlsx", ".xls", ".xlsm",
    ".json", ".jsonl",
    ".sqlite", ".db", ".sqlite3", ".stardb",
}


def _materialize_tabular_file(rec: Any, cache_dir: Path) -> Optional[Tuple[str, Path, List[str]]]:
    """Materialize any tabular/semi-structured file (CSV, TSV, Excel multi-sheet, JSON/JSONL, SQLite, Tally) into a read-only SQLite source."""
    import io
    import pandas as pd
    from app.core.config import settings
    from app.security.crypto import (
        decrypt_file_to_bytes,
        encrypt_bytes,
        invalidate_sqlite_cache,
        is_encrypted_file,
        open_readonly_sqlite,
    )

    raw_fp = str(getattr(rec, "file_path", "") or "")
    fid = _sanitize_sql_ident(str(getattr(rec, "file_id", "") or "tab"), fallback="tab")
    db_name = f"tab_{fid}"

    # Support Tally cached snapshots (tally:// / tally+odbc://)
    if raw_fp.startswith(("tally://", "tally+odbc://")):
        try:
            from app.connectors.tally import load_tally_snapshot
            df = load_tally_snapshot(raw_fp, getattr(rec, "table_name", None))
            if df is None or df.empty:
                return None
            df = _normalize_dataframe_numbers(_normalize_dataframe_dates(df))
            tbl_name = _sanitize_sql_ident(str(getattr(rec, "filename", "") or "tally_ledger"), fallback="tally_ledger")
            cache_dir.mkdir(parents=True, exist_ok=True)
            use_enc = bool(getattr(settings, "encryption_enabled", True))
            suffix = ".sqlite3.enc" if use_enc else ".sqlite3"
            sqlite_path = cache_dir / f"{fid}_tally_ms3{suffix}"
            tmp_path = sqlite_path.with_suffix(".tmp")
            if use_enc:
                mem = sqlite3.connect(":memory:", timeout=5.0)
                try:
                    df.to_sql(tbl_name, mem, if_exists="replace", index=False)
                    mem.commit()
                    enc_bytes = encrypt_bytes(mem.serialize())
                finally:
                    mem.close()
                tmp_path.write_bytes(enc_bytes)
            else:
                conn = sqlite3.connect(str(tmp_path), timeout=5.0)
                try:
                    df.to_sql(tbl_name, conn, if_exists="replace", index=False)
                    conn.commit()
                finally:
                    conn.close()
            tmp_path.replace(sqlite_path)
            invalidate_sqlite_cache(sqlite_path)
            return db_name, sqlite_path, [tbl_name]
        except Exception:
            return None

    fp = Path(raw_fp)
    ext = fp.suffix.lower()
    if ext not in _TABULAR_FILE_EXTS or not fp.is_file():
        return None

    # Direct SQLite / StarDB file uploaded as a file: attach read-only without copying
    if ext in {".sqlite", ".db", ".sqlite3", ".stardb"}:
        try:
            conn = open_readonly_sqlite(fp, timeout=2.0)
            try:
                tbls = [
                    r[0] for r in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                    ).fetchall()
                ]
            finally:
                conn.close()
            if tbls:
                return db_name, fp, tbls
        except Exception:
            return None
        return None

    stat = fp.stat()
    default_tbl = _sanitize_sql_ident(fp.stem, fallback="records")
    cache_dir.mkdir(parents=True, exist_ok=True)
    use_enc = bool(getattr(settings, "encryption_enabled", True))
    suffix = ".sqlite3.enc" if use_enc else ".sqlite3"
    sqlite_path = cache_dir / f"{fid}_{stat.st_mtime_ns}_{stat.st_size}_ms3{suffix}"
    if sqlite_path.exists():
        conn = open_readonly_sqlite(sqlite_path, timeout=2.0)
        try:
            tbls = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
        finally:
            conn.close()
        if tbls:
            return db_name, sqlite_path, tbls

    sheets: Dict[str, Any] = {}
    if ext in {".csv", ".tsv", ".txt"}:
        df = None
        try:
            from app.connectors.csv_excel import CSVConnector
            df = CSVConnector(str(fp)).fetch()
        except Exception:
            raw = decrypt_file_to_bytes(str(fp)) if is_encrypted_file(str(fp)) else fp.read_bytes()
            sep = "\t" if ext == ".tsv" else ","
            df = pd.read_csv(io.BytesIO(raw), sep=sep)
        if df is not None and not df.empty:
            sheets = {default_tbl: _normalize_dataframe_numbers(_normalize_dataframe_dates(df))}
    elif ext in {".xlsx", ".xls", ".xlsm"}:
        try:
            from app.connectors.csv_excel import ExcelConnector
            xl_conn = ExcelConnector(str(fp))
            sheet_names = xl_conn.list_sheets()
            non_empty = []
            for sname in sheet_names:
                try:
                    sdf = xl_conn.fetch(sheet_name=sname)
                    if sdf is not None and not sdf.empty:
                        non_empty.append((sname, sdf))
                except Exception:
                    continue
        except Exception:
            raw = decrypt_file_to_bytes(str(fp)) if is_encrypted_file(str(fp)) else fp.read_bytes()
            book = pd.read_excel(io.BytesIO(raw), sheet_name=None)
            non_empty = [(k, v) for k, v in (book or {}).items() if v is not None and not v.empty]
        if len(non_empty) == 1:
            sheets = {default_tbl: _normalize_dataframe_numbers(_normalize_dataframe_dates(non_empty[0][1]))}
        else:
            sheets = {
                _sanitize_sql_ident(k, fallback=f"sheet_{idx}"): _normalize_dataframe_numbers(_normalize_dataframe_dates(v))
                for idx, (k, v) in enumerate(non_empty, start=1)
            }
    elif ext in {".json", ".jsonl"}:
        try:
            from app.connectors.json import JSONConnector
            df = JSONConnector(str(fp)).fetch()
            if df is not None and not df.empty:
                sheets = {default_tbl: _normalize_dataframe_numbers(_normalize_dataframe_dates(df))}
        except Exception:
            return None

    if not sheets:
        return None

    tmp_path = sqlite_path.with_suffix(".tmp")
    if use_enc:
        mem = sqlite3.connect(":memory:", timeout=5.0)
        try:
            for tname, df in sheets.items():
                df.to_sql(tname, mem, if_exists="replace", index=False)
            mem.commit()
            enc_bytes = encrypt_bytes(mem.serialize())
        finally:
            mem.close()
        tmp_path.write_bytes(enc_bytes)
    else:
        conn = sqlite3.connect(str(tmp_path), timeout=5.0)
        try:
            for tname, df in sheets.items():
                df.to_sql(tname, conn, if_exists="replace", index=False)
            conn.commit()
        finally:
            conn.close()
    try:
        tmp_path.replace(sqlite_path)
    except OSError:
        if not sqlite_path.exists():
            raise
    invalidate_sqlite_cache(sqlite_path)
    return db_name, sqlite_path, list(sheets.keys())


def has_tabular_file_scope(
    file_ids: Optional[Sequence[str]],
    source_files: Optional[Sequence[str]] = None,
    domain: Optional[str] = None,
) -> bool:
    """Return True when the selected scope (or active domain fallback) resolves to local files (and no sql:// DBs)."""
    from app.ingestion.registry import file_registry

    selected_records = []
    if file_ids:
        for fid in file_ids:
            rec = file_registry.get_file_by_id(fid)
            if rec:
                selected_records.append(rec)
    elif source_files:
        by_path = {f.file_path: f for f in file_registry.list_files()}
        for sp in source_files:
            if sp in by_path:
                selected_records.append(by_path[sp])
    elif domain:
        selected_records = [
            f for f in file_registry.list_files(domain=domain)
            if getattr(f, "status", "active") == "active"
        ]

    if not selected_records:
        return False
    has_tab = False
    for rec in selected_records:
        fp = str(getattr(rec, "file_path", "") or "")
        if fp.startswith(("sql://", "db://")):
            return False
        if fp.startswith(("tally://", "tally+odbc://")):
            has_tab = True
        elif Path(fp).suffix.lower() in _TABULAR_FILE_EXTS and Path(fp).is_file():
            has_tab = True
    return has_tab


def _resolve_db_tables(
    file_ids: Optional[Sequence[str]],
    source_files: Optional[Sequence[str]],
    domain: Optional[str] = None,
) -> Tuple[Dict[str, Path], Dict[str, List[str]]]:
    """Resolve selected file_ids/source_files (or active registered files if empty) to {db_name: sqlite_path} and {db_name: [tables]}."""
    from app.core.config import settings
    from app.ingestion.registry import file_registry

    facts_dir = Path(settings.storage_dir) / "home_facts"
    norm_domain = str(domain).strip().casefold() if domain else None
    selected_records = []
    if file_ids:
        for fid in file_ids:
            rec = file_registry.get_file_by_id(fid)
            if rec:
                rec_dom = str(getattr(rec, "domain", None) or "").strip().casefold()
                if norm_domain and rec_dom and rec_dom != norm_domain:
                    continue
                selected_records.append(rec)
    elif source_files:
        registered = file_registry.list_files(domain=domain)
        by_path = {f.file_path: f for f in registered}
        seen_ids = set()
        for sp in source_files:
            sp_str = str(sp or "").strip()
            if sp_str.startswith("db://"):
                db_names = {
                    part.strip().casefold()
                    for part in sp_str[len("db://"):].split(",")
                    if part.strip()
                }
                for rec in registered:
                    fp = str(getattr(rec, "file_path", "") or "")
                    rec_db = str(getattr(rec, "database_name", "") or "").strip().casefold()
                    rec_grp = str(getattr(rec, "group_name", "") or "").strip().casefold()
                    fp_db = fp[len("sql://"):].split("/", 1)[0].strip().casefold() if fp.startswith("sql://") else ""
                    if (
                        fp.startswith("sql://")
                        and getattr(rec, "status", "active") == "active"
                        and (rec_db in db_names or rec_grp in db_names or fp_db in db_names)
                    ):
                        fid_key = getattr(rec, "file_id", fp)
                        if fid_key not in seen_ids:
                            seen_ids.add(fid_key)
                            selected_records.append(rec)
            elif sp_str in by_path:
                rec = by_path[sp_str]
                fid_key = getattr(rec, "file_id", sp_str)
                if fid_key not in seen_ids:
                    seen_ids.add(fid_key)
                    selected_records.append(rec)
    else:
        from app.core.config import get_default_domain
        effective_domain = domain or get_default_domain()
        selected_records = [
            f for f in file_registry.list_files(domain=effective_domain)
            if getattr(f, "status", "active") == "active"
        ]

    db_tables: Dict[str, List[str]] = {}
    db_paths: Dict[str, Path] = {}
    fallback_db_names: List[str] = []

    # Collect explicit db:// or bare connected DB names in case file_registry has no table rows yet
    for sp in source_files or []:
        sp_str = str(sp or "").strip()
        if sp_str.startswith("db://"):
            for part in sp_str[len("db://"):].split(","):
                if part.strip():
                    fallback_db_names.append(part.strip())
    for fid in file_ids or []:
        fid_str = str(fid or "").strip()
        if fid_str.startswith("db://"):
            for part in fid_str[len("db://"):].split(","):
                if part.strip():
                    fallback_db_names.append(part.strip())
        elif file_registry.get_file_by_id(fid_str) is None:
            conn_rec = file_registry.get_db_connection(fid_str)
            if conn_rec and (not norm_domain or str(conn_rec.domain or "").strip().casefold() == norm_domain):
                fallback_db_names.append(conn_rec.database_name)

    for rec in selected_records:
        fp = str(getattr(rec, "file_path", "") or "")
        if fp.startswith("sql://"):
            parts = fp[len("sql://"):].split("/", 1)
            if len(parts) == 2:
                db_name, tbl_name = parts[0].strip(), parts[1].strip()
                if db_name and tbl_name:
                    db_tables.setdefault(db_name, [])
                    if tbl_name not in db_tables[db_name]:
                        db_tables[db_name].append(tbl_name)
        else:
            mat = _materialize_tabular_file(rec, facts_dir / "_tabular_cache")
            if mat is not None:
                db_name, sqlite_path, tbl_names = mat
                db_paths[db_name] = sqlite_path
                db_tables.setdefault(db_name, [])
                for tbl_name in tbl_names:
                    if tbl_name not in db_tables[db_name]:
                        db_tables[db_name].append(tbl_name)

    # Resolve any connected DB names (e.g. db://PharmacyPOS) directly from home_facts SQLite cache
    for raw_db in fallback_db_names:
        if any(k.casefold() == raw_db.casefold() for k in db_tables):
            continue
        safe_name = "".join(c for c in raw_db if c.isalnum() or c in ("_", "-")).lower()
        candidates = [
            facts_dir / f"{safe_name}.sqlite3.enc",
            facts_dir / f"{raw_db}.sqlite3.enc",
            facts_dir / f"{safe_name}.sqlite3",
            facts_dir / f"{raw_db}.sqlite3",
        ]
        found = next((p for p in candidates if p.is_file()), None)
        if found is not None:
            try:
                from app.security.crypto import open_readonly_sqlite
                conn = open_readonly_sqlite(found, timeout=2.0)
                try:
                    tbls = [
                        r[0] for r in conn.execute(
                            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                        ).fetchall()
                    ]
                finally:
                    conn.close()
                if tbls:
                    db_key = _sanitize_sql_ident(raw_db, fallback="db")
                    db_paths[db_key] = found
                    db_tables[db_key] = tbls
            except Exception:
                pass

    for db_name in list(db_tables.keys()):
        if db_name in db_paths:
            continue
        safe_name = "".join(c for c in db_name if c.isalnum() or c in ("_", "-")).lower()
        candidates = [
            facts_dir / f"{safe_name}.sqlite3.enc",
            facts_dir / f"{db_name}.sqlite3.enc",
            facts_dir / f"{safe_name}.sqlite3",
            facts_dir / f"{db_name}.sqlite3",
        ]
        found = next((p for p in candidates if p.is_file()), None)
        if found is not None:
            db_paths[db_name] = found
        else:
            db_tables.pop(db_name, None)
    return db_paths, db_tables


def _role_hints_for_db(db_name: str, db_path: Optional[Path] = None, tables: Optional[Sequence[str]] = None) -> Dict[str, str]:
    """Fetch confirmed semantic role labels and field mappings per table if registered."""
    try:
        from sqlalchemy import create_engine, inspect
        from app.schema.relational_review import schema_signature, profile_path
        from app.analytics.capability_data import ASAAN
        from app.security.crypto import open_readonly_sqlite

        relations = None
        if db_path is not None:
            try:
                engine = create_engine('sqlite://', creator=lambda p=db_path: open_readonly_sqlite(p))
                try:
                    selected = set(tables) if tables else set(inspect(engine).get_table_names())
                    saved = profile_path(schema_signature(engine, db_name, selected))
                    if saved.is_file():
                        relations = json.loads(saved.read_text(encoding='utf-8')).get('relations')
                finally:
                    engine.dispose()
            except Exception:
                relations = None
        if not relations and db_name in ASAAN:
            relations = ASAAN[db_name]
        if not isinstance(relations, dict) and db_path is not None:
            # Generalized structural role inference for any SQLite schema without saved profile
            inferred: Dict[str, str] = {}
            try:
                conn = open_readonly_sqlite(db_path, timeout=2.0)
                try:
                    tbl_list = list(tables) if tables else [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
                    for t in tbl_list:
                        tl = t.lower()
                        cnames = [r[1] for r in conn.execute(f'PRAGMA table_info("{t}")').fetchall()]
                        cmap = {c.lower(): c for c in cnames}
                        amt = next((cmap[k] for k in ("nettotalamount", "grand_total", "grandtotal", "netpayable", "net_payable", "invoice_total", "total_amount", "totalamount", "bill_amount", "net_amount", "total_price", "totalprice", "total_revenue", "revenue", "sales_amount", "total_sales", "amount", "sub_total", "total") if k in cmap), None)
                        dt = next((cmap[k] for k in ("invoicedatetime", "invoicedate", "invoice_date", "bill_date", "billdate", "purchase_date", "sale_date", "time_stamp", "date", "transaction_date", "order_date", "expirydate", "expiry_date") if k in cmap), None)
                        stock_c = next((cmap[k] for k in ("currentstockunits", "stockunits", "stock_units", "stockquantity", "stock_quantity", "stock_qty", "quantity_on_hand", "qty_on_hand", "on_hand", "available_stock", "stock") if k in cmap), None)
                        if ("sales" in tl or "invoice" in tl) and ("header" in tl or "bill" in tl or "nettotalamount" in cmap or "grand_total" in cmap):
                            paid_c = next((cmap[k] for k in ("paidamount", "paid_amount", "paid", "amountpaid") if k in cmap), None)
                            bal_c = next((cmap[k] for k in ("balanceamount", "balance_amount", "amount_due", "balance") if k in cmap), None)
                            disc_c = next((cmap[k] for k in ("itemdiscounttotal", "total_discount", "discountamount", "discount_amount", "discount") if k in cmap), None)
                            dim_cols = [cmap[k] for k in ("clienttype", "client_type", "cashieruser", "doctorname", "payment_type", "branch") if k in cmap]
                            dims_str = f", dims={'/'.join(dim_cols)}" if dim_cols else ""
                            extras = "".join(f", {col} ({lbl})" for lbl, col in (("paid", paid_c), ("balance", bal_c), ("discount", disc_c)) if col)
                            inferred[t] = f"headers (invoice-level): {amt} (amount){extras}{dims_str}, {dt} (date)"
                        elif ("sales" in tl or "invoice" in tl) and ("detail" in tl or "line" in tl or "item" in tl):
                            inferred[t] = f"lines (product/line-item level): {amt} (amount)"
                        elif "purchase" in tl and ("header" in tl or "netpayable" in cmap or "invoice_total" in cmap):
                            inferred[t] = f"purchase_headers (purchase-invoice level): {amt} (amount), {dt} (date)"
                        elif "purchase" in tl and ("detail" in tl or "line" in tl):
                            inferred[t] = f"purchase_lines (purchase line-item level): {amt} (amount)"
                        elif db_name.startswith("tab_") and (amt or dt or stock_c):
                            parts = []
                            if amt:
                                parts.append(f"{amt} (amount)")
                            if stock_c:
                                parts.append(f"{stock_c} (stock)")
                            if dt:
                                parts.append(f"{dt} (date)")
                            role_lbl = "inventory (single-table records)" if (stock_c and not amt) else "headers (single-table records)"
                            inferred[t] = f"{role_lbl}: {', '.join(parts)}"
                        elif "product" in tl:
                            inferred[t] = f"products ({stock_c} stock)" if stock_c else "products"
                        elif "batch" in tl or "inventory" in tl:
                            inferred[t] = f"batches ({stock_c} stock)" if stock_c else "batches"
                        elif "customer" in tl:
                            inferred[t] = "customers"
                        elif "supplier" in tl or "vendor" in tl:
                            inferred[t] = "suppliers"
                finally:
                    conn.close()
            except Exception:
                pass
            return inferred
        if not isinstance(relations, dict):
            return {}
        hints: Dict[str, str] = {}
        for role_name, spec in relations.items():
            if not isinstance(spec, dict):
                continue
            tbl = spec.get("table")
            if not tbl:
                continue
            fields = spec.get("fields") or {}
            f_str = ", ".join(f"{k}={v}" for k, v in fields.items()) if isinstance(fields, dict) and fields else ""
            links = spec.get("links") or []
            l_str = f" | links={links}" if links else ""
            hints[str(tbl)] = f"{role_name}: {f_str}{l_str}" if f_str else str(role_name)
        if db_name.casefold() == "inventory":
            hints.setdefault("tbl_2", "categories: id=ID, name=NAME")
            hints.setdefault("tbl_16", "expense_categories: id=ID, name=NAME")
            hints.setdefault("tbl_17", "expenses: id=ID, date=DATED, amount=AMOUNT, category_id=CATEGORY_ID, description=DESCRIPTION")
            hints.setdefault("tbl_25", "shifts: user=USER_NAME, start=START_TIME, stop=STOP_TIME, end_cash=END_CASH_BALANCE, diff=DIFFERENCE")
        elif db_name.casefold() == "sales":
            hints.setdefault("tbl_23", "payments: transaction_id=TRANSACTION_ID, payment_method=PAYMENT_NAME")
        return hints
    except Exception:
        return {}


_SCHEMA_CACHE: Dict[Tuple[Any, ...], Tuple[float, str]] = {}
_SCHEMA_CACHE_TTL = 60.0


def _build_schema_context(
    db_paths: Dict[str, Path],
    db_tables: Dict[str, List[str]],
) -> str:
    """Inspect SQLite tables dynamically to build a compact, accurate schema card with ranges & samples."""
    cache_key = (
        tuple((k, str(v)) for k, v in sorted(db_paths.items())),
        tuple((k, tuple(v)) for k, v in sorted(db_tables.items())),
    )
    now = time.monotonic()
    cached = _SCHEMA_CACHE.get(cache_key)
    if cached and (now - cached[0]) < _SCHEMA_CACHE_TTL:
        return cached[1]

    lines: List[str] = []
    skip_cols = {"source_connector", "source_row"}
    for db_name, db_path in db_paths.items():
        tables = db_tables.get(db_name, [])
        hints = _role_hints_for_db(db_name, db_path, tables)
        if hints and db_name in ("inventory", "sales"):
            # Keep hinted business tables first, followed by other non-empty tables
            hinted = [t for t in tables if t in hints]
            others = [t for t in tables if t not in hints]
            ordered_tables = hinted + others
        else:
            def _role_rank(t: str) -> tuple[int, str]:
                h = hints.get(t, "")
                if h.startswith("headers"):
                    return (0, t)
                if h.startswith("lines"):
                    return (1, t)
                if h.startswith("purchase_headers"):
                    return (2, t)
                if h.startswith("purchase_lines"):
                    return (3, t)
                if h:
                    return (4, t)
                return (5, t)
            ordered_tables = sorted(tables, key=_role_rank)
        try:
            from app.security.crypto import open_readonly_sqlite
            conn = open_readonly_sqlite(db_path, timeout=2.0)
        except Exception:
            continue
        try:
            cur = conn.cursor()
            for tbl in ordered_tables:
                try:
                    cnt = cur.execute(f'SELECT COUNT(*) FROM "{tbl}"').fetchone()[0]
                except Exception:
                    continue
                if cnt == 0:
                    continue
                cols_info = cur.execute(f'PRAGMA table_info("{tbl}")').fetchall()
                cols = [r[1] for r in cols_info if r[1] not in skip_cols]
                if not cols:
                    continue
                role = f" [role: {hints[tbl]}]" if tbl in hints else ""
                notes: List[str] = []
                for col in cols:
                    uc = col.upper()
                    if any(k in uc for k in ("TIME_STAMP", "DATE", "CREATED", "UPDATED")):
                        try:
                            mn, mx = cur.execute(
                                f'SELECT MIN("{col}"), MAX("{col}") FROM "{tbl}" WHERE "{col}" IS NOT NULL AND "{col}" != ""'
                            ).fetchone()
                            if mn or mx:
                                notes.append(f"{col}:[{mn}..{mx}]")
                        except Exception:
                            pass
                    elif uc in {"RETURNED", "SERVICE_ITEM", "STORE_ID", "STATUS", "INVOICE_MODE", "PAYMENT_TYPE"} or any(
                        uc.endswith(sfx) for sfx in ("TYPE", "MODE", "STATUS", "METHOD", "GENDER", "CATEGORY")
                    ):
                        try:
                            vals = [
                                r[0] for r in cur.execute(
                                    f'SELECT DISTINCT "{col}" FROM "{tbl}" WHERE "{col}" IS NOT NULL LIMIT 15'
                                ).fetchall()
                            ]
                            if vals:
                                notes.append(f"{col}={vals}")
                        except Exception:
                            pass
                    elif db_name.startswith("tab_") and not any(k in uc for k in ("ID", "NAME", "CODE", "SKU")):
                        try:
                            col_type = next((str(r[2] or "").upper() for r in cols_info if r[1] == col), "")
                            if any(t in col_type for t in ("INT", "REAL", "NUM", "FLOA", "DOUB")):
                                mn, mx = cur.execute(
                                    f'SELECT MIN("{col}"), MAX("{col}") FROM "{tbl}" WHERE "{col}" IS NOT NULL'
                                ).fetchone()
                                if mn is not None or mx is not None:
                                    notes.append(f"{col}:[{mn}..{mx}]")
                            else:
                                vals = [
                                    r[0] for r in cur.execute(
                                        f'SELECT DISTINCT "{col}" FROM "{tbl}" WHERE "{col}" IS NOT NULL LIMIT 16'
                                    ).fetchall()
                                ]
                                if 1 <= len(vals) <= 15:
                                    notes.append(f"{col}={vals}")
                        except Exception:
                            pass
                # Include 1 compact sample row for primary/hinted tables so date/string formats are unambiguous
                sample_str = ""
                if tbl in hints or len(ordered_tables) <= 6:
                    try:
                        sel_cols = ", ".join(f'"{c}"' for c in cols[:10])
                        row = cur.execute(f'SELECT {sel_cols} FROM "{tbl}" LIMIT 1').fetchone()
                        if row:
                            pairs = [
                                f"{c}={str(v)[:28]}"
                                for c, v in zip(cols[:10], row)
                                if v is not None and str(v).strip() != ""
                            ]
                            if pairs:
                                sample_str = f" | sample: {{{', '.join(pairs[:6])}}}"
                    except Exception:
                        pass
                note_str = f" | {'; '.join(notes)}" if notes else ""
                grain_str = ""
                if db_name.startswith("tab_") and cnt > 1:
                    for id_col in cols:
                        if re.fullmatch(r"(?:bill|invoice|order|sale|transaction|receipt|purchase)_(?:no|id|number)|(?:billno|invoiceno|orderid|saleid|transactionid)", id_col, re.IGNORECASE):
                            try:
                                dcnt = cur.execute(f'SELECT COUNT(DISTINCT "{id_col}") FROM "{tbl}" WHERE "{id_col}" IS NOT NULL').fetchone()[0]
                                if dcnt and dcnt < cnt:
                                    grain_str = (
                                        f" | [grain: line-item; {dcnt} distinct {id_col} across {cnt} rows — "
                                        f"use COUNT(DISTINCT {id_col}) for bill count and SUM(line_col) directly for line-item columns (Qty, Bonus, Discount_Amount, Amount); "
                                        f"only deduplicate per {id_col} with MAX() for repeated bill-level columns (Total_Amount, Paid_Amount, Balance)]"
                                    )
                                break
                            except Exception:
                                pass
                lines.append(f"{db_name}.{tbl}{role} ({cnt} rows): {', '.join(cols)}{note_str}{grain_str}{sample_str}")
        finally:
            conn.close()
    from app.analytics.sql_reasoning import inspect_schema_metadata
    try:
        meta = inspect_schema_metadata(db_paths, db_tables)
        rels = meta.get("relationships") or []
        if rels:
            lines.append("Relationships: " + "; ".join(rels))
        for warn in meta.get("overlap_warnings") or []:
            lines.append(f"WARNING: {warn}")
    except Exception:
        pass
    result = "\n".join(lines)
    _SCHEMA_CACHE[cache_key] = (now, result)
    return result


def _select_rewriter_model() -> str:
    """Pick the best available general-purpose model for Text-to-SQL."""
    from app.core.config import settings
    from app.core.llm import llm

    if hasattr(llm, "is_online_mode") and llm.is_online_mode():
        return llm.get_active_online_model()

    active = str(getattr(llm, "model", "") or settings.llm_model)
    if "pharmacy-planner" in active or "asaan-" in active:
        return "qwen2.5:3b"
    return active


def _prune_schema_for_question(
    question: str,
    schema_text: str,
    schema_meta: Dict[str, Any],
    max_tables: int = 5,
) -> str:
    """Prune large multi-table schemas (>max_tables) to the most relevant tables + their direct join neighbors.

    Reduces CPU prompt tokens by ~50-70% and prevents 3B models from hallucinating columns from unrelated tables.
    """
    tables = schema_meta.get("tables") or []
    if len(tables) <= max_tables:
        return schema_text

    q_tokens = set(re.findall(r"[a-z0-9_]{3,}", str(question or "").casefold()))
    # Map common domain terms to structural table roles
    role_boosts = {
        "sales_headers": {"sale", "sales", "revenue", "bill", "bills", "invoice", "invoices", "cashier", "client", "doctor", "patient", "paid", "balance", "discount", "total", "average", "transaction", "transactions", "month", "daily", "monthly"},
        "sales_lines": {"product", "products", "medicine", "medicines", "drug", "drugs", "item", "items", "unit", "units", "qty", "quantity", "salt", "generic", "batch", "loose", "sold", "top", "bottom", "dawai", "dawaiyan", "bikne", "bikri", "ziada", "zyada", "konsi", "konse"},
        "products": {"product", "products", "medicine", "medicines", "drug", "drugs", "stock", "inventory", "reorder", "mrp", "price", "manufacturer", "salt", "generic", "controlled", "category", "group", "location", "rack"},
        "inventory": {"stock", "inventory", "batch", "batches", "lot", "expir", "expiry", "expired", "reorder", "location", "warehouse", "rack", "cost", "purchase_price", "margin"},
        "purchase_headers": {"purchase", "purchases", "supplier", "suppliers", "vendor", "vendors", "payable", "procure", "grn", "order"},
        "purchase_lines": {"purchase", "purchases", "supplier", "suppliers", "vendor", "vendors", "purchase_price", "cost", "margin", "gst", "bonus"},
        "suppliers": {"supplier", "suppliers", "vendor", "vendors", "distributor", "payable", "city", "adda"},
        "customers": {"customer", "customers", "patient", "patients", "khata", "cnic", "mobile", "phone"},
        "doctors": {"doctor", "doctors", "prescriber", "clinic", "hospital", "specialization"},
        "expenses": {"expense", "expenses", "kharcha", "spending", "overhead", "rent", "salary", "utilities", "cost"},
        "prescriptions": {"prescription", "prescriptions", "patient", "patients", "diagnosis", "medication", "dosage", "adherence", "age", "gender"},
        "categories": {"category", "categories", "group", "margin", "profit"},
    }

    scored: List[Tuple[float, str]] = []
    for t in tables:
        score = 0.0
        role = t.get("role", "generic")
        boost_words = role_boosts.get(role, set())
        score += 3.0 * len(q_tokens & boost_words)
        # Direct token match on table name or column names
        tbl_toks = set(re.findall(r"[a-z0-9]+", t["table"].lower()))
        score += 4.0 * len(q_tokens & tbl_toks)
        for col in t.get("cols") or []:
            col_toks = set(re.findall(r"[a-z0-9]+", col.lower()))
            if q_tokens & col_toks:
                score += 1.5
        scored.append((score, t["fq_plain"]))

    scored.sort(key=lambda pair: (-pair[0], pair[1]))
    # Keep top positive-scoring tables (at least 2, at most max_tables before adding join neighbors)
    selected = {fq for sc, fq in scored[:max_tables] if sc > 0}
    if len(selected) < max_tables:
        # Always include core fact/dated tables so general database questions (e.g. "how many months of data?")
        # never lose the primary sales/purchase/inventory tables to alphabetical fallback.
        core_roles = {"sales_headers", "sales_lines", "purchase_headers", "inventory", "suppliers", "products"}
        for t in tables:
            if len(selected) >= max_tables:
                break
            if t.get("role") in core_roles or any(
                re.search(r"date|time_stamp|created", c, re.I) for c in (t.get("cols") or [])
            ):
                selected.add(t["fq_plain"])
    if len(selected) < 2:
        selected = {fq for _, fq in scored[:min(3, len(scored))]}

    # Always include direct join neighbors from Relationships so cross-table joins never break
    rels = schema_meta.get("relationships") or []
    neighbors: set = set()
    for rel in rels:
        if " = " not in rel:
            continue
        left, right = rel.split(" = ", 1)
        t_left = left.rsplit(".", 1)[0].strip()
        t_right = right.rsplit(".", 1)[0].strip()
        if t_left in selected and t_right not in selected and len(selected) + len(neighbors) < max_tables + 1:
            neighbors.add(t_right)
        elif t_right in selected and t_left not in selected and len(selected) + len(neighbors) < max_tables + 1:
            neighbors.add(t_left)
    selected |= neighbors

    kept_lines: List[str] = []
    for ln in schema_text.splitlines():
        if ln.startswith(("Relationships:", "Known join candidates:", "WARNING:", "Registered field meanings:", "Purchase order totals:")):
            kept_lines.append(ln)
            continue
        # Table lines start with `<db>.<table>`
        head = ln.split(" ", 1)[0].strip()
        if head in selected:
            kept_lines.append(ln)
    return "\n".join(kept_lines) if kept_lines else schema_text


def _call_ollama(prompt: str, model: str, num_predict: int = 320, timeout: float = 15.0) -> str:
    from app.core.config import settings
    from app.core.llm import llm

    if hasattr(llm, "is_online_mode") and llm.is_online_mode():
        return llm.generate(
            prompt,
            options={"temperature": 0, "num_predict": max(int(num_predict), 512)},
        ).strip()

    resolved_model = model
    try:
        client = llm._get_client()
        installed = llm._installed_names(client)
        if installed and model not in installed:
            matched = llm._match_model(model, installed)
            if matched:
                resolved_model = matched
            else:
                resolved_model = llm._resolve_model(client, active_model=model, installed=installed)
    except Exception:
        resolved_model = model

    body = {
        "model": resolved_model,
        "prompt": prompt,
        "stream": False,
        "keep_alive": "15m",
        "options": {"temperature": 0, "num_predict": num_predict, "num_ctx": 4096},
    }
    req = urllib.request.Request(
        settings.ollama_host.rstrip("/") + "/api/generate",
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.load(resp)
    return str(data.get("response", "")).strip()


def _extract_sql(raw: str) -> str:
    text = raw.strip()
    m = re.search(r"```(?:sql)?\s*(.*?)```", text, re.DOTALL | re.IGNORECASE)
    if m:
        text = m.group(1).strip()
    else:
        m_open = re.search(r"```(?:sql)?\s*(.*)", text, re.DOTALL | re.IGNORECASE)
        if m_open:
            text = m_open.group(1).strip()
        else:
            m_sel = re.search(r"\b(WITH|SELECT)\b.*", text, re.DOTALL | re.IGNORECASE)
            if m_sel:
                text = m_sel.group(0).strip()
    # Strip stray backticks and literal placeholder 'db_name.' if echoed from prompt
    text = text.replace("`", "")
    text = re.sub(r"\bdb_name\.", "", text)
    # Keep only up to the first semicolon if multiple statements appear
    if ";" in text:
        text = text.split(";", 1)[0].strip() + ";"
    return text.strip()


class _SqliteCorr:
    """Pearson correlation aggregate function CORR(x, y) for read-only SQLite queries."""

    def __init__(self) -> None:
        self.n = 0
        self.sx = 0.0
        self.sy = 0.0
        self.sxx = 0.0
        self.syy = 0.0
        self.sxy = 0.0

    def step(self, x: Any, y: Any) -> None:
        if x is None or y is None:
            return
        try:
            fx = float(x)
            fy = float(y)
        except (TypeError, ValueError):
            return
        self.n += 1
        self.sx += fx
        self.sy += fy
        self.sxx += fx * fx
        self.syy += fy * fy
        self.sxy += fx * fy

    def finalize(self) -> Optional[float]:
        if self.n < 2:
            return None
        num = self.n * self.sxy - self.sx * self.sy
        dx = self.n * self.sxx - self.sx * self.sx
        dy = self.n * self.syy - self.sy * self.sy
        den = (dx * dy) ** 0.5
        if den <= 0:
            return None
        return round(num / den, 4)


def _execute_readonly_sql(
    db_paths: Dict[str, Path],
    sql: str,
    max_rows: int = 100,
    *,
    selected_tables: Optional[Dict[str, List[str]]] = None,
) -> Tuple[List[str], List[Tuple[Any, ...]]]:
    cleaned = sql.strip().rstrip(";").strip()
    if not re.match(r"^(SELECT|WITH)\b", cleaned, re.IGNORECASE):
        raise ValueError("Only read-only SELECT/WITH queries are allowed.")
    if _FORBIDDEN_SQL_RE.search(cleaned):
        raise ValueError("Forbidden SQL keyword detected.")

    from app.security.crypto import attach_readonly_sqlite

    conn = sqlite3.connect("file::memory:?cache=private", uri=True, timeout=5.0)
    conn.create_aggregate("CORR", 2, _SqliteCorr)
    t0 = time.monotonic()
    conn.set_progress_handler(lambda: 1 if (time.monotonic() - t0) > 5.0 else 0, 10000)
    try:
        for db_name, db_path in db_paths.items():
            attach_readonly_sqlite(conn, db_name, db_path)
        reads = set()
        if selected_tables is not None:
            allowed = {(db.casefold(), table.casefold()) for db, tables in selected_tables.items() for table in tables}

            def authorize(action, table, _column, database, _source):
                if action == sqlite3.SQLITE_READ:
                    if database is None and table and any(name == table.casefold() for _, name in allowed):
                        return sqlite3.SQLITE_OK
                    key = ((database or "").casefold(), (table or "").casefold())
                    if key not in allowed:
                        return sqlite3.SQLITE_DENY
                    reads.add(key)
                return sqlite3.SQLITE_OK

            conn.set_authorizer(authorize)
        cur = conn.execute(cleaned)
        if selected_tables is not None and not reads:
            raise ValueError("The query did not read any selected source data.")
        cols = [d[0] for d in (cur.description or [])]
        rows = cur.fetchmany(max_rows)
        return cols, rows
    finally:
        conn.close()


def _format_cell(val: Any) -> str:
    if val is None:
        return "—"
    if isinstance(val, float):
        if val.is_integer():
            return f"{int(val):,}"
        return f"{val:,.2f}"
    if isinstance(val, int):
        return f"{val:,}"
    return str(val)


def _format_sql_result(question: str, cols: List[str], rows: List[Tuple[Any, ...]]) -> str:
    if not rows:
        return "No matching records were found in the selected data for this query."
    if len(rows) == 1 and len(cols) == 1:
        parts = [f"**{c.replace('_', ' ')}**: {_format_cell(v)}" for c, v in zip(cols, rows[0])]
        return " | ".join(parts)
    header = "| " + " | ".join(cols) + " |"
    sep = "| " + " | ".join(["---"] * len(cols)) + " |"
    body = ["| " + " | ".join(_format_cell(v) for v in row) + " |" for row in rows[:50]]
    suffix = f"\n\n*(Showing {min(len(rows), 50)} of {len(rows)} rows)*" if len(rows) > 50 else ""
    return "\n".join([header, sep, *body]) + suffix


def answer_with_dynamic_sql(
    question: str,
    file_ids: Optional[Sequence[str]],
    source_files: Optional[Sequence[str]] = None,
    *,
    interactive: bool = False,
    domain: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Dynamically translate a question into read-only SQLite SQL over selected sources."""
    if _EXTERNAL_WORLD_RE.search(str(question or "")):
        return {
            "answer": "The selected database cannot answer external real-world requests (such as weather, news, or market prices) because those fields do not exist in the selected data.",
            "values": {"status": "unsupported", "reason": "external_world_query", "engine": "dynamic_sql"},
            "sources": [],
        }

    from app.analytics.sql_reasoning import (
        inspect_schema_metadata,
        check_missing_schema_concepts,
        stock_growth_horizon_days,
        try_compound_growth_and_stock_sql,
        try_period_comparison_sql,
        try_single_period_total_sql,
        try_entity_ranking_sql,
        try_multipart_summary_sql,
        sanitize_sqlite_syntax,
        build_source_citations,
        format_verified_sql_answer,
    )

    db_paths, db_tables = _resolve_db_tables(file_ids, source_files, domain=domain)
    is_stock_growth = stock_growth_horizon_days(question) is not None
    if not db_paths and not is_stock_growth:
        print(f"[dynamic_sql] no db_paths for file_ids={file_ids} source_files={source_files}", flush=True)
        return None

    schema_meta = inspect_schema_metadata(db_paths, db_tables)
    cite_file_ids = file_ids or ([k.removeprefix("tab_") for k in db_paths if k.startswith("tab_")] or None)
    _cite = lambda q_sql, period=None: build_source_citations(q_sql, db_paths, db_tables, cite_file_ids, source_files, period_hint=period)

    if is_stock_growth:
        missing = check_missing_schema_concepts(question, schema_meta)
        if missing is not None:
            missing["sources"] = _cite(None)
            return missing
        try:
            solved = try_compound_growth_and_stock_sql(question, db_paths, schema_meta, _execute_readonly_sql, _cite)
            if solved is not None:
                return solved
        except (sqlite3.Error, ValueError) as exc:
            print(f"[dynamic_sql] stock growth calculation failed: {exc}", flush=True)
        return {
            "answer": "I couldn't verify this comparison from the selected sources. It requires dated product sales quantities and current on-hand stock linked by product.",
            "values": {"status": "unsupported", "reason": "stock_growth_requires_linked_sales_and_inventory", "engine": "dynamic_sql"},
            "sources": _cite(None),
        }

    schema_text = _build_schema_context(db_paths, db_tables)
    if not schema_text and interactive:
        schema_lines = []
        for table in schema_meta.get("tables", []):
            date_hint = ""
            if table.get("date_col") and (table.get("date_min") or table.get("date_max")):
                date_hint = f' ({table["date_col"]}:[{table.get("date_min")}..{table.get("date_max")}])'
            schema_lines.append(f'{table["fq_plain"]} [role: {table["role"]}]{date_hint}: {", ".join(table["cols"])}')
        schema_text = "\n".join(schema_lines)
        relationships = schema_meta.get("relationships", [])
        if relationships:
            schema_text += "\nKnown join candidates: " + "; ".join(relationships)
    if not schema_text:
        print(f"[dynamic_sql] empty schema_text for db_paths={db_paths}", flush=True)
        if interactive:
            return {
                "answer": "I couldn't inspect any usable tables in the selected sources.",
                "values": {"status": "unsupported", "reason": "no_readable_selected_tables", "engine": "dynamic_sql"},
                "sources": [],
            }
        return None

    def unavailable(answer, reason):
        return {
            "answer": answer,
            "values": {"status": "unavailable", "reason": reason, "engine": "dynamic_sql"},
            "sources": [],
        }

    # Dynamic check for city/branch/location filters not present in schema or distinct values
    loc_match = re.search(r"\b(lahore|karachi|islamabad|rawalpindi|faisalabad|multan|peshawar|quetta|sialkot|hyderabad)\b", str(question or ""), re.IGNORECASE)
    if loc_match and not interactive:
        loc = loc_match.group(1)
        if loc.casefold() not in schema_text.casefold():
            return {
                "answer": f"The selected data cannot answer this request: There is no column or recorded value matching location/branch '{loc}' in the selected tables.",
                "values": {"status": "unsupported", "reason": f"missing_location:{loc}", "engine": "dynamic_sql"},
                "sources": _cite(None, None),
            }

    # Fast fail-closed check when question explicitly asks for concepts/columns absent from selected schema
    missing_check = check_missing_schema_concepts(question, schema_meta)
    if missing_check is not None:
        missing_check["sources"] = _cite(None, None)
        return missing_check

    # Schema-driven deterministic solvers for complex multi-step / comparison / multi-part queries
    for solver in (
        try_period_comparison_sql,
        try_single_period_total_sql,
        try_entity_ranking_sql,
        try_multipart_summary_sql,
    ):
        try:
            solved = solver(question, db_paths, schema_meta, _execute_readonly_sql, _cite)
            if solved is not None:
                return solved
        except Exception as exc:
            print(f"[dynamic_sql] {solver.__name__} skipped: {exc}", flush=True)

    model = _select_rewriter_model()
    distinct_scalar = bool(re.search(r"\b(?:how many|count(?: of)?|number of)\s+(?:distinct|different|unique)\b", question, re.I)) and not re.search(
        r"\b(?:per|by|each|every|for each|breakdown|compare|versus|between)\b", question, re.I
    )
    needs_relative_date_rules = bool(re.search(
        r"\b(latest(?:\s+recorded)?\s+(?:day|date|sales\s+day)|last\s+\d+|tod[ae]y|yest[ae]r?day|aaj|kal|this\s+(?:week|month)|last\s+(?:week|month)|zero\s+transactions|7[\s-]+day|seven\s+calendar|30[\s-]+day)\b",
        str(question or ""),
        re.IGNORECASE,
    ))
    _today_iso = date.today().isoformat()
    _yesterday_iso = (date.today() - timedelta(days=1)).isoformat()
    date_cte_rules = (
        f"- Current local date (today) is '{_today_iso}'; yesterday is '{_yesterday_iso}'. For 'today' / 'aaj', filter `DATE(<date_col>) = '{_today_iso}'` (single scalar aggregate, NO GROUP BY). For 'yesterday' / 'kal', filter `DATE(<date_col>) = '{_yesterday_iso}'` (single scalar aggregate, NO GROUP BY).\n"
        "- For 'latest recorded sales day', define a CTE using the sales header table/date column from the schema: WITH latest AS (SELECT MAX(DATE(<date_col>)) AS d FROM <headers_table>) and compare DATE(<date_col>) = DATE(latest.d).\n"
        "- For 'seven calendar days ending on the latest recorded sales day': DATE(<date_col>) BETWEEN DATE(latest.d, '-6 days') AND DATE(latest.d). For '30 calendar days': DATE(latest.d, '-29 days') AND DATE(latest.d).\n"
        "- For 'Include days with zero transactions', use: WITH RECURSIVE dates(d) AS (SELECT DATE(MAX(DATE(<date_col>)), '-6 days') FROM <headers_table> UNION ALL SELECT DATE(d, '+1 day') FROM dates WHERE d < (SELECT MAX(DATE(<date_col>)) FROM <headers_table>)) SELECT dates.d, COALESCE(SUM(...), 0), COUNT(DISTINCT ...) FROM dates LEFT JOIN <headers_table> ON DATE(<date_col>) = dates.d GROUP BY dates.d ORDER BY dates.d.\n"
        if needs_relative_date_rules
        else "- Query all matching rows directly without any date filter unless a specific month/year/date range is requested.\n"
    )
    from app.core.llm import llm as _llm_ref
    is_online_llm = bool(hasattr(_llm_ref, "is_online_mode") and _llm_ref.is_online_mode())
    pruned_schema = _prune_schema_for_question(
        question,
        schema_text,
        schema_meta,
        max_tables=12 if is_online_llm else 5,
    )
    if is_online_llm and not interactive:
        ql_check = str(question or "").casefold()
        has_vague_superlative = bool(re.search(r"\b(best|worst|biggest|busiest)\b", ql_check))
        has_explicit_metric = bool(re.search(
            r"\b(ranked\s+by|by\s+(?:total|purchase|sales|revenue|spend|value|amount|count|number|orders?|quantity|units?|profit|margin|delivery|average|avg)|"
            r"highest|lowest|most|least|total|revenue|sales|spend|purchase\s+(?:value|amount|orders?)|quantity|units?|orders?|delivery)\b",
            ql_check,
        ))
        clarify_rule = (
            "- Because the question uses a vague subjective word ('best', 'worst', 'biggest', 'busiest') with NO metric specified, reply ONLY with `CLARIFY:` followed by a 1-line plain-English question and a Markdown table (`| # | Metric | Description |`) listing 2-4 concrete business options supported by Schema (never mention raw SQL, table names like tbl_14, or raw column names).\n"
            if (has_vague_superlative and not has_explicit_metric)
            else ""
        )
        base_prompt = (
            "You are an expert SQLite analyst. Write ONE read-only SQLite SELECT/WITH query for the question using ONLY the exact `<db>.<table>` and column names in Schema.\n"
            "Rules:\n"
            f"{clarify_rule}"
            "- Only reply `UNSUPPORTED: <missing field>` when the requested entity or concrete field truly does not exist anywhere in Schema.\n"
            "- Never use backticks or invent columns. Filter `COALESCE(RETURNED, 0) = 0` or `COALESCE(IsCancelled, 0) = 0` when that column exists.\n"
            "- For revenue/sales/purchase totals, use the `(amount)` column on `[role: headers ...]` / `[role: purchase_headers ...]` without unnecessary JOINs (join `[role: suppliers ...]` on `supplier_id = id` when ranking suppliers by name).\n"
            "- Use `strftime('%Y-%m', <date_col>)` for months (e.g. '8th month' = month '08', '9th month' = month '09' in the schema's year range). For comparisons across months/groups, return one row per group (`GROUP BY`) or `p1, p2, p2 - p1 AS change_amount, ROUND(100.0 * (p2 - p1) / NULLIF(p1, 0), 2) AS pct_change`.\n"
            "- Use `LOWER(<col>) LIKE '%<term>%'` for product/entity name filters, `COUNT(DISTINCT <id>)` for distinct transactions, and `ORDER BY ... DESC/ASC LIMIT N` for top/bottom N.\n"
            "- Output ONLY the SQLite query (no markdown or explanation).\n\n"
            f"Schema:\n{pruned_schema}\n\n"
            f"Question: {question}\n"
            "SQL:"
        )
    else:
        base_prompt = (
        "You are an expert SQLite data analyst. First verify which tables, exact columns, and Relationships in the Schema below support the question, then write ONE read-only SQLite SELECT/WITH query.\n"
        "If a required metric, entity, or concept does NOT exist in ANY table in the Schema below, do NOT invent column names—reply ONLY with `UNSUPPORTED: <exact missing field or table>`.\n"
        "If a word such as biggest, best, or busiest does not define a ranking measure, reply ONLY with `CLARIFY: <one question naming the plausible measures>`.\n"
        "Never substitute a related scalar for an entity ranking. Keep every requested measure, grouping, filter, and period. "
        "Purchase orders, actual payments, outstanding balances, and units sold are different measures. If the needed join is not supported, return UNSUPPORTED.\n"
        "For multi-step questions (comparisons, ratios, rankings with filters, or cross-table stock checks), break the computation into clean CTEs (`WITH step1 AS (...), step2 AS (...) SELECT ...`) validated strictly against the exact table and column names in the Schema.\n\n"
        "SQLite Rules:\n"
        "- Always use the exact `<db>.<table>` name and exact column names listed after `(N rows):` in the schema (NEVER use backticks or role-hint labels like `paid`, `balance`, or `amount` unless that exact column exists in the table).\n"
        "- For sales/purchase revenue, totals, or averages, ALWAYS use the mapped `(amount)` column from the schema (e.g. GRAND_TOTAL, NetTotalAmount, SUB_TOTAL, Amount, TOTAL, NetPayable). Use PaidAmount/PAID, BalanceAmount/AMOUNT_DUE, Discount, or Tax ONLY when the question explicitly asks for paid, balance/due, discount, or tax.\n"
        "- For sales/purchase revenue, totals, averages, counts, or breakdowns by client type, cashier, doctor, or month/date, query ONLY the single `[role: headers ...]` (or `[role: purchase_headers ...]`) table — NEVER JOIN lookup or line-item tables when that table already has the needed columns.\n"
        "- Query a single table whenever all needed columns are already in that table; never JOIN a lookup table when the name/type column already exists in the header or detail table.\n"
        "- When grouping by product, supplier, customer, patient, doctor, or cashier, always SELECT and GROUP BY the human-readable name column (not just a raw Code or ID) and filter `WHERE <group_col> IS NOT NULL AND TRIM(<group_col>) != ''` so blank/null values are excluded.\n"
        "- When a table has line-item grain (multiple rows per Bill_No/Invoice_No), use line-item columns (`Qty`, `Amount`, `Discount_Amount`, `Bonus`) for product/item aggregations—NEVER sum bill-level `Total_*` columns (like `Total_Qty`, `Total_Amount`) per product.\n"
        "- For overall totals, averages, counts, or period/group comparisons (e.g. comparing two months or categories), ALWAYS aggregate using SUM(...)/AVG(...)/COUNT(...) (and GROUP BY `strftime('%Y-%m', <date_col>)` or the group column)—NEVER return raw unaggregated rows.\n"
        "- For top/bottom N rankings, use ORDER BY ... DESC/ASC LIMIT N (never SELECT TOP N); for plural 'Which <entities>...' rankings without a count, use LIMIT 5.\n"
        "- Apply ONLY filters explicitly requested in the question (plus COALESCE(RETURNED, 0) = 0 or COALESCE(IsCancelled, 0) = 0 when that column exists in the table). Never invent unrequested WHERE filters (NEVER add `!= 0` or `> 0` on Stock, Qty, or Amount unless explicitly asked).\n"
        "- When using `GROUP BY`, ALWAYS wrap every non-grouped numeric expression (like `SUM(Stock * Unit_Cost)` or `SUM(Amount)`) in an aggregate function (`SUM`, `AVG`, `MIN`, `MAX`, `COUNT`).\n"
        f"{date_cte_rules}"
        "- For a specific month (e.g. July 2026), ALWAYS use `strftime('%Y-%m', <date_col>) = '2026-07'` (NEVER `BETWEEN '2026-07-01' AND '2026-08-01'`). For 'latest month', filter `strftime('%Y-%m', <date_col>) = (SELECT MAX(strftime('%Y-%m', <date_col>)) FROM <table>)` (NEVER filter to a single `MAX(DATE(...))` day). For explicit date ranges, use `DATE(<date_col>) BETWEEN 'YYYY-MM-DD' AND 'YYYY-MM-DD'`.\n"
        "- When filtering by a product, brand, or entity name (unless a full exact SKU/code is given), use case-insensitive substring matching `LOWER(<name_col>) LIKE '%<term>%'` instead of exact `=` so variants/pack sizes are all included. NEVER invent unrequested month/date filters.\n"
        "- For 'how many products/items/units were sold' (total volume), ALWAYS use `SUM(<qty_col>)`. Only use `COUNT(DISTINCT <product_col>)` when the question explicitly asks for 'unique', 'distinct', or 'different' products/medicines/items.\n"
        "- For payment/collection/unpaid percentages: `% collected/paid` = `ROUND(100.0 * SUM(<paid_col>) / NULLIF(SUM(<total_col>), 0), 2)`; `% unpaid/outstanding` = `ROUND(100.0 * SUM(<balance_col>) / NULLIF(SUM(<total_col>), 0), 2)`.\n"
        "- For bill/invoice payment status counts (group by `<bill_id_col>` first if line-item grain, using `SUM(<paid_col>)` and `SUM(<balance_col>)`): fully paid = `balance = 0`; partially paid = `paid > 0 AND balance > 0`; completely unpaid = `paid = 0`. For total or per-branch outstanding/unpaid balance or balance recovery ('reduce unpaid balances by X%'), ALWAYS use `SUM(<balance_col>)` across ALL rows (never `MAX(Total)`, never group by `<bill_id_col>` before `LIMIT 1`, and never filter `paid = 0` unless 'completely unpaid' is asked).\n"
        "- Use COUNT(DISTINCT <id_col>) for distinct transactions/orders.\n"
        "- Effective stock/quantity with partial packs: COALESCE(QUANTITY, 0) + COALESCE(SUB_ITEMS, 0) * 1.0 / NULLIF(COALESCE(ITEMS_PER_UNIT, 1), 0).\n"
        "- Non-service products: COALESCE(SERVICE_ITEM, 0) = 0.\n"
        "- For ties requiring lowest ID, add ORDER BY ..., ID ASC LIMIT 1.\n"
        "- For overall 'average <metric> per transaction' or 'average transaction value' (without 'for each <group>'), compute a single scalar AVG(...) WITHOUT GROUP BY or LIMIT 1.\n"
        "- When asking which <entity> (product/category/customer/etc.) generated the highest or lowest total <metric>, ALWAYS GROUP BY <entity> and ORDER BY SUM(<metric>) DESC/ASC LIMIT 1—never order by unaggregated row values.\n"
        "- When comparing specific groups/categories/years/methods (e.g. 'Compare A and B' or 'between 2024 and 2025 by year'), ALWAYS SELECT the group column and `GROUP BY <group_col>` so one row is returned per group (do NOT pivot into separate columns).\n"
        "- For percentage of total (e.g. '% of transactions where X' or '% of revenue from Y'), the numerator MUST be `SUM(CASE WHEN <cond> THEN <val_or_1> ELSE 0 END)` and the denominator MUST be the unfiltered total `SUM(<val_or_1>)` or `COUNT(*)` over ALL rows: `ROUND(100.0 * SUM(CASE WHEN <cond> THEN <val_or_1> ELSE 0 END) / NULLIF(SUM(<val_or_1>), 0), 2)`.\n"
        "- When the question asks about 'month', 'each month', or 'monthly', ALWAYS group by `strftime('%Y-%m', <date_col>)` (NEVER by `DATE(<date_col>)` or raw `<date_col>`).\n"
        "- For 'average daily <metric>' (overall or 'for each month'), ALWAYS compute daily sums first in a CTE `WITH daily AS (SELECT DATE(<date_col>) AS d, strftime('%Y-%m', <date_col>) AS m, SUM(<amount_col>) AS rev FROM <tbl> GROUP BY DATE(<date_col>))` then `SELECT m, ROUND(AVG(rev), 2) AS avg_daily_rev FROM daily GROUP BY m ORDER BY m` (or `SELECT AVG(rev) FROM daily` if overall).\n"
        "- For day of the week, GROUP BY the day-of-week expression directly on the base table with `SUM(<amount_col>)` (NOT by `DATE(<date_col>)`): `CASE CAST(strftime('%w', <date_col>) AS INTEGER) WHEN 0 THEN 'Sunday' WHEN 1 THEN 'Monday' WHEN 2 THEN 'Tuesday' WHEN 3 THEN 'Wednesday' WHEN 4 THEN 'Thursday' WHEN 5 THEN 'Friday' ELSE 'Saturday' END`.\n"
        "- When the question asks about 'age group' (e.g. 0-17, 18-35, 36-59, 60+), ALWAYS compute and GROUP BY `CASE WHEN <age_col> <= 17 THEN '0-17' WHEN <age_col> <= 35 THEN '18-35' WHEN <age_col> <= 59 THEN '36-59' ELSE '60+' END` (never group by raw age).\n"
        "- For 'for each X, which Y contributed the largest/highest...' ALWAYS use `ROW_NUMBER() OVER (PARTITION BY X ORDER BY SUM(<val_col>) DESC) AS rn` in a CTE and filter `WHERE rn = 1`.\n"
        "- For 'highest percentage of total revenue' or 'top-performing <entities> that contribute most to total revenue', compute `SUM(<amount_col>) AS revenue` and `ROUND(100.0 * SUM(<amount_col>) / NULLIF((SELECT SUM(<amount_col>) FROM <tbl>), 0), 2) AS pct_share` and `ORDER BY revenue DESC LIMIT 5` (or `LIMIT 1` if singular 'Which <entity>'). ONLY use a cumulative `80%` / Pareto CTE (`WHERE cum_rev - rev < 0.80 * total_rev`) when the question explicitly mentions '80%', 'Pareto', or 'cumulative'.\n"
        "- For correlation/relationship between two numeric columns x and y, use `SELECT ROUND(CORR(x, y), 4) AS correlation` (CORR(x, y) is supported).\n"
        "- For period-over-period change ('from A to B' or 'Compare A and B ... percentage increase or decrease'), ALWAYS compute `p2 - p1` (where `p1` is earlier period A and `p2` is later period B) and ALWAYS return `p1`, `p2`, `p2 - p1 AS change_amount`, and `ROUND(100.0 * (p2 - p1) / NULLIF(p1, 0), 2) AS pct_change`.\n"
        "- For what-if discount or balance reduction ('reduces discounts/balances by X%, how much additional revenue / how much must be recovered'), the delta/amount is `ROUND(SUM(<col>) * (X / 100.0), 2)` (use `X / 100.0`, NOT `1 - X / 100.0`).\n"
        "- For 'which <entities> were sold in all <groups>' (e.g. all branches/stores/months), use `GROUP BY <entity_col> HAVING COUNT(DISTINCT <group_col>) = (SELECT COUNT(DISTINCT <group_col>) FROM <tbl>)`.\n"
        "- For 'which <group> should management focus on improving based on revenue and outstanding balance', return `<group>`, `SUM(<total_col>) AS revenue`, `SUM(<balance_col>) AS outstanding`, and `ROUND(100.0 * SUM(<balance_col>) / NULLIF(SUM(<total_col>), 0), 2) AS unpaid_pct`, ordered by `unpaid_pct DESC, revenue ASC LIMIT 1`.\n"
        "- If supported and unambiguous, output ONLY the SQLite query (no markdown prose).\n\n"
        f"Schema:\n{_prune_schema_for_question(question, schema_text, schema_meta)}\n\n"
        f"Question: {question}\n"
        "SQL:"
    )
    if interactive:
        from app.analytics.capability_data import ASAAN

        available = {table["fq_plain"]: set(table["cols"]) for table in schema_meta.get("tables", [])}
        mappings = []
        for database, roles in ASAAN.items():
            for role, relation in roles.items():
                name = f'{database}.{relation["table"]}'
                fields = [f"{key}={field}" for key, field in relation["fields"].items() if field in available.get(name, set())]
                if fields:
                    mappings.append(f"{name} is {database} {role}: {', '.join(fields)}")
        if mappings:
            pruned_interactive = "Registered field meanings:\n" + "\n".join(mappings) + "\n\n" + _prune_schema_for_question(
                question, schema_text, schema_meta, max_tables=12 if is_online_llm else 7
            )
        else:
            pruned_interactive = _prune_schema_for_question(
                question, schema_text, schema_meta, max_tables=12 if is_online_llm else 7
            )
        mapped = ASAAN["inventory"]
        purchase, supplier = mapped["purchase_headers"], mapped["suppliers"]
        purchase_name, supplier_name = f'inventory.{purchase["table"]}', f'inventory.{supplier["table"]}'
        purchase_fields, supplier_fields = purchase["fields"], supplier["fields"]
        has_supplier_spend = (
            bool(re.search(r"\b(?:suppliers?|vendors?|wholesalers?|distributors?)\b", question, re.I))
            and bool(re.search(r"\b(?:rank|top|bottom|most|least|highest|lowest|largest|smallest|biggest|cheapest)\b", question, re.I))
            and {purchase_fields["supplier_id"], purchase_fields["amount"]} <= available.get(purchase_name, set())
            and {supplier_fields["id"], supplier_fields["name"]} <= available.get(supplier_name, set())
        )
        if has_supplier_spend:
            pruned_interactive += (
                f'\nPurchase order totals: {purchase_name}.{purchase_fields["amount"]}. '
                f'Supplier join: {purchase_name}.{purchase_fields["supplier_id"]} = {supplier_name}.{supplier_fields["id"]}. '
                "Order totals are not proof of supplier payments."
            )
        distinct_line = (
            "DISTINCT_COUNT: database.table.physical_column for an unfiltered count of different values across all rows of one selected table.\n"
            if distinct_scalar else ""
        )
        age_group_rule = (
            "- For 'age group', bucket ages using `CASE WHEN <age_col> <= 17 THEN '0-17' WHEN <age_col> <= 35 THEN '18-35' WHEN <age_col> <= 59 THEN '36-59' ELSE '60+' END AS Age_Group` and GROUP BY `Age_Group`.\n"
            if re.search(r"\bage\s+group", str(question or ""), re.I) else ""
        )
        base_prompt = (
            "You are a read-only SQLite query planner. Return exactly one decision for the question.\n"
            "CLARIFY: <one question> if the measure or meaning is ambiguous.\n"
            "UNSUPPORTED: <specific missing field or relationship> if the required facts cannot be computed.\n"
            + distinct_line
            + ("SUPPLIER_SPEND: highest|lowest <integer> for ranking suppliers by total purchase order amount across all selected records, with no extra filters. "
               "Use highest for most spend and lowest for least spend. Examples: SUPPLIER_SPEND: highest 1 or SUPPLIER_SPEND: lowest 1. "
               "Never choose it for actual payments, balances, an explicit percentage, or a selected period.\n" if has_supplier_spend else "")
            + "Otherwise return ONE SQLite SELECT or WITH statement ONLY (no markdown prose).\n"
            "Rules:\n"
            "- Use exact `<db>.<table>` and exact column names from Selected schema (never invent columns or use backticks).\n"
            "- For sales/revenue/purchase/expense totals (including phrasing like 'sale of September', 'September sales', 'sales in August', 'aaj ki sale'), ALWAYS aggregate with `SUM(...)` on the table's exact bill/line total column from Selected schema — NEVER invent column names, NEVER return raw individual invoice rows unless the user explicitly asks to 'list' or 'show all' invoices/transactions, and NEVER sum an unpaid/due/balance column unless the user explicitly asks for unpaid/due balance.\n"
            "- Do NOT add extra `WHERE` filters (such as `IsControlledDrug = 1` or `discount > 0`) that the user did not ask for.\n"
            "- Prefer a single clean `SELECT ... JOIN ... GROUP BY ... ORDER BY ...` query; never reference a CTE column name on a different base table alias.\n"
            "- Use `COALESCE(IsCancelled, 0) = 0` or `COALESCE(RETURNED, 0) = 0` when that column exists.\n"
            "- If a table has a `txn_type` column containing mixed types (e.g. `['sale', 'purchase', 'refund']`), filter `LOWER(txn_type) = 'sale'` for sales/revenue questions (or `'purchase'` for purchases) WITHOUT grouping by `txn_type` unless asked.\n"
            "- For overall totals/counts/averages (without 'by'/'per'/'each'), return a single aggregate row WITHOUT `GROUP BY`.\n"
            "- For breakdowns (`by ...`, `each ...`) and rankings (`top N`, `which ...`, Roman Urdu `sab se ziada bikne wali` = top-selling products), ALWAYS include `GROUP BY` and `ORDER BY <metric> DESC` (with `LIMIT N` or `LIMIT 10` for rankings). When ranking entities (customers, doctors, suppliers, products, invoices), ALWAYS select the human-readable Name/BillNo column alongside the metric and return `LIMIT 5` (or `LIMIT 10` for invoices) rather than `= (SELECT MAX(...))`.\n"
            "- When joining across two tables/sheets, use the exact matching column listed in Relationships (e.g. `Product_Name = Product_Name` or `ProductCode = Code`) — NEVER join a Name column to an ID column.\n"
            "- For expenses / kharcha questions, query the expenses table (e.g. `inventory.tbl_17`) using `SUM(AMOUNT)`.\n"
            + age_group_rule
            + (
                f"- Current local date: today is '{_today_iso}', yesterday is '{_yesterday_iso}'. "
                f"For 'today'/'aaj', filter DATE(<date_col>) = '{_today_iso}' with NO GROUP BY. "
                f"For 'yesterday'/'kal', filter DATE(<date_col>) = '{_yesterday_iso}' with NO GROUP BY.\n"
                if needs_relative_date_rules else ""
            )
            + f"\nSelected schema:\n{pruned_interactive}\n\nUser question: {question}\nDecision:"
        )

    model_started = time.monotonic()
    try:
        raw = _call_ollama(base_prompt, model=model, num_predict=360 if interactive else 450, timeout=40.0 if interactive else 60.0)
    except Exception as exc:
        print(f"[dynamic_sql] base _call_ollama failed: {exc}", flush=True)
        if is_online_llm:
            return unavailable(f"Online LLM query failed: {exc}", "online_llm_error")
        if interactive:
            return unavailable("I couldn't build a query from the selected data because the local query model didn't respond successfully.", "query_model_unavailable")
        return None

    if interactive and has_supplier_spend:
        supplier_plan = re.fullmatch(r"SUPPLIER_SPEND:\s*(highest|lowest)\s+([1-9]\d?)", raw, re.I)
        if supplier_plan:
            direction = supplier_plan[1].casefold()
            low = bool(re.search(r"\b(?:least|lowest|smallest|minimum|bottom|cheapest)\b", question, re.I))
            high = bool(re.search(r"\b(?:most|highest|largest|maximum|top|biggest)\b", question, re.I))
            if (low and direction != "lowest") or (high and direction != "highest"):
                return unavailable("I couldn't verify that the ranking direction matches what you asked for.", "query_did_not_match_request")
            if re.search(r"\b(pay(?:ment|ments|ing)?|paid|cash)\b", question, re.I):
                return unavailable("I couldn't verify supplier payments from the selected data. Purchase order totals do not show what was actually paid to a supplier.", "supplier_payment_measure_not_verified")
            if re.search(r"\b(balance|balances|count|quantity|units|percent\w*|ratio|today|yesterday|months?|weeks?|years?|20\d{2})\b", question, re.I):
                return unavailable("I couldn't verify that a purchase-order spend ranking uses the measure and period you requested.", "query_did_not_match_request")
            from app.analytics.capability_service import rank_suppliers_by_spend

            answer, sources, status = rank_suppliers_by_spend(file_ids, source_files, "pharmacy", int(supplier_plan[2]), direction)
            return {"answer": answer, "sources": sources, "values": {"status": status, "engine": "semantic_supplier_ranking"}}

    if raw.upper().startswith("CLARIFY:"):
        reason = raw.split(":", 1)[1].strip()
        if reason:
            return {
                "answer": reason,
                "values": {"status": "needs_clarification", "reason": "ambiguous_request", "engine": "dynamic_sql"},
                "sources": [],
            }

    if raw.upper().startswith("UNSUPPORTED:"):
        reason = re.sub(r"^(?:followed by (?:the )?reason that\s+)", "", raw.split(":", 1)[1].strip(), flags=re.I)
        return {
            "answer": (f"I couldn't verify this request from the selected data. {reason}" if interactive else f"The selected data cannot answer this request: {reason}"),
            "values": {"status": "unsupported", "reason": reason, "engine": "dynamic_sql"},
            "sources": _cite(None, None),
        }

    distinct_plan = re.fullmatch(r"DISTINCT_COUNT:\s*([\w]+)\.([\w]+)\.([\w]+)", raw, re.I) if interactive and distinct_scalar else None
    if distinct_plan:
        database, table_name, field = (value.casefold() for value in distinct_plan.groups())
        sql = None
        for table in schema_meta["tables"]:
            if (table["db"].casefold(), table["table"].casefold()) != (database, table_name):
                continue
            column = next((item for item in table["cols"] if item.casefold() == field), None)
            if column is not None:
                quoted = column.replace('"', '""')
                sql = f'SELECT COUNT(DISTINCT "{quoted}") AS "Distinct {quoted}" FROM {table["fq"]}'
            break
        if sql is None:
            return unavailable("I couldn't match the field for this distinct count to a column in the selected tables.", "query_validation_failed")
    else:
        sql = sanitize_sqlite_syntax(_extract_sql(raw))
    sql = re.sub(
        r"(?<!DATE\()(?<!\w)([A-Za-z_][A-Za-z0-9_.]*(?:Date|DateTime|Time_Stamp|Created|Updated)[A-Za-z0-9_]*)\s+BETWEEN\s+'(\d{4}-\d{2}-\d{2})'\s+AND\s+'(\d{4}-\d{2}-\d{2})'",
        r"DATE(\1) BETWEEN '\2' AND '\3'",
        sql,
        flags=re.IGNORECASE,
    )
    last_err: Optional[str] = None
    all_tbl_map: Dict[str, str] = {}
    all_real_tbls: Dict[str, str] = {}
    for _tlist in db_tables.values():
        for _t in _tlist:
            all_real_tbls[_t.casefold()] = _t
            if _t.lower().startswith("tbl_"):
                all_tbl_map[_t[4:].lower()] = _t
    attempts = 2 if interactive else 3
    for attempt in range(attempts):
        try:
            for _short, _full in all_tbl_map.items():
                if not re.search(rf"\b(?:WITH|,)\s+{re.escape(_short)}\s+AS\b", sql, re.IGNORECASE):
                    sql = re.sub(rf"(\b(?:FROM|JOIN)\s+(?:[A-Za-z_][A-Za-z0-9_]*\.)?){re.escape(_short)}\b", rf"\g<1>{_full}", sql, flags=re.IGNORECASE)
            # Heal stray hyphens models sometimes insert inside unquoted table names (e.g. e-commerce_... -> ecommerce_...)
            def _heal_hyphen_tbl(m):
                raw_ident = m.group(2)
                if "-" in raw_ident:
                    cand = raw_ident.replace("-", "").casefold()
                    if cand in all_real_tbls:
                        return m.group(1) + all_real_tbls[cand]
                return m.group(0)
            sql = re.sub(r"(\b(?:FROM|JOIN)\s+(?:[A-Za-z_][A-Za-z0-9_]*\.)?)([A-Za-z_][A-Za-z0-9_-]*)", _heal_hyphen_tbl, sql, flags=re.IGNORECASE)
            sql = re.sub(r"\b([A-Za-z_][A-Za-z0-9_]*\.)?(IsCancelled|RETURNED|SERVICE_ITEM)\s*=\s*(?:'false'|false\b)", r"COALESCE(\1\2, 0) = 0", sql, flags=re.IGNORECASE)
            cols, rows = _execute_readonly_sql(db_paths, sql, selected_tables=db_tables)
            top_n_match = re.search(r"\b(?:top|bottom|first|which)\s+(\d+)\b", str(question or ""), re.IGNORECASE)
            want_n = int(top_n_match.group(1)) if top_n_match else (
                10 if re.search(r"\bwhich\s+(?:invoices|bills|orders)\b", str(question or ""), re.IGNORECASE) else (
                    5 if re.search(r"\bwhich\s+(?:doctors|products|customers|suppliers|cashiers|items)\b", str(question or ""), re.IGNORECASE) else 0
                )
            )
            if want_n > 1 and len(rows) == 1 and re.search(r"\bLIMIT\s+1\b", sql, re.IGNORECASE):
                sql = re.sub(r"\bLIMIT\s+1\b", f"LIMIT {want_n}", sql, flags=re.IGNORECASE)
                cols, rows = _execute_readonly_sql(db_paths, sql, selected_tables=db_tables)
            elif want_n > 1 and len(rows) > want_n and not re.search(r"\bLIMIT\s+\d+\b", sql, re.IGNORECASE) and re.search(r"\bORDER\s+BY\b", sql, re.IGNORECASE):
                sql = sql.rstrip("; \n\t") + f" LIMIT {want_n}"
                cols, rows = _execute_readonly_sql(db_paths, sql, selected_tables=db_tables)
            needs_topn_repair = want_n > 1 and len(rows) == 1
            is_empty_or_null = not rows or (len(rows) == 1 and all(v is None for v in rows[0]))
            if is_empty_or_null:
                # Generalized deterministic fallback: if an exact string equality filter on a name/text column
                # returned 0/NULL rows, broaden it to case-insensitive substring matching (`LOWER(col) LIKE '%val%'`).
                like_sql = re.sub(
                    r"\b([A-Za-z_][A-Za-z0-9_.]*(?:Name|Title|Brand|Generic|Category|Item|Product|Medicine|Customer|Patient|Supplier|Vendor|Branch|Store)[A-Za-z0-9_]*)\s*=\s*'([^'%_]+)'",
                    lambda m: f"LOWER({m.group(1)}) LIKE '%{m.group(2).strip().lower()}%'",
                    sql,
                    flags=re.IGNORECASE,
                )
                if like_sql != sql:
                    try:
                        cols2, rows2 = _execute_readonly_sql(db_paths, like_sql, selected_tables=db_tables)
                        if rows2 and not (len(rows2) == 1 and all(v is None for v in rows2[0])):
                            sql, cols, rows = like_sql, cols2, rows2
                            is_empty_or_null = False
                    except Exception:
                        pass
            q_for_scalar = re.sub(r"\bdeduplicated\s+by\s+[a-z0-9_]+\b", "", str(question or ""), flags=re.I)
            is_scalar_q = bool(re.search(r"\b(total|average|avg|how many|count|projected?|retained|recover|sale\s+of|sales\s+(?:of|in)|revenue\s+(?:of|in)|expenses?\s+(?:of|in)|purchases?\s+(?:of|in))\b", q_for_scalar, re.I)) and not bool(
                re.search(r"\b(by|per|each|every|break\s*down|breakdown|top|bottom|compare|trend|monthly|daily|weekly|which|who|highest|lowest|list|between|among|versus|vs\.?|prefer|different|80%|gender|age\s+group)\b", q_for_scalar, re.I)
            )
            needs_scalar_repair = is_scalar_q and len(rows) > 1
            if interactive and distinct_scalar and (len(rows) != 1 or len(cols) != 1 or not re.search(r"\bCOUNT\s*\(\s*DISTINCT\b", sql, re.I)):
                return unavailable("I couldn't verify a single distinct count for the field you requested.", "query_did_not_match_request")
            has_agg = bool(re.search(r"\b(SUM|AVG|COUNT|MIN|MAX)\s*\(", sql, re.IGNORECASE))
            joined_tbls = re.findall(r"\bJOIN\s+(?:[A-Za-z_][A-Za-z0-9_]*\.)?([A-Za-z_][A-Za-z0-9_]*)", sql, re.IGNORECASE)
            ql = str(question or "").casefold()
            has_line_intent = bool(re.search(r"\b(product|products|item|items|medicine|medicines|drug|drugs|qty|quantity|quantities|unit|units|batch|batches|line|loose|pack|packs)\b", ql))
            cte_names = {c.lower() for c in re.findall(r"\b(?:WITH|,)\s+([A-Za-z_][A-Za-z0-9_]*)\s+AS\s*\(", sql, re.IGNORECASE)}
            real_tbls_lower = {t.lower() for tlist in db_tables.values() for t in tlist}
            unrequested_joins = [
                jt for jt in joined_tbls
                if jt.lower() not in cte_names
                and jt.lower() in real_tbls_lower
                and "dates" not in jt.lower()
                and (
                    (
                        not any(
                            stem in ql
                            for stem in (
                                jt.lower().removeprefix("tbl_").rstrip("s"),
                                jt.lower().removeprefix("tbl_"),
                            )
                            if len(stem) >= 3
                        )
                        and not jt.lower().startswith("tbl_sales")
                        and not jt.lower().startswith("tbl_purchase")
                    )
                    or (
                        ("detail" in jt.lower() or "line" in jt.lower())
                        and not has_line_intent
                    )
                )
            ]
            needs_unrequested_join_repair = bool(unrequested_joins)
            needs_agg_repair = (
                not has_agg
                and len(rows) > 5
                and bool(re.search(
                    r"\b(total|revenue|sales?|spend|purchases?|expenses?|profit|margin|average|avg|count|compare|how much|how many|bikri|farokht|kharch[ae]y?|munafa|nafa|kitni|kitna|kitne)\b",
                    str(question or ""),
                    re.IGNORECASE,
                ))
                and not bool(re.search(r"\b(list|show all|every|transactions|invoices|records|details|individual)\b", str(question or ""), re.IGNORECASE))
            )
            needs_pct_repair = (
                bool(re.search(r"\b(percentage|percent|%)\b", ql))
                and (
                    any(isinstance(v, (int, float)) and v > 100.0 for row in rows for v in row)
                    or (
                        len(rows) == 1
                        and len(cols) == 1
                        and isinstance(rows[0][0], (int, float))
                        and float(rows[0][0]) in (0.0, 100.0)
                        and bool(re.search(r"\bWHERE\b", sql, re.IGNORECASE))
                    )
                )
            )
            needs_month_repair = (
                bool(re.search(r"\b(each\s+month|which\s+month|per\s+month|monthly)\b", ql))
                and bool(re.search(r"GROUP\s+BY\s+DATE\(", sql, re.IGNORECASE))
                and "strftime('%Y-%m'" not in sql
                and 'strftime("%Y-%m"' not in sql
            )
            needs_dow_repair = (
                bool(re.search(r"\bday\s+of\s+the\s+week\b", ql))
                and bool(re.search(r"GROUP\s+BY\s+DATE\(", sql, re.IGNORECASE))
            )
            needs_age_group_repair = (
                bool(re.search(r"\bage\s+group", ql))
                and "CASE" not in sql.upper()
            )
            needs_count_id_repair = (
                bool(re.search(r"\b(how many|number of|count)\b", ql))
                and bool(re.search(r"\bSUM\s*\(\s*[A-Za-z_]*ID\b", sql, re.IGNORECASE))
            )
            if (
                is_scalar_q
                and not distinct_scalar
                and not rows
                and "WITH " not in sql.upper()
                and re.search(r"\bCOUNT\s*\(", sql, re.IGNORECASE)
                and re.search(r"\bGROUP\s+BY\b", sql, re.IGNORECASE)
            ):
                stripped_sql = re.sub(r"\s+GROUP\s+BY\s+[^;]+$", "", sql, flags=re.IGNORECASE).strip()
                if stripped_sql and stripped_sql != sql:
                    try:
                        cols2, rows2 = _execute_readonly_sql(db_paths, stripped_sql, selected_tables=db_tables)
                        if rows2:
                            sql, cols, rows = stripped_sql, cols2, rows2
                            is_empty_or_null = False
                    except Exception:
                        pass
            needs_scalar_groupby_repair = (
                is_scalar_q
                and "WITH " not in sql.upper()
                and bool(re.search(r"\bGROUP\s+BY\b", sql, re.IGNORECASE))
                and not (not distinct_scalar and len(rows) == 1 and len(cols) == 1)
            )
            needs_per_group_repair = (
                bool(re.search(r"\bfor\s+each\b", ql))
                and len(rows) == 1
                and not bool(re.search(r"\b(highest|lowest|most|largest)\b", ql))
            )
            needs_zero_cmp_repair = (
                len(rows) == 1
                and len(cols) >= 2
                and (
                    all(isinstance(v, (int, float)) and v == 0 for v in rows[0])
                    or (
                        bool(re.search(r"\b(compare|between|versus|vs\.?)\b", ql))
                        and len(set(rows[0])) == 1
                        and rows[0][0] is not None
                    )
                )
            )
            needs_entity_groupby_repair = (
                bool(re.search(r"\bwhich\s+(?:product|category|customer|supplier|payment\s+method)\b", ql))
                and bool(re.search(r"\b(highest|lowest|most|least)\s+(?:total\s+)?(?:revenue|sales|units|quantity)\b", ql))
                and not bool(re.search(r"\bGROUP\s+BY\b", sql, re.IGNORECASE))
            )
            needs_null_group_repair = (
                bool(re.search(r"\bGROUP\s+BY\b", sql, re.IGNORECASE))
                and bool(re.search(r"\bORDER\s+BY\b", sql, re.IGNORECASE))
                and any(row and (row[0] is None or str(row[0]).strip() == "") for row in rows)
            )
            missing_metric_col = None
            sql_no_aliases = re.sub(r"\bAS\s+[A-Za-z_][A-Za-z0-9_]*", "", sql, flags=re.IGNORECASE)
            for kw, pat in (
                ("bonus", r"\bbonus\b"),
                ("discount", r"\bdiscount(?:_amount)?\b"),
                ("balance", r"\bbalance(?:_amount)?\b"),
                ("paid", r"\bpaid(?:_amount)?\b"),
            ):
                if re.search(pat, ql) and re.search(rf"\b[A-Za-z_]*{kw}[A-Za-z_]*\b", schema_text, re.IGNORECASE):
                    if not re.search(rf"\b[A-Za-z_]*{kw}[A-Za-z_]*\b", sql_no_aliases, re.IGNORECASE):
                        missing_metric_col = kw
                        break
            needs_col_alignment_repair = missing_metric_col is not None
            repeated_bill_col = None
            if "[grain: line-item" in schema_text:
                if not re.search(r"\bGROUP\s+BY\s+(?:bill|invoice|order|sale)_?(?:no|id)\b", sql, re.IGNORECASE):
                    for bill_col, line_col in (("Total_Qty", "Qty"), ("Total_Bonus", "Bonus"), ("Item_Discount", "Discount_Amount"), ("Total_Amount", "Amount")):
                        if re.search(rf"\bSUM\s*\(\s*{bill_col}\s*\)", sql, re.IGNORECASE) and re.search(rf"\b{line_col}\b", schema_text, re.IGNORECASE):
                            if bill_col != "Total_Amount" or "total_amount" not in ql:
                                repeated_bill_col = (bill_col, line_col, "line_instead_of_bill")
                                break
                else:
                    # Inside a bill-dedup CTE, bill-level columns must use MAX(), not SUM(); line-item columns must not use MAX().
                    for bill_col in ("Total_Amount", "Paid_Amount", "Balance", "Total_Qty", "Total_Bonus"):
                        if re.search(rf"\bSUM\s*\(\s*{bill_col}\s*\)", sql, re.IGNORECASE):
                            repeated_bill_col = (bill_col, bill_col, "use_max_in_cte")
                            break
                    if repeated_bill_col is None:
                        for line_col in ("Amount", "Qty", "Bonus", "Discount_Amount"):
                            if re.search(rf"\bMAX\s*\(\s*{line_col}\s*\)", sql, re.IGNORECASE):
                                repeated_bill_col = (line_col, line_col, "dont_dedup_line_col")
                                break
            needs_repeated_bill_col_repair = repeated_bill_col is not None
            needs_pct_change_repair = (
                bool(re.search(r"\bpercentage\s+(?:increase|decrease|change)\b", ql))
                and (
                    "/" not in sql
                    or (len(rows) == 1 and len(cols) == 1 and rows[0][0] in (0, 0.0, None))
                )
            )
            needs_unrequested_nonzero = (
                bool(re.search(r"!=\s*0\b", sql))
                and not bool(re.search(r"\b(non[- ]?zero|not\s+zero|excluding\s+zero|above\s+zero|greater\s+than\s+zero)\b", ql))
            )
            needs_zero_sales_col_repair = (
                bool(re.search(r"\b(sales?|revenue|turnover|billed)\b", ql))
                and not bool(re.search(r"\b(unpaid|due|balance|khata|credit|outstanding|remaining|receivable|payable)\b", ql))
                and bool(re.search(r"\bSUM\s*\([^)]*(?:amount_due|balance|due_amount|unpaid)\b", sql, re.IGNORECASE))
                and len(rows) >= 1
                and all(
                    all(
                        (v in (0, 0.0, None))
                        for v in row[1:]
                        if isinstance(v, (int, float)) or v is None
                    )
                    for row in rows
                )
            )
            result_check_failed = (
                needs_scalar_groupby_repair or needs_topn_repair or needs_pct_repair
                or needs_pct_change_repair or needs_month_repair or needs_dow_repair
                or needs_age_group_repair or needs_count_id_repair or needs_per_group_repair
                or needs_zero_cmp_repair or needs_entity_groupby_repair or needs_null_group_repair
                or needs_unrequested_nonzero or needs_zero_sales_col_repair
            )
            shape_check_failed = (
                needs_agg_repair or needs_scalar_repair or needs_unrequested_join_repair
                or needs_col_alignment_repair or needs_repeated_bill_col_repair
            )
            if interactive and (result_check_failed or shape_check_failed) and attempt + 1 >= attempts:
                return unavailable("I couldn't verify that the generated query uses the requested measure, grouping and filters.", "query_did_not_match_request")
            should_repair = (
                (((is_empty_or_null or result_check_failed) and attempt == 0) or (shape_check_failed and attempt < (1 if interactive else 2)))
                and attempt + 1 < attempts
            )
            if should_repair:
                if needs_zero_sales_col_repair:
                    repair_reason = (
                        f"Your previous query summed an unpaid/due column (`AMOUNT_DUE`/`BALANCE`) and returned 0 for every group:\n{sql}\n\n"
                        "For sales/revenue totals, sum the bill/line total column (`GRAND_TOTAL`, `SUB_TOTAL`, `NetTotalAmount`, `Total_Amount`, or `TotalAmount`) instead:"
                    )
                elif needs_unrequested_nonzero:
                    repair_reason = (
                        f"Your previous query added an unrequested `!= 0` filter:\n{sql}\n\n"
                        "Zero (0) is a valid value (e.g. Stock = 0 is below reorder level). Remove all `!= 0` filters:"
                    )
                elif needs_pct_change_repair:
                    repair_reason = (
                        f"Your previous query returned raw totals without computing the requested percentage increase/decrease:\n{sql}\n\n"
                        "Add `p2 - p1 AS change_amount` and `ROUND(100.0 * (p2 - p1) / NULLIF(p1, 0), 2) AS pct_change` (where p1 is the earlier period and p2 is the later period):"
                    )
                elif needs_col_alignment_repair:
                    matched_cols = sorted(set(re.findall(rf"\b[A-Za-z0-9_]*{missing_metric_col}[A-Za-z0-9_]*\b", schema_text, re.IGNORECASE)))
                    repair_reason = (
                        f"Your previous query used the wrong column. Do NOT copy it.\n"
                        f"Write a FRESH SQLite query using ONLY `{matched_cols[0] if matched_cols else missing_metric_col}` from `{', '.join(matched_cols[:5])}` (e.g. `SELECT SUM({matched_cols[0] if matched_cols else missing_metric_col}) FROM ...` without Bill_No deduplication for line-item columns):"
                    )
                elif needs_repeated_bill_col_repair:
                    bcol, lcol, mode = repeated_bill_col
                    if mode == "use_max_in_cte":
                        repair_reason = (
                            f"Your previous query used `SUM({bcol})` per Bill_No, which multiplies repeated bill-level values by line-item count:\n{sql}\n\n"
                            f"Replace `SUM({bcol})` with `MAX({bcol})` inside the `GROUP BY Bill_No` query/CTE:"
                        )
                    elif mode == "dont_dedup_line_col":
                        repair_reason = (
                            f"Your previous query deduplicated the line-item column `{lcol}` with `MAX({lcol})` per Bill_No, dropping line items:\n{sql}\n\n"
                            f"`{lcol}` is a line-item column. Remove the `Bill_No` deduplication CTE and use `SELECT SUM({lcol})` directly:"
                        )
                    else:
                        repair_reason = (
                            f"Your previous query summed the repeated bill-level column `{bcol}` across line-item rows:\n{sql}\n\n"
                            f"Use the line-item column `{lcol}` instead (`SUM({lcol})`):"
                        )
                elif needs_null_group_repair:
                    repair_reason = (
                        f"Your previous query ranked NULL/empty group values ({rows[0]}):\n{sql}\n\n"
                        "Add `WHERE <group_col> IS NOT NULL AND TRIM(<group_col>) != ''` so missing values are excluded:"
                    )
                elif needs_count_id_repair:
                    repair_reason = (
                        f"Your previous query used `SUM(...)` on an ID column:\n{sql}\n\n"
                        "Never SUM an ID column. Use `COUNT(*)` or `COUNT(DISTINCT <id_col>)` without any date filter:"
                    )
                elif needs_scalar_groupby_repair:
                    repair_reason = (
                        f"Your previous query used `GROUP BY ... LIMIT 1` for an overall average:\n{sql}\n\n"
                        "Remove `GROUP BY` and `LIMIT 1` so `AVG(...)` is computed over ALL rows in the table:"
                    )
                elif needs_per_group_repair:
                    repair_reason = (
                        f"The question asks 'for each ...', but your query returned only 1 row:\n{sql}\n\n"
                        "Select the group column and `GROUP BY` that column so one row is returned per group:"
                    )
                elif needs_zero_cmp_repair:
                    repair_reason = (
                        f"Your previous query returned identical or all-zero values ({rows[0]}):\n{sql}\n\n"
                        "Apply distinct `CASE WHEN ... THEN ... ELSE 0 END` filters for each compared group/period (e.g. `strftime('%Y', <date_col>) = '2024'` vs `'2025'`), or `GROUP BY` the compared column:"
                    )
                elif needs_entity_groupby_repair:
                    repair_reason = (
                        f"Your previous query did not `GROUP BY` the requested entity:\n{sql}\n\n"
                        "Use `SELECT <entity_col>, SUM(<metric_col>) AS total FROM <table> GROUP BY <entity_col> ORDER BY total ASC/DESC LIMIT 1`:"
                    )
                elif needs_dow_repair:
                    repair_reason = (
                        f"Your previous query grouped by `DATE(...)` instead of day of week:\n{sql}\n\n"
                        "Group directly by the day-of-week CASE expression on the base table (`GROUP BY day_of_week`) with `SUM(<amount_col>)` and `ORDER BY total_revenue DESC LIMIT 1`:"
                    )
                elif needs_pct_repair:
                    repair_reason = (
                        f"Your previous query returned an invalid percentage ({rows[:3]}):\n{sql}\n\n"
                        "Never filter the denominator/outer query with `WHERE`! Put the condition ONLY inside `SUM(CASE WHEN <cond> THEN <val_or_1> ELSE 0 END)` and keep the denominator unfiltered over ALL rows (`COUNT(*)` or `SUM(<val>)`):"
                    )
                elif needs_month_repair:
                    repair_reason = (
                        f"Your previous query grouped by daily `DATE(...)` instead of month:\n{sql}\n\n"
                        "Group by `strftime('%Y-%m', <date_col>)` (NOT `DATE(<date_col>)`) and output ONE corrected SQLite query:"
                    )
                elif needs_age_group_repair:
                    repair_reason = (
                        f"Your previous query did not bucket ages into age groups:\n{sql}\n\n"
                        "Use `CASE WHEN <age_col> <= 17 THEN '0-17' WHEN <age_col> <= 35 THEN '18-35' WHEN <age_col> <= 59 THEN '36-59' ELSE '60+' END AS Age_Group` and GROUP BY `Age_Group`:"
                    )
                elif needs_unrequested_join_repair:
                    repair_reason = (
                        f"Your previous query used unnecessary JOINs ({', '.join(unrequested_joins)}) which can drop rows or fail to match.\n"
                        "Write a FRESH single-table SQLite SELECT query using ONLY the single primary `[role: headers ...]` (or `[role: purchase_headers ...]`) table from the Schema above—with ZERO JOINs and ZERO CTEs:"
                    )
                elif needs_topn_repair:
                    repair_reason = (
                        f"SQL returned only 1 row, but the question asks for {want_n} items:\n{sql}\n\n"
                        f"Use ORDER BY ... DESC/ASC LIMIT {want_n} without filtering to MAX/MIN:"
                    )
                elif needs_agg_repair:
                    repair_reason = (
                        f"Your previous query returned {len(rows)} unaggregated raw rows instead of a summary.\n"
                        "Write a FRESH SQLite aggregate query using `SUM(<amount_col>)` (or `AVG`/`COUNT`) — e.g. `SELECT strftime('%Y-%m', <date_col>) AS Month, SUM(<amount_col>) AS TotalRevenue FROM <table> WHERE strftime('%Y-%m', <date_col>) IN (...) GROUP BY Month ORDER BY Month` — NEVER select individual row columns:"
                    )
                elif needs_scalar_repair:
                    repair_reason = (
                        f"SQL returned {len(rows)} rows, but the question asks for a single overall scalar aggregate:\n{sql}\n\n"
                        "Remove GROUP BY or row-level selection and return ONE aggregate row using SUM(...)/AVG(...)/COUNT(...):"
                    )
                else:
                    join_hint = " Remove ALL JOINs and query the single `[role: headers ...]` table directly if it already has the needed columns (e.g. DoctorName, CashierUser, ClientType, NetTotalAmount)." if re.search(r"\bJOIN\b", sql, re.I) else ""
                    repair_reason = (
                        f"SQL that returned 0 or NULL rows:\n{sql}\n\n"
                        f"Remove any unnecessary JOINs or unrequested WHERE filters,{join_hint} check date ranges/formats/join keys in the schema above, and output ONE corrected read-only SQLite SELECT/WITH query:"
                    )
                repair_schema = schema_text
                if needs_unrequested_join_repair or (needs_agg_repair and not has_line_intent):
                    want_tag = "[role: purchase_headers" if "purchase" in ql else "[role: headers"
                    hdr_lines = [ln for ln in schema_text.splitlines() if want_tag in ln]
                    if hdr_lines:
                        repair_schema = "\n".join(hdr_lines)
                repair_prompt = (
                    f"Schema:\n{repair_schema}\n\n"
                    f"Question: {question}\n"
                    f"{repair_reason}"
                )
                try:
                    raw2 = _call_ollama(repair_prompt, model=model, num_predict=360 if interactive else 480, timeout=25.0 if interactive else 45.0)
                    sql2 = sanitize_sqlite_syntax(_extract_sql(raw2))
                    if sql2 and sql2 != sql:
                        sql = sql2
                        continue
                except Exception:
                    pass
                if interactive and (result_check_failed or shape_check_failed):
                    return unavailable("I couldn't verify that the generated query uses the requested measure, grouping and filters.", "query_did_not_match_request")
            citations = _cite(sql, None)
            formatted = format_verified_sql_answer(question, cols, rows, sql, schema_meta, citations)
            return {
                "answer": formatted,
                "values": {
                    "status": "ok",
                    "engine": "dynamic_sql",
                    "sql": sql,
                    "row_count": len(rows),
                },
                "sources": citations,
            }
        except Exception as exc:
            last_err = str(exc)
            if attempt + 1 < attempts:
                repair_timeout = 45.0
                if interactive:
                    repair_timeout = min(25.0, max(12.0, 55.0 - (time.monotonic() - model_started)))
                    if repair_timeout <= 0 or not isinstance(exc, sqlite3.OperationalError) or "not authorized" in last_err.casefold():
                        break
                repair_prompt = (
                    f"Schema:\n{schema_text}\n\n"
                    f"Question: {question}\n"
                    f"Broken SQL:\n{sql}\n\n"
                    f"SQLite error: {last_err}\n"
                    "Check the Schema above for which exact column names exist in which table (never use role-hint labels like 'amount' or 'balance' if the real column is NetTotalAmount/PaidAmount/BalanceAmount; invoice-level dimensions/totals are on `[role: headers ...]`, product/line-item columns are on `[role: lines ...]`). SQLite does NOT support `WITH ROLLUP`/`CUBE`—if deduplicating per Bill_No, use `WITH inv AS (SELECT Bill_No, MAX(<col>) AS val FROM <table> GROUP BY Bill_No) SELECT SUM(val) FROM inv`. If `misuse of window function`, remove LAG/LEAD/window functions or add `OVER (...)` to every window call. Fix the table/column/syntax error and output ONLY a valid SQLite SELECT/WITH query:"
                )
                if interactive:
                    repair_prompt = (
                        f"{schema_text}\n\nQuestion: {question}\nSQL: {sql}\nSQLite error: {last_err}\n"
                        "Fix only the SQL error without changing the requested calculation. The physical column name is "
                        "on the right of each field mapping. Output one SELECT or WITH statement only. Use literal values."
                    )
                try:
                    raw2 = _call_ollama(repair_prompt, model=model, num_predict=320 if interactive else 480, timeout=repair_timeout)
                    sql = sanitize_sqlite_syntax(_extract_sql(raw2))
                except Exception as exc2:
                    print(f"[dynamic_sql] repair _call_ollama failed: {exc2}", flush=True)
                    break
    print(f"[dynamic_sql] exhausted retries, last_err={last_err}, sql={sql!r}", flush=True)
    if interactive:
        return unavailable("I couldn't verify a runnable query over the selected tables for this request.", "query_validation_failed")
    return None


def summarize_tabular_scope_for_advice(
    file_ids: Optional[Sequence[str]],
    source_files: Optional[Sequence[str]] = None,
    *,
    domain: Optional[str] = None,
) -> Optional[str]:
    """Build a compact, verified SQLite statistical summary of the selected scope (SQL DBs or CSV/Excel) for advice/recommendation queries."""
    db_paths, db_tables = _resolve_db_tables(file_ids, source_files, domain=domain)
    if not db_paths:
        return None

    def _q(ident: str) -> str:
        return '"' + str(ident).replace('"', '""') + '"'

    # Globally prioritize business-critical tables across ALL selected databases
    # so sales headers/lines always appear before inventory/purchases and never get truncated.
    all_candidates: List[Tuple[int, str, str, Dict[str, str]]] = []
    for db_name, db_path in db_paths.items():
        tbls = db_tables.get(db_name) or []
        hints = _role_hints_for_db(db_name, db_path, tbls)
        for t in tbls:
            h = hints.get(t, "").lower()
            if h.startswith("headers"):
                prio = 0
            elif h.startswith("lines"):
                prio = 1
            elif h.startswith(("inventory", "batches")):
                prio = 2
            elif h.startswith("purchase_headers"):
                prio = 3
            elif h.startswith(("suppliers", "customers")):
                prio = 4
            elif h.startswith("expenses"):
                prio = 5
            elif h.startswith("products"):
                prio = 6
            elif h:
                prio = 7
            else:
                prio = 8
            all_candidates.append((prio, db_name, t, hints))

    all_candidates.sort(key=lambda item: (item[0], item[1], item[2]))

    _ROLE_DISPLAY = {
        "headers": "Sales Invoices",
        "lines": "Sales Line Items",
        "purchase_headers": "Purchase Orders (NOT Sales)",
        "purchase_lines": "Purchase Line Items (NOT Sales)",
        "batches": "Inventory Batches / Stock",
        "inventory": "Inventory Stock",
        "products": "Product Catalog",
        "suppliers": "Suppliers / Payables",
        "customers": "Customers / Receivables",
        "expenses": "Operating Expenses",
    }
    _NON_SUMMABLE_RE = re.compile(
        r"(?:^id$|_id$|_no$|code$|price$|rate$|year$|month$|day$|disable_tax|items_per_unit|pack_?size|"
        r"show_on_pos|service_item|is_cancelled|is_posted|is_loose|returned|active|role_id|module_id|"
        r"button_index|item_index|db_version|config_?id|age$|items?_?count|bonus_?count|distinct_?items|"
        r"percent$|pct$|total_?packs|previous_?balance)",
        re.IGNORECASE,
    )

    lines: List[str] = []
    summarized_total = 0
    for _prio, db_name, tbl, hints in all_candidates:
        if summarized_total >= 5:
            break
        fq = f"{_q(db_name)}.{_q(tbl)}"
        try:
            _, cnt_rows = _execute_readonly_sql(db_paths, f"SELECT COUNT(*) FROM {fq}")
            total_rows = cnt_rows[0][0] if cnt_rows else 0
            if not total_rows:
                continue
            col_names, sample_rows = _execute_readonly_sql(db_paths, f"SELECT * FROM {fq} LIMIT 1")
            if not col_names:
                continue
            summarized_total += 1
            sample_row = sample_rows[0] if sample_rows else ()
            cols = []
            for idx, c in enumerate(col_names):
                val = sample_row[idx] if idx < len(sample_row) else None
                t = "NUM" if isinstance(val, (int, float)) else "TEXT"
                cols.append((str(c), t))
            raw_role = hints[tbl].split(":")[0].strip().lower() if tbl in hints else ""
            role_human = _ROLE_DISPLAY.get(raw_role, raw_role)
            role_label = f" ({role_human})" if role_human else ""
            lines.append(f"Table {db_name}.{tbl}{role_label}: {total_rows} rows")

            # Identify date column, numeric columns, and categorical/entity columns generically
            date_col = next((c for c, _ in cols if re.search(r"date|time", c, re.I) and not re.search(r"update|create|expir", c, re.I)), None)
            if date_col:
                _, dr = _execute_readonly_sql(db_paths, f"SELECT MIN(DATE({_q(date_col)})), MAX(DATE({_q(date_col)})) FROM {fq} WHERE {_q(date_col)} IS NOT NULL")
                if dr and dr[0][0]:
                    lines.append(f"  Date range ({date_col}): {dr[0][0]} to {dr[0][1]}")

            id_col = next((c for c, _ in cols if re.search(r"(?:bill|invoice|order|txn|transaction)_?(?:no|id)$", c, re.I)), None)
            if id_col:
                _, ir = _execute_readonly_sql(db_paths, f"SELECT COUNT(DISTINCT {_q(id_col)}) FROM {fq}")
                if ir and ir[0][0]:
                    lines.append(f"  Distinct {id_col}: {ir[0][0]}")

            num_cols = [
                c for c, t in cols
                if ("INT" in t or "REAL" in t or "NUM" in t or "FLOAT" in t or "DEC" in t)
                and not _NON_SUMMABLE_RE.search(c)
            ]
            # Prioritize financial revenue/payable/balance totals ahead of raw quantity/count columns
            def _num_prio(col_name: str) -> int:
                cl = col_name.casefold()
                if re.search(r"grand_?total|net_?total|net_?payable|total_?sales|total_?amount|revenue", cl):
                    return 0
                if re.search(r"paid_?amount|paid|sub_?total|amount$", cl):
                    return 1
                if re.search(r"balance|due|unpaid|outstanding|discount", cl):
                    return 2
                if re.search(r"stock|quantity|qty", cl):
                    return 3
                return 4
            num_cols.sort(key=_num_prio)
            primary_amt = num_cols[0] if num_cols else None
            bal_col = next((c for c in num_cols if re.search(r"balance|due|unpaid|outstanding", c, re.I)), None)
            if num_cols:
                agg_exprs = ", ".join(f"ROUND(SUM({_q(c)}), 2)" for c in num_cols[:5])
                _, nr = _execute_readonly_sql(db_paths, f"SELECT {agg_exprs} FROM {fq}")
                if nr and nr[0]:
                    sums_str = ", ".join(f"SUM({c})={v}" for c, v in zip(num_cols[:5], nr[0]) if v is not None)
                    lines.append(f"  Totals: {sums_str}")

            # Monthly breakdown if date_col and primary_amt exist
            if date_col and primary_amt:
                _, mr = _execute_readonly_sql(
                    db_paths,
                    f"SELECT strftime('%Y-%m', {_q(date_col)}) AS m, COUNT(*), ROUND(SUM({_q(primary_amt)}), 2) FROM {fq} WHERE {_q(date_col)} IS NOT NULL GROUP BY m ORDER BY m LIMIT 12",
                )
                if mr and len(mr) > 1:
                    lines.append("  By month: " + "; ".join(f"{r[0]}: rows={r[1]}, {primary_amt}={r[2]}" for r in mr))

            # Low-cardinality group columns (2..15 distinct values)
            text_cols = [c for c, t in cols if ("CHAR" in t or "TEXT" in t or t == "") and c != date_col and c != id_col]
            for tc in text_cols[:6]:
                _, dc = _execute_readonly_sql(db_paths, f"SELECT COUNT(DISTINCT {_q(tc)}) FROM {fq} WHERE {_q(tc)} IS NOT NULL AND TRIM({_q(tc)}) != ''")
                n_dist = dc[0][0] if dc and dc[0][0] else 0
                if 2 <= n_dist <= 15 and primary_amt:
                    extra = f", ROUND(SUM({_q(bal_col)}), 2)" if bal_col else ""
                    _, gr = _execute_readonly_sql(
                        db_paths,
                        f"SELECT {_q(tc)}, ROUND(SUM({_q(primary_amt)}), 2){extra} FROM {fq} WHERE {_q(tc)} IS NOT NULL AND TRIM({_q(tc)}) != '' GROUP BY {_q(tc)} ORDER BY 2 DESC LIMIT 10",
                    )
                    if gr:
                        fmt = lambda r: f"{r[0]}({primary_amt}={r[1]}" + (f", {bal_col}={r[2]})" if bal_col else ")")
                        lines.append(f"  By {tc}: " + "; ".join(fmt(r) for r in gr))
                elif n_dist > 15 and primary_amt and re.search(r"name|product|item|medicine|category|customer|supplier", tc, re.I):
                    _, top_r = _execute_readonly_sql(
                        db_paths,
                        f"SELECT {_q(tc)}, ROUND(SUM({_q(primary_amt)}), 2) FROM {fq} WHERE {_q(tc)} IS NOT NULL GROUP BY {_q(tc)} ORDER BY 2 DESC LIMIT 5",
                    )
                    _, bot_r = _execute_readonly_sql(
                        db_paths,
                        f"SELECT {_q(tc)}, ROUND(SUM({_q(primary_amt)}), 2) FROM {fq} WHERE {_q(tc)} IS NOT NULL GROUP BY {_q(tc)} ORDER BY 2 ASC LIMIT 3",
                    )
                    if top_r:
                        lines.append(f"  Top {tc} by {primary_amt}: " + "; ".join(f"{r[0]}={r[1]}" for r in top_r))
                    if bot_r:
                        lines.append(f"  Bottom {tc} by {primary_amt}: " + "; ".join(f"{r[0]}={r[1]}" for r in bot_r))
        except Exception:
            continue
    return "\n".join(lines) if lines else None
