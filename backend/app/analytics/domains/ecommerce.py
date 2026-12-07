"""
E-Commerce Store Analytics — DomainPack KPIs on the Module 6.6 KPI engine.

Provides deterministic, pure-pandas + exact Decimal e-commerce KPIs covering:
  1. Financials & Orders: GMV, Net Sales, Total Orders, Average Order Value (AOV),
     Discounts, Tax, Shipping, Collected Cash, Total Refunds, Merchandise Refunds,
     Unallocated Order Refunds, Refunded Order %, Refund Rate %, COGS, Gross Profit & Margin %.
  2. Customer & Fulfillment: Unique Customers, Repeat Customer Rate %, Avg Items Per Order,
     Order Status Breakdown, Payment Gateway Breakdown, Fulfillment Metrics.
  3. Product & Inventory Velocity: Units Sold by SKU, Top Products, Category Revenue Mix,
     Inventory Velocity, Sell-Through Rate %, Slow Moving SKUs.
  4. Reviews & Sentiment: Review Count, Average Customer Rating (1-5), Rating Distribution,
     Positive Review Share % (>= 4 stars).

Contract:
  * Deterministic pure pandas + Decimal(ROUND_HALF_UP). No LLM involvement.
  * Offline, CPU-only, no network.
  * Currency-aware: enforces single-currency aggregation and binds actual currency unit.
  * Grain-aware: never merges stores by display order number, never joins on ambiguous SKU,
    never uses mutable catalog cost as historical cost, and never multiplies header totals across lines.
  * Every result is a `KPIResult` with full `Provenance` back to `source_row`.
  * A figure that cannot be computed is `unavailable` with an explicit reason.
"""

from __future__ import annotations

import json
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
from typing import Dict, List, Optional, Tuple, Any
import numpy as np
import pandas as pd

from app.analytics.filters import KPIFilters, apply_filters
from app.analytics.kpi import build_provenance
from app.analytics.models import (
    KPIResult,
    Period,
    Provenance,
    STATUS_OK,
    STATUS_UNAVAILABLE,
    UNIT_COUNT,
    UNIT_CURRENCY,
    UNIT_PERCENT,
    unavailable,
)

_QUANT_2 = Decimal("0.01")
_ZERO = Decimal("0.00")
_HUNDRED = Decimal("100.00")

_INELIGIBLE_PAYMENT_STATUSES = frozenset({
    "pending", "voided", "void", "cancelled", "canceled", "draft", "unpaid", "expired", "declined",
})
_INELIGIBLE_FULFILLMENT_STATUSES = frozenset({
    "cancelled", "canceled", "void", "voided", "draft", "test",
})
_NON_SALE_TXN_TYPES = frozenset({
    "refund", "refunds", "return", "returns", "inventory", "review", "catalog", "expense", "purchase",
})
_NON_SALE_GRAINS = frozenset({
    "refund_event", "refund_line", "product_variant", "inventory_observation", "review",
})
_GUEST_CUSTOMER_TOKENS = frozenset({
    "", "nan", "none", "null", "n/a", "na", "-", "guest", "anonymous", "walk-in", "walkin", "unknown",
})
_INVALID_ID_TOKENS = frozenset({
    "", "nan", "none", "null", "n/a", "na", "-", "undefined",
})


# ---------------------------------------------------------------------------
# Decimal & Currency Helpers
# ---------------------------------------------------------------------------

def _to_dec(val: Any) -> Decimal:
    """Convert a numeric or string value to exact Decimal, defaulting to 0.00 on NaN/invalid."""
    if val is None or pd.isna(val):
        return _ZERO
    if isinstance(val, Decimal):
        return val
    if isinstance(val, (int, np.integer)):
        return Decimal(int(val))
    if isinstance(val, (float, np.floating)):
        if np.isnan(val) or np.isinf(val):
            return _ZERO
        return Decimal(str(round(float(val), 6)))
    s = str(val).strip().replace(",", "")
    if not s or s.lower() in _INVALID_ID_TOKENS:
        return _ZERO
    try:
        return Decimal(s)
    except (InvalidOperation, ValueError):
        return _ZERO


def _dec_sum(series: pd.Series) -> Decimal:
    """Exact Decimal sum over a pandas Series."""
    total = _ZERO
    for v in series.dropna():
        total += _to_dec(v)
    return total


def _round_dec(val: Decimal) -> float:
    """Round a Decimal to 2 decimal places using ROUND_HALF_UP and return float for JSON."""
    return float(val.quantize(_QUANT_2, rounding=ROUND_HALF_UP))


def _safe_numeric(series: pd.Series) -> pd.Series:
    """Coerce series to float, filling NaNs with 0.0."""
    return pd.to_numeric(series, errors="coerce").fillna(0.0)


def _resolve_currency(df: pd.DataFrame, mask: Optional[pd.Series] = None) -> Tuple[Optional[str], Optional[str]]:
    """
    Determine the active currency for the slice.
    Returns (currency_code, error_reason).
    If multiple distinct currencies exist in the contributing slice, returns (None, reason)
    so the caller abstains rather than summing across currencies.
    """
    sub = df.loc[mask] if (mask is not None and not df.empty) else df
    codes: set[str] = set()
    known_rows = pd.Series(False, index=sub.index, dtype=bool)
    for col in ("currency", "order_currency"):
        if col in sub.columns:
            vals = (
                sub[col]
                .dropna()
                .astype(str)
                .str.strip()
                .str.upper()
            )
            valid = vals.str.fullmatch(r"[A-Z]{3}") & ~vals.str.lower().isin(_INVALID_ID_TOKENS)
            codes.update(vals.loc[valid].unique())
            known_rows.loc[vals.index[valid]] = True

    if len(codes) > 1:
        sorted_codes = ", ".join(sorted(codes))
        return None, f"Mixed currencies detected ({sorted_codes}); filter to a single currency before aggregating"
    if len(codes) == 1:
        if df.attrs.get("commerce_multisource") and not known_rows.all():
            return None, "Some contributing sources have an unspecified currency; confirm their currency before combining money values"
        return next(iter(codes)), None

    # Check DataFrame-level currency attributes
    attr_curr = df.attrs.get("source_currency") or df.attrs.get("store_currency")
    if attr_curr == "MIXED":
        return None, "Mixed currencies detected in source headers; filter to a single currency"
    if attr_curr and str(attr_curr).strip().upper() not in ("", "NONE", "NAN"):
        return str(attr_curr).strip().upper(), None

    return "amount (currency unspecified)", None


def _period_from_df(df: pd.DataFrame, mask: pd.Series, date_col: str = "date") -> Optional[Period]:
    """Compute actual observed Period(start, end) from contributing rows."""
    sub = df.loc[mask] if not df.empty else df
    for col in (date_col, "order_date", "date", "refund_date", "review_date", "observed_at"):
        if col in sub.columns:
            dates = pd.to_datetime(sub[col], errors="coerce").dropna()
            if not dates.empty:
                return Period(
                    start=dates.min().strftime("%Y-%m-%d"),
                    end=dates.max().strftime("%Y-%m-%d"),
                )
    return None


def _timezone_note(df: pd.DataFrame) -> List[str]:
    tz = df.attrs.get("store_timezone")
    if tz:
        return [f"Reporting timezone: {tz}"]
    if "store_timezone" in df.columns and df["store_timezone"].notna().any():
        tz_vals = sorted(set(df["store_timezone"].dropna().astype(str).str.strip()))
        if tz_vals:
            return [f"Reporting timezone: {', '.join(tz_vals)}"]
    return []


def _apply_ecommerce_option_filters(
    df: pd.DataFrame, filters: KPIFilters
) -> Tuple[pd.DataFrame, List[str]]:
    """
    Apply e-commerce-specific dimension filters carried in `filters.options`
    (such as `store_id`, `product_sku`, `variant_id`, `shipping_city`, `payment_gateway`,
    `fulfillment_status`, `payment_status`, `currency`) without adding domain nouns to `filters.py`.
    """
    if df.empty or not filters.options:
        return df, []

    mask = pd.Series(True, index=df.index, dtype=bool)
    notes: List[str] = []

    option_col_map = (
        ("store_id", ("store_id",)),
        ("product_sku", ("product_sku", "sku")),
        ("variant_id", ("variant_id",)),
        ("product_name", ("product_name", "product_id")),
        ("shipping_city", ("shipping_city",)),
        ("shipping_country", ("shipping_country",)),
        ("payment_gateway", ("payment_gateway", "payment_method")),
        ("fulfillment_status", ("fulfillment_status", "status")),
        ("payment_status", ("payment_status", "financial_status")),
        ("currency", ("currency", "order_currency")),
    )
    for opt_key, cand_cols in option_col_map:
        wanted = filters.options.get(opt_key)
        if wanted is None or str(wanted).strip() == "":
            continue
        col_found = next((c for c in cand_cols if c in df.columns and df[c].notna().any()), None)
        if col_found is None:
            notes.append(f"Filter '{opt_key}={wanted}' requested, but column is absent in dataset")
            continue
        w_str = str(wanted).strip().casefold()
        col_s = df[col_found].fillna("").astype(str).str.strip().str.casefold()
        if opt_key in ("product_sku", "variant_id", "store_id", "currency"):
            mask &= col_s == w_str
        else:
            mask &= (col_s == w_str) | col_s.str.contains(w_str, regex=False)
        notes.append(f"Filtered by {opt_key} = {wanted}")

    return df.loc[mask], notes


def _filter_ecommerce_df(
    df: pd.DataFrame, filters: KPIFilters
) -> Tuple[pd.DataFrame, List[str]]:
    """Apply both standard KPIFilters and e-commerce option filters."""
    filtered_df, notes = apply_filters(df, filters)
    filtered_df, opt_notes = _apply_ecommerce_option_filters(filtered_df, filters)
    return filtered_df, list(notes) + opt_notes


# ---------------------------------------------------------------------------
# Eligibility & Grain Helpers
# ---------------------------------------------------------------------------

def _get_sale_mask(df: pd.DataFrame) -> Tuple[pd.Series, List[str]]:
    """
    Boolean mask for rows representing eligible sales / orders.
    Excludes:
      - non-sale record_grain (refund_event, refund_line, product_variant, inventory_observation, review)
      - non-sale txn_type (refund, return, inventory, review, expense, purchase)
      - test orders (is_test == True)
      - cancelled/void/pending/draft orders
    Returns (mask, exclusion_notes).
    """
    if df.empty:
        return pd.Series(False, index=df.index, dtype=bool), []

    mask = pd.Series(True, index=df.index, dtype=bool)
    notes: List[str] = []

    if "record_grain" in df.columns:
        grain = df["record_grain"].fillna("").astype(str).str.strip().str.lower()
        non_sale_grain = grain.isin(_NON_SALE_GRAINS)
        if non_sale_grain.any():
            mask &= ~non_sale_grain

    if "txn_type" in set(df.columns):
        txn = df["txn_type"].fillna("").astype(str).str.strip().str.lower()
        non_sale_txn = txn.isin(_NON_SALE_TXN_TYPES)
        if non_sale_txn.any():
            mask &= ~non_sale_txn

    if "is_test" in df.columns:
        test_flag = df["is_test"].fillna("").astype(str).str.strip().str.lower().isin(
            {"true", "1", "yes", "y", "test"}
        ) | (df["is_test"] == True)  # noqa: E712
        test_OnSale = mask & test_flag
        if test_OnSale.any():
            notes.append(f"Excluded {int(test_OnSale.sum())} test order row(s)")
            mask &= ~test_flag

    if "cancelled_at" in df.columns:
        canc_val = df["cancelled_at"].fillna("").astype(str).str.strip().str.lower()
        has_canc = df["cancelled_at"].notna() & (~canc_val.isin(_INVALID_ID_TOKENS))
        canc_on_sale = mask & has_canc
        if canc_on_sale.any():
            notes.append(f"Excluded {int(canc_on_sale.sum())} cancelled order row(s) (cancelled_at present)")
            mask &= ~has_canc

    for status_col in ("payment_status", "financial_status"):
        if status_col in df.columns:
            st = df[status_col].fillna("").astype(str).str.strip().str.lower()
            ineligible = st.isin(_INELIGIBLE_PAYMENT_STATUSES)
            inel_on_sale = mask & ineligible
            if inel_on_sale.any():
                statuses_found = sorted(set(st[inel_on_sale]))
                notes.append(
                    f"Excluded {int(inel_on_sale.sum())} row(s) with ineligible {status_col} ({', '.join(statuses_found)})"
                )
                mask &= ~ineligible

    for f_col in ("fulfillment_status", "status"):
        if f_col in df.columns:
            fst = df[f_col].fillna("").astype(str).str.strip().str.lower()
            inel_f = fst.isin(_INELIGIBLE_FULFILLMENT_STATUSES)
            inel_f_on_sale = mask & inel_f
            if inel_f_on_sale.any():
                notes.append(
                    f"Excluded {int(inel_f_on_sale.sum())} row(s) with ineligible {f_col}"
                )
                mask &= ~inel_f

    return mask, notes


def _order_key_series(df: pd.DataFrame) -> Tuple[Optional[pd.Series], List[str], List[str]]:
    """
    Build a store-scoped immutable order identity Series for counting/deduplicating orders.
    Never merges two stores that happen to share a display order number (#1001).
    Returns (order_key_series_or_None, columns_used, assumptions).
    """
    id_col = None
    for cand in ("platform_order_id", "order_id", "invoice_id", "display_number"):
        if cand in df.columns:
            s = df[cand].fillna("").astype(str).str.strip()
            if (~s.str.lower().isin(_INVALID_ID_TOKENS)).any():
                id_col = cand
                break

    if id_col is None:
        return None, [], []

    raw_id = df[id_col].fillna("").astype(str).str.strip()
    valid_mask = ~raw_id.str.lower().isin(_INVALID_ID_TOKENS)
    cols_used = [id_col]
    notes: List[str] = []

    if "store_id" in df.columns:
        store_s = df["store_id"].fillna("").astype(str).str.strip()
        if (~store_s.str.lower().isin(_INVALID_ID_TOKENS)).any():
            cols_used.insert(0, "store_id")
            combined = store_s.where(~store_s.str.lower().isin(_INVALID_ID_TOKENS), "default_store") + "::" + raw_id
            return combined.where(valid_mask, None), cols_used, notes

    return raw_id.where(valid_mask, None), cols_used, notes


def _is_order_header_only(df: pd.DataFrame) -> bool:
    """True when the dataset contains only order-header grain without product/SKU line items."""
    if "record_grain" in df.columns:
        grains = set(df["record_grain"].dropna().astype(str).str.strip().str.lower())
        if grains and grains == {"order_header"}:
            return True
    line_cols = ("product_sku", "product_name", "variant_id", "line_id", "shopify_line_item_id")
    for c in line_cols:
        if c in df.columns:
            vals = df[c].fillna("").astype(str).str.strip().str.lower()
            if (~vals.isin(_INVALID_ID_TOKENS)).any():
                return False
    return True


def _dedup_order_headers(sales: pd.DataFrame) -> Tuple[pd.DataFrame, List[str], List[str]]:
    """
    Return one row per distinct order so header-level columns (like order_total_price,
    order_total_shipping, order_total_tax, order_total_discounts) are never multiplied
    across line items.
    """
    order_keys, key_cols, notes = _order_key_series(sales)
    if order_keys is None:
        return sales, [], ["No order_id column present; treating each row as an order header"]
    temp = sales.copy()
    temp["_ecom_order_key"] = order_keys
    valid = temp[temp["_ecom_order_key"].notna()]
    deduped = valid.drop_duplicates(subset=["_ecom_order_key"], keep="first")
    return deduped, key_cols, notes


# ---------------------------------------------------------------------------
# 1. Financial & Sales KPIs
# ---------------------------------------------------------------------------

def gmv(df: pd.DataFrame, filters: KPIFilters, domain: str = "ecommerce") -> KPIResult:
    """Gross Merchandise Value (GMV): Total merchandise sales before discounts, refunds, and returns."""
    filtered_df, filter_notes = _filter_ecommerce_df(df, filters)
    sale_mask, elig_notes = _get_sale_mask(filtered_df)
    sales = filtered_df[sale_mask]

    formula = "Sum of gross merchandise value before discounts and refunds over eligible orders"
    name = "Gross Merchandise Value (GMV)"
    assumptions = list(filter_notes) + elig_notes + _timezone_note(df)

    curr, curr_err = _resolve_currency(filtered_df, sale_mask if sale_mask.any() else None)
    if curr_err:
        return unavailable("gmv", name, UNIT_CURRENCY, formula, curr_err,
                           build_provenance(filtered_df, sale_mask, filters, [], assumptions))

    if sales.empty:
        return unavailable("gmv", name, curr or UNIT_CURRENCY, formula, "No eligible sales or order records found",
                           build_provenance(filtered_df, sale_mask, filters, [], assumptions))

    col_used: List[str] = []
    if "gross_amount" in sales.columns and sales["gross_amount"].notna().any():
        total_val = _dec_sum(sales["gross_amount"])
        col_used = ["gross_amount"]
    elif "sale_amount" in sales.columns and sales["sale_amount"].notna().any():
        total_val = _dec_sum(sales["sale_amount"])
        col_used = ["sale_amount"]
    elif "amount" in sales.columns and sales["amount"].notna().any():
        total_val = _dec_sum(sales["amount"])
        col_used = ["amount"]
    elif "order_subtotal_price" in sales.columns and sales["order_subtotal_price"].notna().any():
        dedup, kcols, knotes = _dedup_order_headers(sales)
        total_val = _dec_sum(dedup["order_subtotal_price"])
        col_used = kcols + ["order_subtotal_price"]
        assumptions.extend(knotes)
        assumptions.append("Used deduplicated order_subtotal_price at order header grain")
    elif "order_total_price" in sales.columns and sales["order_total_price"].notna().any():
        dedup, kcols, knotes = _dedup_order_headers(sales)
        total_val = _dec_sum(dedup["order_total_price"])
        col_used = kcols + ["order_total_price"]
        assumptions.extend(knotes)
        assumptions.append("Used deduplicated order_total_price at order header grain")
    elif "quantity" in sales.columns and "unit_price" in sales.columns:
        total_val = _ZERO
        for _, r in sales.iterrows():
            total_val += _to_dec(r.get("quantity")) * _to_dec(r.get("unit_price"))
        col_used = ["quantity", "unit_price"]
        assumptions.append("Computed GMV from quantity * unit_price as gross_amount was missing")
    if not col_used:
        return unavailable("gmv", name, curr or UNIT_CURRENCY, formula,
                           "Missing sale amount or price/quantity columns",
                           build_provenance(filtered_df, sale_mask, filters, [], assumptions))

    prov = build_provenance(filtered_df, sale_mask, filters, col_used, assumptions)
    return KPIResult(
        key="gmv",
        name=name,
        value=_round_dec(total_val),
        unit=curr or UNIT_CURRENCY,
        formula=formula,
        status=STATUS_OK,
        period=_period_from_df(filtered_df, sale_mask),
        provenance=prov,
    )


def total_discounts_applied(df: pd.DataFrame, filters: KPIFilters, domain: str = "ecommerce") -> KPIResult:
    """Total discount coupons and promotions granted on eligible orders."""
    filtered_df, filter_notes = _filter_ecommerce_df(df, filters)
    sale_mask, elig_notes = _get_sale_mask(filtered_df)
    sales = filtered_df.loc[sale_mask]

    formula = "Sum of discount_amount over eligible orders"
    name = "Total Discounts Granted"
    assumptions = list(filter_notes) + elig_notes + _timezone_note(df)

    curr, curr_err = _resolve_currency(filtered_df, sale_mask if sale_mask.any() else None)
    if curr_err:
        return unavailable("total_discounts_applied", name, UNIT_CURRENCY, formula, curr_err,
                           build_provenance(filtered_df, sale_mask, filters, [], assumptions))

    if sales.empty:
        return unavailable("total_discounts_applied", name, curr or UNIT_CURRENCY, formula,
                           "No eligible sales records found",
                           build_provenance(filtered_df, sale_mask, filters, [], assumptions))

    disc_col = None
    for cand in ("discount_amount", "discount"):
        if cand in sales.columns and sales[cand].notna().any():
            disc_col = cand
            break

    if disc_col:
        total_disc = _dec_sum(sales[disc_col])
        cols_used = [disc_col]
    elif "order_total_discounts" in sales.columns and sales["order_total_discounts"].notna().any():
        dedup, kcols, knotes = _dedup_order_headers(sales)
        total_disc = _dec_sum(dedup["order_total_discounts"])
        cols_used = kcols + ["order_total_discounts"]
        assumptions.extend(knotes)
        assumptions.append("Summed order_total_discounts deduplicated at order header grain")
    else:
        return unavailable("total_discounts_applied", name, curr or UNIT_CURRENCY, formula,
                           "No discount column found in dataset",
                           build_provenance(filtered_df, sale_mask, filters, [], assumptions))

    prov = build_provenance(filtered_df, sale_mask, filters, cols_used, assumptions)
    return KPIResult(
        key="total_discounts_applied",
        name=name,
        value=_round_dec(total_disc),
        unit=curr or UNIT_CURRENCY,
        formula=formula,
        status=STATUS_OK,
        period=_period_from_df(filtered_df, sale_mask),
        provenance=prov,
    )


def _compute_refund_components(
    df: pd.DataFrame,
    filtered_df: pd.DataFrame,
    filters: KPIFilters,
) -> Tuple[Decimal, Decimal, Decimal, Decimal, Decimal, pd.Series, List[str], List[str]]:
    """
    Decompose refunds into:
      (total_refund, merchandise_refund, unallocated_refund, shipping_refund, tax_refund,
       contributing_mask, columns_used, assumptions)
    Distinguishes order cohort date vs refund event date when `refund_events_json` or
    `refund_date` is present and `filters.option("date_basis") == "refund_date"`.
    """
    assumptions: List[str] = []
    cols_used: List[str] = []
    date_basis = str(filters.option("date_basis", "order_cohort")).lower()

    # 1. Check if standalone refund rows exist in filtered_df
    has_refund_grain = False
    refund_row_mask = pd.Series(False, index=filtered_df.index, dtype=bool)
    if "record_grain" in filtered_df.columns:
        rg = filtered_df["record_grain"].fillna("").astype(str).str.strip().str.lower()
        refund_row_mask |= rg.isin({"refund_event", "refund_line"})
        has_refund_grain = bool(refund_row_mask.any())
    if "txn_type" in filtered_df.columns:
        tt = filtered_df["txn_type"].fillna("").astype(str).str.strip().str.lower()
        refund_row_mask |= tt.isin({"refund", "refunds", "return", "returns"})

    # 2. Check if date_basis == "refund_date" and refund_events_json or refund_date exists on full df
    if date_basis == "refund_date" and "refund_events_json" in df.columns and df["refund_events_json"].notna().any():
        dedup, kcols, _ = _dedup_order_headers(df)
        cols_used.extend(kcols + ["refund_events_json"])
        merch = _ZERO
        unalloc = _ZERO
        ship_ref = _ZERO
        tax_ref = _ZERO
        start_ts = pd.to_datetime(filters.date_from, errors="coerce") if filters.date_from else None
        end_ts = (pd.to_datetime(filters.date_to, errors="coerce") + pd.Timedelta(days=1)) if filters.date_to else None
        matched_orders: set[str] = set()
        for _, r in dedup.iterrows():
            raw_json = r.get("refund_events_json")
            if not raw_json or pd.isna(raw_json):
                continue
            try:
                events = json.loads(str(raw_json))
            except Exception:
                continue
            for ev in events:
                ev_dt = pd.to_datetime(ev.get("created_at"), errors="coerce")
                if pd.notna(ev_dt) and ev_dt.tzinfo is not None:
                    ev_dt = ev_dt.tz_convert("UTC").tz_localize(None)
                if start_ts is not None and pd.notna(start_ts) and (pd.isna(ev_dt) or ev_dt < start_ts):
                    continue
                if end_ts is not None and pd.notna(end_ts) and (pd.isna(ev_dt) or ev_dt >= end_ts):
                    continue
                m_amt = _to_dec(ev.get("merchandise_amount"))
                u_amt = _to_dec(ev.get("unallocated_amount"))
                s_amt = _to_dec(ev.get("shipping_amount"))
                t_amt = _to_dec(ev.get("tax_amount"))
                tot_amt = _to_dec(ev.get("total_refunded"))
                if m_amt == _ZERO and u_amt == _ZERO and tot_amt > _ZERO:
                    m_amt = tot_amt
                merch += m_amt
                unalloc += u_amt
                ship_ref += s_amt
                tax_ref += t_amt
                matched_orders.add(str(r.get("_ecom_order_key") or r.get("order_id") or ""))
        total_ref = merch + unalloc + ship_ref + tax_ref
        assumptions.append("Computed refunds by refund event effective timestamp (date_basis=refund_date)")
        mask = pd.Series(True, index=filtered_df.index, dtype=bool)
        return total_ref, merch, unalloc, ship_ref, tax_ref, mask, cols_used, assumptions

    # 3. Standard order-cohort / table refund calculation
    merch = _ZERO
    unalloc = _ZERO
    ship_ref = _ZERO
    tax_ref = _ZERO
    total_ref = _ZERO
    contrib_mask = pd.Series(False, index=filtered_df.index, dtype=bool)

    if has_refund_grain:
        ref_df = filtered_df[refund_row_mask]
        if "refund_id" in ref_df:
            grains = ref_df["record_grain"].astype("string").str.strip().str.lower()
            refund_keys = [c for c in ("store_id", "refund_id") if c in ref_df]
            line_mask = grains.eq("refund_line").fillna(False)
            events = ref_df.loc[grains.eq("refund_event")].dropna(subset=refund_keys)
            if line_mask.any() and not events.empty:
                ref_df = ref_df.copy()
                row_keys = pd.MultiIndex.from_frame(ref_df[refund_keys])
                for component in ("refund_amount", "merchandise_refund_amount", "shipping_refund_amount", "tax_refund_amount",
                                  "unallocated_order_refund_amount", "unallocated_refund_amount", "order_adjustment_amount"):
                    if component in events:
                        known_events = pd.MultiIndex.from_frame(events.loc[events[component].notna(), refund_keys])
                        ref_df.loc[line_mask & row_keys.isin(known_events), component] = pd.NA
                assumptions.append("Used event-level amounts where recorded, with linked line allocations for missing components")
        if "merchandise_refund_amount" in ref_df.columns and ref_df["merchandise_refund_amount"].notna().any():
            merch += _dec_sum(ref_df["merchandise_refund_amount"].abs())
            cols_used.append("merchandise_refund_amount")
        if "unallocated_order_refund_amount" in ref_df.columns and ref_df["unallocated_order_refund_amount"].notna().any():
            unalloc += _dec_sum(ref_df["unallocated_order_refund_amount"].abs())
            cols_used.append("unallocated_order_refund_amount")
        elif "unallocated_refund_amount" in ref_df.columns and ref_df["unallocated_refund_amount"].notna().any():
            unalloc += _dec_sum(ref_df["unallocated_refund_amount"].abs())
            cols_used.append("unallocated_refund_amount")
        elif "order_adjustment_amount" in ref_df.columns and ref_df["order_adjustment_amount"].notna().any():
            unalloc += _dec_sum(ref_df["order_adjustment_amount"].abs())
            cols_used.append("order_adjustment_amount")
        if "shipping_refund_amount" in ref_df.columns and ref_df["shipping_refund_amount"].notna().any():
            ship_ref += _dec_sum(ref_df["shipping_refund_amount"].abs())
            cols_used.append("shipping_refund_amount")
        if "tax_refund_amount" in ref_df.columns and ref_df["tax_refund_amount"].notna().any():
            tax_ref += _dec_sum(ref_df["tax_refund_amount"].abs())
            cols_used.append("tax_refund_amount")
        if "refund_amount" in ref_df.columns and ref_df["refund_amount"].notna().any():
            r_sum = _dec_sum(ref_df["refund_amount"].abs())
            cols_used.append("refund_amount")
            if merch + unalloc + ship_ref + tax_ref == _ZERO:
                merch = r_sum
                total_ref = r_sum
            else:
                total_ref = max(r_sum, merch + unalloc + ship_ref + tax_ref)
        else:
            total_ref = merch + unalloc + ship_ref + tax_ref
        contrib_mask |= refund_row_mask
        return total_ref, merch, unalloc, ship_ref, tax_ref, contrib_mask, cols_used, assumptions

    # 4. Refunds stored on order/line rows
    sale_mask, _ = _get_sale_mask(filtered_df)
    sales = filtered_df[sale_mask]
    has_merch_col = "merchandise_refund_amount" in sales.columns and sales["merchandise_refund_amount"].notna().any()
    has_unalloc_col = "unallocated_order_refund_amount" in sales.columns and sales["unallocated_order_refund_amount"].notna().any()
    has_ship_ref = "shipping_refund_amount" in sales.columns and sales["shipping_refund_amount"].notna().any()
    has_tax_ref = "tax_refund_amount" in sales.columns and sales["tax_refund_amount"].notna().any()

    if has_merch_col or has_unalloc_col:
        if has_merch_col:
            merch = _dec_sum(sales["merchandise_refund_amount"].abs())
            cols_used.append("merchandise_refund_amount")
            contrib_mask |= sale_mask & (_safe_numeric(filtered_df["merchandise_refund_amount"]).abs() > 0)
        if has_unalloc_col:
            unalloc = _dec_sum(sales["unallocated_order_refund_amount"].abs())
            cols_used.append("unallocated_order_refund_amount")
            contrib_mask |= sale_mask & (_safe_numeric(filtered_df["unallocated_order_refund_amount"]).abs() > 0)
        if has_ship_ref:
            ship_ref = _dec_sum(sales["shipping_refund_amount"].abs())
            cols_used.append("shipping_refund_amount")
        if has_tax_ref:
            tax_ref = _dec_sum(sales["tax_refund_amount"].abs())
            cols_used.append("tax_refund_amount")
        if "refund_amount" in sales.columns and sales["refund_amount"].notna().any():
            r_sum = _dec_sum(sales["refund_amount"].abs())
            cols_used.append("refund_amount")
            total_ref = max(r_sum, merch + unalloc)
        else:
            total_ref = merch + unalloc
        return total_ref, merch, unalloc, ship_ref, tax_ref, contrib_mask, cols_used, assumptions

    ref_col = None
    for cand in ("refund_amount", "refund"):
        if cand in sales.columns and sales[cand].notna().any():
            ref_col = cand
            break

    if ref_col:
        total_ref = _dec_sum(sales[ref_col].abs())
        merch = total_ref
        cols_used.append(ref_col)
        contrib_mask |= sale_mask & (_safe_numeric(filtered_df[ref_col]).abs() > 0)
    elif "order_refund_amount" in sales.columns and sales["order_refund_amount"].notna().any():
        dedup, kcols, knotes = _dedup_order_headers(sales)
        total_ref = _dec_sum(dedup["order_refund_amount"].abs())
        merch = total_ref
        cols_used.extend(kcols + ["order_refund_amount"])
        assumptions.extend(knotes)
        contrib_mask |= sale_mask & (_safe_numeric(filtered_df["order_refund_amount"]).abs() > 0)
    elif refund_row_mask.any():
        ref_rows = filtered_df[refund_row_mask]
        amt_col = "amount" if "amount" in ref_rows.columns else ("sale_amount" if "sale_amount" in ref_rows.columns else None)
        if amt_col:
            total_ref = _dec_sum(ref_rows[amt_col].abs())
            merch = total_ref
            cols_used.extend(["txn_type", amt_col])
            contrib_mask |= refund_row_mask

    return total_ref, merch, unalloc, ship_ref, tax_ref, contrib_mask, cols_used, assumptions


def _refund_rows_for_date_basis(df: pd.DataFrame, filters: KPIFilters) -> Optional[pd.DataFrame]:
    """Select standalone refund events by event date or their linked order date."""
    from dataclasses import replace

    basis = filters.option("date_basis")
    if basis not in {"refund_date", "order_cohort"} or "record_grain" not in df:
        return None
    refund_mask = df["record_grain"].isin({"refund_event", "refund_line"})
    if not refund_mask.any():
        return None

    if basis == "refund_date":
        refunds = df.loc[refund_mask].copy()
        if "refund_date" in refunds:
            refunds["date"] = refunds["refund_date"].fillna(refunds.get("date", pd.NaT))
        return _filter_ecommerce_df(refunds, filters)[0]

    orders = _filter_ecommerce_df(df.loc[~refund_mask], filters)[0]
    order_mask, _ = _get_sale_mask(orders)
    keys, _, _ = _order_key_series(df)
    if keys is None:
        return df.iloc[0:0]
    selected_order_keys = keys.loc[orders.loc[order_mask].index].dropna()
    undated = replace(filters, date_from=None, date_to=None, year=None, month=None, day=None)
    refunds = df.loc[refund_mask & keys.isin(selected_order_keys)]
    return _filter_ecommerce_df(refunds, undated)[0]


def _has_monetary_refund_evidence(df: pd.DataFrame) -> bool:
    columns = (
        "refund_amount", "refund", "order_refund_amount", "merchandise_refund_amount",
        "shipping_refund_amount", "tax_refund_amount", "unallocated_order_refund_amount",
        "unallocated_refund_amount", "refund_events_json",
    )
    return any(column in df and df[column].notna().any() for column in columns)


def total_refunds_ecom(df: pd.DataFrame, filters: KPIFilters, domain: str = "ecommerce") -> KPIResult:
    """Total refund value across merchandise and unallocated order refund adjustments."""
    filtered_df, filter_notes = _filter_ecommerce_df(df, filters)
    basis_rows = _refund_rows_for_date_basis(df, filters)
    if basis_rows is not None:
        filtered_df = basis_rows
        filter_notes.append(f"Refund date basis: {filters.option('date_basis')}")
    formula = "Sum of merchandise and unallocated order refund amounts"
    name = "Total Refunds"
    basis = filters.option("date_basis")
    if basis in {"refund_date", "order_cohort"}:
        name += " (by refund date)" if basis == "refund_date" else " (by order cohort)"
    has_event_history = "refund_events_json" in df and df["refund_events_json"].notna().any()
    if basis == "refund_date" and basis_rows is None and not has_event_history:
        return unavailable("total_refunds_ecom", name, UNIT_CURRENCY, formula,
                           "Refund event dates are missing from the selected source.")


    if not _has_monetary_refund_evidence(df):
        return unavailable("total_refunds_ecom", name, UNIT_CURRENCY, formula,
                           "No monetary refund evidence is available in the selected source.")

    curr, curr_err = _resolve_currency(filtered_df)
    if curr_err:
        return unavailable("total_refunds_ecom", name, UNIT_CURRENCY, formula, curr_err,
                           build_provenance(filtered_df, pd.Series(False, index=filtered_df.index), filters, [], filter_notes))

    total_ref, merch, unalloc, ship_ref, tax_ref, mask, cols_used, ref_notes = _compute_refund_components(
        df if basis_rows is None else basis_rows, filtered_df, filters
    )
    assumptions = list(filter_notes) + ref_notes + _timezone_note(df)
    prov_mask = mask if mask.any() else pd.Series(True, index=filtered_df.index, dtype=bool)
    prov = build_provenance(filtered_df, prov_mask, filters, cols_used, assumptions)

    breakdown = [
        {"component": "Merchandise Refunds", "amount": _round_dec(merch)},
        {"component": "Unallocated Order Refunds", "amount": _round_dec(unalloc)},
    ]
    if ship_ref > _ZERO:
        breakdown.append({"component": "Shipping Refunds", "amount": _round_dec(ship_ref)})
    if tax_ref > _ZERO:
        breakdown.append({"component": "Tax Refunds", "amount": _round_dec(tax_ref)})

    return KPIResult(
        key="total_refunds_ecom",
        name=name,
        value=_round_dec(total_ref),
        unit=curr or UNIT_CURRENCY,
        formula=formula,
        status=STATUS_OK,
        period=_period_from_df(filtered_df, prov_mask),
        breakdown=breakdown,
        breakdown_columns=["component", "amount"],
        provenance=prov,
    )


def merchandise_refunds_ecom(df: pd.DataFrame, filters: KPIFilters, domain: str = "ecommerce") -> KPIResult:
    """Line-allocated merchandise refund value."""
    filtered_df, filter_notes = _filter_ecommerce_df(df, filters)
    formula = "Sum of line-allocated merchandise refund amounts"
    name = "Merchandise Refunds"

    if not _has_monetary_refund_evidence(df):
        return unavailable("merchandise_refunds_ecom", name, UNIT_CURRENCY, formula,
                           "No monetary refund evidence is available in the selected source.")

    curr, curr_err = _resolve_currency(filtered_df)
    if curr_err:
        return unavailable("merchandise_refunds_ecom", name, UNIT_CURRENCY, formula, curr_err)

    _, merch, _, _, _, mask, cols_used, ref_notes = _compute_refund_components(df, filtered_df, filters)
    prov_mask = mask if mask.any() else pd.Series(True, index=filtered_df.index, dtype=bool)
    prov = build_provenance(filtered_df, prov_mask, filters, cols_used, list(filter_notes) + ref_notes)

    return KPIResult(
        key="merchandise_refunds_ecom",
        name=name,
        value=_round_dec(merch),
        unit=curr or UNIT_CURRENCY,
        formula=formula,
        status=STATUS_OK,
        period=_period_from_df(filtered_df, prov_mask),
        provenance=prov,
    )


def unallocated_refunds_ecom(df: pd.DataFrame, filters: KPIFilters, domain: str = "ecommerce") -> KPIResult:
    """Order-level unallocated refund adjustments not tied to specific merchandise lines."""
    filtered_df, filter_notes = _filter_ecommerce_df(df, filters)
    formula = "Sum of unallocated order-level refund adjustments"
    name = "Unallocated Order Refunds"

    if not _has_monetary_refund_evidence(df):
        return unavailable("unallocated_refunds_ecom", name, UNIT_CURRENCY, formula,
                           "No monetary refund evidence is available in the selected source.")

    curr, curr_err = _resolve_currency(filtered_df)
    if curr_err:
        return unavailable("unallocated_refunds_ecom", name, UNIT_CURRENCY, formula, curr_err)

    _, _, unalloc, _, _, mask, cols_used, ref_notes = _compute_refund_components(df, filtered_df, filters)
    prov_mask = mask if mask.any() else pd.Series(True, index=filtered_df.index, dtype=bool)
    prov = build_provenance(filtered_df, prov_mask, filters, cols_used, list(filter_notes) + ref_notes)

    return KPIResult(
        key="unallocated_refunds_ecom",
        name=name,
        value=_round_dec(unalloc),
        unit=curr or UNIT_CURRENCY,
        formula=formula,
        status=STATUS_OK,
        period=_period_from_df(filtered_df, prov_mask),
        provenance=prov,
    )


def ecommerce_net_sales(df: pd.DataFrame, filters: KPIFilters, domain: str = "ecommerce") -> KPIResult:
    """Net Sales: Gross merchandise sales minus discounts and refunds."""
    filtered_df, filter_notes = _filter_ecommerce_df(df, filters)
    sale_mask, elig_notes = _get_sale_mask(filtered_df)
    sales = filtered_df[sale_mask]

    formula = "Gross sales - discounts - merchandise refunds"
    name = "Net Sales"
    assumptions = list(filter_notes) + elig_notes + _timezone_note(df)

    curr, curr_err = _resolve_currency(filtered_df, sale_mask if sale_mask.any() else None)
    if curr_err:
        return unavailable("ecommerce_net_sales", name, UNIT_CURRENCY, formula, curr_err,
                           build_provenance(filtered_df, sale_mask, filters, [], assumptions))

    if sales.empty:
        return unavailable("ecommerce_net_sales", name, curr or UNIT_CURRENCY, formula,
                           "No eligible sales records found",
                           build_provenance(filtered_df, sale_mask, filters, [], assumptions))

    col_used: List[str] = []
    _, merchandise_refund, _, _, _, refund_mask, ref_cols, ref_notes = _compute_refund_components(df, filtered_df, filters)
    assumptions.extend(ref_notes)

    if "net_amount" in sales.columns and sales["net_amount"].notna().any():
        total_val = _dec_sum(sales["net_amount"])
        col_used = ["net_amount"]
    elif "gross_amount" in sales.columns and sales["gross_amount"].notna().any():
        gross_val = _dec_sum(sales["gross_amount"])
        disc_val = _ZERO
        col_used = ["gross_amount"]
        if "discount_amount" in sales.columns and sales["discount_amount"].notna().any():
            disc_val = _dec_sum(sales["discount_amount"])
            col_used.append("discount_amount")
        elif "discount" in sales.columns and sales["discount"].notna().any():
            disc_val = _dec_sum(sales["discount"])
            col_used.append("discount")
        elif "order_total_discounts" in sales.columns and sales["order_total_discounts"].notna().any():
            dedup, kcols, _ = _dedup_order_headers(sales)
            disc_val = _dec_sum(dedup["order_total_discounts"])
            col_used.extend(kcols + ["order_total_discounts"])
        total_val = gross_val - disc_val - merchandise_refund
        col_used.extend(ref_cols)
        assumptions.append("Derived net sales as gross_amount - discounts - merchandise refunds")
    else:
        amt_col = "sale_amount" if ("sale_amount" in sales.columns and sales["sale_amount"].notna().any()) else (
            "amount" if ("amount" in sales.columns and sales["amount"].notna().any()) else None
        )
        if not amt_col:
            return unavailable("ecommerce_net_sales", name, curr or UNIT_CURRENCY, formula,
                               "Missing sales amount column",
                               build_provenance(filtered_df, sale_mask, filters, [], assumptions))
        base_amt = _dec_sum(sales[amt_col])
        total_val = base_amt - merchandise_refund
        col_used = [amt_col] + ref_cols
        assumptions.append("Derived net sales by deducting merchandise refunds from sale_amount")

    contributing_rows = sale_mask if col_used == ["net_amount"] else sale_mask | refund_mask
    prov = build_provenance(filtered_df, contributing_rows, filters, col_used, assumptions)
    return KPIResult(
        key="ecommerce_net_sales",
        name=name,
        value=_round_dec(total_val),
        unit=curr or UNIT_CURRENCY,
        formula=formula,
        status=STATUS_OK,
        period=_period_from_df(filtered_df, sale_mask),
        provenance=prov,
    )


def total_orders(df: pd.DataFrame, filters: KPIFilters, domain: str = "ecommerce") -> KPIResult:
    """Count of distinct eligible orders (scoped by store and immutable order ID)."""
    filtered_df, filter_notes = _filter_ecommerce_df(df, filters)
    sale_mask, elig_notes = _get_sale_mask(filtered_df)
    sales = filtered_df[sale_mask]

    formula = "Count of distinct (store_id, order_id) over eligible order rows"
    name = "Total Orders"
    assumptions = list(filter_notes) + elig_notes

    if sales.empty:
        return unavailable("total_orders", name, UNIT_COUNT, formula, "No eligible order records found",
                           build_provenance(filtered_df, sale_mask, filters, [], assumptions))

    order_keys, key_cols, knotes = _order_key_series(sales)
    assumptions.extend(knotes)
    if order_keys is None:
        # Check if dataset has line-level evidence without order IDs
        if "line_id" in sales.columns or (
            "record_grain" in sales.columns
            and (sales["record_grain"].astype(str).str.lower() == "order_line").any()
        ):
            return unavailable(
                "total_orders", name, UNIT_COUNT, formula,
                "Order identifier is missing on line-grain data; refusing to use line row count as order count",
                build_provenance(filtered_df, sale_mask, filters, [], assumptions),
            )
        order_count = int(len(sales))
        assumptions.append("Assuming each row represents one distinct order as order_id was absent")
    else:
        order_count = int(order_keys.dropna().nunique())

    prov = build_provenance(filtered_df, sale_mask, filters, key_cols, assumptions)
    return KPIResult(
        key="total_orders",
        name=name,
        value=order_count,
        unit=UNIT_COUNT,
        formula=formula,
        status=STATUS_OK,
        period=_period_from_df(filtered_df, sale_mask),
        provenance=prov,
    )


def average_order_value_ecom(df: pd.DataFrame, filters: KPIFilters, domain: str = "ecommerce") -> KPIResult:
    """Average Order Value (AOV): Eligible order sales revenue divided by distinct eligible order count."""
    filtered_df, filter_notes = _filter_ecommerce_df(df, filters)
    sale_mask, elig_notes = _get_sale_mask(filtered_df)
    sales = filtered_df[sale_mask]

    formula = "Total Sale Revenue / Unique Order Count"
    name = "Average Order Value (AOV)"
    assumptions = list(filter_notes) + elig_notes + _timezone_note(df)

    curr, curr_err = _resolve_currency(filtered_df, sale_mask if sale_mask.any() else None)
    if curr_err:
        return unavailable("average_order_value_ecom", name, UNIT_CURRENCY, formula, curr_err,
                           build_provenance(filtered_df, sale_mask, filters, [], assumptions))

    if sales.empty:
        return unavailable("average_order_value_ecom", name, curr or UNIT_CURRENCY, formula,
                           "No eligible sales records found",
                           build_provenance(filtered_df, sale_mask, filters, [], assumptions))

    amount_col = None
    for cand in ("sale_amount", "amount", "gross_amount", "order_total_price"):
        if cand in sales.columns and sales[cand].notna().any():
            amount_col = cand
            break

    if not amount_col:
        return unavailable("average_order_value_ecom", name, curr or UNIT_CURRENCY, formula,
                           "Missing amount column",
                           build_provenance(filtered_df, sale_mask, filters, [], assumptions))

    order_keys, key_cols, knotes = _order_key_series(sales)
    assumptions.extend(knotes)
    if order_keys is None:
        if "line_id" in sales.columns or (
            "record_grain" in sales.columns
            and (sales["record_grain"].astype(str).str.lower() == "order_line").any()
        ):
            return unavailable(
                "average_order_value_ecom", name, curr or UNIT_CURRENCY, formula,
                "Order identifier is missing on line-grain data; cannot compute AOV without order grain",
                build_provenance(filtered_df, sale_mask, filters, [amount_col], assumptions),
            )
        order_count = len(sales)
        assumptions.append("Assuming each row represents one distinct order as order_id was absent")
    else:
        order_count = int(order_keys.dropna().nunique())

    if order_count == 0:
        return unavailable("average_order_value_ecom", name, curr or UNIT_CURRENCY, formula,
                           "Zero valid orders found",
                           build_provenance(filtered_df, sale_mask, filters, [amount_col] + key_cols, assumptions))

    if amount_col == "order_total_price":
        dedup, _, _ = _dedup_order_headers(sales)
        total_revenue = _dec_sum(dedup[amount_col])
    else:
        total_revenue = _dec_sum(sales[amount_col])

    aov_val = total_revenue / Decimal(order_count)
    cols_used = [amount_col] + key_cols
    prov = build_provenance(filtered_df, sale_mask, filters, cols_used, assumptions)

    return KPIResult(
        key="average_order_value_ecom",
        name=name,
        value=_round_dec(aov_val),
        unit=curr or UNIT_CURRENCY,
        formula=formula,
        status=STATUS_OK,
        period=_period_from_df(filtered_df, sale_mask),
        provenance=prov,
    )


def total_tax_ecom(df: pd.DataFrame, filters: KPIFilters, domain: str = "ecommerce") -> KPIResult:
    """Total tax collected across eligible orders (deduplicated at order header grain when needed)."""
    filtered_df, filter_notes = _filter_ecommerce_df(df, filters)
    sale_mask, elig_notes = _get_sale_mask(filtered_df)
    sales = filtered_df[sale_mask]

    formula = "Sum of tax on eligible orders (net of tax refunds when recorded)"
    name = "Total Tax"
    assumptions = list(filter_notes) + elig_notes + _timezone_note(df)

    curr, curr_err = _resolve_currency(filtered_df, sale_mask if sale_mask.any() else None)
    if curr_err:
        return unavailable("total_tax_ecom", name, UNIT_CURRENCY, formula, curr_err)
    if sales.empty:
        return unavailable("total_tax_ecom", name, curr or UNIT_CURRENCY, formula, "No eligible order records found")

    cols_used: List[str] = []
    if "order_total_tax" in sales.columns and sales["order_total_tax"].notna().any():
        dedup, kcols, knotes = _dedup_order_headers(sales)
        gross_tax = _dec_sum(dedup["order_total_tax"])
        cols_used = kcols + ["order_total_tax"]
        assumptions.extend(knotes)
    elif "tax_amount" in sales.columns and sales["tax_amount"].notna().any():
        gross_tax = _dec_sum(sales["tax_amount"])
        cols_used = ["tax_amount"]
    elif "tax" in sales.columns and sales["tax"].notna().any():
        gross_tax = _dec_sum(sales["tax"])
        cols_used = ["tax"]
    else:
        return unavailable("total_tax_ecom", name, curr or UNIT_CURRENCY, formula, "No tax column found in dataset")

    _, _, _, _, tax_ref, _, _, _ = _compute_refund_components(df, filtered_df, filters)
    net_tax = max(_ZERO, gross_tax - tax_ref)
    if tax_ref > _ZERO:
        cols_used.append("tax_refund_amount")
        assumptions.append(f"Deducted {_round_dec(tax_ref)} in refunded tax from gross tax {_round_dec(gross_tax)}")

    prov = build_provenance(filtered_df, sale_mask, filters, cols_used, assumptions)
    return KPIResult(
        key="total_tax_ecom",
        name=name,
        value=_round_dec(net_tax),
        unit=curr or UNIT_CURRENCY,
        formula=formula,
        status=STATUS_OK,
        period=_period_from_df(filtered_df, sale_mask),
        provenance=prov,
    )


def total_shipping_ecom(df: pd.DataFrame, filters: KPIFilters, domain: str = "ecommerce") -> KPIResult:
    """Total shipping charges across eligible orders (never multiplied across line items)."""
    filtered_df, filter_notes = _filter_ecommerce_df(df, filters)
    sale_mask, elig_notes = _get_sale_mask(filtered_df)
    sales = filtered_df[sale_mask]

    formula = "Sum of shipping charges on eligible orders (net of shipping refunds when recorded)"
    name = "Total Shipping"
    assumptions = list(filter_notes) + elig_notes + _timezone_note(df)

    curr, curr_err = _resolve_currency(filtered_df, sale_mask if sale_mask.any() else None)
    if curr_err:
        return unavailable("total_shipping_ecom", name, UNIT_CURRENCY, formula, curr_err)
    if sales.empty:
        return unavailable("total_shipping_ecom", name, curr or UNIT_CURRENCY, formula, "No eligible order records found")

    cols_used: List[str] = []
    if "order_total_shipping" in sales.columns and sales["order_total_shipping"].notna().any():
        dedup, kcols, knotes = _dedup_order_headers(sales)
        gross_ship = _dec_sum(dedup["order_total_shipping"])
        cols_used = kcols + ["order_total_shipping"]
        assumptions.extend(knotes)
    elif "order_shipping_amount" in sales.columns and sales["order_shipping_amount"].notna().any():
        dedup, kcols, knotes = _dedup_order_headers(sales)
        gross_ship = _dec_sum(dedup["order_shipping_amount"])
        cols_used = kcols + ["order_shipping_amount"]
        assumptions.extend(knotes)
    elif "shipping_amount" in sales.columns and sales["shipping_amount"].notna().any():
        gross_ship = _dec_sum(sales["shipping_amount"])
        cols_used = ["shipping_amount"]
    else:
        return unavailable("total_shipping_ecom", name, curr or UNIT_CURRENCY, formula, "No shipping column found in dataset")

    _, _, _, ship_ref, _, _, _, _ = _compute_refund_components(df, filtered_df, filters)
    net_ship = max(_ZERO, gross_ship - ship_ref)
    if ship_ref > _ZERO:
        cols_used.append("shipping_refund_amount")
        assumptions.append(f"Deducted {_round_dec(ship_ref)} in refunded shipping from gross shipping {_round_dec(gross_ship)}")

    prov = build_provenance(filtered_df, sale_mask, filters, cols_used, assumptions)
    return KPIResult(
        key="total_shipping_ecom",
        name=name,
        value=_round_dec(net_ship),
        unit=curr or UNIT_CURRENCY,
        formula=formula,
        status=STATUS_OK,
        period=_period_from_df(filtered_df, sale_mask),
        provenance=prov,
    )


def total_collected_cash_ecom(df: pd.DataFrame, filters: KPIFilters, domain: str = "ecommerce") -> KPIResult:
    """Reconciled platform order total net of all refunds (Net Sales + Net Tax + Net Shipping)."""
    filtered_df, filter_notes = _filter_ecommerce_df(df, filters)
    sale_mask, elig_notes = _get_sale_mask(filtered_df)
    sales = filtered_df[sale_mask]

    formula = "Net Sales + Net Shipping + Net Tax (reconciled with platform order_total_price net of refunds)"
    name = "Total Collected / Reconciled Order Value"
    assumptions = list(filter_notes) + elig_notes + _timezone_note(df)

    curr, curr_err = _resolve_currency(filtered_df, sale_mask if sale_mask.any() else None)
    if curr_err:
        return unavailable("total_collected_cash_ecom", name, UNIT_CURRENCY, formula, curr_err)
    if sales.empty:
        return unavailable("total_collected_cash_ecom", name, curr or UNIT_CURRENCY, formula, "No eligible order records found")

    net_res = ecommerce_net_sales(df, filters, domain=domain)
    if not net_res.is_available or net_res.value is None:
        return unavailable("total_collected_cash_ecom", name, curr or UNIT_CURRENCY, formula,
                           f"Net sales unavailable: {net_res.reason}")

    tax_res = total_tax_ecom(df, filters, domain=domain)
    ship_res = total_shipping_ecom(df, filters, domain=domain)

    net_val = _to_dec(net_res.value)
    tax_val = _to_dec(tax_res.value) if tax_res.is_available and tax_res.value is not None else _ZERO
    ship_val = _to_dec(ship_res.value) if ship_res.is_available and ship_res.value is not None else _ZERO
    reconciled = net_val + tax_val + ship_val

    cols_used = list(net_res.provenance.columns_used)
    if tax_res.is_available:
        cols_used.extend(tax_res.provenance.columns_used)
    if ship_res.is_available:
        cols_used.extend(ship_res.provenance.columns_used)

    if "order_total_price" in sales.columns and sales["order_total_price"].notna().any():
        dedup, kcols, _ = _dedup_order_headers(sales)
        header_gross = _dec_sum(dedup["order_total_price"])
        tot_ref, _, _, s_ref, t_ref, _, _, _ = _compute_refund_components(df, filtered_df, filters)
        header_net = header_gross - tot_ref - s_ref - t_ref
        diff = abs(header_net - reconciled)
        if diff > Decimal("0.05"):
            assumptions.append(
                f"Platform order_total_price net of refunds is {_round_dec(header_net)} "
                f"(unallocated header difference of {_round_dec(header_net - reconciled)} vs component sum {_round_dec(reconciled)})"
            )
        cols_used.extend(kcols + ["order_total_price"])

    prov = build_provenance(filtered_df, sale_mask, filters, cols_used, assumptions)
    return KPIResult(
        key="total_collected_cash_ecom",
        name=name,
        value=_round_dec(reconciled),
        unit=curr or UNIT_CURRENCY,
        formula=formula,
        status=STATUS_OK,
        period=_period_from_df(filtered_df, sale_mask),
        provenance=prov,
    )


def refunded_order_pct_ecom(df: pd.DataFrame, filters: KPIFilters, domain: str = "ecommerce") -> KPIResult:
    """Percentage of eligible orders that have a partial or full refund."""
    filtered_df, filter_notes = _filter_ecommerce_df(df, filters)
    sale_mask, elig_notes = _get_sale_mask(filtered_df)
    sales = filtered_df[sale_mask]

    formula = "(Distinct Orders with Refunds / Total Distinct Eligible Orders) * 100"
    name = "Refunded Order %"
    assumptions = list(filter_notes) + elig_notes

    if sales.empty:
        return unavailable("refunded_order_pct_ecom", name, UNIT_PERCENT, formula, "No eligible order records found")

    order_keys, key_cols, knotes = _order_key_series(sales)
    assumptions.extend(knotes)
    if order_keys is None:
        return unavailable("refunded_order_pct_ecom", name, UNIT_PERCENT, formula, "Missing order_id column")

    total_ord = int(order_keys.dropna().nunique())
    if total_ord == 0:
        return unavailable("refunded_order_pct_ecom", name, UNIT_PERCENT, formula, "Zero eligible orders")

    refund_flag = pd.Series(False, index=sales.index, dtype=bool)
    cols_used = list(key_cols)
    for rcol in ("refund_amount", "merchandise_refund_amount", "unallocated_order_refund_amount", "order_refund_amount"):
        if rcol in sales.columns and sales[rcol].notna().any():
            refund_flag |= _safe_numeric(sales[rcol]).abs() > 0
            cols_used.append(rcol)
    for scol in ("payment_status", "financial_status"):
        if scol in sales.columns:
            st = sales[scol].fillna("").astype(str).str.strip().str.lower()
            refund_flag |= st.isin({"refunded", "partially_refunded"})
            cols_used.append(scol)

    # Non-sale records also include catalog, reviews, inventory and cancelled orders.
    refund_rows = pd.Series(False, index=filtered_df.index)
    if "record_grain" in filtered_df:
        refund_rows |= filtered_df["record_grain"].isin({"refund_event", "refund_line"})
    if "txn_type" in filtered_df:
        refund_rows |= filtered_df["txn_type"].astype("string").str.casefold().isin({"refund", "refunds"})
    ref_order_keys, _, _ = _order_key_series(filtered_df.loc[refund_rows])
    if ref_order_keys is not None:
        refund_flag |= order_keys.isin(ref_order_keys.dropna())
    if not refund_flag.any() and not _has_monetary_refund_evidence(df) and len(cols_used) == len(key_cols):
        return unavailable("refunded_order_pct_ecom", name, UNIT_PERCENT, formula,
                           "No refund events, amounts, or financial statuses establish refunded orders.")

    refunded_orders = int(order_keys[refund_flag].dropna().nunique())
    pct = (Decimal(refunded_orders) * _HUNDRED) / Decimal(total_ord)
    prov = build_provenance(filtered_df, sale_mask, filters, cols_used, assumptions)

    return KPIResult(
        key="refunded_order_pct_ecom",
        name=name,
        value=_round_dec(pct),
        unit=UNIT_PERCENT,
        formula=formula,
        status=STATUS_OK,
        period=_period_from_df(filtered_df, sale_mask),
        provenance=prov,
    )


def refund_rate_pct_ecom(df: pd.DataFrame, filters: KPIFilters, domain: str = "ecommerce") -> KPIResult:
    """Refund percentage of gross merchandise sales."""
    filtered_df, filter_notes = _filter_ecommerce_df(df, filters)
    sale_mask, elig_notes = _get_sale_mask(filtered_df)
    sales = filtered_df[sale_mask]

    formula = "(Total Refunds / Gross Sales) * 100"
    name = "Refund Rate %"
    assumptions = list(filter_notes) + elig_notes

    if sales.empty:
        return unavailable("refund_rate_pct_ecom", name, UNIT_PERCENT, formula, "No sales records found")

    gmv_res = gmv(df, filters, domain=domain)
    if not gmv_res.is_available or gmv_res.value is None:
        return unavailable("refund_rate_pct_ecom", name, UNIT_PERCENT, formula, f"Missing sales amount: {gmv_res.reason}")

    gross_val = _to_dec(gmv_res.value)
    if gross_val <= _ZERO:
        return unavailable("refund_rate_pct_ecom", name, UNIT_PERCENT, formula, "Gross sales are 0")

    ref_result = total_refunds_ecom(df, filters, domain=domain)
    if not ref_result.is_available:
        return unavailable("refund_rate_pct_ecom", name, UNIT_PERCENT, formula, ref_result.reason)
    ref_val = _to_dec(ref_result.value)

    rate = (ref_val * _HUNDRED) / gross_val
    cols_used = list(dict.fromkeys(gmv_res.provenance.columns_used + ref_result.provenance.columns_used))
    prov = build_provenance(filtered_df, sale_mask, filters, cols_used, assumptions)

    return KPIResult(
        key="refund_rate_pct_ecom",
        name=name,
        value=_round_dec(rate),
        unit=UNIT_PERCENT,
        formula=formula,
        status=STATUS_OK,
        period=_period_from_df(filtered_df, sale_mask),
        provenance=prov,
    )


def _compute_cost_and_profit(
    df: pd.DataFrame,
    filters: KPIFilters,
) -> Tuple[Optional[Decimal], Optional[Decimal], Optional[Decimal], pd.Series, List[str], List[str], Optional[str], Optional[str]]:
    """
    Shared helper for `ecom_cogs`, `ecom_gross_profit`, and `ecom_gross_margin_pct`.
    Enforces:
      - Currency uniformity
      - Historical cost requirement (never silently uses mutable catalog cost unless explicitly allowed)
      - Complete cost coverage requirement (abstains with partial-coverage explanation when some sale lines lack cost)
      - Restocked return unit adjustment when `refunded_qty` is present
    Returns (revenue_dec, cogs_dec, profit_dec, sale_mask, cols_used, assumptions, currency, error_reason).
    """
    filtered_df, filter_notes = _filter_ecommerce_df(df, filters)
    sale_mask, elig_notes = _get_sale_mask(filtered_df)
    sales = filtered_df[sale_mask]
    assumptions = list(filter_notes) + elig_notes + _timezone_note(df)

    curr, curr_err = _resolve_currency(filtered_df, sale_mask if sale_mask.any() else None)
    if curr_err:
        return None, None, None, sale_mask, [], assumptions, UNIT_CURRENCY, curr_err

    if sales.empty:
        return None, None, None, sale_mask, [], assumptions, curr or UNIT_CURRENCY, "No eligible sales records found"

    # Guard against mutable catalog cost being used as historical order-time cost
    if "_cost_source" in sales.columns:
        cost_sources = set(sales["_cost_source"].dropna().astype(str).str.lower())
        if cost_sources == {"mutable_catalog"} and not filters.option("allow_catalog_cost", False):
            return (
                None, None, None, sale_mask, [], assumptions, curr or UNIT_CURRENCY,
                "Historical unit cost at order time is unavailable; refusing to use mutable current catalog cost for historical gross profit/margin",
            )

    cost_col = None
    for cand in ("historical_unit_cost", "cost_per_item", "cost", "cogs"):
        if cand in sales.columns and sales[cand].notna().any():
            cost_col = cand
            break

    if not cost_col:
        return (
            None, None, None, sale_mask, [], assumptions, curr or UNIT_CURRENCY,
            "Missing historical cost_per_item / COGS column to calculate profit",
        )

    amt_col = None
    for cand in ("sale_amount", "amount", "gross_amount"):
        if cand in sales.columns and sales[cand].notna().any():
            amt_col = cand
            break

    if not amt_col or "quantity" not in sales.columns:
        return (
            None, None, None, sale_mask, [], assumptions, curr or UNIT_CURRENCY,
            "Missing sale_amount or quantity column",
        )

    # Check historical cost coverage across eligible sale rows
    cost_series = pd.to_numeric(sales[cost_col], errors="coerce")
    valid_cost_mask = cost_series.notna()
    total_sale_rows = len(sales)
    costed_sale_rows = int(valid_cost_mask.sum())

    if costed_sale_rows == 0:
        return (
            None, None, None, sale_mask, [amt_col, "quantity", cost_col], assumptions, curr or UNIT_CURRENCY,
            "No eligible sale rows have a valid numeric unit cost",
        )

    if costed_sale_rows < total_sale_rows and not filters.option("allow_partial_cost", False):
        cov_pct = round((costed_sale_rows / total_sale_rows) * 100.0, 1)
        reason = (
            f"Partial historical cost coverage ({costed_sale_rows}/{total_sale_rows} sale lines, {cov_pct}%); "
            "abstaining from full-store gross profit/margin until all sold SKUs have historical cost"
        )
        assumptions.append(reason)
        return None, None, None, sale_mask, [amt_col, "quantity", cost_col], assumptions, curr or UNIT_CURRENCY, reason

    cols_used = [amt_col, "quantity", cost_col]
    has_ref_qty = "refunded_qty" in sales.columns and (_safe_numeric(sales["refunded_qty"]) > 0).any()
    has_merch_ref = "merchandise_refund_amount" in sales.columns and (_safe_numeric(sales["merchandise_refund_amount"]) > 0).any()

    rev_total = _ZERO
    cogs_total = _ZERO
    for _, r in sales.iterrows():
        line_rev = _to_dec(r.get(amt_col))
        qty = _to_dec(r.get("quantity"))
        unit_cost = _to_dec(r.get(cost_col))

        if has_ref_qty:
            ref_qty = _to_dec(r.get("refunded_qty"))
            restock_type = str(r.get("refund_restock_type") or "").strip().upper()
            if ref_qty > _ZERO and restock_type != "NO_RESTOCK":
                qty = max(_ZERO, qty - ref_qty)
            if has_merch_ref:
                line_rev = max(_ZERO, line_rev - _to_dec(r.get("merchandise_refund_amount")))
            elif "refund_amount" in sales.columns:
                line_rev = max(_ZERO, line_rev - _to_dec(r.get("refund_amount")))

        rev_total += line_rev
        cogs_total += qty * unit_cost

    if has_ref_qty:
        cols_used.append("refunded_qty")
        assumptions.append("Adjusted COGS and revenue for returned/restocked units (refunded_qty)")

    profit_total = rev_total - cogs_total
    return rev_total, cogs_total, profit_total, sale_mask, cols_used, assumptions, curr or UNIT_CURRENCY, None


def ecom_cogs(df: pd.DataFrame, filters: KPIFilters, domain: str = "ecommerce") -> KPIResult:
    """Cost of Goods Sold (COGS) over eligible sales with verified historical unit cost."""
    filtered_df, _ = apply_filters(df, filters)
    formula = "Sum of (Net Quantity Sold * Historical Unit Cost)"
    name = "Cost of Goods Sold (COGS)"

    _, cogs_val, _, sale_mask, cols_used, assumptions, curr, err = _compute_cost_and_profit(df, filters)
    prov = build_provenance(filtered_df, sale_mask, filters, cols_used, assumptions)
    if err or cogs_val is None:
        return unavailable("ecom_cogs", name, curr, formula, err or "COGS unavailable", prov)

    return KPIResult(
        key="ecom_cogs",
        name=name,
        value=_round_dec(cogs_val),
        unit=curr,
        formula=formula,
        status=STATUS_OK,
        period=_period_from_df(filtered_df, sale_mask),
        provenance=prov,
    )


def ecom_gross_profit(df: pd.DataFrame, filters: KPIFilters, domain: str = "ecommerce") -> KPIResult:
    """Gross Profit: Total Revenue minus Cost of Goods Sold (COGS)."""
    filtered_df, _ = apply_filters(df, filters)
    formula = "Revenue - (Quantity * Unit Cost)"
    name = "Gross Profit"

    _, _, profit_val, sale_mask, cols_used, assumptions, curr, err = _compute_cost_and_profit(df, filters)
    prov = build_provenance(filtered_df, sale_mask, filters, cols_used, assumptions)
    if err or profit_val is None:
        return unavailable("ecom_gross_profit", name, curr, formula, err or "Gross profit unavailable", prov)

    return KPIResult(
        key="ecom_gross_profit",
        name=name,
        value=_round_dec(profit_val),
        unit=curr,
        formula=formula,
        status=STATUS_OK,
        period=_period_from_df(filtered_df, sale_mask),
        provenance=prov,
    )


def ecom_gross_margin_pct(df: pd.DataFrame, filters: KPIFilters, domain: str = "ecommerce") -> KPIResult:
    """Gross Margin %: (Gross Profit / Revenue) * 100."""
    filtered_df, _ = apply_filters(df, filters)
    formula = "(Gross Profit / Revenue) * 100"
    name = "Gross Margin %"

    rev_val, _, profit_val, sale_mask, cols_used, assumptions, _, err = _compute_cost_and_profit(df, filters)
    prov = build_provenance(filtered_df, sale_mask, filters, cols_used, assumptions)
    if err or profit_val is None or rev_val is None:
        return unavailable("ecom_gross_margin_pct", name, UNIT_PERCENT, formula,
                           f"Cannot compute margin: {err}", prov)
    if rev_val == _ZERO:
        return unavailable("ecom_gross_margin_pct", name, UNIT_PERCENT, formula, "Total revenue is 0", prov)

    margin = (profit_val * _HUNDRED) / rev_val
    return KPIResult(
        key="ecom_gross_margin_pct",
        name=name,
        value=_round_dec(margin),
        unit=UNIT_PERCENT,
        formula=formula,
        status=STATUS_OK,
        period=_period_from_df(filtered_df, sale_mask),
        provenance=prov,
    )


# ---------------------------------------------------------------------------
# 2. Customer, Order Status, Payment Gateway & Fulfillment KPIs
# ---------------------------------------------------------------------------

def _valid_customer_series(sales: pd.DataFrame) -> Tuple[Optional[pd.Series], Optional[str], List[str]]:
    """Extract non-guest, non-empty customer identifiers from eligible sales."""
    cust_col = None
    for cand in ("customer_id", "customer_email", "customer_name"):
        if cand in sales.columns and sales[cand].notna().any():
            cust_col = cand
            break
    if not cust_col:
        return None, None, []

    raw_s = sales[cust_col].fillna("").astype(str).str.strip()
    valid_mask = sales[cust_col].notna() & (~raw_s.str.lower().isin(_GUEST_CUSTOMER_TOKENS))
    notes: List[str] = []
    guest_count = int((~valid_mask).sum())
    if guest_count > 0:
        notes.append(f"Excluded {guest_count} guest/unidentified customer row(s) from customer identity calculations")
    return raw_s.where(valid_mask, None), cust_col, notes


def unique_customers_count(df: pd.DataFrame, filters: KPIFilters, domain: str = "ecommerce") -> KPIResult:
    """Count of distinct identified buyers across eligible orders."""
    filtered_df, filter_notes = _filter_ecommerce_df(df, filters)
    sale_mask, elig_notes = _get_sale_mask(filtered_df)
    sales = filtered_df[sale_mask]

    cust_s, cust_col, cust_notes = _valid_customer_series(sales)
    formula = f"Distinct count of identified {cust_col or 'customer_id'}"
    name = "Unique Customers"
    assumptions = list(filter_notes) + elig_notes + cust_notes

    if cust_s is None or cust_col is None or cust_s.dropna().empty:
        return unavailable("unique_customers_count", name, UNIT_COUNT, formula,
                           "No identified customer column found",
                           build_provenance(filtered_df, sale_mask, filters, [], assumptions))

    count = int(cust_s.dropna().nunique())
    prov = build_provenance(filtered_df, sale_mask, filters, [cust_col], assumptions)

    return KPIResult(
        key="unique_customers_count",
        name=name,
        value=count,
        unit=UNIT_COUNT,
        formula=formula,
        status=STATUS_OK,
        period=_period_from_df(filtered_df, sale_mask),
        provenance=prov,
    )


def repeat_customer_rate_pct(df: pd.DataFrame, filters: KPIFilters, domain: str = "ecommerce") -> KPIResult:
    """Percentage of identified customers who have placed 2 or more distinct eligible orders in the cohort window."""
    filtered_df, filter_notes = _filter_ecommerce_df(df, filters)
    sale_mask, elig_notes = _get_sale_mask(filtered_df)
    sales = filtered_df[sale_mask]

    formula = "(Identified Customers with >= 2 distinct orders / Total Unique Identified Customers) * 100"
    name = "Repeat Customer Rate %"
    assumptions = list(filter_notes) + elig_notes

    cust_s, cust_col, cust_notes = _valid_customer_series(sales)
    assumptions.extend(cust_notes)
    if cust_s is None or cust_col is None or cust_s.dropna().empty:
        return unavailable("repeat_customer_rate_pct", name, UNIT_PERCENT, formula,
                           "No identified customer column found",
                           build_provenance(filtered_df, sale_mask, filters, [], assumptions))

    order_keys, key_cols, knotes = _order_key_series(sales)
    assumptions.extend(knotes)
    temp = pd.DataFrame({"cust": cust_s, "order": order_keys if order_keys is not None else sales.index})
    valid_temp = temp[temp["cust"].notna()]

    if order_keys is not None:
        orders_per_cust = valid_temp.groupby("cust")["order"].nunique()
    else:
        orders_per_cust = valid_temp.groupby("cust").size()

    total_custs = len(orders_per_cust)
    if total_custs == 0:
        return unavailable("repeat_customer_rate_pct", name, UNIT_PERCENT, formula,
                           "Zero identified customers in dataset",
                           build_provenance(filtered_df, sale_mask, filters, [cust_col] + key_cols, assumptions))

    repeat_custs = int((orders_per_cust >= 2).sum())
    rate = (Decimal(repeat_custs) * _HUNDRED) / Decimal(total_custs)

    period = _period_from_df(filtered_df, sale_mask)
    if period and period.start and period.end:
        assumptions.append(f"Cohort window: {period.start} to {period.end} ({repeat_custs}/{total_custs} repeat buyers)")

    cols_used = [cust_col] + key_cols
    prov = build_provenance(filtered_df, sale_mask, filters, cols_used, assumptions)

    return KPIResult(
        key="repeat_customer_rate_pct",
        name=name,
        value=_round_dec(rate),
        unit=UNIT_PERCENT,
        formula=formula,
        status=STATUS_OK,
        period=period,
        provenance=prov,
    )


def avg_items_per_order(df: pd.DataFrame, filters: KPIFilters, domain: str = "ecommerce") -> KPIResult:
    """Average units/items per eligible order."""
    filtered_df, filter_notes = _filter_ecommerce_df(df, filters)
    sale_mask, elig_notes = _get_sale_mask(filtered_df)
    sales = filtered_df[sale_mask]

    formula = "Total Units Sold / Unique Eligible Orders"
    name = "Average Items Per Order"
    assumptions = list(filter_notes) + elig_notes

    if sales.empty or "quantity" not in sales.columns or sales["quantity"].isna().all():
        return unavailable("avg_items_per_order", name, UNIT_COUNT, formula, "Missing quantity column",
                           build_provenance(filtered_df, sale_mask, filters, [], assumptions))

    total_units = _dec_sum(sales["quantity"])
    order_keys, key_cols, knotes = _order_key_series(sales)
    assumptions.extend(knotes)
    order_count = int(order_keys.dropna().nunique()) if order_keys is not None else len(sales)
    if order_count == 0:
        return unavailable("avg_items_per_order", name, UNIT_COUNT, formula, "Zero valid orders found")

    avg_items = total_units / Decimal(order_count)
    cols_used = ["quantity"] + key_cols
    prov = build_provenance(filtered_df, sale_mask, filters, cols_used, assumptions)

    return KPIResult(
        key="avg_items_per_order",
        name=name,
        value=_round_dec(avg_items),
        unit=UNIT_COUNT,
        formula=formula,
        status=STATUS_OK,
        period=_period_from_df(filtered_df, sale_mask),
        provenance=prov,
    )


def order_status_breakdown_ecom(df: pd.DataFrame, filters: KPIFilters, domain: str = "ecommerce") -> KPIResult:
    """Breakdown of distinct orders across financial and fulfillment statuses (including pending/cancelled/refunded)."""
    filtered_df, filter_notes = _filter_ecommerce_df(df, filters)
    formula = "Distinct orders grouped by payment_status and fulfillment_status"
    name = "Order Status Breakdown"

    # Exclude non-order grains (catalog, inventory, reviews, standalone refund rows) and test orders
    mask = pd.Series(True, index=filtered_df.index, dtype=bool)
    if "record_grain" in filtered_df.columns:
        mask &= ~filtered_df["record_grain"].fillna("").astype(str).str.lower().isin(_NON_SALE_GRAINS)
    if "txn_type" in filtered_df.columns:
        mask &= ~filtered_df["txn_type"].fillna("").astype(str).str.lower().isin(_NON_SALE_TXN_TYPES)
    if "is_test" in filtered_df.columns:
        mask &= ~(filtered_df["is_test"].fillna("").astype(str).str.lower().isin({"true", "1", "yes"}) | (filtered_df["is_test"] == True))  # noqa: E712

    orders_df = filtered_df[mask]
    status_col = next((c for c in ("payment_status", "financial_status", "fulfillment_status", "status")
                       if c in orders_df.columns and orders_df[c].notna().any()), None)
    if orders_df.empty or not status_col:
        return unavailable("order_status_breakdown_ecom", name, UNIT_COUNT, formula,
                           "No order status column found in dataset")

    dedup, key_cols, knotes = _dedup_order_headers(orders_df)
    st_series = dedup[status_col].fillna("unspecified").astype(str).str.strip().str.lower()
    counts = st_series.value_counts()

    breakdown = [
        {"status": str(st), "order_count": int(cnt)}
        for st, cnt in counts.items()
    ]
    prov = build_provenance(filtered_df, mask, filters, key_cols + [status_col], list(filter_notes) + knotes)
    return KPIResult(
        key="order_status_breakdown_ecom",
        name=name,
        value=int(len(dedup)),
        unit=UNIT_COUNT,
        formula=formula,
        status=STATUS_OK,
        period=_period_from_df(filtered_df, mask),
        breakdown=breakdown,
        breakdown_columns=["status", "order_count"],
        provenance=prov,
    )


def payment_gateway_breakdown_ecom(df: pd.DataFrame, filters: KPIFilters, domain: str = "ecommerce") -> KPIResult:
    """Breakdown of eligible orders and sales value by payment gateway without multiplying split tenders or lines."""
    filtered_df, filter_notes = _filter_ecommerce_df(df, filters)
    sale_mask, elig_notes = _get_sale_mask(filtered_df)
    sales = filtered_df[sale_mask]

    formula = "Eligible orders and revenue grouped by payment_gateway at order grain"
    name = "Payment Gateway Breakdown"
    assumptions = list(filter_notes) + elig_notes

    curr, curr_err = _resolve_currency(filtered_df, sale_mask if sale_mask.any() else None)
    if curr_err:
        return unavailable("payment_gateway_breakdown_ecom", name, UNIT_CURRENCY, formula, curr_err)

    if sales.empty or "payment_gateway" not in sales.columns or sales["payment_gateway"].isna().all():
        return unavailable("payment_gateway_breakdown_ecom", name, curr or UNIT_CURRENCY, formula,
                           "No payment_gateway column found in dataset")

    order_keys, key_cols, knotes = _order_key_series(sales)
    assumptions.extend(knotes)
    amt_col = next((c for c in ("sale_amount", "amount", "gross_amount", "order_total_price")
                    if c in sales.columns and sales[cand := c].notna().any()), None)

    temp = sales.copy()
    temp["_ord_key"] = order_keys if order_keys is not None else [f"row_{i}" for i in range(len(temp))]
    temp["_gw"] = temp["payment_gateway"].fillna("unspecified").astype(str).str.strip()
    temp["_amt"] = _safe_numeric(temp[amt_col]) if amt_col else 0.0

    if amt_col == "order_total_price":
        ord_grp = temp.groupby("_ord_key", as_index=False).agg(
            payment_gateway=("_gw", "first"),
            amount=("_amt", "first"),
        )
    else:
        ord_grp = temp.groupby("_ord_key", as_index=False).agg(
            payment_gateway=("_gw", "first"),
            amount=("_amt", "sum"),
        )

    gw_summary = (
        ord_grp.groupby("payment_gateway", as_index=False)
        .agg(order_count=("_ord_key", "nunique"), amount=("amount", "sum"))
        .sort_values(["amount", "payment_gateway"], ascending=[False, True])
    )

    breakdown = [
        {
            "payment_gateway": str(r["payment_gateway"]),
            "order_count": int(r["order_count"]),
            "amount": _round_dec(_to_dec(r["amount"])),
        }
        for _, r in gw_summary.iterrows()
    ]
    total_amt = _dec_sum(gw_summary["amount"])
    cols_used = ["payment_gateway"] + key_cols + ([amt_col] if amt_col else [])
    prov = build_provenance(filtered_df, sale_mask, filters, cols_used, assumptions)

    return KPIResult(
        key="payment_gateway_breakdown_ecom",
        name=name,
        value=_round_dec(total_amt),
        unit=curr or UNIT_CURRENCY,
        formula=formula,
        status=STATUS_OK,
        period=_period_from_df(filtered_df, sale_mask),
        breakdown=breakdown,
        breakdown_columns=["payment_gateway", "order_count", "amount"],
        provenance=prov,
    )


def fulfillment_metrics_ecom(df: pd.DataFrame, filters: KPIFilters, domain: str = "ecommerce") -> KPIResult:
    """Fulfillment rate % across eligible orders with fulfillment status breakdown."""
    filtered_df, filter_notes = _filter_ecommerce_df(df, filters)
    sale_mask, elig_notes = _get_sale_mask(filtered_df)
    sales = filtered_df[sale_mask]

    formula = "(Fulfilled Distinct Orders / Total Eligible Orders) * 100"
    name = "Order Fulfillment Rate %"
    assumptions = list(filter_notes) + elig_notes

    if sales.empty or "fulfillment_status" not in sales.columns or sales["fulfillment_status"].isna().all():
        return unavailable("fulfillment_metrics_ecom", name, UNIT_PERCENT, formula,
                           "No fulfillment_status column found in dataset")

    dedup, key_cols, knotes = _dedup_order_headers(sales)
    assumptions.extend(knotes)
    if dedup.empty:
        return unavailable("fulfillment_metrics_ecom", name, UNIT_PERCENT, formula, "Zero eligible orders")

    fst = dedup["fulfillment_status"].fillna("unfulfilled").astype(str).str.strip().str.lower()
    fulfilled_count = int(fst.isin({"fulfilled", "completed", "delivered", "shipped"}).sum())
    total_ord = len(dedup)
    rate = (Decimal(fulfilled_count) * _HUNDRED) / Decimal(total_ord)

    counts = fst.value_counts()
    breakdown = [{"fulfillment_status": str(k), "order_count": int(v)} for k, v in counts.items()]
    prov = build_provenance(filtered_df, sale_mask, filters, key_cols + ["fulfillment_status"], assumptions)

    return KPIResult(
        key="fulfillment_metrics_ecom",
        name=name,
        value=_round_dec(rate),
        unit=UNIT_PERCENT,
        formula=formula,
        status=STATUS_OK,
        period=_period_from_df(filtered_df, sale_mask),
        breakdown=breakdown,
        breakdown_columns=["fulfillment_status", "order_count"],
        provenance=prov,
    )


# ---------------------------------------------------------------------------
# 3. Product Velocity, Category Mix & Inventory KPIs
# ---------------------------------------------------------------------------

def _resolve_sku_column(sales: pd.DataFrame) -> Optional[str]:
    for cand in ("product_sku", "variant_id", "product_id", "product_name"):
        if cand in sales.columns:
            s = sales[cand].fillna("").astype(str).str.strip().str.lower()
            if (~s.isin(_INVALID_ID_TOKENS)).any():
                return cand
    return None


def units_sold_by_sku(df: pd.DataFrame, filters: KPIFilters, domain: str = "ecommerce") -> KPIResult:
    """Net units sold grouped by SKU / product identifier."""
    filtered_df, filter_notes = _filter_ecommerce_df(df, filters)
    sale_mask, elig_notes = _get_sale_mask(filtered_df)
    sales = filtered_df[sale_mask]

    formula = "Sum of net units sold (quantity - refunded_qty) grouped by SKU"
    name = "Units Sold by SKU"
    assumptions = list(filter_notes) + elig_notes

    if sales.empty or _is_order_header_only(sales):
        return unavailable("units_sold_by_sku", name, UNIT_COUNT, formula,
                           "Order-header-only dataset or missing product/SKU line items")

    sku_col = _resolve_sku_column(sales)
    if not sku_col or "quantity" not in sales.columns:
        return unavailable("units_sold_by_sku", name, UNIT_COUNT, formula, "Missing SKU or quantity columns")

    temp = sales.copy()
    temp["_sku"] = temp[sku_col].fillna("Unspecified").astype(str).str.strip()
    temp["_qty"] = _safe_numeric(temp["quantity"])
    cols_used = [sku_col, "quantity"]
    if "refunded_qty" in temp.columns and (_safe_numeric(temp["refunded_qty"]) > 0).any():
        temp["_net_qty"] = (temp["_qty"] - _safe_numeric(temp["refunded_qty"])).clip(lower=0.0)
        cols_used.append("refunded_qty")
    else:
        temp["_net_qty"] = temp["_qty"]

    grp = (
        temp.groupby("_sku", as_index=False)
        .agg(units_sold=("_net_qty", "sum"), gross_units=("_qty", "sum"))
        .sort_values(["units_sold", "_sku"], ascending=[False, True])
    )
    breakdown = [
        {"sku": str(r["_sku"]), "units_sold": _round_dec(_to_dec(r["units_sold"])), "gross_units": _round_dec(_to_dec(r["gross_units"]))}
        for _, r in grp.iterrows()
    ]
    total_units = _dec_sum(grp["units_sold"])
    prov = build_provenance(filtered_df, sale_mask, filters, cols_used, assumptions)

    return KPIResult(
        key="units_sold_by_sku",
        name=name,
        value=_round_dec(total_units),
        unit=UNIT_COUNT,
        formula=formula,
        status=STATUS_OK,
        period=_period_from_df(filtered_df, sale_mask),
        breakdown=breakdown,
        breakdown_columns=["sku", "units_sold", "gross_units"],
        provenance=prov,
    )


def top_products_ecom(df: pd.DataFrame, filters: KPIFilters, domain: str = "ecommerce") -> KPIResult:
    """Top products ranked by net sales with gross sales, units sold, and refunds breakdown."""
    filtered_df, filter_notes = _filter_ecommerce_df(df, filters)
    sale_mask, elig_notes = _get_sale_mask(filtered_df)
    sales = filtered_df[sale_mask]

    formula = "Product lines grouped by product/SKU, ranked by net sales"
    name = "Top Products by Net Sales"
    assumptions = list(filter_notes) + elig_notes

    curr, curr_err = _resolve_currency(filtered_df, sale_mask if sale_mask.any() else None)
    if curr_err:
        return unavailable("top_products_ecom", name, UNIT_CURRENCY, formula, curr_err)

    if sales.empty or _is_order_header_only(sales):
        return unavailable("top_products_ecom", name, curr or UNIT_CURRENCY, formula,
                           "Order-header-only dataset has no product line items")

    prod_col = next((c for c in ("product_name", "product_sku", "product_id", "variant_id")
                     if c in sales.columns and sales[c].notna().any()), None)
    amt_col = next((c for c in ("sale_amount", "amount", "gross_amount")
                    if c in sales.columns and sales[c].notna().any()), None)
    if not prod_col or not amt_col:
        return unavailable("top_products_ecom", name, curr or UNIT_CURRENCY, formula,
                           "Missing product identifier or sales amount column")

    temp = sales.copy()
    temp["_prod"] = temp[prod_col].fillna("Unspecified").astype(str).str.strip()
    temp["_gross"] = _safe_numeric(temp["gross_amount"] if "gross_amount" in temp.columns and temp["gross_amount"].notna().any() else temp[amt_col])
    temp["_sale"] = _safe_numeric(temp[amt_col])
    temp["_ref"] = _safe_numeric(temp["merchandise_refund_amount"] if "merchandise_refund_amount" in temp.columns and temp["merchandise_refund_amount"].notna().any() else temp.get("refund_amount", pd.Series(0.0, index=temp.index)))
    temp["_net"] = temp["_sale"] - temp["_ref"]
    temp["_qty"] = _safe_numeric(temp["quantity"]) if "quantity" in temp.columns else 1.0

    grp = (
        temp.groupby("_prod", as_index=False)
        .agg(net_sales=("_net", "sum"), gross_sales=("_gross", "sum"), refunds=("_ref", "sum"), units_sold=("_qty", "sum"))
        .sort_values(["net_sales", "_prod"], ascending=[False, True])
    )
    breakdown = [
        {
            "product": str(r["_prod"]),
            "net_sales": _round_dec(_to_dec(r["net_sales"])),
            "gross_sales": _round_dec(_to_dec(r["gross_sales"])),
            "refunds": _round_dec(_to_dec(r["refunds"])),
            "units_sold": _round_dec(_to_dec(r["units_sold"])),
        }
        for _, r in grp.head(20).iterrows()
    ]
    total_net = _dec_sum(grp["net_sales"])
    cols_used = [prod_col, amt_col]
    prov = build_provenance(filtered_df, sale_mask, filters, cols_used, assumptions)

    return KPIResult(
        key="top_products_ecom",
        name=name,
        value=_round_dec(total_net),
        unit=curr or UNIT_CURRENCY,
        formula=formula,
        status=STATUS_OK,
        period=_period_from_df(filtered_df, sale_mask),
        breakdown=breakdown,
        breakdown_columns=["product", "net_sales", "gross_sales", "refunds", "units_sold"],
        provenance=prov,
    )


def category_revenue_mix_ecom(df: pd.DataFrame, filters: KPIFilters, domain: str = "ecommerce") -> KPIResult:
    """Category revenue mix across eligible product lines."""
    filtered_df, filter_notes = _filter_ecommerce_df(df, filters)
    sale_mask, elig_notes = _get_sale_mask(filtered_df)
    sales = filtered_df[sale_mask]

    formula = "Sales grouped by category with revenue share %"
    name = "Category Revenue Mix"
    assumptions = list(filter_notes) + elig_notes

    curr, curr_err = _resolve_currency(filtered_df, sale_mask if sale_mask.any() else None)
    if curr_err:
        return unavailable("category_revenue_mix_ecom", name, UNIT_CURRENCY, formula, curr_err)

    cat_col = next((c for c in ("category", "product_type") if c in sales.columns and sales[c].notna().any()), None)
    amt_col = next((c for c in ("sale_amount", "amount", "gross_amount") if c in sales.columns and sales[c].notna().any()), None)
    if sales.empty or not cat_col or not amt_col:
        return unavailable("category_revenue_mix_ecom", name, curr or UNIT_CURRENCY, formula,
                           "Missing category or sales amount column")

    temp = sales.copy()
    temp["_cat"] = temp[cat_col].fillna("Uncategorized").astype(str).str.strip()
    temp["_amt"] = _safe_numeric(temp[amt_col])
    grp = (
        temp.groupby("_cat", as_index=False)
        .agg(amount=("_amt", "sum"), row_count=("_amt", "size"))
        .sort_values(["amount", "_cat"], ascending=[False, True])
    )
    total_amt = _dec_sum(grp["amount"])
    breakdown = []
    for _, r in grp.iterrows():
        c_amt = _to_dec(r["amount"])
        share = _round_dec((c_amt * _HUNDRED) / total_amt) if total_amt > _ZERO else 0.0
        breakdown.append({
            "category": str(r["_cat"]),
            "amount": _round_dec(c_amt),
            "share_pct": share,
            "row_count": int(r["row_count"]),
        })

    prov = build_provenance(filtered_df, sale_mask, filters, [cat_col, amt_col], assumptions)
    return KPIResult(
        key="category_revenue_mix_ecom",
        name=name,
        value=_round_dec(total_amt),
        unit=curr or UNIT_CURRENCY,
        formula=formula,
        status=STATUS_OK,
        period=_period_from_df(filtered_df, sale_mask),
        breakdown=breakdown,
        breakdown_columns=["category", "amount", "share_pct", "row_count"],
        provenance=prov,
    )


def slow_moving_skus_count(df: pd.DataFrame, filters: KPIFilters, domain: str = "ecommerce") -> KPIResult:
    """Count of inventory SKUs with zero or single-unit sales in the period."""
    filtered_df, filter_notes = _filter_ecommerce_df(df, filters)
    sale_mask, elig_notes = _get_sale_mask(filtered_df)
    sales = filtered_df[sale_mask]

    formula = "Count of SKUs with <= 1 unit sold in period"
    name = "Slow Moving SKUs Count"
    assumptions = list(filter_notes) + elig_notes

    sku_col = _resolve_sku_column(sales) or _resolve_sku_column(filtered_df)
    if not sku_col or ("quantity" not in sales.columns and "stock_qty" not in filtered_df.columns):
        return unavailable("slow_moving_skus_count", name, UNIT_COUNT, formula, "Missing SKU or quantity columns")

    if not sales.empty and "quantity" in sales.columns and sku_col in sales.columns:
        qty_per_sku = sales.groupby(sales[sku_col].astype(str).str.strip())["quantity"].apply(lambda s: _safe_numeric(s).sum()).to_dict()
    else:
        qty_per_sku = {}

    # Include catalog/inventory SKUs with 0 sales when catalog/inventory rows exist
    inv_mask = ~sale_mask
    if inv_mask.any() and sku_col in filtered_df.columns:
        inv_rows = filtered_df[inv_mask]
        if "record_grain" in inv_rows.columns:
            inv_rows = inv_rows[inv_rows["record_grain"].fillna("").astype(str).str.lower().isin({"product_variant", "inventory_observation"})]
        for raw_sku in inv_rows[sku_col].dropna().astype(str).str.strip():
            if raw_sku and raw_sku.lower() not in _INVALID_ID_TOKENS:
                qty_per_sku.setdefault(raw_sku, 0.0)

    if not qty_per_sku:
        return unavailable("slow_moving_skus_count", name, UNIT_COUNT, formula, "No valid SKUs found in period")

    slow_skus = sorted([k for k, v in qty_per_sku.items() if k.lower() not in _INVALID_ID_TOKENS and v <= 1.0])
    slow_count = len(slow_skus)
    breakdown = [{"sku": k, "units_sold": round(float(qty_per_sku[k]), 2)} for k in slow_skus[:25]]
    prov_mask = sale_mask if sale_mask.any() else pd.Series(True, index=filtered_df.index, dtype=bool)
    prov = build_provenance(filtered_df, prov_mask, filters, [sku_col, "quantity"], assumptions)

    return KPIResult(
        key="slow_moving_skus_count",
        name=name,
        value=slow_count,
        unit=UNIT_COUNT,
        formula=formula,
        status=STATUS_OK,
        period=_period_from_df(filtered_df, prov_mask),
        breakdown=breakdown,
        breakdown_columns=["sku", "units_sold"],
        provenance=prov,
    )


def inventory_velocity_ecom(df: pd.DataFrame, filters: KPIFilters, domain: str = "ecommerce") -> KPIResult:
    """Average daily unit sales velocity across active SKUs over the observed period."""
    filtered_df, filter_notes = _filter_ecommerce_df(df, filters)
    sale_mask, elig_notes = _get_sale_mask(filtered_df)
    sales = filtered_df[sale_mask]

    formula = "Total Net Units Sold / Observed Window Days"
    name = "Daily Inventory Sales Velocity"
    assumptions = list(filter_notes) + elig_notes

    sku_col = _resolve_sku_column(sales)
    if sales.empty or not sku_col or "quantity" not in sales.columns:
        return unavailable("inventory_velocity_ecom", name, "units/day", formula,
                           "Requires SKU and sales quantity columns")

    period = _period_from_df(filtered_df, sale_mask)
    days = 1
    if period and period.start and period.end:
        d_start = pd.to_datetime(period.start, errors="coerce")
        d_end = pd.to_datetime(period.end, errors="coerce")
        if pd.notna(d_start) and pd.notna(d_end):
            days = max(1, int((d_end - d_start).days) + 1)

    total_units = _dec_sum(sales["quantity"])
    velocity = total_units / Decimal(days)
    assumptions.append(f"Velocity computed over {days} day(s) ({period.start if period else 'N/A'} to {period.end if period else 'N/A'})")
    prov = build_provenance(filtered_df, sale_mask, filters, [sku_col, "quantity"], assumptions)

    return KPIResult(
        key="inventory_velocity_ecom",
        name=name,
        value=_round_dec(velocity),
        unit="units/day",
        formula=formula,
        status=STATUS_OK,
        period=period,
        provenance=prov,
    )


def sell_through_rate_ecom(df: pd.DataFrame, filters: KPIFilters, domain: str = "ecommerce") -> KPIResult:
    """
    Sell-Through Rate %: Net Units Sold / (Net Units Sold + Ending Available Stock) * 100.
    Strictly requires BOTH sales quantity and inventory stock coverage over the window.
    """
    filtered_df, filter_notes = _filter_ecommerce_df(df, filters)
    sale_mask, elig_notes = _get_sale_mask(filtered_df)
    sales = filtered_df[sale_mask]

    formula = "(Net Units Sold / (Net Units Sold + Ending Stock On Hand)) * 100"
    name = "Sell-Through Rate %"
    assumptions = list(filter_notes) + elig_notes

    stock_col = next((c for c in ("stock_qty", "closing_stock_qty", "opening_stock_qty")
                      if c in filtered_df.columns and filtered_df[c].notna().any()), None)
    if sales.empty or "quantity" not in sales.columns or not stock_col:
        return unavailable(
            "sell_through_rate_ecom", name, UNIT_PERCENT, formula,
            "Sell-through rate requires both sales quantities and inventory stock observations over the period",
            build_provenance(filtered_df, sale_mask, filters, [], assumptions),
        )

    sku_col = _resolve_sku_column(filtered_df)
    if not sku_col:
        return unavailable("sell_through_rate_ecom", name, UNIT_PERCENT, formula, "Missing SKU/variant identifier column")

    units_sold = _dec_sum(sales["quantity"])
    if "refunded_qty" in sales.columns and (_safe_numeric(sales["refunded_qty"]) > 0).any():
        units_sold = max(_ZERO, units_sold - _dec_sum(sales["refunded_qty"]))

    # Deduplicate ending stock per (sku, location_id) to avoid multiplying stock across multiple sales lines
    stock_rows = filtered_df[filtered_df[stock_col].notna()].copy()
    stock_rows["_sku_key"] = stock_rows[sku_col].fillna("").astype(str).str.strip()
    if "location_id" in stock_rows.columns and stock_rows["location_id"].notna().any():
        stock_rows["_loc_key"] = stock_rows["location_id"].fillna("default").astype(str).str.strip()
        dedup_stock = stock_rows.drop_duplicates(subset=["_sku_key", "_loc_key"], keep="last")
    else:
        dedup_stock = stock_rows.drop_duplicates(subset=["_sku_key"], keep="last")

    ending_stock = max(_ZERO, _dec_sum(dedup_stock[stock_col]))
    denom = units_sold + ending_stock
    if denom <= _ZERO:
        return unavailable("sell_through_rate_ecom", name, UNIT_PERCENT, formula,
                           "Total available inventory (units sold + ending stock) is zero")

    rate = (units_sold * _HUNDRED) / denom
    prov = build_provenance(filtered_df, sale_mask, filters, [sku_col, "quantity", stock_col], assumptions)

    return KPIResult(
        key="sell_through_rate_ecom",
        name=name,
        value=_round_dec(rate),
        unit=UNIT_PERCENT,
        formula=formula,
        status=STATUS_OK,
        period=_period_from_df(filtered_df, sale_mask),
        provenance=prov,
    )


# ---------------------------------------------------------------------------
# 4. Customer Reviews & Sentiment KPIs
# ---------------------------------------------------------------------------

def _extract_valid_reviews(filtered_df: pd.DataFrame) -> Tuple[pd.DataFrame, pd.Series, List[str], List[str]]:
    """
    Extract valid, deduplicated customer review records with ratings in [1, 5].
    Records rejected ratings and linkage coverage in assumptions.
    """
    assumptions: List[str] = []
    cols_used = ["rating"]
    if "rating" not in filtered_df.columns or filtered_df["rating"].isna().all():
        return pd.DataFrame(), pd.Series(False, index=filtered_df.index, dtype=bool), cols_used, assumptions

    has_rating = filtered_df["rating"].notna() & (filtered_df["rating"].astype(str).str.strip() != "")
    num_rating = pd.to_numeric(filtered_df["rating"], errors="coerce")
    valid_range = has_rating & num_rating.notna() & (num_rating >= 1.0) & (num_rating <= 5.0)
    invalid_count = int((has_rating & ~valid_range).sum())
    if invalid_count > 0:
        assumptions.append(f"Excluded {invalid_count} review row(s) with invalid rating outside [1, 5]")

    rev_df = filtered_df[valid_range].copy()
    rev_df["_num_rating"] = num_rating[valid_range]

    if "review_id" in rev_df.columns and rev_df["review_id"].notna().any():
        cols_used.append("review_id")
        rev_ids = rev_df["review_id"].fillna("").astype(str).str.strip()
        has_id = ~rev_ids.str.lower().isin(_INVALID_ID_TOKENS)
        before_cnt = len(rev_df)
        review_keys = [c for c in ("store_id", "review_provider", "review_id") if c in rev_df]
        with_id = rev_df[has_id].drop_duplicates(subset=review_keys, keep="first")
        without_id = rev_df[~has_id]
        rev_df = pd.concat([with_id, without_id], ignore_index=False)
        dup_cnt = before_cnt - len(rev_df)
        if dup_cnt > 0:
            assumptions.append(f"Deduplicated {dup_cnt} repeated review_id row(s)")

    # Check product linkage coverage
    prod_cols = [c for c in ("product_sku", "variant_id", "platform_product_id", "product_name") if c in rev_df.columns]
    if prod_cols and not rev_df.empty:
        linked_mask = pd.Series(False, index=rev_df.index, dtype=bool)
        for pc in prod_cols:
            s = rev_df[pc].fillna("").astype(str).str.strip().str.lower()
            linked_mask |= ~s.isin(_INVALID_ID_TOKENS)
        linked_cnt = int(linked_mask.sum())
        if linked_cnt < len(rev_df):
            assumptions.append(f"Product linkage coverage: {linked_cnt}/{len(rev_df)} reviews linked to a product/SKU")

    final_mask = filtered_df.index.isin(rev_df.index)
    return rev_df, pd.Series(final_mask, index=filtered_df.index, dtype=bool), cols_used, assumptions


def review_count_ecom(df: pd.DataFrame, filters: KPIFilters, domain: str = "ecommerce") -> KPIResult:
    """Total count of valid deduplicated customer reviews."""
    filtered_df, filter_notes = _filter_ecommerce_df(df, filters)
    formula = "Count of valid deduplicated reviews with rating in [1, 5]"
    name = "Customer Review Count"

    rev_df, mask, cols_used, rev_notes = _extract_valid_reviews(filtered_df)
    assumptions = list(filter_notes) + rev_notes
    if rev_df.empty:
        return unavailable("review_count_ecom", name, UNIT_COUNT, formula, "No valid customer reviews found",
                           build_provenance(filtered_df, mask, filters, cols_used, assumptions))

    prov = build_provenance(filtered_df, mask, filters, cols_used, assumptions)
    return KPIResult(
        key="review_count_ecom",
        name=name,
        value=int(len(rev_df)),
        unit=UNIT_COUNT,
        formula=formula,
        status=STATUS_OK,
        period=_period_from_df(filtered_df, mask, date_col="review_date"),
        provenance=prov,
    )


def avg_customer_rating(df: pd.DataFrame, filters: KPIFilters, domain: str = "ecommerce") -> KPIResult:
    """Average customer review star rating (1-5 scale)."""
    filtered_df, filter_notes = _filter_ecommerce_df(df, filters)
    formula = "Mean of valid customer review star ratings (1-5 scale)"
    name = "Average Customer Rating"

    rev_df, mask, cols_used, rev_notes = _extract_valid_reviews(filtered_df)
    assumptions = list(filter_notes) + rev_notes
    if rev_df.empty:
        return unavailable("avg_customer_rating", name, "stars", formula, "No valid review ratings found in dataset",
                           build_provenance(filtered_df, mask, filters, cols_used, assumptions))

    total_stars = _dec_sum(rev_df["_num_rating"])
    avg_r = total_stars / Decimal(len(rev_df))
    prov = build_provenance(filtered_df, mask, filters, cols_used, assumptions)

    return KPIResult(
        key="avg_customer_rating",
        name=name,
        value=_round_dec(avg_r),
        unit="stars",
        formula=formula,
        status=STATUS_OK,
        period=_period_from_df(filtered_df, mask, date_col="review_date"),
        provenance=prov,
    )


def rating_distribution_ecom(df: pd.DataFrame, filters: KPIFilters, domain: str = "ecommerce") -> KPIResult:
    """Star rating distribution (1 to 5 stars) across valid deduplicated reviews."""
    filtered_df, filter_notes = _filter_ecommerce_df(df, filters)
    formula = "Count and share % of valid reviews by star bucket (1-5)"
    name = "Review Rating Distribution"

    rev_df, mask, cols_used, rev_notes = _extract_valid_reviews(filtered_df)
    assumptions = list(filter_notes) + rev_notes
    if rev_df.empty:
        return unavailable("rating_distribution_ecom", name, UNIT_COUNT, formula, "No valid reviews found",
                           build_provenance(filtered_df, mask, filters, cols_used, assumptions))

    buckets = rev_df["_num_rating"].round().astype(int).value_counts().to_dict()
    total_rev = len(rev_df)
    breakdown = []
    for star in (5, 4, 3, 2, 1):
        cnt = int(buckets.get(star, 0))
        share = _round_dec((Decimal(cnt) * _HUNDRED) / Decimal(total_rev))
        breakdown.append({"stars": star, "review_count": cnt, "share_pct": share})

    prov = build_provenance(filtered_df, mask, filters, cols_used, assumptions)
    return KPIResult(
        key="rating_distribution_ecom",
        name=name,
        value=total_rev,
        unit=UNIT_COUNT,
        formula=formula,
        status=STATUS_OK,
        period=_period_from_df(filtered_df, mask, date_col="review_date"),
        breakdown=breakdown,
        breakdown_columns=["stars", "review_count", "share_pct"],
        provenance=prov,
    )


def positive_review_share_pct(df: pd.DataFrame, filters: KPIFilters, domain: str = "ecommerce") -> KPIResult:
    """Percentage of valid customer reviews with rating >= 4 stars."""
    filtered_df, filter_notes = _filter_ecommerce_df(df, filters)
    formula = "(Reviews with rating >= 4.0 stars / Total Valid Reviews) * 100"
    name = "Positive Review Share % (>= 4★)"

    rev_df, mask, cols_used, rev_notes = _extract_valid_reviews(filtered_df)
    assumptions = list(filter_notes) + rev_notes + ["Positive review threshold defined explicitly as rating >= 4.0 stars"]
    if rev_df.empty:
        return unavailable("positive_review_share_pct", name, UNIT_PERCENT, formula, "No valid reviews found",
                           build_provenance(filtered_df, mask, filters, cols_used, assumptions))

    pos_cnt = int((rev_df["_num_rating"] >= 4.0).sum())
    share = (Decimal(pos_cnt) * _HUNDRED) / Decimal(len(rev_df))
    prov = build_provenance(filtered_df, mask, filters, cols_used, assumptions)

    return KPIResult(
        key="positive_review_share_pct",
        name=name,
        value=_round_dec(share),
        unit=UNIT_PERCENT,
        formula=formula,
        status=STATUS_OK,
        period=_period_from_df(filtered_df, mask, date_col="review_date"),
        provenance=prov,
    )


# ---------------------------------------------------------------------------
# Natural Language Chat Routing Rules (English + Roman Urdu)
# ---------------------------------------------------------------------------

ECOMMERCE_QUESTION_RULES: Tuple[Tuple[Tuple[str, ...], Tuple[str, ...]], ...] = (
    (("gmv", "gross merchandise value", "gross sales", "total sales", "kul farokht", "gross farokht"), ("gmv",)),
    (("net sales", "net revenue", "store revenue", "saaf farokht", "net bikri"), ("ecommerce_net_sales", "gmv")),
    (("aov", "average order value", "average cart size", "avg order", "ausat order"), ("average_order_value_ecom", "total_orders")),
    (("how many orders", "total orders", "order count", "kitne orders", "kul orders"), ("total_orders", "order_status_breakdown_ecom")),
    (("order status", "pending orders", "cancelled orders", "fulfilled orders"), ("order_status_breakdown_ecom", "fulfillment_metrics_ecom")),
    (("payment gateway", "payment method", "gateway breakdown", "stripe", "paypal", "cod"), ("payment_gateway_breakdown_ecom",)),
    (("fulfillment", "fulfillment rate", "shipping status", "delivery rate"), ("fulfillment_metrics_ecom",)),
    (("discount", "discounts", "coupon", "promo", "riayat", "chhoot"), ("total_discounts_applied",)),
    (("tax", "taxes", "vat", "gst", "sales tax"), ("total_tax_ecom",)),
    (("shipping fee", "shipping charges", "total shipping", "delivery charges"), ("total_shipping_ecom",)),
    (("collected cash", "reconciled total", "total collected"), ("total_collected_cash_ecom",)),
    (("refund", "refunds", "return rate", "returns", "wapsi", "refunded orders"), ("total_refunds_ecom", "refund_rate_pct_ecom", "refunded_order_pct_ecom", "merchandise_refunds_ecom", "unallocated_refunds_ecom")),
    (("cogs", "cost of goods", "laagat"), ("ecom_cogs", "ecom_gross_profit")),
    (("profit", "gross profit", "margin", "gross margin", "munafa", "nafa"), ("ecom_gross_profit", "ecom_gross_margin_pct", "ecom_cogs")),
    (("repeat customer", "repeat rate", "customer retention", "loyalty", "dobara khareedari"), ("repeat_customer_rate_pct", "unique_customers_count")),
    (("unique customers", "total customers", "how many buyers", "buyer count", "kitne gahak", "customers"), ("unique_customers_count", "repeat_customer_rate_pct")),
    (("items per order", "units per order", "basket size"), ("avg_items_per_order",)),
    (("top products", "best selling", "top skus", "units sold by sku", "sab se zyada bikne"), ("top_products_ecom", "units_sold_by_sku")),
    (("category mix", "category revenue", "sales by category"), ("category_revenue_mix_ecom",)),
    (("slow moving", "dead stock", "unsold products", "stagnant inventory", "ahista bikne"), ("slow_moving_skus_count", "inventory_velocity_ecom")),
    (("sell through", "sell-through", "inventory velocity", "stock velocity"), ("sell_through_rate_ecom", "inventory_velocity_ecom")),
    (("rating", "reviews", "stars", "customer feedback", "satisfaction", "positive reviews"), ("avg_customer_rating", "review_count_ecom", "positive_review_share_pct", "rating_distribution_ecom")),
)


def analyze_ecommerce_question(
    question: str, df: pd.DataFrame, filters: KPIFilters, domain: str = "ecommerce"
) -> Optional[KPIResult]:
    """
    Domain-specific complete-dataset question analyzer for e-commerce:
      1. Exact order / display number / platform GID / refund ID lookup
         (multi-store aware, asks for store clarification on collision, never multiplies header totals).
      2. Exact SKU / variant ID lookup (preserving leading zeros like '00123' and '#1001',
         refusing ambiguous SKU joins when multiple variants share a SKU).
      3. Period-over-period comparisons ('this month vs last month', 'last 7 days vs previous 7 days',
         or explicit date comparison).
      4. E-commerce anomaly summary & explanation ('are there any anomalies', 'margin erosion',
         'refund surges', 'duplicate orders').
      5. Qualitative + quantitative product review queries.
    """
    import re
    from dataclasses import replace

    if df is None or df.empty:
        return None

    raw_q = str(question or "").strip()
    q = raw_q.casefold()

    # Check if dataset has a schema conflict from _build_canonical_ecommerce
    if df.attrs.get("ecommerce_conflict_error"):
        err_msg = str(df.attrs["ecommerce_conflict_error"])
        empty_mask = pd.Series(False, index=df.index, dtype=bool)
        return unavailable(
            "ecommerce_source_disambiguation",
            "Source Disambiguation Required",
            UNIT_COUNT,
            "Multi-source identity verification",
            err_msg,
            build_provenance(df, empty_mask, filters, [], [err_msg]),
        )

    # Extract explicit store, SKU, city, gateway, or category filters from the question
    opt_updates: Dict[str, Any] = dict(filters.options or {})
    if "store_id" in df.columns and "store_id" not in opt_updates:
        known_stores = [
            str(s).strip() for s in df["store_id"].dropna().unique()
            if str(s).strip().lower() not in _INVALID_ID_TOKENS
        ]
        matched_stores = [
            s for s in known_stores
            if re.search(rf"(?<!\w){re.escape(s.casefold())}(?!\w)", q)
        ]
        if len(matched_stores) == 1:
            opt_updates["store_id"] = matched_stores[0]

    if "shipping_city" in df.columns and "shipping_city" not in opt_updates:
        known_cities = [
            str(c).strip() for c in df["shipping_city"].dropna().unique()
            if len(str(c).strip()) >= 3 and str(c).strip().lower() not in _INVALID_ID_TOKENS
        ]
        matched_cities = [
            c for c in known_cities
            if re.search(rf"\b(?:in|for|from|to|city)\s+{re.escape(c.casefold())}\b", q)
            or re.search(rf"(?<!\w){re.escape(c.casefold())}(?!\w)", q)
        ]
        if len(matched_cities) == 1:
            opt_updates["shipping_city"] = matched_cities[0]

    if "category" in df.columns and not filters.category:
        known_cats = [
            str(c).strip() for c in df["category"].dropna().unique()
            if len(str(c).strip()) >= 3 and str(c).strip().lower() not in _INVALID_ID_TOKENS
        ]
        matched_cats = [
            c for c in known_cats
            if re.search(rf"(?<!\w){re.escape(c.casefold())}(?!\w)", q)
        ]
        if len(matched_cats) == 1:
            filters = replace(filters, category=matched_cats[0])

    if opt_updates != (filters.options or {}):
        filters = replace(filters, options=opt_updates)

    # ------------------------------------------------------------------
    # 1. Exact Order / Refund Lookup (preserving #1001 and GIDs)
    # ------------------------------------------------------------------
    order_match = re.search(
        r"(?:\border\s*(?:details\s+for\s+|no\.?|number|id|#)?\s*[:#-]?\s*(#?[a-z0-9][a-z0-9_/-]*\d[a-z0-9_/-]*)|"
        r"(#\d{3,}[a-z0-9_-]*)|"
        r"(gid://shopify/Order/\d+))",
        raw_q,
        re.IGNORECASE,
    )
    if order_match:
        raw_order_token = (order_match.group(1) or order_match.group(2) or order_match.group(3) or "").strip()
        wanted_lower = raw_order_token.casefold()
        wanted_bare = wanted_lower.lstrip("#")

        id_cols = [c for c in ("order_id", "display_number", "platform_order_id", "invoice_id") if c in df.columns]
        if id_cols:
            match_mask = pd.Series(False, index=df.index, dtype=bool)
            for col in id_cols:
                s = df[col].fillna("").astype(str).str.strip().str.casefold()
                s_bare = s.str.lstrip("#")
                match_mask |= (s == wanted_lower) | (s_bare == wanted_bare)

            if opt_updates.get("store_id") and "store_id" in df.columns:
                st_s = df["store_id"].fillna("").astype(str).str.strip().str.casefold()
                match_mask &= st_s == str(opt_updates["store_id"]).strip().casefold()

            matched_rows = df.loc[match_mask]
            if matched_rows.empty:
                return unavailable(
                    "ecommerce_order_lookup",
                    f"Order {raw_order_token}",
                    UNIT_COUNT,
                    "Exact order identifier lookup in selected e-commerce scope",
                    f"Order '{raw_order_token}' was not found in the selected data sources",
                    build_provenance(df, match_mask, filters, id_cols, []),
                )

            # Check multi-store collision on display order number (#1001 in two stores)
            if "store_id" in matched_rows.columns:
                stores = sorted({
                    str(s).strip() for s in matched_rows["store_id"].dropna().unique()
                    if str(s).strip().lower() not in _INVALID_ID_TOKENS
                })
                if len(stores) > 1:
                    return unavailable(
                        "ecommerce_order_lookup",
                        f"Order {raw_order_token} (Ambiguous Store)",
                        UNIT_COUNT,
                        "Store-scoped order lookup",
                        f"Order '{raw_order_token}' exists in multiple stores ({', '.join(stores)}). "
                        f"Please specify which store you want to inspect.",
                        build_provenance(df, match_mask, filters, ["store_id"] + id_cols, []),
                    )

            curr, curr_err = _resolve_currency(df, match_mask)
            if curr_err:
                return unavailable(
                    "ecommerce_order_lookup",
                    f"Order {raw_order_token}",
                    UNIT_CURRENCY,
                    "Exact order lookup",
                    curr_err,
                    build_provenance(df, match_mask, filters, id_cols, []),
                )

            # Separate sale rows vs refund rows for this order
            grain_s = (
                matched_rows["record_grain"].fillna("").astype(str).str.lower()
                if "record_grain" in matched_rows.columns
                else pd.Series("", index=matched_rows.index)
            )
            sale_rows = matched_rows[~grain_s.isin({"refund_event", "refund_line"})]
            if sale_rows.empty:
                sale_rows = matched_rows

            first_row = sale_rows.iloc[0]
            ord_label = str(first_row.get("order_id") or first_row.get("display_number") or raw_order_token)
            store_label = str(first_row.get("store_id") or "").strip()
            payment_st = str(first_row.get("payment_status") or first_row.get("financial_status") or "unknown").strip()
            fulfill_st = str(first_row.get("fulfillment_status") or first_row.get("status") or "unknown").strip()

            # Compute order header total without multiplying across lines
            if "order_total_price" in sale_rows.columns and sale_rows["order_total_price"].notna().any():
                order_total = _to_dec(sale_rows["order_total_price"].dropna().iloc[0])
            elif "sale_amount" in sale_rows.columns and sale_rows["sale_amount"].notna().any():
                order_total = _dec_sum(sale_rows["sale_amount"])
            elif "gross_amount" in sale_rows.columns and sale_rows["gross_amount"].notna().any():
                order_total = _dec_sum(sale_rows["gross_amount"])
            else:
                order_total = _ZERO

            # Discounts, tax, shipping, refunds
            if "order_total_discounts" in sale_rows.columns and sale_rows["order_total_discounts"].notna().any():
                ord_disc = _to_dec(sale_rows["order_total_discounts"].dropna().iloc[0])
            elif "discount_amount" in sale_rows.columns:
                ord_disc = _dec_sum(sale_rows["discount_amount"])
            else:
                ord_disc = _ZERO

            if "order_total_tax" in sale_rows.columns and sale_rows["order_total_tax"].notna().any():
                ord_tax = _to_dec(sale_rows["order_total_tax"].dropna().iloc[0])
            elif "tax_amount" in sale_rows.columns:
                ord_tax = _dec_sum(sale_rows["tax_amount"])
            else:
                ord_tax = _ZERO

            if "order_total_shipping" in sale_rows.columns and sale_rows["order_total_shipping"].notna().any():
                ord_ship = _to_dec(sale_rows["order_total_shipping"].dropna().iloc[0])
            elif "shipping_amount" in sale_rows.columns:
                ord_ship = _dec_sum(sale_rows["shipping_amount"])
            else:
                ord_ship = _ZERO

            ord_refund = _ZERO
            if "refund_amount" in matched_rows.columns and matched_rows["refund_amount"].notna().any():
                ref_event_rows = matched_rows[grain_s.isin({"refund_event", "refund_line"})]
                if not ref_event_rows.empty:
                    ord_refund = _dec_sum(ref_event_rows["refund_amount"])
                else:
                    ord_refund = _dec_sum(sale_rows["refund_amount"])

            # Check if question asks specifically for profit/margin/cost on this order
            if re.search(r"\b(profit|margin|cogs|cost)\b", q):
                if sale_rows.attrs.get("cost_is_mutable_catalog") or (
                    "_cost_source" in sale_rows.columns
                    and (sale_rows["_cost_source"].fillna("").astype(str) == "mutable_catalog").any()
                ):
                    return unavailable(
                        "ecommerce_order_lookup",
                        f"Order {ord_label} Profit",
                        curr or UNIT_CURRENCY,
                        "Order gross profit",
                        f"Cannot compute historical profit for order {ord_label}: only mutable catalog cost is available",
                        build_provenance(df, match_mask, filters, id_cols, []),
                    )
                cost_col = next((c for c in ("historical_unit_cost", "cost_per_item") if c in sale_rows.columns and sale_rows[c].notna().any()), None)
                if not cost_col or sale_rows[cost_col].isna().any():
                    return unavailable(
                        "ecommerce_order_lookup",
                        f"Order {ord_label} Profit",
                        curr or UNIT_CURRENCY,
                        "Order gross profit",
                        f"Cannot compute profit for order {ord_label}: missing historical unit cost on one or more line items",
                        build_provenance(df, match_mask, filters, id_cols, []),
                    )

            breakdown = []
            for _, r in sale_rows.iterrows():
                item_entry: Dict[str, Any] = {
                    "order_id": ord_label,
                    "payment_status": payment_st,
                    "fulfillment_status": fulfill_st,
                }
                if store_label and store_label.lower() not in _INVALID_ID_TOKENS:
                    item_entry["store_id"] = store_label
                if pd.notna(r.get("product_sku")) and str(r.get("product_sku")).strip():
                    item_entry["product_sku"] = str(r.get("product_sku")).strip()
                if pd.notna(r.get("product_name")) and str(r.get("product_name")).strip():
                    item_entry["product_name"] = str(r.get("product_name")).strip()
                if pd.notna(r.get("quantity")):
                    item_entry["quantity"] = float(_to_dec(r.get("quantity")))
                if pd.notna(r.get("sale_amount")):
                    item_entry["amount"] = _round_dec(_to_dec(r.get("sale_amount")))
                if ord_disc > _ZERO:
                    item_entry["discount_amount"] = _round_dec(ord_disc)
                if ord_tax > _ZERO:
                    item_entry["tax_amount"] = _round_dec(ord_tax)
                if ord_ship > _ZERO:
                    item_entry["shipping_amount"] = _round_dec(ord_ship)
                if ord_refund > _ZERO:
                    item_entry["refund_amount"] = _round_dec(ord_refund)
                breakdown.append(item_entry)

            # Choose headline value based on what the user asked about the order
            if re.search(r"\b(refund|refunded|return)\b", q):
                val = _round_dec(ord_refund)
                metric_title = f"Order {ord_label} Refund Amount"
                unit_out = curr or UNIT_CURRENCY
            elif re.search(r"\b(discount|coupon)\b", q):
                val = _round_dec(ord_disc)
                metric_title = f"Order {ord_label} Discount"
                unit_out = curr or UNIT_CURRENCY
            elif re.search(r"\b(tax|gst|vat)\b", q):
                val = _round_dec(ord_tax)
                metric_title = f"Order {ord_label} Tax"
                unit_out = curr or UNIT_CURRENCY
            elif re.search(r"\b(shipping|delivery fee|freight)\b", q):
                val = _round_dec(ord_ship)
                metric_title = f"Order {ord_label} Shipping"
                unit_out = curr or UNIT_CURRENCY
            elif re.search(r"\b(how many|quantity|qty|units|items)\b", q):
                qty_val = _dec_sum(sale_rows["quantity"]) if "quantity" in sale_rows.columns else Decimal(len(sale_rows))
                val = float(qty_val)
                metric_title = f"Order {ord_label} Quantity"
                unit_out = UNIT_COUNT
            else:
                val = _round_dec(order_total)
                metric_title = f"Order {ord_label} Total ({payment_st}, {fulfill_st})"
                unit_out = curr or UNIT_CURRENCY

            assumptions = [
                f"Matched order {ord_label}" + (f" in store {store_label}" if store_label else ""),
                f"Payment status: {payment_st}; Fulfillment status: {fulfill_st}",
            ] + _timezone_note(df)
            prov = build_provenance(df, match_mask, filters, id_cols, assumptions)
            return KPIResult(
                key="ecommerce_order_lookup",
                name=metric_title,
                value=val,
                unit=unit_out,
                formula="Exact order record lookup (header totals deduplicated across lines)",
                status=STATUS_OK,
                period=_period_from_df(df, match_mask),
                breakdown=breakdown,
                breakdown_columns=list(breakdown[0].keys()) if breakdown else None,
                provenance=prov,
            )

    # ------------------------------------------------------------------
    # 2. Exact SKU / Variant Lookup (preserving leading zeros e.g. 00123)
    # ------------------------------------------------------------------
    sku_match = re.search(
        r"\b(?:sku|item\s+code|product\s+code|variant)\s*(?:no\.?|number|id|#)?\s*[:#-]?\s*([A-Za-z0-9_/-]*\d[A-Za-z0-9_/-]*)\b",
        raw_q,
        re.IGNORECASE,
    )
    if sku_match:
        raw_sku = sku_match.group(1).strip()
        wanted_sku = raw_sku.casefold()
        sku_cols = [c for c in ("product_sku", "sku", "variant_id", "product_code") if c in df.columns]
        if sku_cols:
            filtered_df, filter_notes = _filter_ecommerce_df(df, filters)
            sku_mask = pd.Series(False, index=filtered_df.index, dtype=bool)
            for col in sku_cols:
                # Exact string comparison preserving leading zeros ('00123' != '123')
                s = filtered_df[col].fillna("").astype(str).str.strip().str.casefold()
                sku_mask |= s == wanted_sku

            matched_sku_rows = filtered_df.loc[sku_mask]
            if matched_sku_rows.empty:
                return unavailable(
                    "ecommerce_sku_lookup",
                    f"SKU {raw_sku}",
                    UNIT_COUNT,
                    "Exact string SKU/variant match (preserving leading zeros)",
                    f"SKU or variant '{raw_sku}' was not found in the selected data",
                    build_provenance(filtered_df, sku_mask, filters, sku_cols, filter_notes),
                )

            # Check if this SKU is shared across multiple distinct variant_ids (ambiguous SKU)
            if "variant_id" in matched_sku_rows.columns and "product_sku" in matched_sku_rows.columns:
                sku_exact = matched_sku_rows["product_sku"].fillna("").astype(str).str.strip().str.casefold() == wanted_sku
                if sku_exact.any():
                    variants = sorted({
                        str(v).strip() for v in matched_sku_rows.loc[sku_exact, "variant_id"].dropna().unique()
                        if str(v).strip().lower() not in _INVALID_ID_TOKENS
                    })
                    if len(variants) > 1 and re.search(r"\b(stock|inventory|on[- ]hand|available|warehouse|location|cost|margin|profit)\b", q):
                        return unavailable(
                            "ecommerce_sku_lookup",
                            f"SKU {raw_sku} (Ambiguous Variant)",
                            UNIT_COUNT,
                            "Variant-safe SKU lookup",
                            f"SKU '{raw_sku}' is shared by multiple variants ({', '.join(variants)}). "
                            f"Please query by immutable variant_id to avoid an ambiguous SKU join.",
                            build_provenance(filtered_df, sku_mask, filters, ["product_sku", "variant_id"], filter_notes),
                        )

            # If asking about stock/inventory for this SKU/variant
            if re.search(r"\b(stock|inventory|on[- ]hand|available|warehouse|location)\b", q) and not re.search(r"\b(sales|revenue|sold)\b", q):
                inv_rows = matched_sku_rows
                if "record_grain" in inv_rows.columns:
                    inv_grain = inv_rows["record_grain"].fillna("").astype(str).str.lower() == "inventory_observation"
                    if inv_grain.any():
                        inv_rows = inv_rows[inv_grain]
                if "stock_qty" not in inv_rows.columns or not inv_rows["stock_qty"].notna().any():
                    return unavailable(
                        "ecommerce_sku_lookup",
                        f"SKU {raw_sku} Stock",
                        UNIT_COUNT,
                        "Latest inventory observation by variant and location",
                        f"No inventory observations recorded for SKU '{raw_sku}'",
                        build_provenance(filtered_df, sku_mask, filters, sku_cols, filter_notes),
                    )
                inv_rows = inv_rows.copy()
                observed = pd.Series(pd.NaT, index=inv_rows.index, dtype="datetime64[ns, UTC]")
                for column in ("observed_at", "date"):
                    if column in inv_rows:
                        observed = observed.fillna(pd.to_datetime(inv_rows[column], errors="coerce", utc=True))
                inv_rows["_obs"] = observed
                dedup_cols = [c for c in ("store_id", "variant_id", "product_sku", "location_id", "location_name") if c in inv_rows.columns]
                formula = "Sum of latest observed stock_qty across locations for exact SKU/variant"
                if dedup_cols:
                    repeated = inv_rows.duplicated(dedup_cols, keep=False)
                    latest = inv_rows.groupby(dedup_cols, dropna=False)["_obs"].transform("max")
                    latest_rows = inv_rows.loc[~repeated | inv_rows["_obs"].eq(latest)]
                    if (repeated & observed.isna()).any() or latest_rows["stock_qty"].isna().any() or (
                        latest_rows.groupby(dedup_cols, dropna=False)["stock_qty"].nunique().gt(1).any()
                    ):
                        return unavailable(
                            "ecommerce_sku_lookup", f"SKU {raw_sku} Stock", UNIT_COUNT, formula,
                            "The latest inventory observation has missing dates or missing or conflicting quantities.",
                            build_provenance(filtered_df, sku_mask, filters, sku_cols + ["stock_qty"], filter_notes),
                        )
                    inv_rows = latest_rows
                    inv_rows = inv_rows.drop_duplicates(subset=dedup_cols, keep="first")
                contributing = pd.Series(True, index=inv_rows.index)
                total_stock = _dec_sum(inv_rows["stock_qty"])
                breakdown = []
                for _, r in inv_rows.iterrows():
                    breakdown.append({
                        "product_sku": str(r.get("product_sku") or raw_sku),
                        "variant_id": str(r.get("variant_id") or ""),
                        "location": str(r.get("location_name") or r.get("location_id") or "default"),
                        "stock_units": float(_to_dec(r.get("stock_qty"))),
                    })
                return KPIResult(
                    key="ecommerce_sku_lookup",
                    name=f"SKU {raw_sku} On-Hand Stock",
                    value=float(total_stock),
                    unit="units",
                    formula=formula,
                    status=STATUS_OK,
                    period=_period_from_df(inv_rows, contributing, date_col="_obs"),
                    breakdown=breakdown,
                    breakdown_columns=["product_sku", "variant_id", "location", "stock_units"],
                    provenance=build_provenance(
                        inv_rows, contributing, filters,
                        sku_cols + ["stock_qty"] + [c for c in ("observed_at", "date") if c in inv_rows], filter_notes,
                    ),
                )

            # Otherwise compute sales & units for this exact SKU
            sale_mask, elig_notes = _get_sale_mask(filtered_df)
            active_sku_mask = sku_mask & sale_mask
            sku_sales = filtered_df.loc[active_sku_mask]
            curr, curr_err = _resolve_currency(filtered_df, active_sku_mask if active_sku_mask.any() else sku_mask)
            if curr_err:
                return unavailable("ecommerce_sku_lookup", f"SKU {raw_sku}", UNIT_CURRENCY, "Exact SKU sales lookup", curr_err)
            if sku_sales.empty:
                return KPIResult(
                    key="ecommerce_sku_lookup",
                    name=f"SKU {raw_sku} Sales",
                    value=0.0,
                    unit="units" if re.search(r"\b(units?|qty|quantity|how many)\b", q) else (curr or UNIT_CURRENCY),
                    formula="Exact SKU match over eligible orders",
                    status=STATUS_OK,
                    provenance=build_provenance(filtered_df, sku_mask, filters, sku_cols, filter_notes + elig_notes + ["Zero eligible sales found for this SKU"]),
                )

            qty_sold = _dec_sum(sku_sales["quantity"]) if "quantity" in sku_sales.columns else Decimal(len(sku_sales))
            ref_qty = _dec_sum(sku_sales["refunded_qty"]) if "refunded_qty" in sku_sales.columns else _ZERO
            net_qty = max(_ZERO, qty_sold - ref_qty)
            rev_col = next((c for c in ("sale_amount", "net_amount", "gross_amount") if c in sku_sales.columns and sku_sales[c].notna().any()), None)
            gross_rev = _dec_sum(sku_sales[rev_col]) if rev_col else _ZERO
            ref_amt = _dec_sum(sku_sales["merchandise_refund_amount"]) if "merchandise_refund_amount" in sku_sales.columns and sku_sales["merchandise_refund_amount"].notna().any() else (
                _dec_sum(sku_sales["refund_amount"]) if "refund_amount" in sku_sales.columns else _ZERO
            )
            net_rev = max(_ZERO, gross_rev - ref_amt)
            prod_title = str(sku_sales["product_name"].dropna().iloc[0]) if "product_name" in sku_sales.columns and sku_sales["product_name"].notna().any() else raw_sku

            asks_units = bool(re.search(r"\b(units?|qty|quantity|how many)\b", q) and not re.search(r"\b(revenue|sales amount|net sales|gmv)\b", q))
            breakdown = [{
                "product_sku": raw_sku,
                "product": prod_title,
                "units": float(net_qty),
                "revenue": _round_dec(net_rev),
            }]
            return KPIResult(
                key="ecommerce_sku_lookup",
                name=f"SKU {raw_sku} ({prod_title}) {'Units Sold' if asks_units else 'Net Sales'}",
                value=float(net_qty) if asks_units else _round_dec(net_rev),
                unit="units" if asks_units else (curr or UNIT_CURRENCY),
                formula="Exact SKU string match over eligible orders (preserving leading zeros)",
                status=STATUS_OK,
                period=_period_from_df(filtered_df, active_sku_mask),
                breakdown=breakdown,
                breakdown_columns=["product_sku", "product", "units", "revenue"],
                provenance=build_provenance(filtered_df, active_sku_mask, filters, sku_cols + ([rev_col] if rev_col else []), filter_notes + elig_notes),
            )

    if (re.search(r"\bsku(?:s)?\b", q)
            and re.search(r"\b(?:most|highest|top|sab se zyada)\b", q)
            and re.search(r"\bunits?\b", q)):
        ranked = units_sold_by_sku(df, filters, domain)
        if not ranked.is_available or not ranked.breakdown:
            return ranked
        top = ranked.breakdown[0]
        return replace(ranked, name=f"Top SKU {top['sku']} by Units Sold",
                       value=top["units_sold"], breakdown=[top])

    # ------------------------------------------------------------------
    # 3. Anomaly Detection & Explanation Queries
    # ------------------------------------------------------------------
    if re.search(
        r"\b(anomal(?:y|ies)|outlier(?:s)?|refund\s+surge(?:s)?|margin\s+erosion|duplicate\s+order(?:s)?|"
        r"order\s+collision(?:s)?|unusual\s+discount(?:s)?|fulfillment\s+bottleneck(?:s)?|suspicious\s+order(?:s)?)\b",
        q,
    ):
        from app.anomaly.detectors import DetectorConfig, run_all_detectors
        filtered_df, filter_notes = _filter_ecommerce_df(df, filters)
        anomalies = run_all_detectors(filtered_df, DetectorConfig(), domain="ecommerce")
        breakdown = []
        source_rows_set: set[int] = set()
        for a in anomalies:
            for r_num in (a.source_rows or []):
                try:
                    source_rows_set.add(int(r_num))
                except (TypeError, ValueError):
                    pass
            breakdown.append({
                "type": a.type,
                "severity": a.severity,
                "title": a.title,
                "description": a.description,
                "recommendation": a.recommendation,
            })
        mask = (
            filtered_df["source_row"].isin(source_rows_set)
            if ("source_row" in filtered_df.columns and source_rows_set)
            else pd.Series(True, index=filtered_df.index, dtype=bool)
        )
        return KPIResult(
            key="ecommerce_anomaly_scan",
            name="E-Commerce Anomaly Scan",
            value=len(anomalies),
            unit=UNIT_COUNT,
            formula="Deterministic statistical & rule-based e-commerce anomaly detectors",
            status=STATUS_OK,
            period=_period_from_df(filtered_df, mask),
            breakdown=breakdown,
            breakdown_columns=["type", "severity", "title", "description", "recommendation"] if breakdown else None,
            provenance=build_provenance(filtered_df, mask, filters, [], filter_notes + [f"Detected {len(anomalies)} anomaly event(s)"]),
        )

    # ------------------------------------------------------------------
    # 4. Period-over-Period Comparison ('vs', 'versus', 'compare')
    # ------------------------------------------------------------------
    if re.search(r"\b(compare|vs\.?|versus|difference\s+between|month[- ]over[- ]month|week[- ]over[- ]week)\b", q):
        # Check for two explicit months or 'this month vs last month' or 'last N days vs previous N days'
        if "date" in df.columns and df["date"].notna().any():
            dates = pd.to_datetime(df["date"], errors="coerce").dropna()
            if not dates.empty:
                latest = dates.max().normalize()
                p1_filters: Optional[KPIFilters] = None
                p2_filters: Optional[KPIFilters] = None
                p1_label = "Current Period"
                p2_label = "Prior Period"

                m_days = re.search(r"\b(?:last|past)\s+(\d{1,3})\s+days?\b", q)
                from calendar import month_name

                month_pattern = "|".join(month_name[1:])
                explicit_months = re.findall(rf"\b({month_pattern})\s+(20\d{{2}})\b", raw_q, re.I)
                if len(explicit_months) == 2:
                    first, second = [
                        pd.Period(f"{year}-{list(month_name).index(month.title()):02d}", freq="M")
                        for month, year in explicit_months
                    ]
                    p1_label, p2_label = str(first), str(second)
                    p1_filters, p2_filters = [
                        replace(filters, date_from=str(period.start_time.date()),
                                date_to=str(period.end_time.date()), month=None, day=None, year=None)
                        for period in (first, second)
                    ]
                elif m_days:
                    n_days = int(m_days.group(1))
                    p1_end = latest
                    p1_start = p1_end - pd.Timedelta(days=n_days - 1)
                    p2_end = p1_start - pd.Timedelta(days=1)
                    p2_start = p2_end - pd.Timedelta(days=n_days - 1)
                    p1_label = f"Last {n_days}d ({p1_start:%Y-%m-%d} to {p1_end:%Y-%m-%d})"
                    p2_label = f"Previous {n_days}d ({p2_start:%Y-%m-%d} to {p2_end:%Y-%m-%d})"
                    p1_filters = replace(filters, date_from=p1_start.strftime("%Y-%m-%d"), date_to=p1_end.strftime("%Y-%m-%d"), month=None, day=None, year=None)
                    p2_filters = replace(filters, date_from=p2_start.strftime("%Y-%m-%d"), date_to=p2_end.strftime("%Y-%m-%d"), month=None, day=None, year=None)
                elif re.search(r"\b(month|mahine|mahina)\b", q):
                    p1_end = latest
                    p1_start = latest.replace(day=1)
                    p2_end = p1_start - pd.Timedelta(days=1)
                    p2_start = p2_end.replace(day=1)
                    p1_label = f"Current Month ({p1_start:%Y-%m})"
                    p2_label = f"Prior Month ({p2_start:%Y-%m})"
                    p1_filters = replace(filters, date_from=p1_start.strftime("%Y-%m-%d"), date_to=p1_end.strftime("%Y-%m-%d"), month=None, day=None, year=None)
                    p2_filters = replace(filters, date_from=p2_start.strftime("%Y-%m-%d"), date_to=p2_end.strftime("%Y-%m-%d"), month=None, day=None, year=None)

                if p1_filters is not None and p2_filters is not None:
                    target_fn = ecommerce_net_sales
                    if re.search(r"\b(refunds?|returns?)\b", q):
                        target_fn = total_refunds_ecom
                    elif re.search(r"\b(profit)\b", q):
                        target_fn = ecom_gross_profit
                    elif re.search(r"\b(gmv|gross)\b", q):
                        target_fn = gmv
                    elif re.search(r"\b(orders?|order count)\b", q):
                        target_fn = total_orders
                    elif re.search(r"\b(aov|average order)\b", q):
                        target_fn = average_order_value_ecom

                    r1 = target_fn(df, p1_filters, domain=domain)
                    r2 = target_fn(df, p2_filters, domain=domain)
                    if r1.is_available and r2.is_available and r1.unit != r2.unit:
                        return unavailable(f"{r1.key}_comparison", "Period Comparison",
                                           UNIT_CURRENCY, "Compare the two selected periods",
                                           "The periods use different currencies")
                    if r1.is_available and r2.is_available and r1.value is not None and r2.value is not None:
                        v1 = _to_dec(r1.value)
                        v2 = _to_dec(r2.value)
                        diff = v1 - v2
                        pct_change = _round_dec((diff * _HUNDRED) / v2) if v2 != _ZERO else None
                        breakdown = [
                            {"period": p1_label, "value": _round_dec(v1), "unit": r1.unit},
                            {"period": p2_label, "value": _round_dec(v2), "unit": r2.unit},
                            {"period": "Difference", "value": _round_dec(diff), "sales_change_pct": pct_change},
                        ]
                        combined_rows = sorted(set(r1.provenance.source_rows) | set(r2.provenance.source_rows))
                        prov = Provenance(
                            sources=sorted(set(r1.provenance.sources) | set(r2.provenance.sources)),
                            row_count=r1.provenance.row_count + r2.provenance.row_count,
                            source_rows=combined_rows,
                            source_row_refs=list(dict.fromkeys(
                                r1.provenance.source_row_refs + r2.provenance.source_row_refs
                            )),
                            filter_description=f"{p1_label} vs {p2_label}",
                            columns_used=sorted(set(r1.provenance.columns_used) | set(r2.provenance.columns_used)),
                            assumptions=list(dict.fromkeys(r1.provenance.assumptions + r2.provenance.assumptions)),
                        )
                        return KPIResult(
                            key=f"{r1.key}_comparison",
                            name=f"{r1.name} Comparison ({p1_label} vs {p2_label})",
                            value=_round_dec(diff),
                            unit=r1.unit,
                            formula=f"{r1.name}({p1_label}) - {r1.name}({p2_label})",
                            status=STATUS_OK,
                            breakdown=breakdown,
                            breakdown_columns=["period", "value", "unit", "sales_change_pct"],
                            provenance=prov,
                        )

                    unavailable_period = r1 if not r1.is_available else r2
                    return unavailable(f"{r1.key}_comparison", "Period Comparison",
                                       r1.unit, "Compare the two selected periods",
                                       unavailable_period.reason or "Comparable values are unavailable")

    if filters.option("date_basis") and re.search(r"\b(refunds?|returns?)\b", q):
        return total_refunds_ecom(df, filters, domain)

    if re.fullmatch(r"(?:what (?:is|are)\s+)?(?:(?:our|the|total)\s+)*net (?:sales(?: revenue)?|revenue)[?.!]*", q.strip()):
        return ecommerce_net_sales(df, filters, domain)

    return None


# ---------------------------------------------------------------------------
# Engine Registration Hook
# ---------------------------------------------------------------------------

def register(engine, domain: str = "ecommerce") -> None:
    """
    Attach the E-Commerce domain KPIs to a KPIEngine instance.
    """
    from app.analytics.engine import KPISpec

    specs = [
        KPISpec("gmv", "Gross Merchandise Value (GMV)", UNIT_CURRENCY,
                "Total merchandise sales before discounts and refunds.", gmv, domain=domain, tags=("money", "headline")),
        KPISpec("ecommerce_net_sales", "Net Sales", UNIT_CURRENCY,
                "Gross sales minus discounts and refunds.", ecommerce_net_sales, domain=domain, tags=("money", "headline")),
        KPISpec("total_orders", "Total Orders", UNIT_COUNT,
                "Distinct eligible orders count.", total_orders, domain=domain, tags=("volume", "headline")),
        KPISpec("average_order_value_ecom", "Average Order Value (AOV)", UNIT_CURRENCY,
                "Eligible sales / total unique orders.", average_order_value_ecom, domain=domain, tags=("money", "headline")),
        KPISpec("total_discounts_applied", "Total Discounts", UNIT_CURRENCY,
                "Sum of discount deductions.", total_discounts_applied, domain=domain, tags=("money",)),
        KPISpec("total_tax_ecom", "Total Tax", UNIT_CURRENCY,
                "Sum of order taxes net of tax refunds.", total_tax_ecom, domain=domain, tags=("money",)),
        KPISpec("total_shipping_ecom", "Total Shipping", UNIT_CURRENCY,
                "Sum of shipping charges net of shipping refunds.", total_shipping_ecom, domain=domain, tags=("money",)),
        KPISpec("total_collected_cash_ecom", "Total Collected / Reconciled Order Value", UNIT_CURRENCY,
                "Net Sales + Net Tax + Net Shipping.", total_collected_cash_ecom, domain=domain, tags=("money",)),
        KPISpec("total_refunds_ecom", "Total Refunds", UNIT_CURRENCY,
                "Sum of merchandise and unallocated order refunds.", total_refunds_ecom, domain=domain, tags=("money",)),
        KPISpec("merchandise_refunds_ecom", "Merchandise Refunds", UNIT_CURRENCY,
                "Line-allocated merchandise refund value.", merchandise_refunds_ecom, domain=domain, tags=("money",)),
        KPISpec("unallocated_refunds_ecom", "Unallocated Order Refunds", UNIT_CURRENCY,
                "Order-level unallocated refund adjustments.", unallocated_refunds_ecom, domain=domain, tags=("money",)),
        KPISpec("refunded_order_pct_ecom", "Refunded Order %", UNIT_PERCENT,
                "(Distinct Orders with Refunds / Total Eligible Orders) * 100.", refunded_order_pct_ecom, domain=domain, tags=("ratio",)),
        KPISpec("refund_rate_pct_ecom", "Refund Rate %", UNIT_PERCENT,
                "(Total refunds / Gross sales) * 100.", refund_rate_pct_ecom, domain=domain, tags=("ratio",)),
        KPISpec("ecom_cogs", "Cost of Goods Sold (COGS)", UNIT_CURRENCY,
                "Net units sold * historical unit cost.", ecom_cogs, domain=domain, tags=("money",)),
        KPISpec("ecom_gross_profit", "Gross Profit", UNIT_CURRENCY,
                "Revenue minus COGS.", ecom_gross_profit, domain=domain, tags=("money", "headline")),
        KPISpec("ecom_gross_margin_pct", "Gross Margin %", UNIT_PERCENT,
                "(Gross profit / Revenue) * 100.", ecom_gross_margin_pct, domain=domain, tags=("ratio",)),
        KPISpec("unique_customers_count", "Unique Customers", UNIT_COUNT,
                "Distinct identified buyer count.", unique_customers_count, domain=domain, tags=("volume",)),
        KPISpec("repeat_customer_rate_pct", "Repeat Customer Rate %", UNIT_PERCENT,
                "(Identified Customers with >= 2 orders / Total Customers) * 100.", repeat_customer_rate_pct, domain=domain, tags=("ratio",)),
        KPISpec("avg_items_per_order", "Avg Items Per Order", UNIT_COUNT,
                "Total units sold / unique orders.", avg_items_per_order, domain=domain, tags=("volume",)),
        KPISpec("order_status_breakdown_ecom", "Order Status Breakdown", UNIT_COUNT,
                "Distinct orders by financial/fulfillment status.", order_status_breakdown_ecom, domain=domain, tags=("breakdown", "volume")),
        KPISpec("payment_gateway_breakdown_ecom", "Payment Gateway Breakdown", UNIT_CURRENCY,
                "Orders and value grouped by payment gateway.", payment_gateway_breakdown_ecom, domain=domain, tags=("breakdown", "money")),
        KPISpec("fulfillment_metrics_ecom", "Order Fulfillment Rate %", UNIT_PERCENT,
                "(Fulfilled Orders / Total Eligible Orders) * 100.", fulfillment_metrics_ecom, domain=domain, tags=("ratio", "breakdown")),
        KPISpec("units_sold_by_sku", "Units Sold by SKU", UNIT_COUNT,
                "Net units sold grouped by SKU.", units_sold_by_sku, domain=domain, tags=("breakdown", "volume")),
        KPISpec("top_products_ecom", "Top Products by Net Sales", UNIT_CURRENCY,
                "Products ranked by net sales.", top_products_ecom, domain=domain, tags=("breakdown", "money")),
        KPISpec("category_revenue_mix_ecom", "Category Revenue Mix", UNIT_CURRENCY,
                "Sales and share % by category.", category_revenue_mix_ecom, domain=domain, tags=("breakdown", "money")),
        KPISpec("slow_moving_skus_count", "Slow Moving SKUs", UNIT_COUNT,
                "SKUs with <= 1 unit sold.", slow_moving_skus_count, domain=domain, tags=("volume", "breakdown")),
        KPISpec("inventory_velocity_ecom", "Daily Inventory Sales Velocity", "units/day",
                "Total net units sold / observed window days.", inventory_velocity_ecom, domain=domain, tags=("volume",)),
        KPISpec("sell_through_rate_ecom", "Sell-Through Rate %", UNIT_PERCENT,
                "Net units sold / (Net units sold + Ending stock) * 100.", sell_through_rate_ecom, domain=domain, tags=("ratio",)),
        KPISpec("review_count_ecom", "Customer Review Count", UNIT_COUNT,
                "Valid deduplicated customer reviews count.", review_count_ecom, domain=domain, tags=("volume",)),
        KPISpec("avg_customer_rating", "Avg Customer Rating", "stars",
                "Average star rating across valid reviews.", avg_customer_rating, domain=domain, tags=("ratio",)),
        KPISpec("rating_distribution_ecom", "Review Rating Distribution", UNIT_COUNT,
                "Review counts and shares across 1-5 stars.", rating_distribution_ecom, domain=domain, tags=("breakdown",)),
        KPISpec("positive_review_share_pct", "Positive Review Share % (>= 4★)", UNIT_PERCENT,
                "Share of valid reviews with rating >= 4 stars.", positive_review_share_pct, domain=domain, tags=("ratio",)),
    ]

    for spec in specs:
        engine.register(spec, replace=True)
