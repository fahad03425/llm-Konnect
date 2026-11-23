"""
Module 6.7 (Statistical Anomaly Detection) — detectors.py

Pure deterministic code-driven statistical anomaly detectors:
- Duplicate invoices & conflicting invoice-header detection (grain-aware)
- Transaction spikes (via Z-score & IQR analysis, order-grain aware in e-commerce)
- Abnormal refund patterns & refund/return surges (distinguishing return indicators from amounts)
- Unusual discounts
- Negative or zero pricing
- Pharmacy inventory shrinkage / stock movement mismatch
- E-commerce margin erosion, review rating drops, and oversold/negative stock

Contract:
"Anomalies are detected entirely by code; the LLM's only role is to write
a plain-language explanation of an already-flagged item."
"""

from __future__ import annotations

from functools import lru_cache
import hashlib
import os
from typing import Any, Dict, List, Optional, Sequence, Tuple
import numpy as np
import pandas as pd

from app.core.config import get_default_domain
from app.anomaly.models import (
    AnomalyCheckCoverage,
    AnomalyRecord,
    AnomalyRecordReference,
    AnomalyScanResult,
    AnomalyType,
    Severity,
)

# ---------------------------------------------------------------------------
# Tolerance constants for inventory shrinkage / stock movement mismatch
# ---------------------------------------------------------------------------
SHRINKAGE_TOLERANCE_PCT: float = 0.05
SHRINKAGE_TOLERANCE_ABS: float = 0.01

_SEVERITY_ORDER = {Severity.HIGH: 0, Severity.MEDIUM: 1, Severity.LOW: 2}
_NULL_TOKENS = {"", "nan", "none", "null", "na", "nat", "<na>"}


def _safe_float(val: Any) -> Optional[float]:
    try:
        if pd.isna(val):
            return None
        f = float(val)
        return f if np.isfinite(f) else None
    except (ValueError, TypeError):
        return None


def _clean_str(val: Any) -> str:
    if val is None:
        return ""
    try:
        if pd.isna(val):
            return ""
    except (TypeError, ValueError):
        pass
    s = str(val).strip()
    return "" if s.lower() in _NULL_TOKENS else s


@lru_cache(maxsize=16384)
def _normalize_clean_str(s: str, is_date: bool = False) -> Optional[str]:
    if is_date:
        dt = pd.to_datetime(s, errors="coerce")
        if pd.notna(dt):
            if dt.hour == 0 and dt.minute == 0 and dt.second == 0:
                return dt.strftime("%Y-%m-%d")
            return dt.strftime("%Y-%m-%d %H:%M:%S")
    num = _safe_float(s)
    if num is not None and (is_date is False):
        return f"{num:.4f}"
    return s.casefold()


def _normalize_scalar(val: Any, is_date: bool = False) -> Optional[str]:
    s = _clean_str(val)
    if not s:
        return None
    return _normalize_clean_str(s, is_date=is_date)


def _get_row_ref(row: Any, idx: Any) -> int:
    if hasattr(row, "get") and "source_row" in row and pd.notna(row.get("source_row")):
        try:
            return int(float(row.get("source_row")))
        except (ValueError, TypeError):
            pass
    try:
        return int(idx) + 1
    except (ValueError, TypeError):
        return 1


def _infer_unit(df: pd.DataFrame, domain: Optional[str] = None) -> str:
    attrs = getattr(df, "attrs", {}) or {}
    curr = _clean_str(attrs.get("source_currency") or attrs.get("store_currency"))
    if curr and curr.upper() != "MIXED":
        return curr.upper()
    if "currency" in df.columns and df["currency"].notna().any():
        vals = {_clean_str(v).upper() for v in df["currency"].dropna().tolist() if _clean_str(v)}
        if len(vals) == 1:
            return next(iter(vals))
    if str(domain or "").strip().lower() == "ecommerce":
        return "USD"
    return "PKR"


def _row_store_id(row: Any, df_attrs: Optional[Dict[str, Any]] = None) -> str:
    attrs = df_attrs or {}
    if hasattr(row, "get"):
        for k in ("store_id", "_extra.store_id", "shop", "_extra.shop"):
            sid = _clean_str(row.get(k))
            if sid:
                return sid
    s_dom = _clean_str(attrs.get("store_domain"))
    if s_dom:
        return s_dom
    sf = _clean_str(row.get("source_file") if hasattr(row, "get") else "")
    if sf.startswith("shopify://"):
        parts = sf[len("shopify://"):].split("/")
        if parts and parts[0]:
            return parts[0]
    return ""


def _make_finding_id(prefix: str, domain: str, anomaly_type: Any, key_parts: Sequence[Any]) -> str:
    t_str = anomaly_type.value if hasattr(anomaly_type, "value") else str(anomaly_type)
    raw = "|".join([str(domain or "").strip().lower(), t_str, *[_clean_str(k) or str(k) for k in key_parts]])
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
    return f"{prefix}_{digest}"


def _build_record_ref(
    row: Any,
    idx: Any,
    df_attrs: Optional[Dict[str, Any]] = None,
    observed_value: Optional[float] = None,
    unit: Optional[str] = None,
    fallback_col: Optional[str] = None,
) -> AnomalyRecordReference:
    attrs = df_attrs or {}
    source_file = _clean_str(row.get("source_file") if hasattr(row, "get") else "") or _clean_str(attrs.get("source_path"))
    sheet_name = _clean_str(
        row.get("sheet_name") or row.get("_extra.sheet_name") or attrs.get("selected_sheet")
        if hasattr(row, "get") else ""
    ) or None
    source_row = _get_row_ref(row, idx)
    table_name = _clean_str(row.get("table_name") if hasattr(row, "get") else "") or None
    record_key = _clean_str(
        row.get("row_id") or row.get("record_key") or row.get("_extra.ID") or row.get("_extra.id") or row.get("transaction_id")
        if hasattr(row, "get") else ""
    ) or None
    store_id = _row_store_id(row, attrs) or None
    order_id = _clean_str(row.get("order_id") or row.get("platform_order_id") or row.get("display_number") if hasattr(row, "get") else "") or None
    invoice_id = _clean_str(row.get("invoice_id") if hasattr(row, "get") else "") or None
    product_id = _clean_str(
        row.get("product_sku") or row.get("product_name") or row.get("product_id") or row.get("description")
        if hasattr(row, "get") else ""
    ) or None
    review_id = _clean_str(row.get("review_id") if hasattr(row, "get") else "") or None
    date_val = _normalize_scalar(row.get("date") or row.get("order_date") if hasattr(row, "get") else "", is_date=True)

    is_shopify = (
        source_file.startswith("shopify://")
        or bool(store_id)
        or bool(_clean_str(row.get("shopify_line_item_id") or row.get("platform_order_id") or row.get("review_id") if hasattr(row, "get") else ""))
    )
    is_db = (
        bool(table_name)
        or source_file.startswith(("sql://", "db://"))
        or _clean_str(row.get("source_type") if hasattr(row, "get") else "").lower() == "database"
    )

    if is_shopify:
        source_type = "shopify"
    elif is_db:
        source_type = "database"
    else:
        source_type = "file"

    summary_parts: List[str] = []
    if source_type == "shopify":
        if store_id:
            summary_parts.append(f"Store: {store_id}")
        if order_id:
            summary_parts.append(f"Order: {order_id}")
        elif review_id:
            summary_parts.append(f"Review: {review_id}")
        if product_id:
            summary_parts.append(f"Item: {product_id}")
        if review_id and order_id:
            summary_parts.append(f"Review: {review_id}")
        if not summary_parts and source_row:
            summary_parts.append(f"Row #{source_row}")
    elif source_type == "database":
        if table_name:
            summary_parts.append(f"Table: {table_name}")
        elif source_file:
            summary_parts.append(source_file)
        if record_key:
            summary_parts.append(f"Key: {record_key}")
        elif invoice_id:
            summary_parts.append(f"Invoice: {invoice_id}")
        if source_row is not None:
            summary_parts.append(f"Row #{source_row}")
    else:
        fname = os.path.basename(source_file) if source_file else "Dataset"
        summary_parts.append(fname)
        if sheet_name:
            summary_parts.append(f"Sheet: {sheet_name}")
        if invoice_id:
            summary_parts.append(f"Invoice: {invoice_id}")
        elif order_id:
            summary_parts.append(f"Order: {order_id}")
        if source_row is not None:
            summary_parts.append(f"Row #{source_row}")

    fields: Dict[str, Any] = {}
    for k in (
        "invoice_id", "order_id", "line_id", "shopify_line_item_id", "product_id",
        "product_sku", "product_name", "customer_id", "cashier_name", "branch",
        "date", "quantity", "unit_price", "amount", "sale_amount", "discount",
        "refund_amount", "rating", "is_returned", "financial_status",
    ):
        if hasattr(row, "get") and k in row:
            v = row.get(k)
            if v is not None and _clean_str(v):
                if isinstance(v, (np.floating, float)):
                    fv = _safe_float(v)
                    if fv is not None:
                        fields[k] = round(fv, 4)
                elif isinstance(v, (np.integer, int)):
                    fields[k] = int(v)
                else:
                    fields[k] = str(v).strip()

    obs = observed_value
    if obs is None and fallback_col and hasattr(row, "get"):
        obs = _safe_float(row.get(fallback_col))

    rec_key_id = f"{source_type}|{source_file}|{sheet_name or ''}|{table_name or ''}|{record_key or ''}|{store_id or ''}|{order_id or invoice_id or ''}|{review_id or ''}|{source_row}"
    rec_id = f"ref_{hashlib.sha256(rec_key_id.encode('utf-8')).hexdigest()[:10]}"
    return AnomalyRecordReference(
        record_id=rec_id,
        source_type=source_type,
        source_file=os.path.basename(source_file) if source_type == "file" and source_file else source_file,
        sheet_name=sheet_name,
        source_row=source_row,
        table_name=table_name,
        record_key=record_key,
        store_id=store_id,
        order_id=order_id,
        invoice_id=invoice_id,
        product_id=product_id,
        review_id=review_id,
        date=date_val,
        observed_value=round(obs, 2) if obs is not None else None,
        unit=unit,
        summary=" · ".join(summary_parts),
        fields=fields,
    )


def _format_source_summary(refs: List[AnomalyRecordReference], first_row: Any = None) -> str:
    if refs:
        if len(refs) == 1:
            return refs[0].summary
        first = refs[0]
        if first.source_type == "shopify":
            base = f"Store: {first.store_id}" if first.store_id else "Shopify"
            if first.order_id:
                base += f" · Order: {first.order_id}"
            elif first.product_id:
                base += f" · {first.product_id}"
            return f"{base} ({len(refs)} records)"
        if first.source_type == "database":
            base = f"Table: {first.table_name or first.source_file or 'Database'}"
            rows = [str(r.source_row) for r in refs[:3] if r.source_row is not None]
            row_hint = f" · Rows {', '.join(rows)}" + ("..." if len(refs) > 3 else "") if rows else ""
            return f"{base}{row_hint} ({len(refs)} records)"
        fname = first.source_file or "Dataset"
        if first.sheet_name:
            fname += f" ({first.sheet_name})"
        rows = [f"#{r.source_row}" for r in refs[:3] if r.source_row is not None]
        row_hint = f" · Rows {', '.join(rows)}" + ("..." if len(refs) > 3 else "") if rows else ""
        return f"{fname}{row_hint}"
    return _clean_str(first_row.get("source_file") if hasattr(first_row, "get") else "") or "Dataset"


def _row_has_return_indicator(row: Any) -> Tuple[bool, Optional[str]]:
    if not hasattr(row, "get"):
        return False, None
    for bcol in ("is_returned", "returned"):
        for col in (bcol, f"_extra.{bcol}"):
            if col in row:
                raw = row.get(col)
                if isinstance(raw, (bool, np.bool_)) and bool(raw):
                    return True, bcol
                if _clean_str(raw).lower() in ("true", "1", "yes", "returned", "refunded"):
                    return True, bcol
    for scol in ("return_status", "financial_status", "payment_status"):
        for col in (scol, f"_extra.{scol}"):
            if col in row:
                val = _clean_str(row.get(col)).lower()
                if val in ("returned", "refunded", "partially_refunded"):
                    return True, scol
    for tcol in ("txn_type", "_extra.txn_type"):
        if tcol in row and _clean_str(row.get(tcol)).lower() in ("refund", "return", "refunds", "returns"):
            return True, "txn_type"
    return False, None


def _is_overlapping_snapshot_group(grp: pd.DataFrame) -> bool:
    """
    Detect whether identical rows represent overlapping snapshots / repeated multi-file
    imports (different source_file or ingestion chunk_id) rather than a single-file double entry.
    """
    if "source_file" in grp.columns:
        files = {_clean_str(v) for v in grp["source_file"].tolist() if _clean_str(v)}
        if len(files) > 1:
            return True
    if "ingested_at" in grp.columns:
        ing = {_clean_str(v) for v in grp["ingested_at"].tolist() if _clean_str(v)}
        if len(ing) > 1:
            return True
    return False


def _dedupe_ecommerce_rows(df: pd.DataFrame) -> pd.DataFrame:
    """
    Remove repeated overlapping snapshot rows in e-commerce while preserving distinct
    stores, orders, line items, and reviews.
    """
    if df is None or df.empty:
        return df
    work = df.copy()
    attrs = getattr(df, "attrs", {}) or {}
    work["_ecom_store"] = [_row_store_id(row, attrs) for _, row in work.iterrows()]

    key_cols = ["_ecom_store"]
    candidate_keys = [
        "record_grain", "order_id", "platform_order_id", "line_id",
        "shopify_line_item_id", "refund_id", "review_id", "product_sku",
        "product_id", "date", "quantity", "sale_amount", "amount",
        "refund_amount", "rating", "variant_id", "refund_line_id", "location_id",
        "observed_at", "quantity_type", "stock_qty",
    ]
    for c in candidate_keys:
        if c in work.columns:
            work[f"_norm_{c}"] = work[c].map(_normalize_scalar)
            key_cols.append(f"_norm_{c}")

    if len(key_cols) > 1:
        work = work.drop_duplicates(subset=key_cols, keep="first")

    drop_tmp = [c for c in work.columns if c.startswith("_norm_") or c == "_ecom_store"]
    return work.drop(columns=drop_tmp, errors="ignore")


def detect_duplicate_invoices(df: pd.DataFrame, domain: Optional[str] = None) -> List[AnomalyRecord]:
    """
    Detect duplicate invoices/orders and conflicting invoice headers with strict grain separation:
    1. Exact duplicate rows: never flags valid multiline invoices with distinct line items.
    2. Overlapping cross-snapshot imports with identical identities in e-commerce are not falsely
       flagged as duplicate transactions.
    3. Header conflicts / collisions: same (store, invoice_id) having conflicting header attributes
       (date, customer_id, customer_name, invoice_total, net_payable, branch, cashier_name).
    """
    anomalies: List[AnomalyRecord] = []
    if df is None or df.empty:
        return anomalies

    attrs = getattr(df, "attrs", {}) or {}
    eff_domain = str(domain or get_default_domain()).strip().lower()
    unit = _infer_unit(df, eff_domain)

    id_col = next((c for c in ("invoice_id", "order_id", "platform_order_id") if c in df.columns and df[c].notna().any()), None)
    if not id_col:
        return anomalies

    clean_df = df.copy()
    raw_id = clean_df[id_col].map(_clean_str)
    stores = pd.Series([_row_store_id(r, attrs) for _, r in clean_df.iterrows()], index=clean_df.index)
    clean_df["_store_norm"] = stores.where(stores != "", "default")
    clean_df["_clean_inv"] = clean_df["_store_norm"] + "::" + raw_id
    clean_df["_display_inv"] = raw_id
    clean_df["_store_display"] = stores

    valid_df = clean_df[raw_id != ""].copy()
    if valid_df.empty:
        return anomalies

    # Ignore non-transaction catalog/inventory-only rows that happen not to carry invoice_id/order_id
    # (already filtered by raw_id != "").
    # Normalize line signature columns so multiline invoices with distinct lines never collide.
    line_sig_candidates = [
        "line_id", "shopify_line_item_id", "date", "order_date",
        "product_id", "product_code", "product_sku", "product_name", "description", "batch_no",
        "amount", "sale_amount", "unit_price", "quantity",
    ]
    norm_sig_cols: List[str] = ["_clean_inv"]
    for col in line_sig_candidates:
        if col in valid_df.columns and valid_df[col].notna().any():
            is_dt = col in ("date", "order_date")
            ncol = f"_sig_{col}"
            valid_df[ncol] = valid_df[col].map(lambda v, d=is_dt: _normalize_scalar(v, is_date=d))
            norm_sig_cols.append(ncol)

    if len(norm_sig_cols) > 1:
        dup_mask = valid_df.duplicated(subset=norm_sig_cols, keep=False)
        if dup_mask.any():
            dup_rows = valid_df[dup_mask]
            for clean_key, grp in dup_rows.groupby("_clean_inv", sort=False):
                # Keep only rows that belong to an actual repeated line signature (exclude unique lines on same invoice)
                sub_dup = grp[grp.duplicated(subset=norm_sig_cols, keep=False)]
                if len(sub_dup) <= 1:
                    continue
                if eff_domain == "ecommerce" and _is_overlapping_snapshot_group(sub_dup):
                    continue

                first_idx = sub_dup.index[0]
                first_row = sub_dup.loc[first_idx]
                inv_id = str(first_row.get("_display_inv") or clean_key)
                store_lbl = str(first_row.get("_store_display") or "")
                refs = [
                    _build_record_ref(r, idx, attrs, observed_value=_safe_float(r.get("amount") or r.get("sale_amount")), unit=unit)
                    for idx, r in sub_dup.iterrows()
                ]
                row_refs = [r.source_row for r in refs if r.source_row is not None]
                amt_val = _safe_float(first_row.get("amount") or first_row.get("sale_amount"))
                finding_id = _make_finding_id(
                    "anom_dup",
                    eff_domain,
                    AnomalyType.DUPLICATE_INVOICE,
                    [store_lbl, inv_id, ",".join(str(x) for x in row_refs)],
                )
                title = f"Duplicate rows on {id_col.replace('_', ' ')} {inv_id}"
                desc = f"{len(sub_dup)} identical line entries share {id_col.replace('_', ' ')} '{inv_id}'."
                anomalies.append(
                    AnomalyRecord(
                        id=finding_id,
                        anomaly_type=AnomalyType.DUPLICATE_INVOICE,
                        severity=Severity.HIGH,
                        metric_name=id_col,
                        observed_value=inv_id,
                        expected_range="1 unique record per invoice/line item",
                        statistical_score=float(len(sub_dup)),
                        method="exact_duplicate",
                        source_row=row_refs[0] if row_refs else None,
                        source_file=_clean_str(first_row.get("source_file")),
                        metadata={
                            "invoice_id": inv_id,
                            "order_id": inv_id,
                            "store_id": store_lbl,
                            "duplicate_count": len(sub_dup),
                            "matching_rows": row_refs,
                            "date": _clean_str(first_row.get("date") or first_row.get("order_date")),
                            "amount": amt_val,
                            "product_id": _clean_str(first_row.get("product_id") or first_row.get("product_sku")),
                        },
                        title=title,
                        description=desc,
                        rule_reason=(
                            f"Exact duplicate rule: '{inv_id}' appeared {len(sub_dup)} times with identical "
                            f"line attributes across {len(refs)} source row(s)."
                        ),
                        detector="detect_duplicate_invoices",
                        unit="rows",
                        threshold=1.0,
                        metric_value=float(len(sub_dup)),
                        row_index=row_refs[0] if row_refs else None,
                        is_grouped=True,
                        affected_count=len(refs),
                        affected_records=refs,
                        source_summary=_format_source_summary(refs, first_row),
                    )
                )

    # 2. Invoice/Order Header Conflicts (same store + invoice_id with conflicting header attributes)
    header_check_cols = [
        c for c in ["date", "customer_id", "customer_name", "invoice_total", "net_payable", "branch", "cashier_name"]
        if c in valid_df.columns and valid_df[c].notna().any()
    ]
    if header_check_cols:
        multi_df = valid_df[valid_df.duplicated(subset=["_clean_inv"], keep=False)].copy()
        if not multi_df.empty:
            for chk_col in header_check_cols:
                is_dt = chk_col == "date"
                multi_df[f"_hdr_{chk_col}"] = multi_df[chk_col].map(lambda v, d=is_dt: _normalize_scalar(v, is_date=d))

            for clean_key, grp in multi_df.groupby("_clean_inv", sort=False):
                if len(grp) < 2:
                    continue
                has_verified_header_join = (
                    ("_header_table_name" in grp.columns and grp["_header_table_name"].notna().any())
                    or ("_header_source_row" in grp.columns and grp["_header_source_row"].notna().any())
                )
                conflicts: Dict[str, List[str]] = {}
                for chk_col in header_check_cols:
                    if chk_col == "invoice_total" and has_verified_header_join:
                        continue
                    hdr_col = f"_hdr_{chk_col}"
                    norm_series = grp[hdr_col]
                    if norm_series.dropna().nunique() > 1:
                        raw_distinct: List[str] = []
                        seen_norm = set()
                        for raw_v, n_v in zip(grp[chk_col], norm_series):
                            if n_v is None or n_v in seen_norm:
                                continue
                            seen_norm.add(n_v)
                            raw_distinct.append(_clean_str(raw_v) or str(n_v))
                        conflicts[chk_col] = raw_distinct

                if not conflicts:
                    continue

                first_row = grp.iloc[0]
                inv_id = str(first_row.get("_display_inv") or clean_key)
                store_lbl = str(first_row.get("_store_display") or "")
                refs = [
                    _build_record_ref(r, idx, attrs, observed_value=_safe_float(r.get("invoice_total") or r.get("amount")), unit=unit)
                    for idx, r in grp.iterrows()
                ]
                row_refs = [r.source_row for r in refs if r.source_row is not None]
                conflict_fields = list(conflicts.keys())
                primary_field = conflict_fields[0]
                primary_vals = conflicts[primary_field]
                max_distinct = max(len(v) for v in conflicts.values())

                conflict_summary = "; ".join(f"{k}: {', '.join(vals[:4])}" for k, vals in conflicts.items())
                finding_id = _make_finding_id(
                    "anom_col",
                    eff_domain,
                    AnomalyType.CONFLICTING_INVOICE_HEADER,
                    [store_lbl, inv_id, ",".join(conflict_fields), ",".join(str(x) for x in row_refs)],
                )
                anomalies.append(
                    AnomalyRecord(
                        id=finding_id,
                        anomaly_type=AnomalyType.CONFLICTING_INVOICE_HEADER,
                        severity=Severity.HIGH,
                        metric_name=f"invoice_header_conflict_{'_'.join(conflict_fields[:2])}",
                        observed_value=inv_id,
                        expected_range=f"1 consistent {', '.join(conflict_fields)} per {id_col.replace('_', ' ')}",
                        statistical_score=float(max_distinct),
                        method="collision",
                        source_row=row_refs[0] if row_refs else None,
                        source_file=_clean_str(first_row.get("source_file")),
                        metadata={
                            "invoice_id": inv_id,
                            "order_id": inv_id,
                            "store_id": store_lbl,
                            "conflict_field": primary_field if len(conflict_fields) == 1 else ", ".join(conflict_fields),
                            "conflicting_fields": conflicts,
                            "distinct_values": primary_vals,
                            "matching_rows": row_refs,
                        },
                        title=f"Conflicting header values on {inv_id}",
                        description=(
                            f"{id_col.replace('_', ' ').title()} '{inv_id}' has inconsistent header values "
                            f"across {len(refs)} rows ({conflict_summary})."
                        ),
                        rule_reason=(
                            f"Header consistency check failed for '{inv_id}': expected single consistent "
                            f"header value(s), found {conflict_summary}."
                        ),
                        detector="detect_duplicate_invoices",
                        unit="conflicts",
                        threshold=1.0,
                        metric_value=float(len(conflict_fields)),
                        row_index=row_refs[0] if row_refs else None,
                        is_grouped=True,
                        affected_count=len(refs),
                        affected_records=refs,
                        source_summary=_format_source_summary(refs, first_row),
                    )
                )

    return anomalies


def detect_transaction_spikes(
    df: pd.DataFrame,
    z_threshold: float = 3.0,
    iqr_multiplier: float = 1.5,
    domain: Optional[str] = None,
) -> List[AnomalyRecord]:
    """
    Detect unusual transaction spikes using Z-score and IQR.
    In e-commerce datasets with order_id, aggregates deduplicated lines to order grain
    before testing order totals so multiline orders are never evaluated twice or per-line.
    """
    anomalies: List[AnomalyRecord] = []
    if df is None or df.empty:
        return anomalies

    attrs = getattr(df, "attrs", {}) or {}
    eff_domain = str(domain or get_default_domain()).strip().lower()
    unit = _infer_unit(df, eff_domain)

    work = _dedupe_ecommerce_rows(df) if eff_domain == "ecommerce" else df.copy()
    amt_col = next((c for c in ("amount", "sale_amount", "order_total_price", "gross_amount") if c in work.columns and work[c].notna().any()), None)
    if not amt_col:
        return anomalies

    work["_amt"] = pd.to_numeric(work[amt_col], errors="coerce")
    if "txn_type" in work.columns:
        work = work[work["txn_type"].astype(str).str.lower().isin(["sale", "", "nan", "none"]) | ~work["txn_type"].astype(str).str.lower().isin(["refund", "expense", "purchase", "inventory", "review"])]
    work = work[work["_amt"].notna() & (work["_amt"] > 0)]
    if work.empty:
        return anomalies

    order_id_col = next((c for c in ("order_id", "platform_order_id") if c in work.columns and work[c].notna().any()), None)
    use_order_grain = eff_domain == "ecommerce" and order_id_col is not None

    outlier_candidates: List[Dict[str, Any]] = []
    if use_order_grain:
        work["_store_norm"] = [_row_store_id(r, attrs) for _, r in work.iterrows()]
        work["_ord_norm"] = work[order_id_col].map(_clean_str)
        ord_df = work[work["_ord_norm"] != ""]
        if len(ord_df) == 0:
            return anomalies

        has_header_total = "order_total_price" in ord_df.columns and ord_df["order_total_price"].notna().any()
        order_groups: List[Dict[str, Any]] = []
        for (store_key, ord_key), grp in ord_df.groupby(["_store_norm", "_ord_norm"], sort=False):
            if has_header_total and grp["order_total_price"].notna().any():
                hdr_vals = pd.to_numeric(grp["order_total_price"], errors="coerce").dropna()
                total_val = float(hdr_vals.iloc[0]) if not hdr_vals.empty else float(grp["_amt"].sum())
            else:
                total_val = float(grp["_amt"].sum())
            order_groups.append({
                "val": total_val,
                "grp": grp,
                "store_id": store_key,
                "doc_id": ord_key,
            })

        if len(order_groups) < 4:
            return anomalies

        series = pd.Series([g["val"] for g in order_groups], dtype=float)
        mean_val = float(series.mean())
        std_val = float(series.std(ddof=1)) if len(series) > 1 else 0.0
        q25 = float(series.quantile(0.25))
        q75 = float(series.quantile(0.75))
        iqr = q75 - q25
        upper_iqr = q75 + (iqr_multiplier * iqr)
        lower_iqr = max(0.0, q25 - (iqr_multiplier * iqr))

        for g in order_groups:
            val = g["val"]
            z_score = abs(val - mean_val) / std_val if std_val > 1e-6 else 0.0
            is_z_outlier = z_score >= z_threshold
            is_iqr_outlier = (val > upper_iqr) or (val < lower_iqr and val > 0)
            if is_z_outlier or is_iqr_outlier:
                grp = g["grp"]
                refs = [
                    _build_record_ref(r, idx, attrs, observed_value=_safe_float(r.get(amt_col)), unit=unit)
                    for idx, r in grp.iterrows()
                ]
                outlier_candidates.append({
                    "val": val,
                    "row": grp.iloc[0],
                    "idx": grp.index[0],
                    "refs": refs,
                    "store_id": g["store_id"],
                    "doc_id": g["doc_id"],
                    "id_label": "order_id",
                    "z_score": z_score,
                    "is_z_outlier": is_z_outlier,
                    "is_iqr_outlier": is_iqr_outlier,
                })
    else:
        if len(work) < 4:
            return anomalies
        series = pd.Series(work["_amt"].astype(float).tolist(), dtype=float)
        mean_val = float(series.mean())
        std_val = float(series.std(ddof=1)) if len(series) > 1 else 0.0
        q25 = float(series.quantile(0.25))
        q75 = float(series.quantile(0.75))
        iqr = q75 - q25
        upper_iqr = q75 + (iqr_multiplier * iqr)
        lower_iqr = max(0.0, q25 - (iqr_multiplier * iqr))

        amt_vals = work["_amt"].astype(float)
        if std_val > 1e-6:
            z_series = (amt_vals - mean_val).abs() / std_val
        else:
            z_series = pd.Series(0.0, index=work.index)
        is_z_mask = z_series >= z_threshold
        is_iqr_mask = (amt_vals > upper_iqr) | ((amt_vals < lower_iqr) & (amt_vals > 0))
        outlier_mask = is_z_mask | is_iqr_mask

        for idx, row in work[outlier_mask].iterrows():
            val = float(row["_amt"])
            z_score = float(z_series.loc[idx])
            is_z_outlier = bool(is_z_mask.loc[idx])
            is_iqr_outlier = bool(is_iqr_mask.loc[idx])
            ref = _build_record_ref(row, idx, attrs, observed_value=val, unit=unit)
            doc_id = _clean_str(row.get("invoice_id") or row.get("order_id") or row.get("transaction_id"))
            outlier_candidates.append({
                "val": val,
                "row": row,
                "idx": idx,
                "refs": [ref],
                "store_id": _row_store_id(row, attrs),
                "doc_id": doc_id,
                "id_label": "invoice_id" if _clean_str(row.get("invoice_id")) else "order_id",
                "z_score": z_score,
                "is_z_outlier": is_z_outlier,
                "is_iqr_outlier": is_iqr_outlier,
            })

    for cand in outlier_candidates:
        val = cand["val"]
        z_score = cand["z_score"]
        is_z_outlier = cand["is_z_outlier"]
        is_iqr_outlier = cand["is_iqr_outlier"]

        if is_z_outlier or is_iqr_outlier:
            row = cand["row"]
            refs = cand["refs"]
            row_refs = [r.source_row for r in refs if r.source_row is not None]
            row_ref = row_refs[0] if row_refs else _get_row_ref(row, cand["idx"])
            severity = Severity.HIGH if z_score >= 4.0 or val > (q75 + 3.0 * iqr) else Severity.MEDIUM
            method_used = "z-score & iqr" if (is_z_outlier and is_iqr_outlier) else ("z-score" if is_z_outlier else "iqr")
            doc_id = cand["doc_id"]
            store_id = cand["store_id"]
            expected_str = f"{lower_iqr:,.2f} - {upper_iqr:,.2f} {unit} (Mean: {mean_val:,.2f} ± {z_threshold}σ)"
            metric_label = "order_total" if use_order_grain else amt_col

            finding_id = _make_finding_id(
                "anom_spk",
                eff_domain,
                AnomalyType.TRANSACTION_SPIKE,
                [store_id, doc_id or row_ref, f"{val:.2f}", method_used],
            )
            title = f"Transaction spike on {doc_id}" if doc_id else f"High-value transaction ({unit} {val:,.2f})"
            anomalies.append(
                AnomalyRecord(
                    id=finding_id,
                    anomaly_type=AnomalyType.TRANSACTION_SPIKE,
                    severity=severity,
                    metric_name=metric_label if use_order_grain else "amount",
                    observed_value=round(val, 2),
                    expected_range=expected_str,
                    statistical_score=round(z_score, 2),
                    method=method_used,
                    source_row=row_ref,
                    source_file=_clean_str(row.get("source_file")),
                    metadata={
                        "invoice_id": doc_id if cand["id_label"] == "invoice_id" else "",
                        "order_id": doc_id,
                        "store_id": store_id,
                        "customer_id": _clean_str(row.get("customer_id")),
                        "product_id": _clean_str(row.get("product_id") or row.get("product_sku")),
                        "date": _clean_str(row.get("date") or row.get("order_date")),
                        "z_score": round(z_score, 2),
                        "iqr_upper_bound": round(upper_iqr, 2),
                        "mean": round(mean_val, 2),
                        "std": round(std_val, 2),
                        "grain": "order" if use_order_grain else "row",
                        "line_count": len(refs),
                    },
                    title=title,
                    description=(
                        f"{'Order' if use_order_grain else 'Transaction'} {doc_id or f'Row #{row_ref}'} total of "
                        f"{unit} {val:,.2f} exceeds the typical range ({expected_str})."
                    ),
                    rule_reason=(
                        f"Flagged by {method_used}: observed {unit} {val:,.2f} vs normal IQR upper bound "
                        f"{unit} {upper_iqr:,.2f} (mean {unit} {mean_val:,.2f}, Z-score {z_score:.2f})."
                    ),
                    detector="detect_transaction_spikes",
                    unit=unit,
                    reference_value=round(mean_val, 2),
                    threshold=round(upper_iqr, 2),
                    metric_value=round(val, 2),
                    row_index=row_ref,
                    is_grouped=len(refs) > 1,
                    affected_count=len(refs),
                    affected_records=refs,
                    source_summary=_format_source_summary(refs, row),
                )
            )

    return anomalies


def detect_abnormal_refund_patterns(
    df: pd.DataFrame,
    threshold_sigma: float = 2.5,
    domain: Optional[str] = None,
) -> List[AnomalyRecord]:
    """
    Detect abnormal refund/return patterns grouped by customer, cashier, or product.
    Handles numeric amount < 0, txn_type == refund, refund_amount > 0, and return indicators.
    """
    anomalies: List[AnomalyRecord] = []
    if df is None or df.empty:
        return anomalies

    attrs = getattr(df, "attrs", {}) or {}
    eff_domain = str(domain or get_default_domain()).strip().lower()
    unit = _infer_unit(df, eff_domain)

    clean_df = _dedupe_ecommerce_rows(df) if eff_domain == "ecommerce" else df.copy()
    has_ref_col = "refund_amount" in clean_df.columns and clean_df["refund_amount"].notna().any()
    has_amt_col = "amount" in clean_df.columns and clean_df["amount"].notna().any()

    clean_df["_amt"] = pd.to_numeric(clean_df["amount"], errors="coerce") if has_amt_col else np.nan
    clean_df["_ref_amt"] = pd.to_numeric(clean_df["refund_amount"], errors="coerce") if has_ref_col else np.nan

    ind_flags = []
    ind_cols = []
    for _, row in clean_df.iterrows():
        has_ind, col_name = _row_has_return_indicator(row)
        ind_flags.append(has_ind)
        ind_cols.append(col_name)
    clean_df["_ret_ind"] = ind_flags
    clean_df["_ret_ind_col"] = ind_cols

    is_refund = clean_df["_ret_ind"] | (clean_df["_ref_amt"].fillna(0.0) > 0) | (clean_df["_amt"].fillna(0.0) < 0)
    refund_df = clean_df[is_refund].copy()
    if refund_df.empty:
        return anomalies

    def _effective_refund_val(row: pd.Series) -> Optional[float]:
        ra = _safe_float(row.get("_ref_amt"))
        if ra is not None and ra > 0:
            return ra
        am = _safe_float(row.get("_amt"))
        if am is not None:
            if am < 0:
                return abs(am)
            if _clean_str(row.get("txn_type")).lower() in ("refund", "return"):
                return am
        return None

    refund_df["_eff_refund"] = [_effective_refund_val(r) for _, r in refund_df.iterrows()]
    has_monetary_refunds = refund_df["_eff_refund"].notna().any()

    group_cols = [c for c in ["customer_id", "cashier", "cashier_name", "product_id", "product_sku"] if c in clean_df.columns]
    for g_col in group_cols:
        grp_valid = refund_df[refund_df[g_col].map(_clean_str) != ""]
        if grp_valid.empty:
            continue
        counts = grp_valid.groupby(grp_valid[g_col].map(_clean_str)).size()
        amounts_sum = grp_valid.groupby(grp_valid[g_col].map(_clean_str))["_eff_refund"].apply(lambda s: float(s.dropna().sum()))

        if len(counts) >= 3:
            cnt_mean = float(counts.mean())
            cnt_std = float(counts.std(ddof=1)) if len(counts) > 1 else 0.0
            amt_mean = float(amounts_sum.mean())
            amt_std = float(amounts_sum.std(ddof=1)) if len(amounts_sum) > 1 else 0.0

            for entity, cnt in counts.items():
                if str(entity).strip().lower() in ("", "nan", "none", "walk-in"):
                    continue
                entity_rows = grp_valid[grp_valid[g_col].map(_clean_str) == entity]
                entity_amt = float(amounts_sum.get(entity, 0.0))
                cnt_z = (cnt - cnt_mean) / cnt_std if cnt_std > 1e-6 else 0.0
                amt_z = (entity_amt - amt_mean) / amt_std if (has_monetary_refunds and amt_std > 1e-6) else 0.0

                is_outlier = (cnt_z >= threshold_sigma) or (has_monetary_refunds and amt_z >= threshold_sigma)
                if not is_outlier and len(counts) < 10:
                    is_outlier = (cnt >= 2.5 * cnt_mean and cnt >= 3) or (
                        has_monetary_refunds and entity_amt >= 2.5 * amt_mean and entity_amt > 100
                    )

                if is_outlier:
                    sample_row = entity_rows.iloc[0]
                    refs = [
                        _build_record_ref(r, idx, attrs, observed_value=_safe_float(r.get("_eff_refund")), unit=unit if has_monetary_refunds else "count")
                        for idx, r in entity_rows.iterrows()
                    ]
                    row_refs = [r.source_row for r in refs if r.source_row is not None]
                    score = round(max(cnt_z, amt_z), 2)
                    finding_id = _make_finding_id(
                        "anom_ref",
                        eff_domain,
                        AnomalyType.ABNORMAL_REFUND,
                        [g_col, entity, str(int(cnt))],
                    )
                    expected_str = (
                        f"Avg {g_col} refunds: {cnt_mean:.1f} count, {amt_mean:.2f} {unit}"
                        if has_monetary_refunds
                        else f"Avg {g_col} returns: {cnt_mean:.1f} count (refund currency absent)"
                    )
                    anomalies.append(
                        AnomalyRecord(
                            id=finding_id,
                            anomaly_type=AnomalyType.ABNORMAL_REFUND,
                            severity=Severity.HIGH if (cnt_z >= 3.5 or amt_z >= 3.5) else Severity.MEDIUM,
                            metric_name=f"refunds_by_{g_col}",
                            observed_value={
                                "refund_count": int(cnt),
                                "total_refund_amount": round(entity_amt, 2) if has_monetary_refunds else None,
                            },
                            expected_range=expected_str,
                            statistical_score=score,
                            method="group_z_score",
                            source_row=row_refs[0] if row_refs else None,
                            source_file=_clean_str(sample_row.get("source_file")),
                            metadata={
                                "dimension": g_col,
                                "entity_id": str(entity),
                                "refund_count": int(cnt),
                                "total_refund_amount": round(entity_amt, 2) if has_monetary_refunds else 0.0,
                                "refund_amount_available": bool(has_monetary_refunds),
                                "count_z_score": round(cnt_z, 2),
                                "amount_z_score": round(amt_z, 2),
                            },
                            title=f"Abnormal refund frequency for {g_col.replace('_', ' ')} {entity}",
                            description=(
                                f"{g_col.replace('_', ' ').title()} '{entity}' had {int(cnt)} returns/refunds"
                                + (f" totaling {unit} {entity_amt:,.2f}." if has_monetary_refunds else " (return indicator only; currency refund amount not recorded).")
                            ),
                            rule_reason=(
                                f"Peer comparison across {len(counts)} {g_col} groups flagged '{entity}' with "
                                f"{int(cnt)} refunds vs group mean {cnt_mean:.1f} (score {score}σ)."
                            ),
                            detector="detect_abnormal_refund_patterns",
                            unit=unit if has_monetary_refunds else "count",
                            reference_value=round(amt_mean if has_monetary_refunds else cnt_mean, 2),
                            threshold=round(threshold_sigma, 2),
                            metric_value=round(entity_amt if has_monetary_refunds else float(cnt), 2),
                            row_index=row_refs[0] if row_refs else None,
                            is_grouped=True,
                            affected_count=len(refs),
                            affected_records=refs,
                            source_summary=_format_source_summary(refs, sample_row),
                        )
                    )

    return anomalies


def detect_unusual_discounts(df: pd.DataFrame, z_threshold: float = 3.0, domain: Optional[str] = None) -> List[AnomalyRecord]:
    """
    Detect unusual discount amounts (> gross amount, > 50% rate, or Z-score outlier).
    """
    anomalies: List[AnomalyRecord] = []
    if df is None or df.empty:
        return anomalies

    attrs = getattr(df, "attrs", {}) or {}
    eff_domain = str(domain or get_default_domain()).strip().lower()
    unit = _infer_unit(df, eff_domain)

    disc_col = next((c for c in ("discount", "discount_amount") if c in df.columns and df[c].notna().any()), None)
    if not disc_col:
        return anomalies

    clean_df = _dedupe_ecommerce_rows(df) if eff_domain == "ecommerce" else df.copy()
    clean_df["_disc"] = pd.to_numeric(clean_df[disc_col], errors="coerce")
    amt_col = next((c for c in ("amount", "sale_amount", "gross_amount") if c in clean_df.columns and clean_df[c].notna().any()), None)
    clean_df["_amt"] = pd.to_numeric(clean_df[amt_col], errors="coerce").fillna(0.0) if amt_col else pd.Series(0.0, index=clean_df.index)

    disc_valid = clean_df[clean_df["_disc"] > 0]
    if disc_valid.empty:
        return anomalies

    mean_disc = float(disc_valid["_disc"].mean())
    std_disc = float(disc_valid["_disc"].std(ddof=1)) if len(disc_valid) > 1 else 0.0

    for idx, row in disc_valid.iterrows():
        disc_val = float(row["_disc"])
        amt_val = float(row["_amt"])
        ref = _build_record_ref(row, idx, attrs, observed_value=disc_val, unit=unit)
        row_ref = ref.source_row or _get_row_ref(row, idx)

        disc_rate = (disc_val / (amt_val + disc_val)) if (amt_val + disc_val) > 0 else 0.0
        z_score = abs(disc_val - mean_disc) / std_disc if std_disc > 1e-6 else 0.0

        is_greater_than_amount = (amt_val > 0 and disc_val > amt_val)
        is_extreme_rate = disc_rate > 0.50
        is_z_outlier = z_score >= z_threshold and disc_val > 100.0

        if is_greater_than_amount or is_extreme_rate or is_z_outlier:
            severity = Severity.HIGH if is_greater_than_amount else Severity.MEDIUM
            doc_id = _clean_str(row.get("invoice_id") or row.get("order_id"))
            store_id = _row_store_id(row, attrs)
            finding_id = _make_finding_id(
                "anom_disc",
                eff_domain,
                AnomalyType.UNUSUAL_DISCOUNT,
                [store_id, doc_id or row_ref, f"{disc_val:.2f}", _clean_str(row.get("product_id") or row.get("product_sku"))],
            )
            anomalies.append(
                AnomalyRecord(
                    id=finding_id,
                    anomaly_type=AnomalyType.UNUSUAL_DISCOUNT,
                    severity=severity,
                    metric_name="discount",
                    observed_value=round(disc_val, 2),
                    expected_range=f"Avg discount: {mean_disc:.2f} {unit} (Normal rate: < 20%)",
                    statistical_score=round(z_score, 2),
                    method="z_score_and_ratio",
                    source_row=row_ref,
                    source_file=_clean_str(row.get("source_file")),
                    metadata={
                        "invoice_id": doc_id,
                        "order_id": doc_id,
                        "store_id": store_id,
                        "product_id": _clean_str(row.get("product_id") or row.get("product_sku")),
                        "discount_amount": round(disc_val, 2),
                        "gross_amount": round(amt_val, 2),
                        "discount_pct": round(disc_rate * 100, 2),
                        "z_score": round(z_score, 2),
                    },
                    title=f"Unusual discount ({disc_rate * 100:.1f}%)" + (f" on {doc_id}" if doc_id else ""),
                    description=f"Discount of {unit} {disc_val:,.2f} ({disc_rate * 100:.1f}%) against sale amount {unit} {amt_val:,.2f}.",
                    rule_reason=(
                        f"Discount exceeded sale amount or 50% threshold ({disc_rate * 100:.1f}%, "
                        f"mean discount {unit} {mean_disc:,.2f}, Z-score {z_score:.2f})."
                    ),
                    detector="detect_unusual_discounts",
                    unit=unit,
                    reference_value=round(mean_disc, 2),
                    threshold=50.0,
                    metric_value=round(disc_val, 2),
                    row_index=row_ref,
                    is_grouped=False,
                    affected_count=1,
                    affected_records=[ref],
                    source_summary=_format_source_summary([ref], row),
                )
            )

    return anomalies


def detect_negative_or_zero_prices(df: pd.DataFrame, domain: Optional[str] = None) -> List[AnomalyRecord]:
    """Detect non-refund sales rows with zero or negative unit price."""
    anomalies: List[AnomalyRecord] = []
    if df is None or df.empty or "unit_price" not in df.columns:
        return anomalies

    attrs = getattr(df, "attrs", {}) or {}
    eff_domain = str(domain or get_default_domain()).strip().lower()
    unit = _infer_unit(df, eff_domain)

    clean_df = _dedupe_ecommerce_rows(df) if eff_domain == "ecommerce" else df.copy()
    clean_df["_price"] = pd.to_numeric(clean_df["unit_price"], errors="coerce")

    sale_mask = clean_df["_price"].notna()
    if "txn_type" in clean_df.columns:
        sale_mask = sale_mask & (clean_df["txn_type"].astype(str).str.lower() == "sale")

    bad_prices = clean_df[sale_mask & (clean_df["_price"] <= 0)]
    for idx, row in bad_prices.iterrows():
        val = float(row["_price"])
        ref = _build_record_ref(row, idx, attrs, observed_value=val, unit=unit)
        row_ref = ref.source_row or _get_row_ref(row, idx)
        doc_id = _clean_str(row.get("invoice_id") or row.get("order_id"))
        pid = _clean_str(row.get("product_id") or row.get("product_sku") or row.get("product_name"))
        store_id = _row_store_id(row, attrs)
        finding_id = _make_finding_id(
            "anom_prc",
            eff_domain,
            AnomalyType.NEGATIVE_OR_ZERO_PRICE,
            [store_id, doc_id or row_ref, pid, f"{val:.2f}"],
        )
        anomalies.append(
            AnomalyRecord(
                id=finding_id,
                anomaly_type=AnomalyType.NEGATIVE_OR_ZERO_PRICE,
                severity=Severity.MEDIUM,
                metric_name="unit_price",
                observed_value=round(val, 2),
                expected_range=f"Unit price must be > 0.00 {unit} for sales transactions",
                statistical_score=0.0,
                method="boundary_check",
                source_row=row_ref,
                source_file=_clean_str(row.get("source_file")),
                metadata={
                    "invoice_id": doc_id,
                    "order_id": doc_id,
                    "store_id": store_id,
                    "product_id": pid,
                    "unit_price": val,
                },
                title=f"Zero or negative unit price ({unit} {val:,.2f})",
                description=f"Non-refund sale item {pid or 'item'} recorded unit price {unit} {val:,.2f}.",
                rule_reason=f"Boundary rule: unit price ({unit} {val:,.2f}) on a sale row is <= 0.",
                detector="detect_negative_or_zero_prices",
                unit=unit,
                reference_value=0.0,
                threshold=0.0,
                metric_value=round(val, 2),
                row_index=row_ref,
                is_grouped=False,
                affected_count=1,
                affected_records=[ref],
                source_summary=_format_source_summary([ref], row),
            )
        )

    return anomalies


def detect_stock_movement_mismatch(df: pd.DataFrame, domain: Optional[str] = None) -> List[AnomalyRecord]:
    """
    Detect physical inventory shrinkage where stock decrement exceeds recorded net sales
    beyond SHRINKAGE_TOLERANCE_PCT and SHRINKAGE_TOLERANCE_ABS.
    """
    anomalies: List[AnomalyRecord] = []
    if df is None or df.empty:
        return anomalies
    if "opening_stock_qty" not in df.columns or "closing_stock_qty" not in df.columns or "product_id" not in df.columns:
        return anomalies

    attrs = getattr(df, "attrs", {}) or {}
    eff_domain = str(domain or get_default_domain()).strip().lower()
    clean_df = df.copy()
    clean_df["_open"] = pd.to_numeric(clean_df["opening_stock_qty"], errors="coerce")
    clean_df["_close"] = pd.to_numeric(clean_df["closing_stock_qty"], errors="coerce")
    if clean_df["_open"].dropna().empty or clean_df["_close"].dropna().empty:
        return anomalies

    clean_df["_qty"] = pd.to_numeric(clean_df["quantity"], errors="coerce").fillna(0.0) if "quantity" in clean_df.columns else 0.0
    is_refund = pd.Series(False, index=clean_df.index)
    if "txn_type" in clean_df.columns:
        txn_str = clean_df["txn_type"].astype(str).str.lower().str.strip()
        is_refund = txn_str.isin(["refund", "refunds", "return", "returns"])

    for pid, grp in clean_df.groupby("product_id"):
        if not _clean_str(pid):
            continue
        open_vals = grp["_open"].dropna()
        close_vals = grp["_close"].dropna()
        if open_vals.empty or close_vals.empty:
            continue

        opening = float(open_vals.iloc[0])
        closing = float(close_vals.iloc[-1])
        stock_decrease = opening - closing
        if stock_decrease <= 0:
            continue

        grp_refunds = is_refund.loc[grp.index]
        sales_qty = float(grp.loc[~grp_refunds, "_qty"].sum())
        refund_qty = float(grp.loc[grp_refunds, "_qty"].sum())
        qty_sold = max(0.0, sales_qty - refund_qty)

        discrepancy = stock_decrease - qty_sold
        tol_threshold = max(SHRINKAGE_TOLERANCE_ABS, qty_sold * SHRINKAGE_TOLERANCE_PCT)
        if discrepancy > tol_threshold:
            first_idx = grp.index[0]
            first_row = grp.loc[first_idx]
            refs = [
                _build_record_ref(r, idx, attrs, observed_value=_safe_float(r.get("quantity")), unit="units")
                for idx, r in grp.iterrows()
            ]
            row_ref = refs[0].source_row if refs else _get_row_ref(first_row, first_idx)
            discrepancy_pct = ((discrepancy / qty_sold) * 100.0) if qty_sold > 0 else 100.0
            severity = Severity.HIGH if (discrepancy >= 10.0 or discrepancy_pct > 20.0) else Severity.MEDIUM
            prod_name = _clean_str(first_row.get("description") or first_row.get("product_name") or pid)
            finding_id = _make_finding_id(
                "anom_stk",
                eff_domain,
                AnomalyType.STOCK_MOVEMENT_MISMATCH,
                [pid, f"{opening:.2f}", f"{closing:.2f}", f"{discrepancy:.2f}"],
            )
            anomalies.append(
                AnomalyRecord(
                    id=finding_id,
                    anomaly_type=AnomalyType.STOCK_MOVEMENT_MISMATCH,
                    severity=severity,
                    metric_name="stock_movement_mismatch",
                    observed_value=round(discrepancy, 2),
                    expected_range=f"Stock decrease <= {qty_sold:.2f} units (+{int(SHRINKAGE_TOLERANCE_PCT * 100)}% tolerance)",
                    statistical_score=round(discrepancy, 2),
                    method="inventory_reconciliation",
                    source_row=row_ref,
                    source_file=_clean_str(first_row.get("source_file")),
                    metadata={
                        "product_id": str(pid),
                        "product_name": prod_name,
                        "opening_stock_qty": round(opening, 2),
                        "closing_stock_qty": round(closing, 2),
                        "stock_decrease": round(stock_decrease, 2),
                        "quantity_sold": round(qty_sold, 2),
                        "discrepancy_units": round(discrepancy, 2),
                        "discrepancy_pct": round(discrepancy_pct, 2),
                    },
                    title=f"Stock shrinkage on {prod_name}",
                    description=(
                        f"{prod_name} decreased by {stock_decrease:.1f} units (opening {opening:.1f} to closing {closing:.1f}), "
                        f"while recorded sales were {qty_sold:.1f} units (unexplained gap: {discrepancy:.1f} units)."
                    ),
                    rule_reason=(
                        f"Stock reconciliation gap of {discrepancy:.2f} units exceeds 5% tolerance threshold "
                        f"({tol_threshold:.2f} units) over recorded sales ({qty_sold:.2f} units)."
                    ),
                    detector="detect_stock_movement_mismatch",
                    unit="units",
                    reference_value=round(qty_sold, 2),
                    threshold=round(tol_threshold, 2),
                    metric_value=round(discrepancy, 2),
                    row_index=row_ref,
                    is_grouped=len(refs) > 1,
                    affected_count=len(refs),
                    affected_records=refs,
                    source_summary=_format_source_summary(refs, first_row),
                )
            )

    return anomalies


def detect_ecommerce_margin_erosion(df: pd.DataFrame) -> List[AnomalyRecord]:
    """Detect e-commerce line items sold below historical unit cost."""
    anomalies: List[AnomalyRecord] = []
    if df is None or df.empty:
        return anomalies
    if "_cost_source" in df.columns and set(df["_cost_source"].dropna().astype(str).str.lower()) == {"mutable_catalog"}:
        return anomalies

    attrs = getattr(df, "attrs", {}) or {}
    unit = _infer_unit(df, "ecommerce")
    cost_col = next((c for c in ("historical_unit_cost", "cost_per_item", "cost", "cogs") if c in df.columns and df[c].notna().any()), None)
    price_col = next((c for c in ("unit_price", "price", "sale_amount", "amount") if c in df.columns and df[c].notna().any()), None)
    if not cost_col or not price_col:
        return anomalies

    clean_df = _dedupe_ecommerce_rows(df)
    clean_df["_cost"] = pd.to_numeric(clean_df[cost_col], errors="coerce")
    clean_df["_price"] = pd.to_numeric(clean_df[price_col], errors="coerce")
    valid_df = clean_df[clean_df["_cost"].notna() & clean_df["_price"].notna() & (clean_df["_cost"] > 0)]

    for idx, row in valid_df.iterrows():
        unit_cost = float(row["_cost"])
        unit_price = float(row["_price"])
        if unit_price < unit_cost:
            loss_per_unit = unit_cost - unit_price
            loss_pct = (loss_per_unit / unit_cost) * 100.0
            ref = _build_record_ref(row, idx, attrs, observed_value=unit_price, unit=unit)
            row_ref = ref.source_row or _get_row_ref(row, idx)
            severity = Severity.HIGH if (loss_pct > 25.0 or loss_per_unit > 50.0) else Severity.MEDIUM
            prod_name = _clean_str(row.get("product_name") or row.get("product_sku") or row.get("product_id")) or "Item"
            order_id = _clean_str(row.get("order_id") or row.get("platform_order_id") or row.get("invoice_id"))
            store_id = _row_store_id(row, attrs)
            finding_id = _make_finding_id(
                "anom_mrg",
                "ecommerce",
                AnomalyType.MARGIN_EROSION,
                [store_id, order_id or row_ref, prod_name, f"{unit_price:.2f}", f"{unit_cost:.2f}"],
            )
            anomalies.append(
                AnomalyRecord(
                    id=finding_id,
                    anomaly_type=AnomalyType.MARGIN_EROSION,
                    severity=severity,
                    metric_name="margin_erosion",
                    observed_value=round(unit_price, 2),
                    expected_range=f">= {unit_cost:.2f} (unit cost)",
                    statistical_score=round(loss_per_unit, 2),
                    method="unit_economics_check",
                    source_row=row_ref,
                    source_file=_clean_str(row.get("source_file")),
                    metadata={
                        "product_name": prod_name,
                        "order_id": order_id,
                        "store_id": store_id,
                        "unit_price": round(unit_price, 2),
                        "unit_cost": round(unit_cost, 2),
                        "loss_per_unit": round(loss_per_unit, 2),
                        "loss_pct": round(loss_pct, 2),
                    },
                    title=f"Below-cost sale on {prod_name}",
                    description=(
                        f"{prod_name}" + (f" ({order_id})" if order_id else "") +
                        f" sold at {unit} {unit_price:,.2f} below unit cost {unit} {unit_cost:,.2f}."
                    ),
                    rule_reason=(
                        f"Unit price ({unit} {unit_price:,.2f}) is {unit} {loss_per_unit:,.2f} (-{loss_pct:.1f}%) "
                        f"below recorded unit cost ({unit} {unit_cost:,.2f})."
                    ),
                    detector="detect_ecommerce_margin_erosion",
                    unit=unit,
                    reference_value=round(unit_cost, 2),
                    threshold=round(unit_cost, 2),
                    metric_value=round(unit_price, 2),
                    row_index=row_ref,
                    is_grouped=False,
                    affected_count=1,
                    affected_records=[ref],
                    source_summary=_format_source_summary([ref], row),
                )
            )

    return anomalies


def detect_ecommerce_refund_surges(df: pd.DataFrame) -> List[AnomalyRecord]:
    """
    Detect e-commerce refund/return surges across products or orders while:
    - Deduplicating overlapping snapshot rows first.
    - Never inventing currency amounts when only a return indicator (`is_returned`, `financial_status`)
      is present without numeric `refund_amount`.
    - Catching both product refund surges (>20%) and order-level return/over-refund surges.
    """
    anomalies: List[AnomalyRecord] = []
    if df is None or df.empty:
        return anomalies

    attrs = getattr(df, "attrs", {}) or {}
    unit = _infer_unit(df, "ecommerce")
    clean_df = _dedupe_ecommerce_rows(df)

    sku_col = next((c for c in ("product_sku", "product_name", "product_id") if c in clean_df.columns and clean_df[c].notna().any()), None)
    has_ref_col = "refund_amount" in clean_df.columns and clean_df["refund_amount"].notna().any()
    sales_col = next((c for c in ("sale_amount", "amount", "order_total_price", "gross_amount") if c in clean_df.columns and clean_df[c].notna().any()), None)

    clean_df["_refund"] = pd.to_numeric(clean_df["refund_amount"], errors="coerce") if has_ref_col else np.nan
    clean_df["_sales"] = pd.to_numeric(clean_df[sales_col], errors="coerce").fillna(0.0) if sales_col else 0.0
    clean_df["_store_norm"] = [_row_store_id(r, attrs) for _, r in clean_df.iterrows()]

    ind_pairs = [_row_has_return_indicator(r) for _, r in clean_df.iterrows()]
    clean_df["_ret_ind"] = [p[0] for p in ind_pairs]
    clean_df["_ret_ind_col"] = [p[1] for p in ind_pairs]
    has_ind_col = clean_df["_ret_ind"].any()

    if not has_ref_col and not has_ind_col:
        return anomalies

    # 1. Product-level monetary refund surge (preserves product SKU grouping and exact percentages)
    if sku_col and has_ref_col:
        for sku, grp in clean_df.groupby(sku_col, sort=False):
            if not _clean_str(sku) or len(grp) < 2:
                continue
            total_sales = float(grp["_sales"].sum())
            ref_series = grp["_refund"].dropna()
            total_refund = float(ref_series.sum()) if not ref_series.empty else 0.0
            if total_sales > 0 and total_refund > 0:
                refund_rate = (total_refund / total_sales) * 100.0
                if refund_rate > 20.0 and total_refund >= 20.0:
                    first_row = grp.iloc[0]
                    refs = [
                        _build_record_ref(r, idx, attrs, observed_value=_safe_float(r.get("refund_amount")), unit=unit)
                        for idx, r in grp.iterrows()
                    ]
                    row_ref = refs[0].source_row if refs else _get_row_ref(first_row, grp.index[0])
                    severity = Severity.HIGH if refund_rate > 40.0 else Severity.MEDIUM
                    prod_name = _clean_str(first_row.get("product_name") or sku)
                    store_id = _row_store_id(first_row, attrs)
                    finding_id = _make_finding_id(
                        "anom_ref",
                        "ecommerce",
                        AnomalyType.REFUND_SURGE,
                        [store_id, str(sku), f"{refund_rate:.2f}"],
                    )
                    anomalies.append(
                        AnomalyRecord(
                            id=finding_id,
                            anomaly_type=AnomalyType.REFUND_SURGE,
                            severity=severity,
                            metric_name="refund_surge",
                            observed_value=round(refund_rate, 2),
                            expected_range="< 10.0% refund rate",
                            statistical_score=round(refund_rate, 2),
                            method="product_refund_ratio",
                            source_row=row_ref,
                            source_file=_clean_str(first_row.get("source_file")),
                            metadata={
                                "product_sku": str(sku),
                                "product_name": prod_name,
                                "store_id": store_id,
                                "total_sales": round(total_sales, 2),
                                "total_refund": round(total_refund, 2),
                                "refund_rate_pct": round(refund_rate, 2),
                                "refund_amount_available": True,
                            },
                            title=f"Refund surge on {prod_name} ({refund_rate:.1f}%)",
                            description=f"Product '{prod_name}' has {unit} {total_refund:,.2f} refunded out of {unit} {total_sales:,.2f} sales ({refund_rate:.1f}%).",
                            rule_reason=f"Refund rate {refund_rate:.1f}% across {len(refs)} records exceeds the 20.0% threshold.",
                            detector="detect_ecommerce_refund_surges",
                            unit="percent",
                            reference_value=10.0,
                            threshold=20.0,
                            metric_value=round(refund_rate, 2),
                            row_index=row_ref,
                            is_grouped=len(refs) > 1,
                            affected_count=len(refs),
                            affected_records=refs,
                            source_summary=_format_source_summary(refs, first_row),
                        )
                    )

    # 2. Order-grain return-indicator / order-cohort refund surge
    order_col = next((c for c in ("order_id", "platform_order_id") if c in clean_df.columns and clean_df[c].notna().any()), None)
    if order_col:
        clean_df["_ord_key"] = clean_df["_store_norm"] + "::" + clean_df[order_col].map(_clean_str)
        ord_valid = clean_df[clean_df[order_col].map(_clean_str) != ""].copy()
        if not ord_valid.empty:
            # Check individual over-refunded orders where refund_amount > sale_amount
            if has_ref_col and sales_col:
                for ok, ogrp in ord_valid.groupby("_ord_key", sort=False):
                    ord_sale = float(pd.to_numeric(ogrp["order_total_price"], errors="coerce").dropna().iloc[0]) if ("order_total_price" in ogrp.columns and ogrp["order_total_price"].notna().any()) else float(ogrp["_sales"].sum())
                    ord_ref = float(ogrp["_refund"].dropna().sum()) if ogrp["_refund"].notna().any() else 0.0
                    if ord_sale > 0 and ord_ref > ord_sale + 0.01:
                        first_row = ogrp.iloc[0]
                        refs = [_build_record_ref(r, idx, attrs, observed_value=_safe_float(r.get("refund_amount")), unit=unit) for idx, r in ogrp.iterrows()]
                        oid = _clean_str(first_row.get(order_col))
                        sid = _row_store_id(first_row, attrs)
                        fid = _make_finding_id("anom_ordref", "ecommerce", AnomalyType.ABNORMAL_REFUND, [sid, oid, f"{ord_ref:.2f}"])
                        anomalies.append(
                            AnomalyRecord(
                                id=fid,
                                anomaly_type=AnomalyType.ABNORMAL_REFUND,
                                severity=Severity.HIGH,
                                metric_name="order_over_refund",
                                observed_value=round(ord_ref, 2),
                                expected_range=f"<= {ord_sale:.2f} {unit} (order sale total)",
                                statistical_score=round(ord_ref - ord_sale, 2),
                                method="order_refund_vs_sale",
                                source_row=refs[0].source_row,
                                source_file=_clean_str(first_row.get("source_file")),
                                metadata={"order_id": oid, "store_id": sid, "order_sale": round(ord_sale, 2), "order_refund": round(ord_ref, 2)},
                                title=f"Refund exceeds order total on {oid}",
                                description=f"Order '{oid}' recorded refund {unit} {ord_ref:,.2f} exceeding order sale {unit} {ord_sale:,.2f}.",
                                rule_reason=f"Refunded amount ({unit} {ord_ref:,.2f}) exceeds recorded order value ({unit} {ord_sale:,.2f}).",
                                detector="detect_ecommerce_refund_surges",
                                unit=unit,
                                reference_value=round(ord_sale, 2),
                                threshold=round(ord_sale, 2),
                                metric_value=round(ord_ref, 2),
                                row_index=refs[0].source_row,
                                is_grouped=len(refs) > 1,
                                affected_count=len(refs),
                                affected_records=refs,
                                source_summary=_format_source_summary(refs, first_row),
                            )
                        )

            # Check return-indicator surge when refund_amount is missing or mostly NaN on returned orders
            returned_rows = ord_valid[ord_valid["_ret_ind"]]
            if not returned_rows.empty:
                missing_ref_on_returned = returned_rows["_refund"].isna().all() or (returned_rows["_refund"].fillna(0.0) <= 0).all()
                if missing_ref_on_returned:
                    for store_key, sgrp in ord_valid.groupby("_store_norm", sort=False):
                        sku_flagged_orders = set()
                        if sku_col:
                            for sku_val, sku_grp in sgrp.groupby(sku_col, sort=False):
                                sku_clean = _clean_str(sku_val)
                                if not sku_clean:
                                    continue
                                total_sku_orders = int(sku_grp["_ord_key"].nunique())
                                ret_sku_df = sku_grp[sku_grp["_ret_ind"]]
                                ret_sku_orders = int(ret_sku_df["_ord_key"].nunique())
                                if total_sku_orders >= 2 and ret_sku_orders >= 2:
                                    sku_ret_rate = (ret_sku_orders / total_sku_orders) * 100.0
                                    if sku_ret_rate > 20.0:
                                        ind_col_name = next((c for c in ret_sku_df["_ret_ind_col"] if c), "return_indicator")
                                        refs = [
                                            _build_record_ref(r, idx, attrs, unit="orders")
                                            for idx, r in ret_sku_df.iterrows()
                                        ]
                                        first_row = ret_sku_df.iloc[0]
                                        prod_name = _clean_str(first_row.get("product_name") or sku_clean)
                                        fid = _make_finding_id(
                                            "anom_skuretsrg",
                                            "ecommerce",
                                            AnomalyType.REFUND_SURGE,
                                            [store_key or "default", sku_clean, "indicator", f"{sku_ret_rate:.2f}", str(ret_sku_orders)],
                                        )
                                        anomalies.append(
                                            AnomalyRecord(
                                                id=fid,
                                                anomaly_type=AnomalyType.REFUND_SURGE,
                                                severity=Severity.HIGH if sku_ret_rate > 40.0 else Severity.MEDIUM,
                                                metric_name="return_rate_indicator",
                                                observed_value=round(sku_ret_rate, 2),
                                                expected_range="< 20.0% returned orders",
                                                statistical_score=round(sku_ret_rate, 2),
                                                method="product_return_indicator_ratio",
                                                source_row=refs[0].source_row,
                                                source_file=_clean_str(first_row.get("source_file")),
                                                metadata={
                                                    "product_sku": str(sku_val),
                                                    "product_name": prod_name,
                                                    "store_id": store_key,
                                                    "returned_orders": ret_sku_orders,
                                                    "total_orders": total_sku_orders,
                                                    "return_rate_pct": round(sku_ret_rate, 2),
                                                    "return_indicator_column": ind_col_name,
                                                    "refund_amount_available": False,
                                                },
                                                title=f"Return surge on {prod_name} ({sku_ret_rate:.1f}%)" + (f" · {store_key}" if store_key else ""),
                                                description=(
                                                    f"Product '{prod_name}' had {ret_sku_orders} of {total_sku_orders} orders ({sku_ret_rate:.1f}%) "
                                                    f"marked returned via '{ind_col_name}'; numeric refund amount is not recorded in this source."
                                                ),
                                                rule_reason=(
                                                    f"Order-level return indicator '{ind_col_name}' flagged {ret_sku_orders}/{total_sku_orders} "
                                                    f"orders ({sku_ret_rate:.1f}% > 20.0% threshold). Exact refund amount is unavailable."
                                                ),
                                                detector="detect_ecommerce_refund_surges",
                                                unit="percent",
                                                reference_value=20.0,
                                                threshold=20.0,
                                                metric_value=round(sku_ret_rate, 2),
                                                row_index=refs[0].source_row,
                                                is_grouped=len(refs) > 1,
                                                affected_count=len(refs),
                                                affected_records=refs,
                                                source_summary=_format_source_summary(refs, first_row),
                                            )
                                        )
                                        sku_flagged_orders.update(ret_sku_df["_ord_key"].tolist())

                        # Group at store order grain when no SKU breakdown captured all returned orders
                        total_orders = int(sgrp["_ord_key"].nunique())
                        ret_orders_df = sgrp[sgrp["_ret_ind"]]
                        returned_orders = int(ret_orders_df["_ord_key"].nunique())
                        all_ret_keys = set(ret_orders_df["_ord_key"].tolist())
                        if (
                            total_orders >= 3
                            and returned_orders >= 2
                            and (not sku_flagged_orders or all_ret_keys != sku_flagged_orders)
                        ):
                            ret_rate = (returned_orders / total_orders) * 100.0
                            if ret_rate > 20.0:
                                ind_col_name = next((c for c in ret_orders_df["_ret_ind_col"] if c), "return_indicator")
                                refs = [
                                    _build_record_ref(r, idx, attrs, unit="orders")
                                    for idx, r in ret_orders_df.iterrows()
                                ]
                                first_row = ret_orders_df.iloc[0]
                                fid = _make_finding_id("anom_retsrg", "ecommerce", AnomalyType.REFUND_SURGE, [store_key or "default", "indicator", f"{ret_rate:.2f}", str(returned_orders)])
                                anomalies.append(
                                    AnomalyRecord(
                                        id=fid,
                                        anomaly_type=AnomalyType.REFUND_SURGE,
                                        severity=Severity.HIGH if ret_rate > 40.0 else Severity.MEDIUM,
                                        metric_name="return_rate_indicator",
                                        observed_value=round(ret_rate, 2),
                                        expected_range="< 20.0% returned orders",
                                        statistical_score=round(ret_rate, 2),
                                        method="order_return_indicator_ratio",
                                        source_row=refs[0].source_row,
                                        source_file=_clean_str(first_row.get("source_file")),
                                        metadata={
                                            "store_id": store_key,
                                            "returned_orders": returned_orders,
                                            "total_orders": total_orders,
                                            "return_rate_pct": round(ret_rate, 2),
                                            "return_indicator_column": ind_col_name,
                                            "refund_amount_available": False,
                                        },
                                        title=f"High order return rate ({ret_rate:.1f}%)" + (f" · {store_key}" if store_key else ""),
                                        description=(
                                            f"{returned_orders} of {total_orders} orders ({ret_rate:.1f}%) are marked returned via "
                                            f"'{ind_col_name}'; numeric refund amount is not recorded in this source."
                                        ),
                                        rule_reason=(
                                            f"Order-level return indicator '{ind_col_name}' flagged {returned_orders}/{total_orders} "
                                            f"orders ({ret_rate:.1f}% > 20.0% threshold). Exact refund amount is unavailable."
                                        ),
                                        detector="detect_ecommerce_refund_surges",
                                        unit="percent",
                                        reference_value=20.0,
                                        threshold=20.0,
                                        metric_value=round(ret_rate, 2),
                                        row_index=refs[0].source_row,
                                        is_grouped=True,
                                        affected_count=len(refs),
                                        affected_records=refs,
                                        source_summary=_format_source_summary(refs, first_row),
                                    )
                                )
            elif has_ref_col and sales_col and not sku_col:
                # Order-level monetary refund surge when dataset has no SKU column
                total_sales = float(ord_valid.groupby("_ord_key")["_sales"].sum().sum())
                total_ref = float(ord_valid.groupby("_ord_key")["_refund"].sum().sum())
                if total_sales > 0 and total_ref > 0:
                    ref_rate = (total_ref / total_sales) * 100.0
                    if ref_rate > 20.0 and total_ref >= 20.0 and ord_valid["_ord_key"].nunique() >= 2:
                        ref_rows = ord_valid[ord_valid["_refund"].fillna(0) > 0]
                        refs = [_build_record_ref(r, idx, attrs, observed_value=_safe_float(r.get("refund_amount")), unit=unit) for idx, r in ref_rows.iterrows()]
                        first_row = ref_rows.iloc[0] if not ref_rows.empty else ord_valid.iloc[0]
                        sid = _row_store_id(first_row, attrs)
                        fid = _make_finding_id("anom_ordref_srg", "ecommerce", AnomalyType.REFUND_SURGE, [sid or "default", f"{ref_rate:.2f}"])
                        anomalies.append(
                            AnomalyRecord(
                                id=fid,
                                anomaly_type=AnomalyType.REFUND_SURGE,
                                severity=Severity.HIGH if ref_rate > 40.0 else Severity.MEDIUM,
                                metric_name="order_refund_surge",
                                observed_value=round(ref_rate, 2),
                                expected_range="< 20.0% refund rate",
                                statistical_score=round(ref_rate, 2),
                                method="order_refund_ratio",
                                source_row=refs[0].source_row if refs else None,
                                source_file=_clean_str(first_row.get("source_file")),
                                metadata={"store_id": sid, "total_sales": round(total_sales, 2), "total_refund": round(total_ref, 2), "refund_rate_pct": round(ref_rate, 2)},
                                title=f"Order refund surge ({ref_rate:.1f}%)",
                                description=f"Total refunds of {unit} {total_ref:,.2f} represent {ref_rate:.1f}% of {unit} {total_sales:,.2f} sales.",
                                rule_reason=f"Aggregate order refund rate ({ref_rate:.1f}%) exceeds 20.0% threshold.",
                                detector="detect_ecommerce_refund_surges",
                                unit="percent",
                                reference_value=10.0,
                                threshold=20.0,
                                metric_value=round(ref_rate, 2),
                                row_index=refs[0].source_row if refs else None,
                                is_grouped=len(refs) > 1,
                                affected_count=max(1, len(refs)),
                                affected_records=refs,
                                source_summary=_format_source_summary(refs, first_row),
                            )
                        )

    return anomalies


def detect_ecommerce_review_rating_drops(df: pd.DataFrame) -> List[AnomalyRecord]:
    """Detect e-commerce products with low average rating (< 3.0 on >= 2 unique reviews)."""
    anomalies: List[AnomalyRecord] = []
    if df is None or df.empty or "rating" not in df.columns:
        return anomalies

    attrs = getattr(df, "attrs", {}) or {}
    sku_col = next((c for c in ("variant_id", "product_id", "product_sku", "product_name") if c in df.columns and df[c].notna().any()), None)
    if not sku_col:
        return anomalies

    clean_df = _dedupe_ecommerce_rows(df)
    clean_df["_ecom_store"] = [_row_store_id(row, attrs) for _, row in clean_df.iterrows()]
    clean_df["_rating"] = pd.to_numeric(clean_df["rating"], errors="coerce")
    valid_reviews = clean_df[clean_df["_rating"].between(1, 5)].copy()
    if "review_id" in valid_reviews.columns and valid_reviews["review_id"].notna().any():
        review_keys = [c for c in ("_ecom_store", "review_provider", "review_id") if c in valid_reviews]
        duplicate = valid_reviews["review_id"].notna() & valid_reviews.duplicated(
            subset=review_keys, keep="first"
        )
        valid_reviews = valid_reviews.loc[~duplicate]

    for (_, sku), grp in valid_reviews.groupby(["_ecom_store", sku_col], sort=False):
        if len(grp) >= 2:
            avg_r = float(grp["_rating"].mean())
            if avg_r < 3.0:
                first_row = grp.iloc[0]
                refs = [
                    _build_record_ref(r, idx, attrs, observed_value=_safe_float(r.get("rating")), unit="stars")
                    for idx, r in grp.iterrows()
                ]
                row_ref = refs[0].source_row if refs else _get_row_ref(first_row, grp.index[0])
                severity = Severity.HIGH if avg_r <= 2.0 else Severity.MEDIUM
                store_id = _row_store_id(first_row, attrs)
                finding_id = _make_finding_id(
                    "anom_rev",
                    "ecommerce",
                    AnomalyType.REVIEW_RATING_DROP,
                    [store_id, str(sku), f"{avg_r:.2f}", str(len(grp))],
                )
                anomalies.append(
                    AnomalyRecord(
                        id=finding_id,
                        anomaly_type=AnomalyType.REVIEW_RATING_DROP,
                        severity=severity,
                        metric_name="review_rating_drop",
                        observed_value=round(avg_r, 2),
                        expected_range=">= 4.0 stars",
                        statistical_score=round(5.0 - avg_r, 2),
                        method="rating_cluster_analysis",
                        source_row=row_ref,
                        source_file=_clean_str(first_row.get("source_file")),
                        metadata={
                            "product": str(sku),
                            "store_id": store_id,
                            "average_rating": round(avg_r, 2),
                            "review_count": len(grp),
                        },
                        title=f"Low rating on {sku} ({avg_r:.2f} stars)",
                        description=f"Product '{sku}' averages {avg_r:.2f} stars across {len(grp)} reviews (benchmark >= 3.0).",
                        rule_reason=f"Mean review rating {avg_r:.2f} across {len(grp)} reviews fell below 3.00 stars.",
                        detector="detect_ecommerce_review_rating_drops",
                        unit="stars",
                        reference_value=4.0,
                        threshold=3.0,
                        metric_value=round(avg_r, 2),
                        row_index=row_ref,
                        is_grouped=True,
                        affected_count=len(refs),
                        affected_records=refs,
                        source_summary=_format_source_summary(refs, first_row),
                    )
                )

    return anomalies


def detect_ecommerce_negative_stock(df: pd.DataFrame) -> List[AnomalyRecord]:
    """Detect oversold / negative inventory observations in e-commerce datasets."""
    anomalies: List[AnomalyRecord] = []
    if df is None or df.empty:
        return anomalies

    attrs = getattr(df, "attrs", {}) or {}
    qty_col = next(
        (c for c in ("stock_qty", "stock_quantity", "inventory_quantity", "available_quantity") if c in df.columns and df[c].notna().any()),
        None,
    )
    if not qty_col:
        return anomalies

    clean_df = _dedupe_ecommerce_rows(df)
    clean_df["_stk"] = pd.to_numeric(clean_df[qty_col], errors="coerce")
    neg_rows = clean_df[clean_df["_stk"].notna() & (clean_df["_stk"] < 0)]

    for idx, row in neg_rows.iterrows():
        stk_val = float(row["_stk"])
        sku_label = _clean_str(row.get("product_sku") or row.get("product_name") or row.get("variant_id")) or "Unknown SKU"
        ref = _build_record_ref(row, idx, attrs, observed_value=stk_val, unit="units")
        row_ref = ref.source_row or _get_row_ref(row, idx)
        store_id = _row_store_id(row, attrs)
        loc_id = _clean_str(row.get("location_id"))
        finding_id = _make_finding_id(
            "anom_negstk",
            "ecommerce",
            AnomalyType.STOCK_MOVEMENT_MISMATCH,
            [store_id, sku_label, loc_id, f"{stk_val:.2f}"],
        )
        msg = f"Oversold / negative inventory ({stk_val:.0f} units) detected for {sku_label}."
        anomalies.append(
            AnomalyRecord(
                id=finding_id,
                anomaly_type=AnomalyType.STOCK_MOVEMENT_MISMATCH,
                severity=Severity.HIGH if stk_val <= -5 else Severity.MEDIUM,
                metric_name="negative_or_oversold_inventory",
                observed_value=round(stk_val, 2),
                expected_range=">= 0 units",
                statistical_score=round(abs(stk_val), 2),
                method="inventory_stockout_check",
                source_row=row_ref,
                source_file=_clean_str(row.get("source_file")),
                metadata={
                    "product_sku": sku_label,
                    "store_id": store_id,
                    "location_id": loc_id,
                    "stock_quantity": round(stk_val, 2),
                },
                explanation=msg,
                title=f"Negative stock on {sku_label} ({stk_val:.0f} units)",
                description=msg,
                rule_reason=f"Inventory count ({stk_val:.0f} units) in column '{qty_col}' is negative.",
                detector="detect_ecommerce_negative_stock",
                unit="units",
                reference_value=0.0,
                threshold=0.0,
                metric_value=round(stk_val, 2),
                row_index=row_ref,
                is_grouped=False,
                affected_count=1,
                affected_records=[ref],
                source_summary=_format_source_summary([ref], row),
            )
        )
    return anomalies


def _build_scan_coverage(df: pd.DataFrame, domain: str, findings: List[AnomalyRecord]) -> List[AnomalyCheckCoverage]:
    """Compute per-check coverage status and clear reasons for any skipped checks."""
    eff_domain = str(domain or get_default_domain()).strip().lower()
    total_rows = int(len(df)) if df is not None else 0
    flagged_by_detector: Dict[str, int] = {}
    for f in findings:
        d = f.detector or (f.anomaly_type.value if hasattr(f.anomaly_type, "value") else str(f.anomaly_type))
        flagged_by_detector[d] = flagged_by_detector.get(d, 0) + 1

    coverage: List[AnomalyCheckCoverage] = []
    cols = set(df.columns) if df is not None and not df.empty else set()

    def _has_any(candidates: Sequence[str]) -> bool:
        return any(c in cols and df[c].notna().any() for c in candidates)

    # 1. Duplicate & conflicting headers
    if _has_any(("invoice_id", "order_id", "platform_order_id")):
        coverage.append(AnomalyCheckCoverage(
            check_id="duplicate_and_header_integrity",
            label="Duplicate Invoices & Header Conflicts" if eff_domain != "ecommerce" else "Duplicate Orders & Header Conflicts",
            domain=eff_domain,
            status="checked",
            records_checked=total_rows,
            flagged_count=flagged_by_detector.get("detect_duplicate_invoices", 0),
        ))
    else:
        coverage.append(AnomalyCheckCoverage(
            check_id="duplicate_and_header_integrity",
            label="Duplicate Invoices & Header Conflicts" if eff_domain != "ecommerce" else "Duplicate Orders & Header Conflicts",
            domain=eff_domain,
            status="missing_fields",
            records_checked=0,
            missing_columns=["invoice_id" if eff_domain != "ecommerce" else "order_id"],
            reason="Missing invoice or order identifier column.",
        ))

    # 2. Transaction spikes
    amt_col = next((c for c in ("amount", "sale_amount", "order_total_price", "gross_amount") if c in cols and df[c].notna().any()), None)
    if not amt_col:
        coverage.append(AnomalyCheckCoverage(
            check_id="transaction_spikes",
            label="Transaction Spikes (Z-Score & IQR)",
            domain=eff_domain,
            status="missing_fields",
            missing_columns=["amount"],
            reason="Missing transaction amount column.",
        ))
    else:
        valid_amt_cnt = int(pd.to_numeric(df[amt_col], errors="coerce").dropna().gt(0).sum())
        if valid_amt_cnt < 4:
            coverage.append(AnomalyCheckCoverage(
                check_id="transaction_spikes",
                label="Transaction Spikes (Z-Score & IQR)",
                domain=eff_domain,
                status="insufficient_data",
                records_checked=valid_amt_cnt,
                reason=f"Needs at least 4 positive transactions/orders for Z-score and IQR comparison (found {valid_amt_cnt}).",
            ))
        else:
            coverage.append(AnomalyCheckCoverage(
                check_id="transaction_spikes",
                label="Transaction Spikes (Z-Score & IQR)",
                domain=eff_domain,
                status="checked",
                records_checked=valid_amt_cnt,
                flagged_count=flagged_by_detector.get("detect_transaction_spikes", 0),
            ))

    # 3. Abnormal refunds
    has_ref_fields = _has_any((
        "refund_amount", "amount", "txn_type", "_extra.txn_type",
        "is_returned", "_extra.is_returned", "financial_status", "_extra.financial_status",
        "return_status", "_extra.return_status",
    ))
    has_group_fields = _has_any(("customer_id", "cashier", "cashier_name", "product_id", "product_sku"))
    if not has_ref_fields or not has_group_fields:
        missing = []
        if not has_ref_fields:
            missing.append("refund_amount / amount")
        if not has_group_fields:
            missing.append("customer_id / cashier / product_id")
        coverage.append(AnomalyCheckCoverage(
            check_id="abnormal_refunds",
            label="Abnormal Refund Patterns",
            domain=eff_domain,
            status="missing_fields",
            missing_columns=missing,
            reason=f"Missing required columns for peer refund check: {', '.join(missing)}.",
        ))
    else:
        coverage.append(AnomalyCheckCoverage(
            check_id="abnormal_refunds",
            label="Abnormal Refund Patterns",
            domain=eff_domain,
            status="checked",
            records_checked=total_rows,
            flagged_count=flagged_by_detector.get("detect_abnormal_refund_patterns", 0),
        ))

    # 4. Unusual discounts
    if _has_any(("discount", "discount_amount")):
        coverage.append(AnomalyCheckCoverage(
            check_id="unusual_discounts",
            label="Unusual Discounts",
            domain=eff_domain,
            status="checked",
            records_checked=total_rows,
            flagged_count=flagged_by_detector.get("detect_unusual_discounts", 0),
        ))
    else:
        coverage.append(AnomalyCheckCoverage(
            check_id="unusual_discounts",
            label="Unusual Discounts",
            domain=eff_domain,
            status="missing_fields",
            missing_columns=["discount"],
            reason="Discount column is absent or empty in this source.",
        ))

    # 5. Negative or zero unit price
    if _has_any(("unit_price",)):
        coverage.append(AnomalyCheckCoverage(
            check_id="negative_or_zero_price",
            label="Negative or Zero Unit Price",
            domain=eff_domain,
            status="checked",
            records_checked=total_rows,
            flagged_count=flagged_by_detector.get("detect_negative_or_zero_prices", 0),
        ))
    else:
        coverage.append(AnomalyCheckCoverage(
            check_id="negative_or_zero_price",
            label="Negative or Zero Unit Price",
            domain=eff_domain,
            status="missing_fields",
            missing_columns=["unit_price"],
            reason="Unit price column is absent in this source.",
        ))

    if eff_domain == "pharmacy":
        has_open = _has_any(("opening_stock_qty",))
        has_close = _has_any(("closing_stock_qty",))
        has_prod = _has_any(("product_id",))
        if has_open and has_close and has_prod:
            coverage.append(AnomalyCheckCoverage(
                check_id="stock_movement_mismatch",
                label="Inventory Shrinkage & Stock Movement",
                domain=eff_domain,
                status="checked",
                records_checked=total_rows,
                flagged_count=flagged_by_detector.get("detect_stock_movement_mismatch", 0),
            ))
        else:
            missing = [c for c, ok in (("product_id", has_prod), ("opening_stock_qty", has_open), ("closing_stock_qty", has_close)) if not ok]
            coverage.append(AnomalyCheckCoverage(
                check_id="stock_movement_mismatch",
                label="Inventory Shrinkage & Stock Movement",
                domain=eff_domain,
                status="missing_fields",
                missing_columns=missing,
                reason=f"Requires {', '.join(missing)} to compare opening/closing stock against sales.",
            ))

    if eff_domain == "ecommerce":
        is_mutable_cost_only = (
            "_cost_source" in cols
            and set(df["_cost_source"].dropna().astype(str).str.lower()) == {"mutable_catalog"}
        )
        has_cost = _has_any(("historical_unit_cost", "cost_per_item", "cost", "cogs")) and not is_mutable_cost_only
        has_price = _has_any(("unit_price", "price", "sale_amount", "amount"))
        if has_cost and has_price:
            coverage.append(AnomalyCheckCoverage(
                check_id="margin_erosion",
                label="Margin Erosion (Below-Cost Sales)",
                domain=eff_domain,
                status="checked",
                records_checked=total_rows,
                flagged_count=flagged_by_detector.get("detect_ecommerce_margin_erosion", 0),
            ))
        else:
            coverage.append(AnomalyCheckCoverage(
                check_id="margin_erosion",
                label="Margin Erosion (Below-Cost Sales)",
                domain=eff_domain,
                status="missing_fields",
                missing_columns=["historical_unit_cost"] if not has_cost else ["unit_price"],
                reason=(
                    "Only mutable catalog cost is available; historical order-time unit cost is required."
                    if is_mutable_cost_only
                    else "Historical unit cost or selling price column is missing."
                ),
            ))

        has_ref_ind = any(_row_has_return_indicator(r)[0] for _, r in df.iterrows()) if not df.empty else False
        if _has_any(("refund_amount",)) or has_ref_ind:
            coverage.append(AnomalyCheckCoverage(
                check_id="refund_surge",
                label="Refund & Return Surge",
                domain=eff_domain,
                status="checked",
                records_checked=total_rows,
                flagged_count=flagged_by_detector.get("detect_ecommerce_refund_surges", 0),
                reason="Checked using return status indicator (numeric refund_amount missing)." if (not _has_any(("refund_amount",)) and has_ref_ind) else None,
            ))
        else:
            coverage.append(AnomalyCheckCoverage(
                check_id="refund_surge",
                label="Refund & Return Surge",
                domain=eff_domain,
                status="missing_fields",
                missing_columns=["refund_amount"],
                reason="No refund amount or return indicator column present.",
            ))

        if _has_any(("rating",)) and _has_any(("product_name", "product_sku", "product_id")):
            valid_rev_cnt = int(pd.to_numeric(df["rating"], errors="coerce").dropna().gt(0).sum())
            coverage.append(AnomalyCheckCoverage(
                check_id="review_rating_drop",
                label="Review Rating Drops",
                domain=eff_domain,
                status="checked" if valid_rev_cnt >= 2 else "insufficient_data",
                records_checked=valid_rev_cnt,
                flagged_count=flagged_by_detector.get("detect_ecommerce_review_rating_drops", 0),
                reason=None if valid_rev_cnt >= 2 else "Needs at least 2 rated reviews per product to evaluate rating drops.",
            ))
        else:
            coverage.append(AnomalyCheckCoverage(
                check_id="review_rating_drop",
                label="Review Rating Drops",
                domain=eff_domain,
                status="missing_fields",
                missing_columns=["rating"],
                reason="Product review rating column is not present in this source.",
            ))

        if _has_any(("stock_qty", "stock_quantity", "inventory_quantity", "available_quantity")):
            coverage.append(AnomalyCheckCoverage(
                check_id="negative_or_oversold_inventory",
                label="Negative / Oversold Inventory",
                domain=eff_domain,
                status="checked",
                records_checked=total_rows,
                flagged_count=flagged_by_detector.get("detect_ecommerce_negative_stock", 0),
            ))
        else:
            coverage.append(AnomalyCheckCoverage(
                check_id="negative_or_oversold_inventory",
                label="Negative / Oversold Inventory",
                domain=eff_domain,
                status="missing_fields",
                missing_columns=["stock_qty"],
                reason="Inventory stock quantity column is not present in this source.",
            ))

    return coverage


def detect_all_anomalies(df: pd.DataFrame, domain: Optional[str] = None) -> AnomalyScanResult:
    """
    Master runner: Executes all deterministic statistical detectors, compiles coverage,
    and returns a structured AnomalyScanResult sorted stably by severity, score, and ID.
    """
    effective_domain = str(domain or get_default_domain()).strip().lower()
    if df is None or df.empty:
        cov = _build_scan_coverage(pd.DataFrame(), effective_domain, [])
        reasons = [f"{c.label}: {c.reason}" for c in cov if c.reason]
        return AnomalyScanResult(
            total_anomalies=0,
            by_type={},
            by_severity={},
            anomalies=[],
            domain=effective_domain,
            total_records_scanned=0,
            scan_status="insufficient_data",
            coverage=cov,
            checked_types_count=0,
            skipped_types_count=len(cov),
            insufficient_data_reasons=reasons or ["No records matched the active scope or filters."],
        )

    all_anomalies: List[AnomalyRecord] = []

    all_anomalies.extend(detect_duplicate_invoices(df, domain=effective_domain))
    all_anomalies.extend(detect_transaction_spikes(df, domain=effective_domain))
    all_anomalies.extend(detect_abnormal_refund_patterns(df, domain=effective_domain))
    all_anomalies.extend(detect_unusual_discounts(df, domain=effective_domain))
    all_anomalies.extend(detect_negative_or_zero_prices(df, domain=effective_domain))

    if effective_domain == "pharmacy":
        all_anomalies.extend(detect_stock_movement_mismatch(df, domain=effective_domain))
    elif effective_domain == "ecommerce":
        all_anomalies.extend(detect_ecommerce_margin_erosion(df))
        all_anomalies.extend(detect_ecommerce_refund_surges(df))
        all_anomalies.extend(detect_ecommerce_review_rating_drops(df))
        all_anomalies.extend(detect_stock_movement_mismatch(df, domain=effective_domain))
        all_anomalies.extend(detect_ecommerce_negative_stock(df))

    # Stable deterministic sort: severity -> statistical score -> observed value -> type -> id
    all_anomalies.sort(
        key=lambda a: (
            _SEVERITY_ORDER.get(a.severity, 3),
            -(abs(a.statistical_score) if isinstance(a.statistical_score, (int, float)) else 0.0),
            -(abs(_safe_float(a.observed_value) or 0.0)),
            a.anomaly_type.value if hasattr(a.anomaly_type, "value") else str(a.anomaly_type),
            str(a.id),
        )
    )

    by_type: Dict[str, int] = {}
    by_severity: Dict[str, int] = {}
    for a in all_anomalies:
        t_key = a.anomaly_type.value if hasattr(a.anomaly_type, "value") else str(a.anomaly_type)
        s_key = a.severity.value if hasattr(a.severity, "value") else str(a.severity)
        by_type[t_key] = by_type.get(t_key, 0) + 1
        by_severity[s_key] = by_severity.get(s_key, 0) + 1

    coverage = _build_scan_coverage(df, effective_domain, all_anomalies)
    checked_count = sum(1 for c in coverage if c.status == "checked")
    skipped_count = sum(1 for c in coverage if c.status != "checked")
    insufficient_reasons = [f"{c.label}: {c.reason}" for c in coverage if c.status != "checked" and c.reason]

    if checked_count == 0:
        scan_status = "insufficient_data"
    elif skipped_count > 0:
        scan_status = "partial_coverage"
    else:
        scan_status = "completed"

    return AnomalyScanResult(
        total_anomalies=len(all_anomalies),
        by_type=by_type,
        by_severity=by_severity,
        anomalies=all_anomalies,
        domain=effective_domain,
        total_records_scanned=int(len(df)),
        scan_status=scan_status,
        coverage=coverage,
        checked_types_count=checked_count,
        skipped_types_count=skipped_count,
        insufficient_data_reasons=insufficient_reasons,
    )
