"""Schema-driven reasoning, multi-step SQL solvers, validation, and citation helpers.

Works across arbitrary pharmacy SQLite databases and materialized CSV/Excel tables
without hardcoding table or column names.
"""
from __future__ import annotations

import calendar
import re
import sqlite3
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple


_MONTH_MAP = {
    "january": 1, "jan": 1,
    "february": 2, "feb": 2,
    "march": 3, "mar": 3,
    "april": 4, "apr": 4,
    "may": 5,
    "june": 6, "jun": 6,
    "july": 7, "jul": 7,
    "august": 8, "aug": 8,
    "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10,
    "november": 11, "nov": 11,
    "december": 12, "dec": 12,
}

_AMOUNT_COL_CANDIDATES = (
    "nettotalamount", "grand_total", "grandtotal", "netpayable", "net_payable",
    "invoice_total", "invoicetotal", "total_amount", "totalamount", "bill_amount",
    "net_amount", "total_sales", "sales_amount", "total_revenue", "revenue",
    "total_price", "totalprice", "sub_total", "subtotal", "amount", "total",
)

_LINE_AMOUNT_CANDIDATES = (
    "amount", "line_total", "linetotal", "sub_total", "subtotal",
    "totalamount", "total_amount", "total_price", "totalprice", "total",
)

_QTY_COL_CANDIDATES = (
    "quantity", "qty", "quantitysold", "quantity_sold", "units_sold", "unitssold",
    "sold_qty", "qtysold", "sold_units", "item_qty", "order_qty",
    "totalquantity", "total_qty", "units",
)

_STOCK_COL_CANDIDATES = (
    "currentstockunits", "stockunits", "stock_units", "stock_qty", "stock_quantity",
    "stockquantity", "quantity_on_hand", "qty_on_hand", "qtyonhand", "on_hand", "onhand",
    "available_stock", "availablestock", "available_qty", "availableqty",
    "stock", "current_stock", "currentstock", "inventory_qty", "inventoryqty", "quantity",
)

_DATE_COL_CANDIDATES = (
    "invoicedatetime", "invoicedate", "invoice_date", "bill_date", "billdate",
    "sale_date", "saledate", "transaction_date", "transactiondate", "order_date",
    "orderdate", "purchase_date", "purchasedate", "time_stamp", "timestamp", "date",
)

_PAID_COL_CANDIDATES = ("paidamount", "paid_amount", "amountpaid", "amount_paid", "paid")
_BALANCE_COL_CANDIDATES = ("balanceamount", "balance_amount", "amount_due", "amountdue", "unpaid_amount", "remaining_balance", "balance")
_DISCOUNT_COL_CANDIDATES = ("itemdiscounttotal", "total_discount", "discountamount", "discount_amount", "discount")
_CANCEL_COL_CANDIDATES = ("iscancelled", "is_cancelled", "cancelled", "canceled", "returned", "is_returned", "void", "is_void")

_BILL_ID_CANDIDATES = (
    "billno", "bill_no", "bill_id", "invoiceno", "invoice_no", "invoice_id",
    "sale_id", "saleid", "order_id", "orderid", "transaction_id", "transactionid",
    "transactionnumber", "receipt_no", "receipt_id", "id",
)

_PROD_ID_CANDIDATES = (
    "productcode", "product_code", "product_id", "productid", "item_code",
    "item_id", "item_sku", "drug_sku", "med_sku", "sku", "med_code",
    "medicine_id", "drug_id", "code", "id",
)

_PROD_NAME_CANDIDATES = (
    "productname", "product_name", "item_name", "itemname", "medicine_name",
    "medicinename", "drug_name", "drugname", "brand_name", "title", "name",
)


def _pick_col(cols: Sequence[str], candidates: Sequence[str], exclude: Optional[set] = None) -> Optional[str]:
    cmap = {c.lower(): c for c in cols if not exclude or c.lower() not in exclude}
    for cand in candidates:
        if cand in cmap:
            return cmap[cand]
    return None


def inspect_schema_metadata(
    db_paths: Dict[str, Path],
    db_tables: Dict[str, List[str]],
) -> Dict[str, Any]:
    """Inspect selected SQLite databases and return structured table/column/relationship metadata."""
    from app.analytics.capability_data import ASAAN
    from app.security.crypto import open_readonly_sqlite

    tables_info: List[Dict[str, Any]] = []
    skip_cols = {"source_connector", "source_row"}

    for db_name, db_path in db_paths.items():
        tbls = db_tables.get(db_name) or []
        try:
            conn = open_readonly_sqlite(db_path, timeout=2.0)
        except Exception:
            continue
        try:
            cur = conn.cursor()
            for tbl in tbls:
                try:
                    cnt = cur.execute(f'SELECT COUNT(*) FROM "{tbl}"').fetchone()[0]
                except Exception:
                    continue
                if cnt == 0:
                    continue
                cinfo = cur.execute(f'PRAGMA table_info("{tbl}")').fetchall()
                cols = [r[1] for r in cinfo if r[1] not in skip_cols]
                col_types = {r[1]: str(r[2] or "").upper() for r in cinfo if r[1] not in skip_cols}
                if not cols:
                    continue

                tl = tbl.lower()
                date_col = _pick_col(cols, _DATE_COL_CANDIDATES)
                if not date_col:
                    date_col = next(
                        (c for c in cols if re.search(r"date|time_stamp", c, re.I) and not re.search(r"expir|update|create|modified", c, re.I)),
                        None,
                    )
                date_min = date_max = None
                if date_col:
                    try:
                        date_min, date_max = cur.execute(
                            f'SELECT MIN(DATE("{date_col}")), MAX(DATE("{date_col}")) FROM "{tbl}" WHERE "{date_col}" IS NOT NULL AND "{date_col}" != ""'
                        ).fetchone()
                    except Exception:
                        pass

                bill_col = _pick_col(cols, _BILL_ID_CANDIDATES)
                is_line_grain = False
                distinct_bills = cnt
                if bill_col and cnt > 1:
                    try:
                        dcnt = cur.execute(f'SELECT COUNT(DISTINCT "{bill_col}") FROM "{tbl}" WHERE "{bill_col}" IS NOT NULL').fetchone()[0]
                        if dcnt and dcnt < cnt:
                            is_line_grain = True
                            distinct_bills = dcnt
                    except Exception:
                        pass

                amount_col = _pick_col(cols, _AMOUNT_COL_CANDIDATES)
                line_amount_col = _pick_col(cols, _LINE_AMOUNT_CANDIDATES)
                qty_col = _pick_col(cols, _QTY_COL_CANDIDATES)
                stock_col = _pick_col(cols, _STOCK_COL_CANDIDATES)
                paid_col = _pick_col(cols, _PAID_COL_CANDIDATES)
                bal_col = _pick_col(cols, _BALANCE_COL_CANDIDATES)
                disc_col = _pick_col(cols, _DISCOUNT_COL_CANDIDATES)
                cancel_col = _pick_col(cols, _CANCEL_COL_CANDIDATES)
                prod_id_col = _pick_col(cols, _PROD_ID_CANDIDATES)
                prod_name_col = _pick_col(cols, _PROD_NAME_CANDIDATES)

                # Classify table role structurally (schema-agnostic!)
                role = "generic"
                has_purchase_kw = any(k in tl for k in ("purchase", "po_", "procure", "grn"))
                has_sales_kw = any(k in tl for k in ("sales", "sale", "invoice", "bill", "pos", "order", "txn", "receipt", "dispens", "rx", "checkout"))
                has_detail_kw = any(k in tl for k in ("detail", "line", "item"))
                has_header_kw = any(k in tl for k in ("header", "master", "summary"))
                has_batch_kw = any(k in tl for k in ("batch", "lot", "stock", "inventory"))
                has_prod_kw = any(k in tl for k in ("product", "catalog", "medicine", "drug", "formulary", "item"))
                has_expense_kw = any(k in tl for k in ("expense", "cost_center", "expenditure")) or (
                    db_name.casefold() == "inventory" and tl == "tbl_17"
                )
                has_prescription_kw = any(k in tl for k in ("prescription", "patient_rx", "clinical")) or (
                    "diagnosis" in {c.lower() for c in cols} or "medicationprescribed" in {c.lower() for c in cols}
                )

                if has_expense_kw:
                    role = "expenses"
                elif has_prescription_kw:
                    role = "prescriptions"
                elif has_purchase_kw and has_detail_kw:
                    role = "purchase_lines"
                elif has_purchase_kw:
                    role = "purchase_headers"
                elif (has_sales_kw and has_detail_kw) or (has_detail_kw and bill_col and qty_col and (prod_id_col or prod_name_col) and not stock_col):
                    role = "sales_lines"
                elif has_sales_kw and (has_header_kw or (amount_col and date_col and not has_detail_kw)):
                    role = "sales_headers"
                elif has_batch_kw and stock_col:
                    role = "inventory"
                elif has_prod_kw and (prod_name_col or stock_col):
                    role = "products"
                elif "supplier" in tl or "vendor" in tl:
                    role = "suppliers"
                elif "customer" in tl or "patient" in tl:
                    role = "customers"
                elif "doctor" in tl:
                    role = "doctors"
                elif tl in ("tbl_2", "tbl_16", "categories", "tbl_categories", "expense_categories", "tbl_expense_categories") or ("category" in tl and len(cols) <= 5):
                    role = "categories"
                elif date_col and (amount_col or qty_col):
                    role = "sales_headers"
                elif stock_col and (prod_name_col or prod_id_col):
                    role = "inventory"

                # Use the registered roles for opaque connector table names.
                for logical_role, relation in ASAAN.get(db_name.casefold(), {}).items():
                    if tl != relation["table"].casefold():
                        continue
                    fields = relation["fields"]
                    role = {"headers": "sales_headers", "lines": "sales_lines", "batches": "inventory"}.get(logical_role, logical_role)
                    if role == "sales_lines":
                        prod_id_col = _pick_col(cols, (fields.get("product_id", "").casefold(),))
                        stock_col = None
                    elif role == "products":
                        prod_id_col = _pick_col(cols, (fields["id"].casefold(),))
                    break

                tables_info.append({
                    "db": db_name,
                    "table": tbl,
                    "fq": f'"{db_name}"."{tbl}"',
                    "fq_plain": f"{db_name}.{tbl}",
                    "row_count": cnt,
                    "cols": cols,
                    "col_types": col_types,
                    "role": role,
                    "date_col": date_col,
                    "date_min": date_min,
                    "date_max": date_max,
                    "bill_col": bill_col,
                    "is_line_grain": is_line_grain,
                    "distinct_bills": distinct_bills,
                    "amount_col": amount_col,
                    "line_amount_col": line_amount_col,
                    "qty_col": qty_col,
                    "stock_col": stock_col,
                    "paid_col": paid_col,
                    "balance_col": bal_col,
                    "discount_col": disc_col,
                    "cancel_col": cancel_col,
                    "prod_id_col": prod_id_col,
                    "prod_name_col": prod_name_col,
                })
        finally:
            conn.close()

    relationships = discover_relationships(tables_info)
    overlap_warnings = detect_overlapping_product_ids(db_paths, tables_info)
    return {
        "tables": tables_info,
        "relationships": relationships,
        "overlap_warnings": overlap_warnings,
    }


def discover_relationships(tables_info: List[Dict[str, Any]]) -> List[str]:
    """Infer verified join relationships across tables within the same DB or across linked DBs."""
    rels: List[str] = []
    seen = set()

    def _add(a: str, ca: str, b: str, cb: str) -> None:
        pair = tuple(sorted([(a, ca), (b, cb)]))
        if pair not in seen:
            seen.add(pair)
            rels.append(f"{a}.{ca} = {b}.{cb}")

    for i, t1 in enumerate(tables_info):
        for t2 in tables_info[i + 1:]:
            # Avoid bogus joins between two unrelated CSV files unless explicitly compatible
            same_db = t1["db"] == t2["db"]
            is_asaan_pair = {t1["db"], t2["db"]} == {"sales", "inventory"}
            if not same_db and not is_asaan_pair:
                continue

            c1_map = {c.lower(): c for c in t1["cols"]}
            c2_map = {c.lower(): c for c in t2["cols"]}

            # 1. Exact shared key columns (BillNo, TransactionNumber, ProductCode, SupplierID, CustomerID)
            before_count = len(rels)
            for key in ("billno", "bill_no", "invoice_id", "invoiceno", "order_id", "transactionnumber", "transaction_id", "supplierid", "supplier_id", "customerid", "customer_id", "productcode", "product_code", "product_id", "sku", "category_id", "vendor_id"):
                if key in c1_map and key in c2_map:
                    _add(t1["fq_plain"], c1_map[key], t2["fq_plain"], c2_map[key])

            # 1b. Shared product/item name across sheets of the same workbook or DB when no shared ID key exists
            if (
                len(rels) == before_count
                and t1["prod_name_col"]
                and t2["prod_name_col"]
                and t1["role"] != "categories"
                and t2["role"] != "categories"
                and len(t1["cols"]) >= 3
                and len(t2["cols"]) >= 3
            ):
                if (
                    same_db
                    or (t1["role"] in ("sales_headers", "sales_lines", "purchase_lines") and t2["role"] in ("inventory", "products"))
                    or (t2["role"] in ("sales_headers", "sales_lines", "purchase_lines") and t1["role"] in ("inventory", "products"))
                ):
                    _add(t1["fq_plain"], t1["prod_name_col"], t2["fq_plain"], t2["prod_name_col"])

            # 2. Foreign-key to primary-key pattern (e.g. tbl_SalesDetails.ProductCode = tbl_Products.Code / tbl_Products.ID)
            if t1["role"] in ("sales_lines", "purchase_lines", "inventory") and t2["role"] == "products":
                fk = t1["prod_id_col"]
                pk = _pick_col(t2["cols"], ("code", "productcode", "product_code", "product_id", "sku", "id"))
                if fk and pk:
                    _add(t1["fq_plain"], fk, t2["fq_plain"], pk)
            elif t2["role"] in ("sales_lines", "purchase_lines", "inventory") and t1["role"] == "products":
                fk = t2["prod_id_col"]
                pk = _pick_col(t1["cols"], ("code", "productcode", "product_code", "product_id", "sku", "id"))
                if fk and pk:
                    _add(t2["fq_plain"], fk, t1["fq_plain"], pk)

            # 3. Sales/payment lines -> sales headers (including Asaan POS tbl_22/tbl_23.TRANSACTION_ID = tbl_21.ID)
            if t1["role"] == "sales_lines" and t2["role"] == "sales_headers":
                fk = _pick_col(t1["cols"], ("transaction_id", "sale_id", "invoice_id", "billno", "bill_no", "order_id"))
                pk = _pick_col(t2["cols"], ("id", "transaction_id", "sale_id", "invoice_id", "billno", "bill_no", "order_id"))
                if fk and pk:
                    _add(t1["fq_plain"], fk, t2["fq_plain"], pk)
            elif t2["role"] == "sales_lines" and t1["role"] == "sales_headers":
                fk = _pick_col(t2["cols"], ("transaction_id", "sale_id", "invoice_id", "billno", "bill_no", "order_id"))
                pk = _pick_col(t1["cols"], ("id", "transaction_id", "sale_id", "invoice_id", "billno", "bill_no", "order_id"))
                if fk and pk:
                    _add(t2["fq_plain"], fk, t1["fq_plain"], pk)

            # 4. Category lookup join (e.g. tbl_3.CATEGORY_ID = tbl_2.ID, tbl_17.CATEGORY_ID = tbl_16.ID)
            if "category_id" in c1_map and "id" in c2_map and "name" in c2_map and len(t2["cols"]) <= 4:
                if (t1["role"] == "products" and t2["table"].lower() in ("tbl_2", "categories", "tbl_categories")) or (
                    t1["role"] == "expenses" and t2["table"].lower() in ("tbl_16", "expense_categories", "tbl_expense_categories")
                ):
                    _add(t1["fq_plain"], c1_map["category_id"], t2["fq_plain"], c2_map["id"])
            elif "category_id" in c2_map and "id" in c1_map and "name" in c1_map and len(t1["cols"]) <= 4:
                if (t2["role"] == "products" and t1["table"].lower() in ("tbl_2", "categories", "tbl_categories")) or (
                    t2["role"] == "expenses" and t1["table"].lower() in ("tbl_16", "expense_categories", "tbl_expense_categories")
                ):
                    _add(t2["fq_plain"], c2_map["category_id"], t1["fq_plain"], c1_map["id"])

    return rels[:16]


def detect_overlapping_product_ids(
    db_paths: Dict[str, Path],
    tables_info: List[Dict[str, Any]],
) -> List[str]:
    """Detect when two distinct selected sources share product IDs that refer to DIFFERENT product names."""
    if len(db_paths) < 2:
        return []
    # Collect (db, table, id_col, name_col) -> {id_str: set(lower_names)}
    samples: List[Tuple[Dict[str, Any], Dict[str, set]]] = []
    for t in tables_info:
        if not t["prod_id_col"] or not t["prod_name_col"]:
            continue
        db_path = db_paths.get(t["db"])
        if not db_path:
            continue
        try:
            from app.security.crypto import open_readonly_sqlite
            conn = open_readonly_sqlite(db_path, timeout=1.5)
            try:
                rows = conn.execute(
                    f'SELECT DISTINCT CAST("{t["prod_id_col"]}" AS TEXT), LOWER(TRIM(CAST("{t["prod_name_col"]}" AS TEXT))) '
                    f'FROM "{t["table"]}" WHERE "{t["prod_id_col"]}" IS NOT NULL AND "{t["prod_name_col"]}" IS NOT NULL LIMIT 300'
                ).fetchall()
            finally:
                conn.close()
        except Exception:
            continue
        mapping: Dict[str, set] = {}
        for pid, pname in rows:
            if pid and pname:
                mapping.setdefault(str(pid).strip(), set()).add(str(pname).strip())
        if mapping:
            samples.append((t, mapping))

    warnings: List[str] = []
    for i, (t1, m1) in enumerate(samples):
        for t2, m2 in samples[i + 1:]:
            if t1["db"] == t2["db"]:
                continue
            shared_ids = set(m1.keys()) & set(m2.keys())
            if not shared_ids:
                continue
            conflicts = [pid for pid in shared_ids if not (m1[pid] & m2[pid])]
            if conflicts:
                warnings.append(
                    f"OVERLAPPING PRODUCT IDs ACROSS SOURCES: {t1['fq_plain']}.{t1['prod_id_col']} and "
                    f"{t2['fq_plain']}.{t2['prod_id_col']} share {len(conflicts)} ID(s) (e.g. {sorted(conflicts)[:3]}) "
                    f"that map to DIFFERENT product names. NEVER join these two sources on ID alone — keep source boundaries explicit or match on both ID and Product Name."
                )
    return warnings


def check_missing_schema_concepts(
    question: str,
    schema_meta: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """Fast fail-closed check when a question explicitly asks for data concepts absent from the selected schema."""
    q = str(question or "").casefold()
    tables = schema_meta.get("tables") or []
    if not tables:
        return None

    all_cols_lower = {c.lower() for t in tables for c in t["cols"]}
    all_tbls_lower = {t["table"].lower() for t in tables}
    all_tokens = " ".join(sorted(all_cols_lower | all_tbls_lower))

    checks = [
        (
            r"\b(delivery\s+lead\s+time|lead\s+time|days?\s+to\s+deliver|delivery\s+time)\b",
            r"lead_?time|delivery_?date|delivered_?date|received_?date|sent_?date",
            "delivery/lead-time dates (such as order sent date and delivery/received date)",
        ),
        (
            r"\b(suppliers?|vendors?|distributors?)\b",
            r"supplier|vendor|distributor",
            "supplier/vendor records or columns",
        ),
        (
            r"\b(expir(?:y|ed|ing|ation)|batch(?:es)?|lot\s+(?:no|number|code))\b",
            r"expir|batch|lot",
            "batch or expiry date columns",
        ),
        (
            r"\b(warehouse|rack|shelf|shelves|bin\s+location|storage\s+location)\b",
            r"warehouse|rack|shelf|location|depot|sublocation",
            "warehouse/storage location columns",
        ),
        (
            r"\b(doctors?|prescribers?)\b",
            r"doctor|prescrib",
            "doctor/prescriber columns",
        ),
        (
            r"\b(gross\s+margin|profit\s+margin|gross\s+profit|unit\s+cost|cost\s+of\s+goods|cogs|purchase\s+price)\b",
            r"cost|purchase_?price|trade_?price|margin|profit|cogs",
            "unit cost / purchase price columns needed to compute profit or margin",
        ),
        (
            r"\b(reorder\s+level|below\s+reorder|days?\s+of\s+stock|weeks?\s+of\s+stock|stock\s+left|stock\s+on\s+hand|current\s+stock)\b",
            r"stock|inventory|on_?hand|reorder|minstock|batch",
            "inventory / current stock columns",
        ),
    ]

    missing: List[str] = []
    for q_pat, schema_pat, desc in checks:
        if re.search(q_pat, q) and not re.search(schema_pat, all_tokens):
            missing.append(desc)

    # Fail closed cleanly if the user asks for sales/revenue/invoices on an inventory-only or non-sales schema
    asks_sales_only = bool(re.search(r"\b(total\s+sales|sales\s+revenue|gross\s+sales|net\s+sales|sales\s+last\s+month|sales\s+this\s+month|sales\s+amount|revenue|invoices?|bills?|units?\s+sold|quantity\s+sold)\b", q))
    if asks_sales_only and not re.search(r"\b(stock|inventory|reorder|expir\w*|warehouse|supplier|vendor|purchase)\b", q):
        has_sales_table = any(
            t["role"] in ("sales_headers", "sales_lines")
            or (t.get("amount_col") and t.get("date_col"))
            or any(c.lower() in {"sale_price", "sales_amount", "totalamount", "total_amount", "grand_total", "nettotalamount", "sub_total", "revenue", "txn_type", "quantitysold", "units_sold"} for c in t["cols"])
            for t in tables
        )
        if not has_sales_table:
            missing.append("sales transaction records, revenue amounts, or sale dates (the selected source contains inventory/non-sales data only)")

    if not missing:
        return None

    avail_summary = "; ".join(
        f"{t['table']} ({', '.join(t['cols'][:8])}{'...' if len(t['cols']) > 8 else ''})"
        for t in tables[:4]
    )
    missing_str = " and ".join(missing)
    return {
        "answer": (
            f"The selected data cannot answer this question because it does not contain {missing_str}. "
            f"Available tables/fields in the selected scope: {avail_summary}."
        ),
        "values": {
            "status": "unsupported",
            "reason": f"missing_schema_concept:{','.join(missing)}",
            "engine": "dynamic_sql",
        },
        "missing": missing,
    }


def sanitize_sqlite_syntax(sql: str) -> str:
    """Convert common non-SQLite idioms (PostgreSQL/MySQL) into valid SQLite syntax."""
    s = sql
    # ILIKE -> LIKE (SQLite LIKE is ASCII case-insensitive)
    s = re.sub(r"\bILIKE\b", "LIKE", s, flags=re.IGNORECASE)
    # NOW() / CURRENT_DATE() -> DATE('now')
    s = re.sub(r"\bNOW\s*\(\s*\)", "DATETIME('now')", s, flags=re.IGNORECASE)
    # DATEDIFF('day', a, b) or DATEDIFF(a, b) -> CAST(julianday(b) - julianday(a) AS INTEGER)
    s = re.sub(
        r"\bDATEDIFF\s*\(\s*'day'\s*,\s*([^,]+?)\s*,\s*([^)]+?)\s*\)",
        r"CAST(julianday(\2) - julianday(\1) AS INTEGER)",
        s,
        flags=re.IGNORECASE,
    )
    s = re.sub(
        r"\bDATEDIFF\s*\(\s*([^,]+?)\s*,\s*([^)]+?)\s*\)",
        r"CAST(julianday(\1) - julianday(\2) AS INTEGER)",
        s,
        flags=re.IGNORECASE,
    )
    # EXTRACT(YEAR/MONTH/DAY FROM col) -> CAST(strftime('%Y'/'%m'/'%d', col) AS INTEGER)
    def _repl_extract(m: re.Match) -> str:
        part = m.group(1).upper()
        expr = m.group(2).strip()
        fmt = {"YEAR": "%Y", "MONTH": "%m", "DAY": "%d"}.get(part, "%d")
        return f"CAST(strftime('{fmt}', {expr}) AS INTEGER)"
    s = re.sub(r"\bEXTRACT\s*\(\s*(YEAR|MONTH|DAY)\s+FROM\s+([^)]+?)\s*\)", _repl_extract, s, flags=re.IGNORECASE)
    # Fix %M-%Y / %Y-%M typos
    s = s.replace("'%M-%Y'", "'%m-%Y'").replace('"%M-%Y"', '"%m-%Y"').replace("'%Y-%M'", "'%Y-%m'").replace('"%Y-%M"', '"%Y-%m"')
    return s


def build_source_citations(
    sql: Optional[str],
    db_paths: Dict[str, Path],
    db_tables: Dict[str, List[str]],
    file_ids: Optional[Sequence[str]],
    source_files: Optional[Sequence[str]],
    period_hint: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Build SourceReference-compatible citations for the exact tables/files queried."""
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

    sql_low = (sql or "").casefold()
    matched_citations: List[Dict[str, Any]] = []
    fallback_citations: List[Dict[str, Any]] = []
    seen_keys = set()

    for rec in selected_records:
        fp = str(getattr(rec, "file_path", "") or "")
        fid = str(getattr(rec, "file_id", "") or "")
        fname = str(getattr(rec, "filename", "") or Path(fp).name or fid)
        tbl_name = str(getattr(rec, "table_name", "") or "")

        is_referenced = False
        if fp.startswith("sql://"):
            parts = fp[len("sql://"):].split("/", 1)
            t_part = parts[1].strip() if len(parts) == 2 else tbl_name
            tbl_name = tbl_name or t_part
            if t_part and re.search(rf'(?<!\w){re.escape(t_part.casefold())}(?!\w)', sql_low):
                is_referenced = True
        else:
            stem = Path(fp).stem
            sanitized_fid = re.sub(r"[^A-Za-z0-9_]+", "_", fid).strip("_")[:48]
            if (sanitized_fid and f"tab_{sanitized_fid}".casefold() in sql_low) or (stem and stem.casefold() in sql_low):
                is_referenced = True

        key = (fid, tbl_name or fname)
        if key in seen_keys:
            continue
        seen_keys.add(key)

        label = tbl_name or fname
        if period_hint:
            label = f"{label} ({period_hint})"

        cite = {
            "source_file": fname,
            "source_row": None,
            "label": label,
            "file_id": fid or None,
            "table_name": tbl_name or None,
        }
        if is_referenced:
            matched_citations.append(cite)
        else:
            fallback_citations.append(cite)

    return (matched_citations or fallback_citations)[:10]


def _resolve_sales_and_stock_tables(
    schema_meta: Dict[str, Any],
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Return (sales_headers_tbl, sales_lines_tbl, stock_tbl) dynamically from any schema."""
    tables = schema_meta.get("tables") or []
    headers = [t for t in tables if t["role"] == "sales_headers" and t["date_col"]]
    sales_lines = next((t for t in tables if t["role"] == "sales_lines"), None)
    sales_hdr = next(
        (t for t in headers if sales_lines and t["db"] == sales_lines["db"]),
        headers[0] if headers else None,
    )
    # Single flat sales table can act as both headers and lines
    if sales_lines is None and sales_hdr is not None and (sales_hdr["prod_name_col"] or sales_hdr["prod_id_col"]) and sales_hdr["qty_col"]:
        sales_lines = sales_hdr

    # Prefer products table with explicit stock column, else inventory/batches table with stock column
    stock_tbl = next((t for t in tables if t["role"] == "products" and t["stock_col"]), None)
    if stock_tbl is None:
        stock_tbl = next((t for t in tables if t["role"] == "inventory" and t["stock_col"]), None)
    if stock_tbl is None:
        stock_tbl = next((
            t for t in tables
            if t["stock_col"] and t["stock_col"].casefold() != "quantity"
            and t["role"] not in ("sales_lines", "sales_headers", "purchase_lines", "purchase_headers")
        ), None)
    return sales_hdr, sales_lines, stock_tbl


def _extract_months_from_question(question: str) -> List[str]:
    """Extract explicit YYYY-MM month tokens from natural language like 'September 2026 and October 2026'."""
    q = str(question or "")
    found: List[str] = []
    # Explicit YYYY-MM
    for m in re.finditer(r"\b(20\d{2})-(0[1-9]|1[0-2])\b", q):
        tok = f"{m.group(1)}-{m.group(2)}"
        if tok not in found:
            found.append(tok)
    # Month Name + Year
    month_pat = "|".join(sorted(_MONTH_MAP.keys(), key=len, reverse=True))
    for m in re.finditer(rf"\b({month_pat})\s+(20\d{{2}})\b", q, re.IGNORECASE):
        mo = _MONTH_MAP[m.group(1).lower()]
        yr = int(m.group(2))
        tok = f"{yr:04d}-{mo:02d}"
        if tok not in found:
            found.append(tok)
    return found


def stock_growth_horizon_days(question: str) -> Optional[int]:
    """Recognize monthly unit growth constrained by a stock coverage threshold."""
    q = str(question or "").casefold()
    if not (
        re.search(r"\b(sold\s+more|more\s+units?|higher\s+(?:units?|sales|volume)|grew|increased)\b", q)
        and re.search(r"\b(than\s+(?:the\s+)?(?:last|previous|prior)\s+month|(?:this|latest|current|most\s+recent)(?:\s+recorded)?\s+month|month[- ]over[- ]month)\b", q)
        and re.search(r"\b(stock|inventory|supply|coverage)\b", q)
    ):
        return None
    words = {"a": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7}
    numbers = "|".join(words)
    horizon = re.search(rf"\b(?:less\s+than|under|below|fewer\s+than)\s+(\d+|{numbers})[\s-]*(weeks?|days?|months?)\b", q)
    if not horizon:
        return None
    number, unit = horizon.groups()
    return (int(number) if number.isdigit() else words[number]) * (
        7 if unit.startswith("week") else 30 if unit.startswith("month") else 1
    )


def try_compound_growth_and_stock_sql(
    question: str,
    db_paths: Dict[str, Path],
    schema_meta: Dict[str, Any],
    execute_fn: Callable[[Dict[str, Path], str, int], Tuple[List[str], List[Tuple[Any, ...]]]],
    citations_fn: Callable[[str, Optional[str]], List[Dict[str, Any]]],
) -> Optional[Dict[str, Any]]:
    """Solve compound questions combining period-over-period sales unit growth AND low stock coverage.

    Example: 'Which products sold more units this month than last month and have less than two weeks of stock left?'
    Works dynamically on ANY schema (PharmacyPOS, AsaanPOS, or unseen schemas).
    """
    threshold_days = stock_growth_horizon_days(question)
    if threshold_days is None:
        return None

    sales_hdr, sales_lines, stock_tbl = _resolve_sales_and_stock_tables(schema_meta)
    if not sales_lines or not stock_tbl:
        return None
    if not sales_lines["qty_col"]:
        return None

    # Determine date source (either on sales_lines directly or via join to sales_hdr)
    same_sales_tbl = (sales_hdr is None) or (sales_hdr["fq"] == sales_lines["fq"])
    date_tbl = sales_lines if (same_sales_tbl or not sales_hdr) else sales_hdr
    date_col = date_tbl["date_col"]
    if not date_col:
        return None

    # Find latest two months in the selected sales data
    cancel_filter = f'COALESCE(h."{date_tbl["cancel_col"]}", 0) = 0' if date_tbl["cancel_col"] else "1=1"
    months_sql = (
        f'SELECT DISTINCT strftime(\'%Y-%m\', h."{date_col}") AS m '
        f'FROM {date_tbl["fq"]} h '
        f'WHERE {cancel_filter} AND h."{date_col}" IS NOT NULL AND DATE(h."{date_col}") IS NOT NULL '
        f'ORDER BY m DESC LIMIT 2'
    )
    _, m_rows = execute_fn(db_paths, months_sql, 5)
    if len(m_rows) < 2:
        return {
            "answer": (
                f"Cannot compare two consecutive months because the selected sales data only contains "
                f"{len(m_rows)} recorded month(s)."
            ),
            "values": {"status": "unavailable", "reason": "insufficient_months", "engine": "dynamic_sql"},
            "sources": citations_fn(months_sql, None),
        }
    cur_month, prev_month = str(m_rows[0][0]), str(m_rows[1][0])

    # Determine join between sales_lines and sales_hdr if separate tables
    if not same_sales_tbl and sales_hdr:
        l_key = _pick_col(sales_lines["cols"], ("billno", "bill_no", "sale_id", "invoice_id", "order_id", "transaction_id"))
        h_key = _pick_col(sales_hdr["cols"], ("billno", "bill_no", "id", "sale_id", "invoice_id", "order_id", "transaction_id"))
        if not l_key or not h_key:
            return None
        sales_from = f'{sales_lines["fq"]} d JOIN {sales_hdr["fq"]} h ON d."{l_key}" = h."{h_key}"'
        sales_where = f'{cancel_filter}'
    else:
        sales_from = f'{sales_lines["fq"]} d'
        sales_where = f'COALESCE(d."{sales_lines["cancel_col"]}", 0) = 0' if sales_lines["cancel_col"] else "1=1"
        date_tbl = sales_lines

    date_alias = "d" if same_sales_tbl else "h"
    l_prod_id = sales_lines["prod_id_col"]
    l_prod_name = sales_lines["prod_name_col"]
    s_prod_id = stock_tbl["prod_id_col"]
    s_prod_name = stock_tbl["prod_name_col"]
    stock_from = f'{stock_tbl["fq"]} s'
    stock_name_expr = f's."{s_prod_name}"' if s_prod_name else None
    product_master = None
    stock_group_filter = ""

    # Choose safe join strategy: if overlapping IDs exist across distinct DBs, match on product name!
    has_overlap_warning = bool(schema_meta.get("overlap_warnings")) and (sales_lines["db"] != stock_tbl["db"])
    if l_prod_id and s_prod_id and not has_overlap_warning:
        group_key_expr = f'CAST(d."{l_prod_id}" AS TEXT)'
        stock_key_expr = f'CAST(s."{s_prod_id}" AS TEXT)'
        name_select = f'MAX(d."{l_prod_name}")' if l_prod_name else group_key_expr
    elif l_prod_name:
        if not stock_name_expr and s_prod_id and stock_tbl["role"] == "inventory":
            product_master = next((
                t for t in schema_meta["tables"]
                if t["role"] == "products" and t["db"] == stock_tbl["db"]
                and t["prod_id_col"] and t["prod_name_col"]
            ), None)
            if product_master:
                master_key = product_master["prod_id_col"]
                stock_from += f' JOIN {product_master["fq"]} p ON s."{s_prod_id}" = p."{master_key}"'
                stock_name_expr = f'p."{product_master["prod_name_col"]}"'
                stock_group_filter = f'HAVING COUNT(DISTINCT p."{master_key}") = 1'
        if not stock_name_expr:
            return None
        group_key_expr = f'LOWER(TRIM(CAST(d."{l_prod_name}" AS TEXT)))'
        stock_key_expr = f'LOWER(TRIM(CAST({stock_name_expr} AS TEXT)))'
        name_select = f'MAX(d."{l_prod_name}")'
    else:
        return None

    # Handle partial packs if SUB_ITEMS + ITEMS_PER_UNIT exist in stock_tbl
    scols_low = {c.lower(): c for c in stock_tbl["cols"]}
    pack_col = _pick_col(product_master["cols"], ("items_per_unit",)) if product_master else None
    pack_expr = f'p."{pack_col}"' if pack_col else (
        f's."{scols_low["items_per_unit"]}"' if "items_per_unit" in scols_low else None
    )
    if "sub_items" in scols_low and pack_expr:
        stock_expr = (
            f'SUM(s."{stock_tbl["stock_col"]}" + '
            f'CASE WHEN COALESCE(s."{scols_low["sub_items"]}", 0) = 0 THEN 0 '
            f'ELSE s."{scols_low["sub_items"]}" * 1.0 / NULLIF({pack_expr}, 0) END)'
        )
    else:
        stock_expr = f'SUM(s."{stock_tbl["stock_col"]}")'

    prod_name_final = 'COALESCE(st.stock_name, m.prod_name, m.prod_key)' if stock_name_expr else 'COALESCE(m.prod_name, m.prod_key)'
    stock_name_sel = f', MAX({stock_name_expr}) AS stock_name' if stock_name_expr else ''
    sold_expr = f'COALESCE(d."{sales_lines["qty_col"]}", 0)'
    sold_sub = _pick_col(sales_lines["cols"], ("sub_items",))
    sold_pack = _pick_col(sales_lines["cols"], ("items_per_unit",))
    if sold_sub and sold_pack:
        sold_expr += f' + COALESCE(d."{sold_sub}" * 1.0 / NULLIF(d."{sold_pack}", 0), 0)'

    # Compute active days in cur_month for daily sales velocity
    span_sql = (
        f'SELECT MIN(DATE("{date_col}")), MAX(DATE("{date_col}")), '
        f'CAST(julianday(MAX(DATE("{date_col}"))) - julianday(MIN(DATE("{date_col}"))) + 1 AS REAL) '
        f'FROM {date_tbl["fq"]} h '
        f'WHERE {cancel_filter} AND strftime(\'%Y-%m\', h."{date_col}") = \'{cur_month}\''
    )
    _, span_rows = execute_fn(db_paths, span_sql, 1)
    cur_min_d, cur_max_d, active_days = (span_rows[0] if span_rows else (None, None, 30.0))
    active_days = max(1.0, float(active_days or 30.0))

    compound_sql = f"""
WITH monthly AS (
    SELECT {group_key_expr} AS prod_key,
           {name_select} AS prod_name,
           SUM(CASE WHEN strftime('%Y-%m', {date_alias}."{date_col}") = '{prev_month}' THEN {sold_expr} ELSE 0 END) AS prev_units,
           SUM(CASE WHEN strftime('%Y-%m', {date_alias}."{date_col}") = '{cur_month}' THEN {sold_expr} ELSE 0 END) AS cur_units
    FROM {sales_from}
    WHERE {sales_where}
      AND strftime('%Y-%m', {date_alias}."{date_col}") IN ('{prev_month}', '{cur_month}')
    GROUP BY {group_key_expr}
),
stock_agg AS (
    SELECT {stock_key_expr} AS prod_key,
           {stock_expr} AS current_stock{stock_name_sel}
    FROM {stock_from}
    WHERE NULLIF(TRIM({stock_key_expr}), '') IS NOT NULL
    GROUP BY {stock_key_expr}
    {stock_group_filter}
)
SELECT m.prod_key AS Product_ID,
       {prod_name_final} AS Product_Name,
       ROUND(m.prev_units, 2) AS Prev_Month_Units,
       ROUND(m.cur_units, 2) AS Cur_Month_Units,
       ROUND(st.current_stock, 2) AS Current_Stock,
       ROUND(m.cur_units * 1.0 / {active_days:.1f}, 2) AS Daily_Units_Rate,
       ROUND(st.current_stock * 1.0 / NULLIF(m.cur_units * 1.0 / {active_days:.1f}, 0), 1) AS Days_Of_Stock_Left
FROM monthly m
JOIN stock_agg st ON m.prod_key = st.prod_key
WHERE m.cur_units > m.prev_units
  AND m.cur_units > 0
  AND st.current_stock IS NOT NULL
  AND (st.current_stock * 1.0 / NULLIF(m.cur_units * 1.0 / {active_days:.1f}, 0)) < {threshold_days}
ORDER BY Days_Of_Stock_Left ASC, Cur_Month_Units DESC
LIMIT 50
""".strip()

    cols, rows = execute_fn(db_paths, compound_sql, 50)
    period_label = f"{prev_month} vs {cur_month} ({cur_min_d} to {cur_max_d}, {int(active_days)} active days)"
    citations = citations_fn(compound_sql, period_label)
    source_names = ", ".join(dict.fromkeys(c.get("table_name") or c.get("source_file") or c.get("label") for c in citations if c.get("table_name") or c.get("source_file") or c.get("label")))

    if not rows:
        # Also report how many products grew MoM and their minimum stock coverage for full verifiability
        diag_sql = compound_sql.replace(
            f"AND (st.current_stock * 1.0 / NULLIF(m.cur_units * 1.0 / {active_days:.1f}, 0)) < {threshold_days}",
            "",
        )
        _, grew_rows = execute_fn(db_paths, diag_sql, 50)
        grew_cnt = len(grew_rows)
        min_cov = f"{grew_rows[0][6]} days ({grew_rows[0][1]})" if grew_rows and grew_rows[0][6] is not None else "N/A"
        ans = (
            f"Among products with matched stock records, **0 products** sold more units in **{cur_month}** than **{prev_month}** while having fewer than **{threshold_days} days** of stock left.\n\n"
            f"- **Period compared:** {prev_month} vs {cur_month} (sales pace based on {int(active_days)} active days in {cur_month}: {cur_min_d} to {cur_max_d})\n"
            f"- **Products with matched stock and higher unit sales in {cur_month} than {prev_month}:** {grew_cnt} (lowest stock coverage among them: {min_cov})\n"
            f"- **Sources:** {source_names or 'Selected database tables'}"
        )
        return {
            "answer": ans,
            "values": {
                "status": "ok",
                "engine": "dynamic_sql_compound",
                "sql": compound_sql,
                "row_count": 0,
                "period": period_label,
                "threshold_days": threshold_days,
                "growing_products_count": grew_cnt,
            },
            "sources": citations,
        }

    # Build lead-in + verified table
    header = "| Product ID | Product | " + f"{prev_month} Units | {cur_month} Units | Stock | Daily Rate | Days Left |"
    sep = "| --- | --- | ---: | ---: | ---: | ---: | ---: |"
    body = [
        f"| {r[0]} | {r[1]} | {r[2]:g} | {r[3]:g} | {r[4]:g} | {r[5]:g}/day | {r[6]:g} days |"
        for r in rows[:30]
    ]
    ans = (
        f"**{len(rows)} product(s)** sold more units in **{cur_month}** than **{prev_month}** and have fewer than **{threshold_days} days** of stock left.\n\n"
        + "\n".join([header, sep, *body])
        + f"\n\n*Period: {period_label} | Units: sold units & stock units | Sources: {source_names or 'Selected database tables'}*"
    )
    return {
        "answer": ans,
        "values": {
            "status": "ok",
            "engine": "dynamic_sql_compound",
            "sql": compound_sql,
            "row_count": len(rows),
            "period": period_label,
            "threshold_days": threshold_days,
        },
        "sources": citations,
    }


def try_period_comparison_sql(
    question: str,
    db_paths: Dict[str, Path],
    schema_meta: Dict[str, Any],
    execute_fn: Callable[[Dict[str, Path], str, int], Tuple[List[str], List[Tuple[Any, ...]]]],
    citations_fn: Callable[[str, Optional[str]], List[Dict[str, Any]]],
) -> Optional[Dict[str, Any]]:
    """Solve explicit two-month comparison questions with exact p1, p2, delta, and percentage change."""
    ql = str(question or "").casefold()
    if not re.search(r"\b(compare|comparison|versus|vs\.?|between|percentage\s+(?:change|increase|decrease)|percent\s+(?:change|increase|decrease)|growth|difference)\b", ql):
        return None
    # Do not hijack grouped comparisons ("by branch", "by product", "by category", "top N")
    if re.search(r"\b(by\s+(?:branch|product|category|supplier|customer|cashier|doctor|payment)|top\s+\d+|which\s+products?|stock\s+left|weeks?\s+of\s+stock)\b", ql):
        return None

    months = _extract_months_from_question(question)
    if len(months) != 2:
        return None
    m1, m2 = sorted(months)  # earlier period = p1, later period = p2

    is_purchase = bool(re.search(r"\b(purchase|purchases|procurement|buying)\b", ql))
    is_units = bool(re.search(r"\b(units?|quantity|quantities)\b", ql)) and not bool(re.search(r"\b(revenue|sales\s+amount|sales\s+revenue|total\s+sales|money)\b", ql))

    tables = schema_meta.get("tables") or []
    target = None
    if is_purchase:
        target = next((t for t in tables if t["role"] == "purchase_headers" and t["date_col"]), None)
    if target is None:
        target = next((t for t in tables if t["role"] == "sales_headers" and t["date_col"]), None)
    if target is None:
        target = next((t for t in tables if t["date_col"] and (t["amount_col"] or t["qty_col"])), None)
    if target is None:
        return None

    metric_col = target["qty_col"] if is_units else target["amount_col"]
    if not metric_col:
        return None

    cancel_where = f'COALESCE("{target["cancel_col"]}", 0) = 0' if target["cancel_col"] else "1=1"
    # Respect line-item grain deduplication for bill-level columns
    use_dedup = bool(target["is_line_grain"] and target["bill_col"] and metric_col.lower() in {"total_amount", "paid_amount", "balance", "total_qty"})
    if use_dedup:
        sql = f"""
WITH bills AS (
    SELECT "{target["bill_col"]}" AS bid,
           strftime('%Y-%m', MAX("{target["date_col"]}")) AS m,
           MAX(COALESCE("{metric_col}", 0)) AS val
    FROM {target["fq"]}
    WHERE {cancel_where} AND strftime('%Y-%m', "{target["date_col"]}") IN ('{m1}', '{m2}')
    GROUP BY "{target["bill_col"]}"
)
SELECT
    ROUND(SUM(CASE WHEN m = '{m1}' THEN val ELSE 0 END), 2) AS p1,
    ROUND(SUM(CASE WHEN m = '{m2}' THEN val ELSE 0 END), 2) AS p2,
    COUNT(CASE WHEN m = '{m1}' THEN 1 END) AS n1,
    COUNT(CASE WHEN m = '{m2}' THEN 1 END) AS n2
FROM bills
""".strip()
    else:
        sql = f"""
SELECT
    ROUND(SUM(CASE WHEN strftime('%Y-%m', "{target["date_col"]}") = '{m1}' THEN COALESCE("{metric_col}", 0) ELSE 0 END), 2) AS p1,
    ROUND(SUM(CASE WHEN strftime('%Y-%m', "{target["date_col"]}") = '{m2}' THEN COALESCE("{metric_col}", 0) ELSE 0 END), 2) AS p2,
    COUNT(CASE WHEN strftime('%Y-%m', "{target["date_col"]}") = '{m1}' THEN 1 END) AS n1,
    COUNT(CASE WHEN strftime('%Y-%m', "{target["date_col"]}") = '{m2}' THEN 1 END) AS n2
FROM {target["fq"]}
WHERE {cancel_where}
  AND strftime('%Y-%m', "{target["date_col"]}") IN ('{m1}', '{m2}')
""".strip()

    _, rows = execute_fn(db_paths, sql, 5)
    if not rows:
        return None
    p1 = float(rows[0][0] or 0.0)
    p2 = float(rows[0][1] or 0.0)
    n1 = int(rows[0][2] or 0)
    n2 = int(rows[0][3] or 0)
    delta = round(p2 - p1, 2)
    pct = round(100.0 * delta / p1, 2) if p1 != 0 else None

    unit_lbl = "units" if is_units else "PKR"
    metric_lbl = "Units Sold" if is_units else ("Purchase Spend" if is_purchase else "Total Sales Revenue")
    direction = "increased" if delta > 0 else ("decreased" if delta < 0 else "remained unchanged")
    pct_str = f"{pct:+.2f}%" if pct is not None else "N/A (baseline is 0)"
    citations = citations_fn(sql, f"{m1} vs {m2}")
    source_names = ", ".join(dict.fromkeys(c.get("table_name") or c.get("source_file") or c.get("label") for c in citations if c.get("table_name") or c.get("source_file") or c.get("label")))

    def _fmt_v(v: float) -> str:
        return f"{v:,.0f} units" if is_units and v.is_integer() else (f"{v:,.2f} units" if is_units else f"PKR {v:,.2f}")

    ans = (
        f"**{metric_lbl} {direction} by {_fmt_v(abs(delta))} ({pct_str})** from **{m1}** ({_fmt_v(p1)}) to **{m2}** ({_fmt_v(p2)}).\n\n"
        f"| Period | {metric_lbl} | Records |\n"
        f"| --- | ---: | ---: |\n"
        f"| {m1} | {_fmt_v(p1)} | {n1:,} |\n"
        f"| {m2} | {_fmt_v(p2)} | {n2:,} |\n"
        f"| **Change ({m2} − {m1})** | **{'+' if delta > 0 else ''}{_fmt_v(delta)} ({pct_str})** | {n2 - n1:+,} |\n\n"
        f"*Period: {m1} vs {m2} | Unit: {unit_lbl} | Source: {source_names or target['table']}*"
    )
    return {
        "answer": ans,
        "values": {
            "status": "ok",
            "engine": "dynamic_sql_comparison",
            "sql": sql,
            "row_count": 2,
            "period": f"{m1} vs {m2}",
            "p1": p1,
            "p2": p2,
            "change_amount": delta,
            "pct_change": pct,
            "units": unit_lbl,
        },
        "sources": citations,
    }


def try_single_period_total_sql(
    question: str,
    db_paths: Dict[str, Path],
    schema_meta: Dict[str, Any],
    execute_fn: Callable[[Dict[str, Path], str, int], Tuple[List[str], List[Tuple[Any, ...]]]],
    citations_fn: Callable[[str, Optional[str]], List[Dict[str, Any]]],
) -> Optional[Dict[str, Any]]:
    """Solve single-month scalar totals (e.g. 'tell me sale of september', 'september ki sale btao', 'expenses in august 2026').

    Works dynamically across any connected SQL database or tabular file without hardcoded column names.
    """
    ql = str(question or "").casefold().strip()
    if not ql:
        return None
    # Reject grouped, ranked, comparison, entity-filtered, multi-metric, or row-listing questions
    if re.search(
        r"\b(by\s+|per\s+|each\s+|every\s+|break\s*down|breakdown|top\s+\d+|bottom\s+\d+|"
        r"which\s+|who\s+|compare|versus|vs\.?|between|daily|weekly|monthly|trend|growth|change|"
        r"list\b|show\s+all|individual|transactions|invoices|records|details|"
        r"product|products|medicine|medicines|drug|drugs|item|items|branch|store|warehouse|"
        r"category|categories|doctor|customer|patient|supplier|vendor|payment|cash|card|"
        r"profit|margin|discount|tax|average|avg|percentage|percent|forecast|predict|units?|quantity|qty)\b",
        ql,
    ):
        return None

    is_expense = bool(re.search(r"\b(expenses?|kharch[ae]y?|spending)\b", ql))
    is_purchase = bool(re.search(r"\b(purchases?|procurement|khareed\w*)\b", ql)) and not is_expense
    is_sales = bool(re.search(r"\b(sales?|revenue|turnover|bikri|farokht|frokt|frokht)\b", ql)) and not is_expense and not is_purchase
    if not (is_sales or is_purchase or is_expense):
        return None

    # Extract explicit YYYY-MM, bare month name, or relative month phrase (must be exactly 1 period)
    explicit_months = _extract_months_from_question(question)
    if len(explicit_months) > 1:
        return None

    target_year: Optional[int] = None
    target_month: Optional[int] = None
    month_label = ""
    relative_mode: Optional[str] = None  # "last_month" | "this_month" | "latest_month"
    if len(explicit_months) == 1:
        yr_s, mo_s = explicit_months[0].split("-", 1)
        target_year, target_month = int(yr_s), int(mo_s)
        month_label = explicit_months[0]
    else:
        month_pat = "|".join(sorted(_MONTH_MAP.keys(), key=len, reverse=True))
        found_mo = []
        for m in re.finditer(rf"\b({month_pat})\b", ql, re.IGNORECASE):
            mo_num = _MONTH_MAP[m.group(1).lower()]
            if mo_num not in found_mo:
                found_mo.append(mo_num)
        if len(found_mo) == 1:
            target_month = found_mo[0]
            month_names = [
                "", "January", "February", "March", "April", "May", "June",
                "July", "August", "September", "October", "November", "December",
            ]
            month_label = month_names[target_month]
        elif len(found_mo) == 0:
            if re.search(r"\b(last\s+month|previous\s+month|past\s+month|pichl[ae]y?\s+mahin[ae]y?|guzishta\s+mahin[ae]y?)\b", ql):
                relative_mode = "last_month"
            elif re.search(r"\b(this\s+month|current\s+month|is\s+mahin[ae]y?|iss\s+mahin[ae]y?|mojooda\s+mahin[ae]y?)\b", ql):
                relative_mode = "this_month"
            elif re.search(r"\b(latest\s+month|most\s+recent\s+month|akhri\s+mahin[ae]y?)\b", ql):
                relative_mode = "latest_month"
            else:
                return None
        else:
            return None

    tables = schema_meta.get("tables") or []
    target = None
    if is_expense:
        target = next((t for t in tables if t.get("role") == "expenses" and t.get("date_col") and t.get("amount_col")), None)
    elif is_purchase:
        target = next((t for t in tables if t.get("role") == "purchase_headers" and t.get("date_col") and t.get("amount_col")), None)
        if target is None:
            target = next((t for t in tables if t.get("role") == "purchase_lines" and t.get("date_col") and (t.get("line_amount_col") or t.get("amount_col"))), None)
    else:
        target = next((t for t in tables if t.get("role") == "sales_headers" and t.get("date_col") and t.get("amount_col")), None)
        if target is None:
            target = next((t for t in tables if t.get("role") == "sales_lines" and t.get("date_col") and (t.get("line_amount_col") or t.get("amount_col"))), None)

    if target is None:
        return None

    date_col = target["date_col"]
    amt_col = target["amount_col"] or target["line_amount_col"]
    if not date_col or not amt_col:
        return None

    where_clauses: List[str] = []
    if target.get("cancel_col"):
        where_clauses.append(f'COALESCE("{target["cancel_col"]}", 0) = 0')
    cols_lower = {str(c).casefold(): str(c) for c in (target.get("cols") or [])}
    if "txn_type" in cols_lower:
        tt_col = cols_lower["txn_type"]
        if is_sales:
            where_clauses.append(f"LOWER(TRIM(\"{tt_col}\")) = 'sale'")
        elif is_purchase:
            where_clauses.append(f"LOWER(TRIM(\"{tt_col}\")) = 'purchase'")
        elif is_expense:
            where_clauses.append(f"LOWER(TRIM(\"{tt_col}\")) = 'expense'")

    relative_note = ""
    if relative_mode is not None:
        from datetime import date, timedelta
        today = date.today()
        this_ym = today.strftime("%Y-%m")
        last_ym = (today.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
        dmax_full = str(target.get("date_max") or "")
        dmax_ym = dmax_full[:7] if len(dmax_full) >= 7 else ""
        dmin_full = str(target.get("date_min") or "")

        if relative_mode == "latest_month":
            ym = dmax_ym or this_ym
        elif relative_mode == "last_month":
            if dmax_ym and dmax_ym < last_ym:
                ym = dmax_ym
                relative_note = (
                    f"\n\n*Note: No records exist for calendar last month ({last_ym}); "
                    f"selected data covers {dmin_full} to {dmax_full}, so showing the latest recorded month ({ym}).*"
                )
            else:
                ym = last_ym
        else:  # this_month
            if dmax_ym and dmax_ym < this_ym:
                ym = dmax_ym
                relative_note = (
                    f"\n\n*Note: No records exist for {this_ym}; "
                    f"selected data covers {dmin_full} to {dmax_full}, so showing the latest recorded month ({ym}).*"
                )
            else:
                ym = this_ym
        where_clauses.append(f"strftime('%Y-%m', \"{date_col}\") = '{ym}'")
        period_str = ym
    elif target_year is not None:
        ym = f"{target_year:04d}-{target_month:02d}"
        where_clauses.append(f"strftime('%Y-%m', \"{date_col}\") = '{ym}'")
        period_str = ym
    else:
        mo_str = f"{target_month:02d}"
        where_clauses.append(f"strftime('%m', \"{date_col}\") = '{mo_str}'")
        # Check if data spans a single year for clean period labeling
        dmin = str(target.get("date_min") or "")[:4]
        dmax = str(target.get("date_max") or "")[:4]
        if dmin.isdigit() and dmin == dmax:
            period_str = f"{dmin}-{mo_str}"
        else:
            period_str = month_label

    where_sql = " AND ".join(where_clauses)
    metric_label = "Total Expenses" if is_expense else ("Total Purchases" if is_purchase else "Total Sales")
    sql = (
        f'SELECT ROUND(SUM(COALESCE("{amt_col}", 0)), 2) AS "{metric_label}", '
        f'COUNT(*) AS "Records", '
        f'MIN(DATE("{date_col}")) AS "PeriodStart", '
        f'MAX(DATE("{date_col}")) AS "PeriodEnd" '
        f'FROM {target["fq"]} WHERE {where_sql}'
    )
    cols, rows = execute_fn(db_paths, sql, 5)
    if not rows:
        return None
    total_val = rows[0][0]
    rec_cnt = int(rows[0][1] or 0)
    p_start = rows[0][2]
    p_end = rows[0][3]

    citations = citations_fn(sql, period_str)
    source_names = ", ".join(dict.fromkeys(
        c.get("table_name") or c.get("source_file") or c.get("label")
        for c in citations
        if c.get("table_name") or c.get("source_file") or c.get("label")
    ))

    if rec_cnt == 0 or total_val is None:
        cov = ""
        if target.get("date_min") and target.get("date_max"):
            cov = f" (available data covers **{target['date_min']} to {target['date_max']}**)"
        ans = f"No recorded {metric_label.lower().replace('total ', '')} were found for **{period_str}**{cov}."
        return {
            "answer": ans,
            "values": {
                "status": "ok",
                "engine": "dynamic_sql_period",
                "sql": sql,
                "row_count": 0,
                "period": period_str,
                "total": 0.0,
            },
            "sources": citations,
        }

    total_f = float(total_val)
    period_disp = f"{p_start} to {p_end}" if (p_start and p_end) else period_str
    ans = (
        f"**{metric_label} ({period_str})**: **{total_f:,.2f}** across **{rec_cnt:,}** recorded "
        f"{'invoice(s)' if is_sales else 'record(s)'}.\n\n"
        f"| Metric | Value |\n| --- | ---: |\n"
        f"| {metric_label} | {total_f:,.2f} |\n"
        f"| Records | {rec_cnt:,} |\n\n"
        f"*Period: {period_disp} | Source: {source_names or target['table']}*"
        f"{relative_note}"
    )
    return {
        "answer": ans,
        "values": {
            "status": "ok",
            "engine": "dynamic_sql_period",
            "sql": sql,
            "row_count": 1,
            "period": period_str,
            "total": total_f,
            "record_count": rec_cnt,
        },
        "sources": citations,
    }


def try_entity_ranking_sql(
    question: str,
    db_paths: Dict[str, Path],
    schema_meta: Dict[str, Any],
    execute_fn: Callable[[Dict[str, Path], str, int], Tuple[List[str], List[Tuple[Any, ...]]]],
    citations_fn: Callable[[str, Optional[str]], List[Dict[str, Any]]],
) -> Optional[Dict[str, Any]]:
    """Solve common entity ranking queries deterministically from inspected schema metadata.

    Handles:
    1. Customers with highest khata / unpaid / receivable balance.
    2. Invoices / bills with highest discounts and/or unpaid balances.
    Works across any SQL database or tabular file without hardcoded table/column names.
    """
    ql = str(question or "").casefold().strip()
    if not ql or _extract_months_from_question(question):
        return None
    if re.search(r"\b(compare|versus|vs\.?|percentage|percent|average|avg|forecast|predict|by\s+month|monthly|daily)\b", ql):
        return None

    limit_m = re.search(r"\b(?:top|bottom|first|highest)\s+(\d+)\b", ql)
    top_n = max(1, min(int(limit_m.group(1)), 25)) if limit_m else 10
    tables = schema_meta.get("tables") or []

    # 1. Customers with highest khata / unpaid / outstanding balance
    if (
        re.search(r"\b(customers?|patients?|clients?)\b", ql)
        and re.search(r"\b(khata|unpaid|balance|outstanding|receivable|due|credit|owe)\b", ql)
        and re.search(r"\b(which|top|highest|most|largest|biggest|list|show)\b", ql)
    ):
        cust_tbl = next((t for t in tables if t.get("role") == "customers" and t.get("balance_col")), None)
        if cust_tbl is None:
            cust_tbl = next(
                (
                    t for t in tables
                    if t.get("role") == "customers"
                    and _pick_col(t.get("cols") or [], ("khatabalance", "khata_balance", "balance", "balanceamount", "balance_amount", "receivable", "outstanding_balance", "due"))
                ),
                None,
            )
        if cust_tbl is not None:
            cols = cust_tbl.get("cols") or []
            name_col = _pick_col(cols, ("name", "customername", "customer_name", "patientname", "patient_name", "fullname", "full_name", "clientname", "title"))
            bal_col = cust_tbl.get("balance_col") or _pick_col(cols, ("khatabalance", "khata_balance", "balance", "balanceamount", "balance_amount", "receivable", "outstanding_balance", "due"))
            if name_col and bal_col:
                sql = (
                    f'SELECT "{name_col}" AS "Customer", ROUND(CAST("{bal_col}" AS REAL), 2) AS "Balance" '
                    f'FROM {cust_tbl["fq"]} '
                    f'WHERE COALESCE(CAST("{bal_col}" AS REAL), 0) > 0 '
                    f'ORDER BY CAST("{bal_col}" AS REAL) DESC LIMIT {top_n}'
                )
                tot_sql = (
                    f'SELECT COUNT(*), ROUND(SUM(COALESCE(CAST("{bal_col}" AS REAL), 0)), 2) '
                    f'FROM {cust_tbl["fq"]} WHERE COALESCE(CAST("{bal_col}" AS REAL), 0) > 0'
                )
                c_cols, c_rows = execute_fn(db_paths, sql, top_n)
                _, t_rows = execute_fn(db_paths, tot_sql, 1)
                if c_rows:
                    cnt_pos = int(t_rows[0][0] or 0) if t_rows else len(c_rows)
                    tot_bal = float(t_rows[0][1] or 0.0) if t_rows else sum(float(r[1] or 0) for r in c_rows)
                    citations = citations_fn(sql, None)
                    src_lbl = ", ".join(dict.fromkeys(c.get("table_name") or c.get("source_file") or "" for c in citations if c.get("table_name") or c.get("source_file")))
                    table_lines = [
                        "| Rank | Customer | Unpaid / Khata Balance |",
                        "| ---: | --- | ---: |",
                    ]
                    for idx, (cname, cbal) in enumerate(c_rows, 1):
                        table_lines.append(f"| {idx} | {cname} | {float(cbal):,.2f} |")
                    ans = (
                        f"Top **{len(c_rows)}** customers by unpaid / khata balance "
                        f"(total **{tot_bal:,.2f}** across **{cnt_pos:,}** customers with positive balance):\n\n"
                        + "\n".join(table_lines)
                        + (f"\n\n*Source: {src_lbl or cust_tbl['table']}*" if (src_lbl or cust_tbl.get("table")) else "")
                    )
                    return {
                        "answer": ans,
                        "values": {
                            "status": "ok",
                            "engine": "dynamic_sql_ranking",
                            "sql": sql,
                            "row_count": len(c_rows),
                            "total_balance": tot_bal,
                            "customers_with_balance": cnt_pos,
                        },
                        "sources": citations,
                    }

        # Fallback: aggregate unpaid balance per customer/patient from sales_headers
        hdr_tbl = next((t for t in tables if t.get("role") == "sales_headers" and t.get("balance_col")), None)
        if hdr_tbl is not None:
            cols = hdr_tbl.get("cols") or []
            name_col = _pick_col(cols, ("patientname", "patient_name", "customername", "customer_name", "customer", "clientname", "client"))
            bal_col = hdr_tbl["balance_col"]
            if name_col and bal_col:
                cancel_where = f'COALESCE("{hdr_tbl["cancel_col"]}", 0) = 0 AND ' if hdr_tbl.get("cancel_col") else ""
                sql = (
                    f'SELECT "{name_col}" AS "Customer", ROUND(SUM(COALESCE(CAST("{bal_col}" AS REAL), 0)), 2) AS "UnpaidBalance", COUNT(*) AS "Invoices" '
                    f'FROM {hdr_tbl["fq"]} '
                    f'WHERE {cancel_where}"{name_col}" IS NOT NULL AND TRIM("{name_col}") != \'\' '
                    f'GROUP BY "{name_col}" HAVING SUM(COALESCE(CAST("{bal_col}" AS REAL), 0)) > 0 '
                    f'ORDER BY "UnpaidBalance" DESC LIMIT {top_n}'
                )
                c_cols, c_rows = execute_fn(db_paths, sql, top_n)
                if c_rows:
                    citations = citations_fn(sql, None)
                    ans = format_verified_sql_answer(question, c_cols, c_rows, sql, schema_meta, citations)
                    return {
                        "answer": ans,
                        "values": {"status": "ok", "engine": "dynamic_sql_ranking", "sql": sql, "row_count": len(c_rows)},
                        "sources": citations,
                    }

    # 2. Invoices / bills with high discounts and/or unpaid balances
    if (
        re.search(r"\b(invoices?|bills?|receipts?|orders?)\b", ql)
        and re.search(r"\b(discounts?|unpaid|balances?|outstanding|due)\b", ql)
        and re.search(r"\b(which|top|highest|unusual\w*|largest|most|show|list)\b", ql)
    ):
        hdr_tbl = next(
            (t for t in tables if t.get("role") == "sales_headers" and (t.get("discount_col") or t.get("balance_col"))),
            None,
        )
        if hdr_tbl is not None:
            cols = hdr_tbl.get("cols") or []
            bill_col = hdr_tbl.get("bill_col") or _pick_col(cols, ("billno", "bill_no", "invoiceno", "invoice_no", "invoice_id", "id"))
            date_col = hdr_tbl.get("date_col")
            amt_col = hdr_tbl.get("amount_col")
            disc_col = hdr_tbl.get("discount_col")
            bal_col = hdr_tbl.get("balance_col")
            wants_disc = bool(re.search(r"\bdiscounts?\b", ql)) and bool(disc_col)
            wants_bal = bool(re.search(r"\b(unpaid|balances?|outstanding|due)\b", ql)) and bool(bal_col)
            if bill_col and (wants_disc or wants_bal):
                sel_parts = [f'"{bill_col}" AS "Invoice"']
                if date_col:
                    sel_parts.append(f'DATE("{date_col}") AS "Date"')
                if amt_col:
                    sel_parts.append(f'ROUND(COALESCE(CAST("{amt_col}" AS REAL), 0), 2) AS "NetTotal"')
                if wants_disc:
                    sel_parts.append(f'ROUND(COALESCE(CAST("{disc_col}" AS REAL), 0), 2) AS "Discount"')
                if wants_bal:
                    sel_parts.append(f'ROUND(COALESCE(CAST("{bal_col}" AS REAL), 0), 2) AS "UnpaidBalance"')
                conds = []
                if hdr_tbl.get("cancel_col"):
                    conds.append(f'COALESCE("{hdr_tbl["cancel_col"]}", 0) = 0')
                or_terms = []
                order_terms = []
                if wants_disc:
                    or_terms.append(f'COALESCE(CAST("{disc_col}" AS REAL), 0) > 0')
                    order_terms.append(f'COALESCE(CAST("{disc_col}" AS REAL), 0)')
                if wants_bal:
                    or_terms.append(f'COALESCE(CAST("{bal_col}" AS REAL), 0) > 0')
                    order_terms.append(f'COALESCE(CAST("{bal_col}" AS REAL), 0)')
                conds.append("(" + " OR ".join(or_terms) + ")")
                order_expr = " + ".join(order_terms)
                sql = (
                    f'SELECT {", ".join(sel_parts)} '
                    f'FROM {hdr_tbl["fq"]} '
                    f'WHERE {" AND ".join(conds)} '
                    f'ORDER BY ({order_expr}) DESC LIMIT {top_n}'
                )
                c_cols, c_rows = execute_fn(db_paths, sql, top_n)
                if c_rows:
                    citations = citations_fn(sql, None)
                    ans = format_verified_sql_answer(question, c_cols, c_rows, sql, schema_meta, citations)
                    return {
                        "answer": ans,
                        "values": {"status": "ok", "engine": "dynamic_sql_ranking", "sql": sql, "row_count": len(c_rows)},
                        "sources": citations,
                    }

    return None


def try_multipart_summary_sql(
    question: str,
    db_paths: Dict[str, Path],
    schema_meta: Dict[str, Any],
    execute_fn: Callable[[Dict[str, Path], str, int], Tuple[List[str], List[Tuple[Any, ...]]]],
    citations_fn: Callable[[str, Optional[str]], List[Dict[str, Any]]],
) -> Optional[Dict[str, Any]]:
    """Solve multi-part scalar summary questions (e.g. distinct bills + total billed + paid + balance)."""
    ql = str(question or "").casefold()
    # Must not be a grouped, ranked, comparison, or single-record lookup
    if re.search(r"\b(by\s+|per\s+|each\s+|top\s+\d+|bottom\s+\d+|compare|versus|vs\.?|which\s+|who\s+|list\s+|bill\s+\d+|invoice\s+\d+|sale[-_]?\d+)\b", ql):
        return None
    if _extract_months_from_question(question):
        return None

    wants_bills = bool(re.search(r"\b(how\s+many|distinct|number\s+of|count\s+of)\b.{0,30}\b(bills?|invoices?|transactions?|orders?)\b", ql))
    wants_total = bool(re.search(r"\b(total\s+(?:net\s+)?(?:sales|revenue|billed|bill|invoice)|billed\s+amount|net\s+sales\s+revenue)\b", ql))
    wants_balance = bool(re.search(r"\b(outstanding\s+balance|unpaid\s+balance|total\s+balance|remaining\s+balance|balance\s+amount)\b", ql))
    wants_paid = bool(re.search(r"\b(total\s+paid|paid\s+amount|amount\s+collected)\b", ql))
    wants_discount = bool(re.search(r"\b(total\s+discount|discount\s+amount)\b", ql))

    requested_count = sum([wants_bills, wants_total, wants_balance, wants_paid, wants_discount])
    if requested_count < 2:
        return None

    tables = schema_meta.get("tables") or []
    target = next((t for t in tables if t["role"] == "sales_headers"), None)
    if target is None:
        target = next((t for t in tables if t["amount_col"] and t["bill_col"]), None)
    if target is None:
        return None

    cancel_where = f'COALESCE("{target["cancel_col"]}", 0) = 0' if target["cancel_col"] else "1=1"
    bill_col = target["bill_col"]
    amt_col = target["amount_col"]
    bal_col = target["balance_col"]
    paid_col = target["paid_col"]
    disc_col = target["discount_col"]

    # Prefer Total_Amount over line Amount when table is line-item grain and user asks for billed/invoice total
    if target["is_line_grain"]:
        cmap = {c.lower(): c for c in target["cols"]}
        if "total_amount" in cmap:
            amt_col = cmap["total_amount"]

    select_parts: List[Tuple[str, str, str]] = []  # (label, sql_expr, kind)
    if target["is_line_grain"] and bill_col:
        # Deduplicate repeated bill-level columns per Bill_No using MAX()
        cte_cols = [f'"{bill_col}" AS bid']
        if wants_total and amt_col:
            cte_cols.append(f'MAX(COALESCE("{amt_col}", 0)) AS bill_total')
            select_parts.append(("Total Billed Amount", "ROUND(SUM(bill_total), 2)", "money"))
        if wants_paid and paid_col:
            cte_cols.append(f'MAX(COALESCE("{paid_col}", 0)) AS bill_paid')
            select_parts.append(("Total Paid Amount", "ROUND(SUM(bill_paid), 2)", "money"))
        if wants_balance and bal_col:
            cte_cols.append(f'MAX(COALESCE("{bal_col}", 0)) AS bill_balance')
            select_parts.append(("Total Outstanding Balance", "ROUND(SUM(bill_balance), 2)", "money"))
        if wants_discount and disc_col:
            cte_cols.append(f'SUM(COALESCE("{disc_col}", 0)) AS bill_discount')
            select_parts.append(("Total Discount", "ROUND(SUM(bill_discount), 2)", "money"))
        if wants_bills:
            select_parts.insert(0, ("Distinct Bills", "COUNT(*)", "count"))
        if len(select_parts) < 2:
            return None
        sql = (
            f'WITH bills AS (\n'
            f'    SELECT {", ".join(cte_cols)}\n'
            f'    FROM {target["fq"]}\n'
            f'    WHERE {cancel_where}\n'
            f'    GROUP BY "{bill_col}"\n'
            f')\n'
            f'SELECT {", ".join(f"{expr} AS \"{lbl}\"" for lbl, expr, _ in select_parts)}\n'
            f'FROM bills'
        )
    else:
        if wants_bills:
            cnt_expr = f'COUNT(DISTINCT "{bill_col}")' if bill_col else "COUNT(*)"
            select_parts.append(("Non-Cancelled Bills" if target["cancel_col"] else "Distinct Bills", cnt_expr, "count"))
        if wants_total and amt_col:
            select_parts.append(("Total Net Sales Revenue", f'ROUND(SUM(COALESCE("{amt_col}", 0)), 2)', "money"))
        if wants_paid and paid_col:
            select_parts.append(("Total Paid Amount", f'ROUND(SUM(COALESCE("{paid_col}", 0)), 2)', "money"))
        if wants_balance and bal_col:
            select_parts.append(("Total Outstanding Balance", f'ROUND(SUM(COALESCE("{bal_col}", 0)), 2)', "money"))
        if wants_discount and disc_col:
            select_parts.append(("Total Discount", f'ROUND(SUM(COALESCE("{disc_col}", 0)), 2)', "money"))
        if len(select_parts) < 2:
            return None
        sql = (
            f'SELECT {", ".join(f"{expr} AS \"{lbl}\"" for lbl, expr, _ in select_parts)}\n'
            f'FROM {target["fq"]}\n'
            f'WHERE {cancel_where}'
        )

    cols, rows = execute_fn(db_paths, sql, 5)
    if not rows:
        return None
    row = rows[0]
    period_str = f"{target['date_min']} to {target['date_max']}" if target.get("date_min") and target.get("date_max") else None
    citations = citations_fn(sql, period_str)
    source_names = ", ".join(dict.fromkeys(c.get("table_name") or c.get("source_file") or c.get("label") for c in citations if c.get("table_name") or c.get("source_file") or c.get("label")))

    headline_parts = []
    table_rows = []
    for (lbl, _, kind), val in zip(select_parts, row):
        if val is None:
            fmt = "—"
        elif kind == "money":
            fmt = f"PKR {float(val):,.2f}"
        else:
            fmt = f"{int(round(float(val))):,}"
        headline_parts.append(f"**{lbl}**: {fmt}")
        table_rows.append(f"| {lbl} | {fmt} |")

    grain_note = f" (deduplicated per `{bill_col}`)" if target["is_line_grain"] else ""
    cancel_note = f" (excluding cancelled records via `{target['cancel_col']} = 0`)" if target["cancel_col"] else ""
    footer_bits = []
    if period_str:
        footer_bits.append(f"Period: {period_str}")
    footer_bits.append(f"Source: {source_names or target['table']}{grain_note}{cancel_note}")

    ans = (
        " · ".join(headline_parts)
        + "\n\n| Metric | Value |\n| --- | ---: |\n"
        + "\n".join(table_rows)
        + f"\n\n*{' | '.join(footer_bits)}*"
    )
    return {
        "answer": ans,
        "values": {
            "status": "ok",
            "engine": "dynamic_sql_multipart",
            "sql": sql,
            "row_count": 1,
            "period": period_str,
            "metrics": {lbl: val for (lbl, _, _), val in zip(select_parts, row)},
        },
        "sources": citations,
    }


def format_verified_sql_answer(
    question: str,
    cols: List[str],
    rows: List[Tuple[Any, ...]],
    sql: str,
    schema_meta: Dict[str, Any],
    citations: List[Dict[str, Any]],
) -> str:
    """Format a verified SQLite result with a clear lead-in, exact numbers/IDs, period, units, and source references."""
    def _fmt(val: Any, col_name: str = "") -> str:
        if val is None:
            return "—"
        cl = col_name.lower()
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            # Never comma-format IDs / Bill numbers / Codes / Years
            if re.search(r"(?:^id$|_id$|code$|billno|bill_no|invoiceno|invoice_no|year$)", cl):
                return str(int(val)) if isinstance(val, int) or float(val).is_integer() else str(val)
            if any(k in cl for k in ("pct", "percent", "margin", "rate", "share")):
                return f"{float(val):,.2f}%"
            if isinstance(val, int) or (isinstance(val, float) and val.is_integer()):
                return f"{int(val):,}"
            return f"{float(val):,.2f}"
        return str(val)

    # Infer period hint from SQL or queried tables
    period_bits: List[str] = []
    ym_matches = sorted(set(re.findall(r"'(20\d{2}-\d{2})'", sql)))
    date_matches = sorted(set(re.findall(r"'(20\d{2}-\d{2}-\d{2})'", sql)))
    if ym_matches:
        period_bits.append(", ".join(ym_matches))
    elif date_matches:
        period_bits.append(f"{date_matches[0]} to {date_matches[-1]}" if len(date_matches) > 1 else date_matches[0])
    else:
        for t in schema_meta.get("tables") or []:
            if t["table"].lower() in sql.lower() and t.get("date_min") and t.get("date_max"):
                period_bits.append(f"{t['date_min']} to {t['date_max']}")
                break

    source_names = ", ".join(
        dict.fromkeys(
            (c.get("table_name") or c.get("source_file") or c.get("label") or "").strip()
            for c in citations
            if (c.get("table_name") or c.get("source_file") or c.get("label"))
        )
    )
    footer_parts = []
    if period_bits:
        footer_parts.append(f"Period: {period_bits[0]}")
    if source_names:
        footer_parts.append(f"Source: {source_names}")
    footer = f"\n\n*{' | '.join(footer_parts)}*" if footer_parts else ""

    if not rows:
        return f"No matching records were found in the selected data for this query.{footer}"

    if len(rows) == 1 and len(cols) == 1:
        label = cols[0].replace("_", " ").strip()
        val_str = _fmt(rows[0][0], cols[0])
        return f"**{label}**: {val_str}{footer}"

    # Build lead-in headline for single-row or ordered/grouped results
    lead = ""
    if len(rows) == 1:
        pairs = [f"**{c.replace('_', ' ')}**: {_fmt(v, c)}" for c, v in zip(cols, rows[0])]
        lead = " · ".join(pairs[:6]) + "\n\n"
    else:
        has_order_by = bool(re.search(r"\bORDER\s+BY\b", sql or "", re.IGNORECASE))
        if has_order_by:
            top_pairs = [f"{c.replace('_', ' ')}: **{_fmt(v, c)}**" for c, v in zip(cols[:3], rows[0])]
            lead = f"Found **{len(rows)}** matching row(s). Top result — " + ", ".join(top_pairs) + ".\n\n"
        else:
            lead = f"Found **{len(rows)}** matching row(s).\n\n"

    header = "| " + " | ".join(cols) + " |"
    sep = "| " + " | ".join(["---"] * len(cols)) + " |"
    body = ["| " + " | ".join(_fmt(v, c) for c, v in zip(cols, row)) + " |" for row in rows[:50]]
    suffix = f"\n\n*(Showing {min(len(rows), 50)} of {len(rows)} rows)*" if len(rows) > 50 else ""
    return lead + "\n".join([header, sep, *body]) + suffix + footer
