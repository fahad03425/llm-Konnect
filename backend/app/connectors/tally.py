"""Module 1.2 — Data connectors (Tally and Local Databases). Month 1.

Supports:
1. TallyPrime / Tally.ERP 9 via live HTTP/XML endpoint (e.g. http://localhost:9000)
   or direct Tally XML export files (.xml).
2. Local relational databases (SQLite .sqlite/.db and MS Access .mdb/.accdb).
"""

import os
import re
import sqlite3
import urllib.parse
import xml.etree.ElementTree as ET
from typing import Optional, Dict, Any, List
import pandas as pd

from app.connectors.base import Connector
import json
import hashlib
import tempfile
from pathlib import Path
from app.core.config import settings
from app.security.crypto import (
    decrypt_bytes,
    decrypt_file_to_bytes,
    encrypt_bytes,
    get_project_root,
    is_encrypted_file,
)


TALLY_ODBC_COLLECTIONS: Dict[str, Dict[str, Any]] = {
    "daybook": {
        "key": "daybook",
        "label": "DayBook Vouchers (Sales, Purchase & Receipts)",
        "query": "SELECT $Date, $VoucherNumber, $VoucherTypeName, $PartyLedgerName, $Amount, $Narration FROM RTSAllVouchers",
        "description": "All accounting & pharmacy vouchers from TallyPrime DayBook.",
    },
    "sales_vouchers": {
        "key": "sales_vouchers",
        "label": "Sales Vouchers",
        "query": "SELECT $Date, $VoucherNumber, $VoucherTypeName, $PartyLedgerName, $Amount, $Narration FROM RTSAllVouchers WHERE $VoucherTypeName = 'Sales'",
        "description": "Sales invoices and revenue vouchers.",
    },
    "purchase_vouchers": {
        "key": "purchase_vouchers",
        "label": "Purchase & Expense Vouchers",
        "query": "SELECT $Date, $VoucherNumber, $VoucherTypeName, $PartyLedgerName, $Amount, $Narration FROM RTSAllVouchers WHERE $VoucherTypeName = 'Purchase'",
        "description": "Supplier purchase bills and expenses.",
    },
    "ledger": {
        "key": "ledger",
        "label": "Ledger Master & Balances",
        "query": "SELECT $Name, $Parent, $OpeningBalance, $ClosingBalance FROM Ledger",
        "description": "Customer, supplier, and account ledgers with opening and closing balances.",
    },
    "stock_item": {
        "key": "stock_item",
        "label": "Stock Items & Valuation",
        "query": "SELECT $Name, $Parent, $ClosingBalance, $ClosingRate, $ClosingValue, $BaseUnits FROM StockItem",
        "description": "Inventory items with closing stock quantities, rates, and valuation.",
    },
}

_FORBIDDEN_ODBC_SQL = re.compile(
    r"\b(?:INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|EXEC|EXECUTE|TRUNCATE|MERGE|GRANT|REVOKE|ATTACH|PRAGMA|CALL)\b",
    re.IGNORECASE,
)


def resolve_tally_odbc_query(
    table_or_query: Optional[str] = None,
    url_query: Optional[str] = None,
):
    """Resolve an ODBC collection key or explicit SQL query to `(sql, collection_key)`."""
    candidate = (table_or_query or url_query or "").strip()
    if not candidate:
        return "SELECT $Name, $ClosingBalance FROM Ledger", None
    lowered = candidate.lower()
    if lowered in TALLY_ODBC_COLLECTIONS:
        return TALLY_ODBC_COLLECTIONS[lowered]["query"], lowered
    return candidate, None


def _validate_readonly_odbc_sql(query: str) -> str:
    """Validate that a Tally ODBC query is a single read-only SELECT statement."""
    cleaned = (query or "").strip()
    if not cleaned:
        raise ValueError("Tally ODBC requires a read-only SELECT query.")
    if ";" in cleaned or "--" in cleaned or "/*" in cleaned:
        raise ValueError("Tally ODBC only permits a single read-only SELECT query without semicolons or comments.")
    if not cleaned.upper().startswith("SELECT ") or _FORBIDDEN_ODBC_SQL.search(cleaned):
        raise ValueError("Tally ODBC only allows read-only SELECT queries; write or DDL statements are rejected.")
    return cleaned


def _tally_snapshots_root() -> Path:
    base = Path(getattr(settings, "storage_dir", "storage"))
    if not base.is_absolute():
        base = Path(get_project_root()) / base
    root = base / "tally_snapshots"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _tally_snapshot_file(path_or_url: str, table_or_query: Optional[str] = None) -> Path:
    normalized = f"{(path_or_url or '').strip()}::{(table_or_query or '').strip()}"
    key = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:32]
    return _tally_snapshots_root() / f"{key}.enc"


def stage_tally_snapshot(
    path_or_url: str,
    df: pd.DataFrame,
    table_or_query: Optional[str] = None,
) -> None:
    """Persist an encrypted snapshot of a successful Tally fetch for offline post-ingest reads."""
    if df is None or df.empty:
        return
    try:
        target = _tally_snapshot_file(path_or_url, table_or_query)
        payload = {
            "source_path": path_or_url,
            "table_or_query": table_or_query,
            "columns": list(df.columns),
            "records": df.to_dict(orient="records"),
            "attrs": {
                "selected_query": df.attrs.get("selected_query"),
                "connector_warnings": df.attrs.get("connector_warnings", []),
                "total_rows": len(df),
            },
        }
        raw = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        enc = encrypt_bytes(raw)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=target.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(enc)
            os.replace(tmp_name, target)
        finally:
            if os.path.exists(tmp_name):
                try:
                    os.remove(tmp_name)
                except OSError:
                    pass
    except Exception:
        pass


def load_tally_snapshot(
    path_or_url: str,
    table_or_query: Optional[str] = None,
) -> Optional[pd.DataFrame]:
    """Load the most recent encrypted Tally snapshot when live Tally is unavailable."""
    try:
        target = _tally_snapshot_file(path_or_url, table_or_query)
        if not target.is_file():
            fallback = _tally_snapshot_file(path_or_url, None)
            if fallback.is_file():
                target = fallback
            else:
                found = None
                for key in TALLY_ODBC_COLLECTIONS:
                    cand = _tally_snapshot_file(path_or_url, key)
                    if cand.is_file():
                        found = cand
                        break
                if found is None:
                    norm_src = (path_or_url or "").strip().casefold()
                    for cand in _tally_snapshots_root().glob("*.enc"):
                        try:
                            p_raw = decrypt_bytes(cand.read_bytes())
                            p_obj = json.loads(p_raw.decode("utf-8"))
                            if str(p_obj.get("source_path") or "").strip().casefold() == norm_src:
                                found = cand
                                break
                        except Exception:
                            continue
                if found is None:
                    return None
                target = found
        plain = decrypt_bytes(target.read_bytes())
        payload = json.loads(plain.decode("utf-8"))
        df = pd.DataFrame(payload.get("records") or [], columns=payload.get("columns") or None)
        attrs = payload.get("attrs") or {}
        if attrs.get("selected_query"):
            df.attrs["selected_query"] = attrs["selected_query"]
        warnings = list(attrs.get("connector_warnings") or [])
        warnings.append("Live Tally source could not be reached; loaded cached local snapshot.")
        df.attrs["connector_warnings"] = warnings
        df.attrs["used_cached_snapshot"] = True
        df.attrs["total_rows"] = len(df)
        return df
    except Exception:
        return None


def discover_tally_odbc() -> Dict[str, Any]:
    """Inspect installed ODBC drivers and configured DSNs without failing if pyodbc is absent."""
    collections = [
        {
            "key": meta["key"],
            "label": meta["label"],
            "query": meta["query"],
            "description": meta["description"],
        }
        for meta in TALLY_ODBC_COLLECTIONS.values()
    ]
    try:
        import pyodbc
    except ImportError:
        return {
            "pyodbc_installed": False,
            "drivers": [],
            "tally_drivers": [],
            "dsns": [],
            "tally_dsns": [],
            "collections": collections,
            "error": "pyodbc is not installed in the backend environment. Install pyodbc and the TallyPrime ODBC Driver to use live ODBC.",
        }

    try:
        drivers = sorted(list(getattr(pyodbc, "drivers", lambda: [])() or []))
    except Exception:
        drivers = []
    try:
        raw_sources = getattr(pyodbc, "dataSources", lambda: {})() or {}
        dsns = [{"dsn": k, "driver": v} for k, v in sorted(raw_sources.items())]
    except Exception:
        dsns = []

    tally_drivers = [d for d in drivers if "tally" in d.lower()]
    tally_dsns = [
        d for d in dsns
        if "tally" in d["dsn"].lower() or "tally" in str(d.get("driver", "")).lower()
    ]
    return {
        "pyodbc_installed": True,
        "drivers": drivers,
        "tally_drivers": tally_drivers,
        "dsns": dsns,
        "tally_dsns": tally_dsns,
        "collections": collections,
        "error": None,
    }


def _classify_odbc_error(exc: Exception, dsn: str):
    """Return `(error_category, actionable_message)` for an ODBC failure."""
    msg = str(exc)
    low = msg.lower()
    if "im002" in low or "data source name not found" in low or "no default driver" in low:
        return (
            "unavailable_dsn",
            f"Tally ODBC DSN '{dsn}' was not found. Open ODBC Data Sources, verify TallyPrime ODBC Server is active, and confirm the DSN name matches.",
        )
    if (
        "im003" in low
        or "im014" in low
        or "specified driver could not be loaded" in low
        or "driver could not be found" in low
        or "architecture mismatch" in low
        or "can't open lib" in low
    ):
        return (
            "missing_driver",
            f"The Tally ODBC driver for DSN '{dsn}' is missing or mismatched (32-bit vs 64-bit). Install the matching TallyPrime ODBC Driver.",
        )
    if (
        "timeout" in low
        or "refused" in low
        or "could not connect" in low
        or "unable to connect" in low
        or "connection" in low
        or "server" in low
        or "9000" in low
    ):
        return (
            "connection_failed",
            f"Could not connect to TallyPrime via ODBC DSN '{dsn}'. Ensure TallyPrime is running with a Company open and ODBC enabled. ({msg})",
        )
    if "read-only" in low:
        return ("rejected_query", msg)
    return ("odbc_error", f"Tally ODBC query failed for DSN '{dsn}': {msg}")


def _normalize_odbc_dataframe(
    frame: pd.DataFrame,
    collection_key: Optional[str],
    query: str,
) -> pd.DataFrame:
    """Clean formatted ODBC numeric/date cells and attach stable `source_ref` while preserving native columns."""
    if frame.empty:
        frame["source_connector"] = "tally_odbc"
        frame["source_row"] = pd.Series(dtype=int)
        return frame

    numeric_cols = {
        "Amount", "ClosingBalance", "OpeningBalance", "ClosingRate", "ClosingValue",
        "BilledQty", "ActualQty", "Rate", "Quantity",
    }
    for col in frame.columns:
        if col in numeric_cols and frame[col].dtype == object:
            sample = frame[col].dropna()
            if not sample.empty and not all(isinstance(v, (int, float)) for v in sample):
                frame[col] = frame[col].apply(
                    lambda v: v if isinstance(v, (int, float)) else _parse_tally_number(v)
                )

    if "Date" in frame.columns:
        frame["Date"] = frame["Date"].apply(lambda v: _parse_tally_date(str(v)) if v is not None else "")

    if "VoucherTypeName" in frame.columns and "txn_type" not in frame.columns:
        def _map_vtype(val: Any) -> str:
            low = str(val or "").strip().lower()
            if "sale" in low:
                return "sale"
            if "purchase" in low or "expense" in low:
                return "expense"
            if "receipt" in low:
                return "receipt"
            if "payment" in low:
                return "payment"
            return low or "sale"

        frame["txn_type"] = frame["VoucherTypeName"].apply(_map_vtype)

    if "txn_type" in frame.columns and "PartyLedgerName" in frame.columns and "supplier_id" not in frame.columns:
        frame["supplier_id"] = frame.apply(
            lambda r: str(r["PartyLedgerName"]) if str(r.get("txn_type", "")).lower() in ("expense", "payment", "purchase") else "",
            axis=1,
        )

    if "Amount" in frame.columns and "VoucherTypeName" in frame.columns:
        frame["Amount"] = frame["Amount"].apply(
            lambda v: abs(float(v)) if isinstance(v, (int, float)) else abs(_parse_tally_number(v))
        )

    if "source_ref" not in frame.columns:
        refs = []
        for idx, row in frame.iterrows():
            guid = row.get("GUID") or row.get("MasterID")
            if guid:
                refs.append(f"tally_odbc:{guid}")
            elif "VoucherNumber" in frame.columns:
                vtype = str(row.get("VoucherTypeName") or "voucher").strip().lower()
                vnum = str(row.get("VoucherNumber") or "na").strip()
                dt = str(row.get("Date") or "").strip()
                refs.append(f"tally_odbc:{vtype}:{vnum}:{dt}:{idx + 1}")
            elif "Name" in frame.columns:
                col_tag = collection_key or "ledger"
                refs.append(f"tally_odbc:{col_tag}:{str(row.get('Name') or idx + 1).strip()}")
            else:
                refs.append(f"tally_odbc:{collection_key or 'query'}:{idx + 1}")
        frame["source_ref"] = refs

    frame["source_connector"] = "tally_odbc"
    frame["source_row"] = frame.index + 1
    frame.attrs["selected_query"] = collection_key or query
    return frame


def _parse_tally_number(val: Optional[str]) -> float:
    """Extracts numeric float value from Tally strings like '50 Box', '18.00/Box', '-900.00', '1,234.50'."""
    if not val:
        return 0.0
    val = str(val).strip().replace(",", "")
    match = re.search(r"[-+]?\d*\.?\d+", val)
    if match:
        try:
            return float(match.group(0))
        except (ValueError, TypeError):
            return 0.0
    return 0.0


def _parse_tally_date(val: Optional[str]) -> str:
    """Converts Tally date strings (e.g. '20260105' or '5-Jan-2026') to ISO 'YYYY-MM-DD'."""
    if not val:
        return ""
    val = val.strip()
    # 8-digit YYYYMMDD format common in Tally XML
    if len(val) == 8 and val.isdigit():
        return f"{val[:4]}-{val[4:6]}-{val[6:]}"
    try:
        dt = pd.to_datetime(val, errors="coerce")
        if pd.notna(dt):
            return dt.strftime("%Y-%m-%d")
    except Exception:
        pass
    return val


def parse_tally_xml(xml_content: str | bytes) -> pd.DataFrame:
    """
    Parses TallyPrime XML voucher exports into a canonical DataFrame.
    Handles Sales, Purchases, Receipts, inventory entries, batches, and expiries.
    """
    if isinstance(xml_content, str):
        xml_bytes = xml_content.encode("utf-8")
    else:
        xml_bytes = xml_content

    if not xml_bytes or not xml_bytes.strip():
        return pd.DataFrame()

    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as e:
        raise ValueError(f"Failed to parse Tally XML payload: {e}")

    errors = [node.text for node in root.findall(".//LINEERROR") if node.text]
    if errors:
        raise ValueError("Tally export failed: " + "; ".join(errors))

    rows: List[Dict[str, Any]] = []

    # Find all VOUCHER elements regardless of envelope nesting
    vouchers = root.findall(".//VOUCHER")
    if not vouchers and root.tag == "VOUCHER":
        vouchers = [root]

    for v in vouchers:
        raw_date = v.findtext("DATE") or ""
        date_iso = _parse_tally_date(raw_date)

        vch_type = v.findtext("VOUCHERTYPENAME") or v.get("VCHTYPE") or "Sales"
        vch_type_low = vch_type.strip().lower()

        if "sale" in vch_type_low:
            txn_type = "sale"
        elif "purchase" in vch_type_low or "expense" in vch_type_low:
            txn_type = "expense"
        elif "receipt" in vch_type_low:
            txn_type = "receipt"
        elif "payment" in vch_type_low:
            txn_type = "payment"
        else:
            txn_type = vch_type_low

        invoice_id = v.findtext("VOUCHERNUMBER") or v.findtext("REFERENCE") or ""
        party_name = v.findtext("PARTYLEDGERNAME") or v.findtext("PARTYNAME") or ""
        narration = v.findtext("NARRATION") or ""
        vch_guid = (v.findtext("GUID") or v.findtext("MASTERID") or "").strip()
        supplier_id = party_name if txn_type in ("expense", "payment", "purchase") else ""

        # Check for inventory entries (<ALLINVENTORYENTRIES.LIST>)
        inv_entries = v.findall(".//ALLINVENTORYENTRIES.LIST")
        if not inv_entries:
            inv_entries = v.findall(".//INVENTORYENTRIES.LIST")

        if inv_entries:
            for item_idx, inv in enumerate(inv_entries, start=1):
                item_name = inv.findtext("STOCKITEMNAME") or inv.findtext("ITEMNAME") or "Unknown Item"
                billed_qty = _parse_tally_number(inv.findtext("BILLEDQTY") or inv.findtext("ACTUALQTY"))
                rate = _parse_tally_number(inv.findtext("RATE"))
                raw_amt = _parse_tally_number(inv.findtext("AMOUNT"))
                amount = abs(raw_amt) if raw_amt != 0.0 else round(billed_qty * rate, 2)

                # Batch & expiry information (<BATCHALLOCATIONS.LIST>)
                batch_elem = inv.find(".//BATCHALLOCATIONS.LIST")
                batch_no = ""
                expiry_date = ""
                if batch_elem is not None:
                    batch_no = batch_elem.findtext("BATCHNAME") or ""
                    raw_exp = batch_elem.findtext("EXPIRYPERIOD") or ""
                    expiry_date = _parse_tally_date(raw_exp)

                src_ref = f"tally_xml:{vch_guid}:{item_idx}" if vch_guid else f"tally_xml:{vch_type_low}:{invoice_id or 'na'}:{date_iso or 'na'}:{len(rows)+1}"
                rows.append({
                    "date": date_iso,
                    "invoice_id": invoice_id,
                    "txn_type": txn_type,
                    "voucher_type": vch_type,
                    "product_id": item_name,
                    "quantity": billed_qty,
                    "rate": rate,
                    "amount": amount,
                    "customer_id": party_name,
                    "supplier_id": supplier_id,
                    "batch_no": batch_no,
                    "expiry_date": expiry_date,
                    "narration": narration,
                    "source_ref": src_ref,
                })
        else:
            # Accounting / ledger voucher without line items (<ALLLEDGERENTRIES.LIST>)
            ledger_entries = v.findall(".//ALLLEDGERENTRIES.LIST")
            if ledger_entries:
                for led_idx, led in enumerate(ledger_entries, start=1):
                    led_name = led.findtext("LEDGERNAME") or ""
                    # Skip the party ledger to record the balancing expense/sales item
                    if led_name.lower() == party_name.lower() and len(ledger_entries) > 1:
                        continue
                    raw_amt = _parse_tally_number(led.findtext("AMOUNT"))
                    amount = abs(raw_amt)
                    src_ref = f"tally_xml:{vch_guid}:{led_idx}" if vch_guid else f"tally_xml:{vch_type_low}:{invoice_id or 'na'}:{date_iso or 'na'}:{len(rows)+1}"
                    rows.append({
                        "date": date_iso,
                        "invoice_id": invoice_id,
                        "txn_type": txn_type,
                        "voucher_type": vch_type,
                        "product_id": led_name or vch_type,
                        "quantity": 1.0,
                        "rate": amount,
                        "amount": amount,
                        "customer_id": party_name,
                        "supplier_id": supplier_id,
                        "batch_no": "",
                        "expiry_date": "",
                        "narration": narration,
                        "source_ref": src_ref,
                    })
            else:
                src_ref = f"tally_xml:{vch_guid}" if vch_guid else f"tally_xml:{vch_type_low}:{invoice_id or 'na'}:{date_iso or 'na'}:{len(rows)+1}"
                # Single minimal voucher entry
                rows.append({
                    "date": date_iso,
                    "invoice_id": invoice_id,
                    "txn_type": txn_type,
                    "voucher_type": vch_type,
                    "product_id": vch_type,
                    "quantity": 1.0,
                    "rate": 0.0,
                    "amount": 0.0,
                    "customer_id": party_name,
                    "supplier_id": supplier_id,
                    "batch_no": "",
                    "expiry_date": "",
                    "narration": narration,
                    "source_ref": src_ref,
                })

    if not vouchers and not rows:
        for idx, led in enumerate(root.findall(".//LEDGER"), start=1):
            name = (led.get("NAME") or led.findtext("NAME") or "").strip()
            if not name:
                continue
            parent = (led.findtext("PARENT") or "").strip()
            opening_bal = _parse_tally_number(led.findtext("OPENINGBALANCE"))
            closing_bal = _parse_tally_number(led.findtext("CLOSINGBALANCE"))
            guid = (led.findtext("GUID") or "").strip()
            is_supplier = "creditor" in parent.lower() or "supplier" in parent.lower()
            rows.append({
                "customer_id": "" if is_supplier else name,
                "supplier_id": name if is_supplier else "",
                "ledger_name": name,
                "category": parent,
                "opening_balance": opening_bal,
                "customer_balance": closing_bal,
                "amount": abs(closing_bal),
                "source_ref": f"tally_xml:{guid or f'ledger:{name}:{idx}'}",
            })

        for idx, stk in enumerate(root.findall(".//STOCKITEM"), start=1):
            name = (stk.get("NAME") or stk.findtext("NAME") or "").strip()
            if not name:
                continue
            parent = (stk.findtext("PARENT") or "").strip()
            qty = _parse_tally_number(stk.findtext("CLOSINGBALANCE"))
            rate = _parse_tally_number(stk.findtext("CLOSINGRATE"))
            val = abs(_parse_tally_number(stk.findtext("CLOSINGVALUE")))
            guid = (stk.findtext("GUID") or "").strip()
            rows.append({
                "product_id": name,
                "product_name": name,
                "category": parent,
                "quantity": qty,
                "rate": rate,
                "amount": val,
                "stock_value": val,
                "source_ref": f"tally_xml:{guid or f'stock:{name}:{idx}'}",
            })

    df = pd.DataFrame(rows)
    if not df.empty:
        df["source_connector"] = "tally"
        df["source_row"] = df.index + 1
    return df


class TallyConnector(Connector):
    """
    Connector for TallyPrime / Tally.ERP 9.
    
    Supports:
    1. Direct Tally XML export files (.xml).
    2. Live HTTP/XML interface (e.g. http://localhost:9000 or tally://localhost:9000).
    """
    def __init__(self, path_or_url: str = "http://localhost:9000", timeout: int = 15):
        self.path_or_url = path_or_url.strip()
        self.timeout = timeout
        self.is_odbc = self.path_or_url.startswith("tally+odbc://")
        self.is_http = self.path_or_url.startswith("http://") or \
                       self.path_or_url.startswith("https://") or \
                       self.path_or_url.startswith("tally://")

    def _get_http_url(self) -> str:
        url = self.path_or_url
        if url.startswith("tally://"):
            url = "http://" + url[len("tally://"):]
        parsed = urllib.parse.urlsplit(url)
        if parsed.query:
            # Strip metadata query params (?report=..., ?company=...) from endpoint URL
            url = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path or "", "", ""))
        return url

    def _resolve_http_report(self, table_or_query: Optional[str] = None):
        parsed = urllib.parse.urlsplit(self.path_or_url)
        qs = urllib.parse.parse_qs(parsed.query)
        report = (table_or_query or qs.get("report", ["DayBook"])[0] or "DayBook").strip()
        company = (qs.get("company", [""])[0] or "").strip()
        return report, company

    def _build_tdl_envelope(self, report: str = "DayBook", company: str = "") -> bytes:
        from xml.sax.saxutils import escape as xml_escape

        safe_report = xml_escape(report or "DayBook")
        company_var = f"        <SVCURRENTCOMPANY>{xml_escape(company)}</SVCURRENTCOMPANY>\r\n" if company else ""
        tdl_request_xml = (
            '<?xml version="1.0" encoding="utf-8"?>\r\n'
            '<ENVELOPE>\r\n'
            '  <HEADER>\r\n'
            '    <VERSION>1</VERSION>\r\n'
            '    <TALLYREQUEST>Export</TALLYREQUEST>\r\n'
            '    <TYPE>Data</TYPE>\r\n'
            f'    <ID>{safe_report}</ID>\r\n'
            '  </HEADER>\r\n'
            '  <BODY>\r\n'
            '    <DESC>\r\n'
            '      <STATICVARIABLES>\r\n'
            f'{company_var}'
            '        <SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>\r\n'
            '      </STATICVARIABLES>\r\n'
            '    </DESC>\r\n'
            '  </BODY>\r\n'
            '</ENVELOPE>'
        )
        return tdl_request_xml.encode("utf-8")

    def _fetch_from_http(self, table_or_query: Optional[str] = None) -> bytes:
        """Sends standard TDL XML export envelope to Tally's local HTTP server."""
        import requests
        url = self._get_http_url()
        report, company = self._resolve_http_report(table_or_query)
        headers = {"Content-Type": "text/xml; charset=utf-8"}
        try:
            resp = requests.post(
                url,
                data=self._build_tdl_envelope(report=report, company=company),
                headers=headers,
                timeout=self.timeout,
            )
            resp.raise_for_status()
            return resp.content
        except requests.exceptions.RequestException as e:
            raise ConnectionError(
                f"Could not connect to TallyPrime at {url}. "
                f"Ensure Tally is open with ODBC/HTTP listening enabled on port 9000. Error: {e}"
            )

    def fetch(self, **kwargs) -> pd.DataFrame:
        table_or_query = kwargs.get("table_or_query")
        allow_cached = bool(kwargs.get("allow_cached_snapshot", False))

        if self.is_odbc:
            try:
                df = self._fetch_odbc(table_or_query)
                stage_tally_snapshot(self.path_or_url, df, table_or_query=table_or_query)
                df.attrs["total_rows"] = len(df)
                return df
            except ValueError:
                # Never fall back to cache on invalid/rejected SQL query
                raise
            except Exception:
                if allow_cached:
                    cached = load_tally_snapshot(self.path_or_url, table_or_query=table_or_query)
                    if cached is not None:
                        return cached
                raise

        if self.is_http:
            try:
                xml_bytes = self._fetch_from_http(table_or_query=table_or_query)
                df = parse_tally_xml(xml_bytes)
                report, _ = self._resolve_http_report(table_or_query)
                df.attrs["selected_query"] = table_or_query or report
                df.attrs["total_rows"] = len(df)
                stage_tally_snapshot(self.path_or_url, df, table_or_query=table_or_query)
                return df
            except Exception:
                if allow_cached:
                    cached = load_tally_snapshot(self.path_or_url, table_or_query=table_or_query)
                    if cached is not None:
                        return cached
                raise

        if not os.path.exists(self.path_or_url):
            raise FileNotFoundError(f"Tally export file not found: {self.path_or_url}")
        xml_bytes = decrypt_file_to_bytes(self.path_or_url)
        df = parse_tally_xml(xml_bytes)
        df.attrs["total_rows"] = len(df)
        return df

    def _fetch_odbc(self, table_or_query: Optional[str] = None) -> pd.DataFrame:
        """Read a Tally ODBC collection through an installed Tally DSN."""
        try:
            import pyodbc
        except ImportError as exc:
            raise RuntimeError(
                "pyodbc is not installed in the backend environment. Install pyodbc and the TallyPrime ODBC Driver to query Tally over ODBC."
            ) from exc

        parsed = urllib.parse.urlsplit(self.path_or_url)
        dsn = urllib.parse.unquote(parsed.netloc or parsed.path.lstrip("/"))
        options = urllib.parse.parse_qs(parsed.query)
        url_query = options.get("query", [None])[0]
        raw_collection = options.get("collection", [None])[0]
        query, collection_key = resolve_tally_odbc_query(table_or_query or raw_collection, url_query)

        if not dsn:
            raise ValueError("Tally ODBC requires a configured DSN name (e.g. tally+odbc://TallyODBC64_9000).")
        validated_query = _validate_readonly_odbc_sql(query)
        # The Windows driver manager treats braces around a Tally DSN as
        # part of the name. Keep escaping for names with special characters.
        dsn_value = dsn if re.fullmatch(r"[A-Za-z0-9_. -]+", dsn) else "{" + dsn.replace("}", "}}") + "}"

        try:
            connection = pyodbc.connect(
                "DSN=" + dsn_value,
                timeout=self.timeout,
                readonly=True,
            )
        except Exception as exc:
            category, message = _classify_odbc_error(exc, dsn)
            err = ConnectionError(message)
            err.error_category = category  # type: ignore[attr-defined]
            raise err from exc

        try:
            connection.timeout = self.timeout
            cursor = connection.cursor()
            try:
                cursor.execute(validated_query)
                description = cursor.description or []
                columns = [column[0].lstrip("$") for column in description]
                rows = [tuple(row) for row in cursor.fetchall()] if columns else []
            finally:
                try:
                    cursor.close()
                except Exception:
                    pass
            frame = pd.DataFrame.from_records(rows, columns=columns) if columns else pd.DataFrame()
            return _normalize_odbc_dataframe(frame, collection_key, validated_query)
        except Exception as exc:
            category, message = _classify_odbc_error(exc, dsn)
            err = RuntimeError(message)
            err.error_category = category  # type: ignore[attr-defined]
            raise err from exc
        finally:
            connection.close()

    def preview(self, n: int = 5, **kwargs) -> pd.DataFrame:
        df = self.fetch(**kwargs)
        head = df.head(n).copy()
        head.attrs.update(df.attrs)
        head.attrs["total_rows"] = len(df)
        return head

    def describe(self) -> str:
        if self.is_odbc:
            return "TallyPrime ODBC connector (read-only collection query)"
        if self.is_http:
            return f"TallyPrime Live HTTP/XML Connector connecting to {self._get_http_url()}"
        enc_badge = " (Encrypted At Rest)" if is_encrypted_file(self.path_or_url) else ""
        return f"Tally XML Export Connector reading from {os.path.basename(self.path_or_url)}{enc_badge}"

    def capabilities(self) -> Dict[str, Any]:
        return {
            "live_http": self.is_http,
            "odbc": self.is_odbc,
            "export_xml": not (self.is_http or self.is_odbc),
            "supports_batch_and_expiry": True,
            "odbc_collections": list(TALLY_ODBC_COLLECTIONS.keys()),
        }


class LocalDBConnector(Connector):
    """
    Connector for local relational databases (SQLite and MS Access)
    or Tally (via delegation to TallyConnector).
    """
    def __init__(self, path_or_url: str, db_type: str = "sqlite"):
        self.path_or_url = path_or_url
        self.db_type = db_type.lower()
        
    def _get_sqlite_conn(self):
        return sqlite3.connect(self.path_or_url)
        
    def _get_odbc_conn(self):
        try:
            import pyodbc
        except ImportError:
            raise ImportError(
                "pyodbc is required for MS Access / ODBC connections but is not installed. "
                "Please install it using: pip install pyodbc"
            )
            
        # Example connection string for Access
        conn_str = (
            r"DRIVER={Microsoft Access Driver (*.mdb, *.accdb)};"
            f"DBQ={self.path_or_url};"
        )
        try:
            return pyodbc.connect(conn_str)
        except pyodbc.Error as e:
            raise RuntimeError(
                f"Failed to connect to MS Access database. Ensure you have the correct Access ODBC drivers installed. Error: {e}"
            )

    def _get_default_sqlite_table(self) -> Optional[str]:
        """Auto-detect the first user table in a SQLite database."""
        try:
            with self._get_sqlite_conn() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%';")
                tables = [r[0] for r in cursor.fetchall()]
                return tables[0] if tables else None
        except Exception:
            return None

    def fetch(self, table_or_query: Optional[str] = None, **kwargs) -> pd.DataFrame:
        if self.db_type == "tally":
            tally_conn = TallyConnector(self.path_or_url)
            return tally_conn.fetch(table_or_query=table_or_query, **kwargs)

        if not table_or_query:
            if self.db_type == "sqlite":
                table_or_query = self._get_default_sqlite_table()
                if not table_or_query:
                    return pd.DataFrame()
            else:
                raise ValueError("Must provide 'table_or_query' to fetch from DB")
            
        is_query = table_or_query.strip().lower().startswith("select ")
        query = table_or_query if is_query else f"SELECT * FROM {table_or_query}"
        
        if self.db_type == "sqlite":
            with self._get_sqlite_conn() as conn:
                df = pd.read_sql_query(query, conn)
        elif self.db_type == "access":
            with self._get_odbc_conn() as conn:
                df = pd.read_sql_query(query, conn)
        else:
            raise ValueError(f"Unsupported db_type: {self.db_type}")
            
        df['source_connector'] = self.db_type
        df['source_row'] = df.index + 1
        return df

    def preview(self, n: int = 5, table_or_query: Optional[str] = None, **kwargs) -> pd.DataFrame:
        if self.db_type == "tally":
            tally_conn = TallyConnector(self.path_or_url)
            return tally_conn.preview(n=n, table_or_query=table_or_query, **kwargs)

        if not table_or_query:
            if self.db_type == "sqlite":
                table_or_query = self._get_default_sqlite_table()
                if not table_or_query:
                    return pd.DataFrame()
            else:
                raise ValueError("Must provide 'table_or_query' to preview from DB")
            
        is_query = table_or_query.strip().lower().startswith("select ")
        query = table_or_query if is_query else f"SELECT * FROM {table_or_query}"
        
        if self.db_type == "sqlite":
            query = f"{query} LIMIT {n}"
            with self._get_sqlite_conn() as conn:
                df = pd.read_sql_query(query, conn)
        elif self.db_type == "access":
            if not is_query:
                query = f"SELECT TOP {n} * FROM {table_or_query}"
            with self._get_odbc_conn() as conn:
                df = pd.read_sql_query(query, conn)
                df = df.head(n)
        else:
            raise ValueError(f"Unsupported db_type: {self.db_type}")
            
        df['source_connector'] = self.db_type
        df['source_row'] = df.index + 1
        return df

    def describe(self) -> str:
        return f"Local DB Connector ({self.db_type}) reading from {self.path_or_url}"
