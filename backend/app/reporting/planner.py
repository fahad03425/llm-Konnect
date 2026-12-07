"""
Module 6.8 — Offline Dynamic Report Planner & Domain Diagnostics Engine.

Inspects the selected dataset + computed `ReportData`, computes domain-specific
decision enrichments (Pharmacy & E-Commerce), scores section materiality/urgency,
and builds a schema-adaptive `ReportBlueprint` with zero network calls.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple
import pandas as pd

from app.reporting.blueprint import (
    PRIORITY_CRITICAL,
    PRIORITY_HEALTHY,
    PRIORITY_HIGH,
    PRIORITY_INFO,
    PRIORITY_WATCH,
    ActionItem,
    BlueprintSection,
    DataCapabilityProfile,
    KPICard,
    ReportBlueprint,
    TableBlock,
)
from app.reporting.models import ReportData


def _find_col(df: Optional[pd.DataFrame], candidates: List[str]) -> Optional[str]:
    if df is None or df.empty:
        return None
    for c in candidates:
        if c in df.columns:
            return c
        extra_c = f"_extra.{c}"
        if extra_c in df.columns:
            return extra_c
    lower_map = {col.replace("_extra.", "").strip().lower(): col for col in df.columns}
    for c in candidates:
        hit = lower_map.get(c.strip().lower())
        if hit:
            return hit
    return None


def _kpi_val(report_data: ReportData, key: str) -> Optional[float]:
    res = report_data.kpis.get(key)
    if res is None:
        return None
    status = getattr(res, "status", "ok") if not isinstance(res, dict) else res.get("status", "ok")
    raw = getattr(res, "value", None) if not isinstance(res, dict) else res.get("value")
    if status != "ok" or raw is None:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _fmt_money(value: Optional[float], currency: str) -> str:
    if value is None:
        return "Unavailable"
    curr = (currency or "PKR").strip()
    if curr == "PKR":
        if abs(value) >= 1_000_000:
            return f"PKR {value * 1e-6:,.2f}M"
        return f"PKR {value:,.0f}"
    if abs(value) >= 1_000_000:
        return f"{curr} {value * 1e-6:,.2f}M"
    return f"{curr} {value:,.2f}"


def _fmt_exact_money(value: Optional[float], currency: str) -> str:
    if value is None:
        return "Unavailable"
    curr = (currency or "PKR").strip()
    if curr == "PKR":
        return f"PKR {value:,.0f}"
    return f"{curr} {value:,.2f}"


def _fmt_pct(value: Optional[float]) -> str:
    if value is None:
        return "Unavailable"
    return f"{value:.1f}%"


def _fmt_delta(value: Optional[float]) -> Optional[str]:
    if value is None:
        return None
    arrow = "▲" if value >= 0 else "▼"
    return f"{arrow} {value:+.1f}% vs prior"


# ---------------------------------------------------------------------------
# 1. Domain Enrichment Computation (Deterministic)
# ---------------------------------------------------------------------------


def compute_domain_enrichments(
    report_data: ReportData,
    source_df: Optional[pd.DataFrame] = None,
    raw_df: Optional[pd.DataFrame] = None,
) -> None:
    """
    Populate high-value deterministic BI diagnostics on `report_data` for both
    Pharmacy and E-Commerce domains. Safe on minimal or partial schemas.
    """
    df = source_df if (source_df is not None and not source_df.empty) else raw_df
    is_ecom = str(report_data.domain or "").strip().lower() == "ecommerce"

    # A. Revenue / Order Velocity Bridge (period-over-period decomposition)
    comp = report_data.period_comparison or {}
    if is_ecom:
        rev_c = comp.get("ecommerce_net_sales") or comp.get("gmv") or {}
        ord_c = comp.get("total_orders") or {}
        aov_c = comp.get("average_order_value_ecom") or {}
    else:
        rev_c = comp.get("total_revenue") or {}
        ord_c = comp.get("transaction_count") or {}
        aov_c = comp.get("average_transaction_value") or {}

    if isinstance(rev_c, dict) and rev_c.get("change_pct") is not None:
        rev_chg = float(rev_c["change_pct"])
        ord_chg = float(ord_c["change_pct"]) if isinstance(ord_c, dict) and ord_c.get("change_pct") is not None else None
        aov_chg = float(aov_c["change_pct"]) if isinstance(aov_c, dict) and aov_c.get("change_pct") is not None else None
        driver = "balanced volume and ticket movement"
        if ord_chg is not None and aov_chg is not None:
            if abs(ord_chg) >= abs(aov_chg) * 1.35:
                driver = "order/transaction volume"
            elif abs(aov_chg) >= abs(ord_chg) * 1.35:
                driver = "average basket / order value"
        report_data.revenue_bridge = {
            "revenue_change_pct": round(rev_chg, 2),
            "volume_change_pct": round(ord_chg, 2) if ord_chg is not None else None,
            "ticket_change_pct": round(aov_chg, 2) if aov_chg is not None else None,
            "primary_driver": driver,
            "current_revenue": rev_c.get("current"),
            "previous_revenue": rev_c.get("previous"),
        }

    # B. ABC Pareto Concentration (both domains)
    if df is not None and not df.empty:
        prod_col = _find_col(df, ["product_name", "Product_Name", "generic_name", "drug_name", "product_sku", "product_id"])
        amt_col = _find_col(df, ["sale_amount", "amount", "Amount", "Total_Amount", "sales_amount", "net_sales", "gross_amount"])
        if prod_col and amt_col:
            work = df[[prod_col, amt_col]].copy()
            work["_amt"] = pd.to_numeric(work[amt_col], errors="coerce").fillna(0.0)
            work = work[work["_amt"] > 0]
            if not work.empty:
                sku_rev = work.groupby(prod_col)["_amt"].sum().sort_values(ascending=False)
                total_sku_rev = float(sku_rev.sum())
                n_skus = len(sku_rev)
                if total_sku_rev > 0 and n_skus >= 2:
                    cum_share = (sku_rev.cumsum() / total_sku_rev) * 100.0
                    class_a = int((cum_share <= 80.0).sum()) or 1
                    class_b = int(((cum_share > 80.0) & (cum_share <= 95.0)).sum())
                    class_c = max(0, n_skus - class_a - class_b)
                    top_10_n = max(1, int(round(n_skus * 0.10)))
                    top_10_share = float((sku_rev.head(top_10_n).sum() / total_sku_rev) * 100.0)
                    class_a_rev_share = float((sku_rev.head(class_a).sum() / total_sku_rev) * 100.0)
                    report_data.abc_inventory = {
                        "total_skus": n_skus,
                        "class_a_count": class_a,
                        "class_a_rev_share_pct": round(class_a_rev_share, 1),
                        "class_b_count": class_b,
                        "class_c_count": class_c,
                        "top_10_pct_sku_count": top_10_n,
                        "top_10_pct_revenue_share": round(top_10_share, 1),
                        "dead_stock_total": _kpi_val(report_data, "dead_stock_value") or 0.0,
                    }

    # C. Pharmacy-specific enrichments
    if not is_ecom:
        # C1. Expiry buckets (Expired, 0-30d, 31-60d, 61-90d) + top at-risk batches
        exp_val = _kpi_val(report_data, "expired_stock_value")
        d30 = _kpi_val(report_data, "expiring_value_30d")
        d60 = _kpi_val(report_data, "expiring_value_60d")
        d90 = _kpi_val(report_data, "expiring_value_90d")
        near_total = _kpi_val(report_data, "near_expiry_total")

        top_batches: List[Dict[str, Any]] = []
        for ek in ("expiring_value_30d", "near_expiry_total", "expiring_value_60d", "expiring_value_90d", "expired_stock_value"):
            res = report_data.kpis.get(ek)
            bd = getattr(res, "breakdown", None) if res is not None else None
            if isinstance(bd, list) and bd:
                for row in bd[:12]:
                    if isinstance(row, dict):
                        val = float(row.get("amount") or row.get("value") or row.get("stock_value") or row.get("line_value") or 0.0)
                        top_batches.append({
                            "name": str(row.get("name") or row.get("product_name") or row.get("generic_name") or row.get("product_id") or "Batch"),
                            "batch_no": str(row.get("batch_no") or row.get("batch") or "—"),
                            "expiry_date": str(row.get("expiry_date") or "—"),
                            "days_to_expiry": row.get("days_to_expiry"),
                            "value": val,
                        })
                if top_batches:
                    break

        if not top_batches and df is not None and not df.empty:
            exp_col = _find_col(df, ["expiry_date", "Expiry_Date", "exp_date"])
            prod_col = _find_col(df, ["product_name", "Product_Name", "generic_name", "product_id"])
            if exp_col and prod_col:
                exp_dt = pd.to_datetime(df[exp_col], errors="coerce")
                date_col = _find_col(df, ["date", "Bill_Date", "Date"])
                ref_dt = pd.to_datetime(df[date_col], errors="coerce").max() if date_col else pd.Timestamp.now()
                if pd.isna(ref_dt):
                    ref_dt = pd.Timestamp.now()
                days_left = (exp_dt - ref_dt).dt.days
                val_col = _find_col(df, ["stock_value", "amount", "cost"])
                qty_col = _find_col(df, ["stock", "closing_stock_qty", "quantity"])
                cost_col = _find_col(df, ["cost", "unit_price"])
                if val_col or (qty_col and cost_col):
                    work = df.copy()
                    work["_days"] = days_left
                    if qty_col and cost_col and val_col == "amount":
                        work["_val"] = (
                            pd.to_numeric(work[qty_col], errors="coerce").fillna(0.0).clip(lower=0)
                            * pd.to_numeric(work[cost_col], errors="coerce").fillna(0.0).clip(lower=0)
                        )
                    else:
                        work["_val"] = pd.to_numeric(work[val_col], errors="coerce").fillna(0.0).clip(lower=0)
                    valid = work[work["_days"].notna() & (work["_val"] > 0)]
                    if not valid.empty:
                        if exp_val is None:
                            exp_val = float(valid[valid["_days"] <= 0]["_val"].sum())
                        if d30 is None:
                            d30 = float(valid[(valid["_days"] > 0) & (valid["_days"] <= 30)]["_val"].sum())
                        if d60 is None:
                            d60 = float(valid[(valid["_days"] > 30) & (valid["_days"] <= 60)]["_val"].sum())
                        if d90 is None:
                            d90 = float(valid[(valid["_days"] > 60) & (valid["_days"] <= 90)]["_val"].sum())
                        at_risk = valid[valid["_days"] <= 90].sort_values(by=["_days", "_val"], ascending=[True, False]).head(10)
                        batch_col = _find_col(df, ["batch_no", "batch"])
                        for _, r in at_risk.iterrows():
                            top_batches.append({
                                "name": str(r[prod_col]),
                                "batch_no": str(r[batch_col]) if batch_col and pd.notna(r[batch_col]) else "—",
                                "expiry_date": str(r[exp_col])[:10],
                                "days_to_expiry": int(r["_days"]),
                                "value": float(r["_val"]),
                            })

        total_exp_risk = sum(float(v or 0.0) for v in (exp_val, d30, d60, d90))
        if total_exp_risk == 0 and near_total:
            total_exp_risk = float(near_total)
        if total_exp_risk > 0 or top_batches:
            report_data.expiry_buckets = {
                "expired": round(float(exp_val or 0.0), 2),
                "days_0_30": round(float(d30 if d30 is not None else (near_total or 0.0)), 2),
                "days_31_60": round(float(d60 or 0.0), 2),
                "days_61_90": round(float(d90 or 0.0), 2),
                "total_exposure": round(float(total_exp_risk), 2),
                "top_at_risk_batches": top_batches[:10],
            }

        # C2. Cashier Discount Audit
        if df is not None and not df.empty:
            cash_col = _find_col(df, ["Cashier_Name", "cashier", "Cashier", "staff_id"])
            amt_col = _find_col(df, ["Amount", "amount", "sales_amount", "Total_Amount"])
            disc_col = _find_col(df, ["Discount_Amount", "discount_amount", "Flat_Discount_Amount", "Item_Discount_Total"])
            inv_col = _find_col(df, ["Bill_No", "invoice_id", "Invoice_No"])
            if cash_col and amt_col and disc_col:
                work = df.copy()
                work["_amt"] = pd.to_numeric(work[amt_col], errors="coerce").fillna(0.0)
                work["_disc"] = pd.to_numeric(work[disc_col], errors="coerce").fillna(0.0).abs()
                grp = work.groupby(cash_col).agg(
                    revenue=("_amt", "sum"),
                    discounts=("_disc", "sum"),
                    invoices=(inv_col, "nunique") if inv_col else ("_amt", "count"),
                ).reset_index()
                if not grp.empty and float(grp["discounts"].sum()) > 0:
                    grp["discount_rate_pct"] = (
                        grp["discounts"] / (grp["revenue"] + grp["discounts"]).replace(0, 1) * 100.0
                    )
                    grp = grp.sort_values(by="discount_rate_pct", ascending=False)
                    report_data.cashier_discount_audit = [
                        {
                            "cashier": str(r[cash_col]),
                            "revenue": round(float(r["revenue"]), 2),
                            "invoices": int(r["invoices"]),
                            "discounts": round(float(r["discounts"]), 2),
                            "discount_rate_pct": round(float(r["discount_rate_pct"]), 2),
                        }
                        for _, r in grp.head(10).iterrows()
                    ]

    # D. E-Commerce-specific enrichments
    if is_ecom:
        # D1. Gross-to-Net Waterfall
        gmv = _kpi_val(report_data, "gmv")
        discounts = _kpi_val(report_data, "total_discounts_applied") or 0.0
        refunds = _kpi_val(report_data, "total_refunds_ecom") or 0.0
        net_sales = _kpi_val(report_data, "ecommerce_net_sales")
        cogs = _kpi_val(report_data, "ecom_cogs")
        gross_profit = _kpi_val(report_data, "ecom_gross_profit")
        gm_pct = _kpi_val(report_data, "ecom_gross_margin_pct")
        if gmv is not None and gmv > 0:
            disc_leak = (abs(discounts) / gmv * 100.0) if gmv > 0 else 0.0
            ref_leak = (abs(refunds) / gmv * 100.0) if gmv > 0 else 0.0
            report_data.ecommerce_waterfall = {
                "gmv": round(gmv, 2),
                "discounts": round(abs(discounts), 2),
                "refunds": round(abs(refunds), 2),
                "total_leakage": round(abs(discounts) + abs(refunds), 2),
                "net_sales": round(net_sales if net_sales is not None else max(0.0, gmv - abs(discounts) - abs(refunds)), 2),
                "cogs": round(cogs, 2) if cogs is not None else None,
                "gross_profit": round(gross_profit, 2) if gross_profit is not None else None,
                "discount_leakage_pct": round(disc_leak, 2),
                "refund_leakage_pct": round(ref_leak, 2),
                "gross_margin_pct": round(gm_pct, 2) if gm_pct is not None else None,
            }

        # D2. High-Refund SKU Offenders (correlated with ratings if available)
        if df is not None and not df.empty:
            prod_col = _find_col(df, ["product_name", "Product_Name", "product_sku", "variant_id", "product_id"])
            ref_col = _find_col(df, ["refund_amount", "Refund_Amount", "refunds"])
            amt_col = _find_col(df, ["sale_amount", "amount", "gross_sales", "line_total"])
            ord_col = _find_col(df, ["order_id", "platform_order_id", "order_number"])
            rat_col = _find_col(df, ["rating", "review_rating", "stars", "customer_rating"])
            if prod_col and ref_col:
                work = df.copy()
                work["_ref"] = pd.to_numeric(work[ref_col], errors="coerce").fillna(0.0).abs()
                work["_amt"] = pd.to_numeric(work[amt_col], errors="coerce").fillna(0.0) if amt_col else 0.0
                if rat_col:
                    work["_rat"] = pd.to_numeric(work[rat_col], errors="coerce")
                agg_dict: Dict[str, Any] = {
                    "refund_amount": ("_ref", "sum"),
                    "sales_amount": ("_amt", "sum"),
                    "orders": (ord_col, "nunique") if ord_col else ("_ref", "count"),
                }
                if rat_col:
                    agg_dict["avg_rating"] = ("_rat", "mean")
                grp = work.groupby(prod_col).agg(**agg_dict).reset_index()
                grp = grp[grp["refund_amount"] > 0]
                if not grp.empty:
                    total_ref = float(grp["refund_amount"].sum())
                    grp["refund_rate_pct"] = grp.apply(
                        lambda r: (r["refund_amount"] / r["sales_amount"] * 100.0) if r["sales_amount"] > 0 else 100.0,
                        axis=1,
                    )
                    grp["share_of_refunds_pct"] = (grp["refund_amount"] / total_ref * 100.0) if total_ref > 0 else 0.0
                    grp = grp.sort_values(by="refund_amount", ascending=False)
                    report_data.refund_offenders = [
                        {
                            "product": str(r[prod_col]),
                            "refund_amount": round(float(r["refund_amount"]), 2),
                            "sales_amount": round(float(r["sales_amount"]), 2),
                            "refund_rate_pct": round(float(r["refund_rate_pct"]), 1),
                            "share_of_refunds_pct": round(float(r["share_of_refunds_pct"]), 1),
                            "orders": int(r["orders"]),
                            "avg_rating": round(float(r["avg_rating"]), 2) if (rat_col and pd.notna(r.get("avg_rating"))) else None,
                        }
                        for _, r in grp.head(10).iterrows()
                    ]

            # D3. Fulfillment & Cancellation Metrics
            ful_col = _find_col(df, ["fulfillment_status", "Fulfillment_Status", "order_status", "status"])
            if ful_col:
                ord_df = df.drop_duplicates(subset=[ord_col]) if ord_col else df
                statuses = ord_df[ful_col].fillna("unknown").astype(str).str.strip().str.lower()
                total_o = len(statuses)
                if total_o > 0:
                    fulfilled = int(statuses.isin({"fulfilled", "delivered", "shipped", "completed", "complete"}).sum())
                    cancelled = int(statuses.isin({"cancelled", "canceled", "void", "voided"}).sum())
                    unfulfilled = int(statuses.isin({"unfulfilled", "pending", "processing", "open", "partial"}).sum())
                    report_data.fulfillment_metrics = {
                        "total_orders": total_o,
                        "fulfilled_orders": fulfilled,
                        "unfulfilled_orders": unfulfilled,
                        "cancelled_orders": cancelled,
                        "fulfillment_rate_pct": round(fulfilled / total_o * 100.0, 1),
                        "cancellation_rate_pct": round(cancelled / total_o * 100.0, 1),
                    }

            # D4. Customer Retention & Repeat Revenue Share
            cust_col = _find_col(df, ["customer_id", "customer_email", "Customer_Name", "customer_name"])
            if cust_col and ord_col and amt_col:
                work = df.copy()
                work["_amt"] = pd.to_numeric(work[amt_col], errors="coerce").fillna(0.0)
                c_grp = work.dropna(subset=[cust_col]).groupby(cust_col).agg(
                    orders=(ord_col, "nunique"),
                    revenue=("_amt", "sum"),
                )
                total_c = len(c_grp)
                if total_c > 0:
                    rep_df = c_grp[c_grp["orders"] >= 2]
                    rep_c = len(rep_df)
                    tot_rev = float(c_grp["revenue"].sum())
                    rep_rev = float(rep_df["revenue"].sum())
                    report_data.customer_retention_breakdown = {
                        "total_customers": total_c,
                        "repeat_customers": rep_c,
                        "new_customers": total_c - rep_c,
                        "repeat_rate_pct": round(rep_c / total_c * 100.0, 1),
                        "repeat_revenue_share_pct": round((rep_rev / tot_rev * 100.0) if tot_rev > 0 else 0.0, 1),
                    }


# ---------------------------------------------------------------------------
# 2. Data Capability Detection
# ---------------------------------------------------------------------------


def detect_capabilities(
    report_data: ReportData,
    source_df: Optional[pd.DataFrame] = None,
    raw_df: Optional[pd.DataFrame] = None,
) -> DataCapabilityProfile:
    df = source_df if (source_df is not None and not source_df.empty) else raw_df
    date_span = 0
    has_dates = False
    if df is not None and not df.empty:
        dcol = _find_col(df, ["date", "Bill_Date", "Date", "order_date", "created_at"])
        if dcol:
            dts = pd.to_datetime(df[dcol], errors="coerce").dropna()
            if not dts.empty:
                has_dates = True
                date_span = int((dts.max() - dts.min()).days)

    curr = report_data.get_currency()
    is_ecom = str(report_data.domain or "").strip().lower() == "ecommerce"
    has_rev = any(
        _kpi_val(report_data, k) is not None
        for k in ("gmv", "ecommerce_net_sales", "total_revenue")
    ) or report_data.executive_metrics.total_revenue > 0
    has_margin = any(
        _kpi_val(report_data, k) is not None
        for k in ("gross_profit", "gross_margin_pct", "ecom_gross_profit", "ecom_gross_margin_pct")
    )
    has_comp = any(
        isinstance(v, dict) and v.get("current") is not None and v.get("previous") is not None
        for v in (report_data.period_comparison or {}).values()
    )

    has_stock_cols = bool(
        df is None
        or _find_col(df, ["stock", "closing_stock_qty", "opening_stock_qty", "last_sold_date", "on_hand", "inventory_qty"])
    )

    return DataCapabilityProfile(
        domain=report_data.domain,
        currency=curr,
        row_count=len(df) if df is not None else report_data.executive_metrics.line_items_count,
        date_span_days=date_span,
        has_dates=has_dates,
        has_period_comparison=has_comp,
        has_revenue=has_rev,
        has_cost_margin=has_margin,
        has_transactions=bool(_kpi_val(report_data, "total_orders") or _kpi_val(report_data, "transaction_count") or report_data.executive_metrics.total_invoices > 0),
        has_branches=len(report_data.branch_performance) > 1,
        has_products=bool(report_data.top_products or report_data.slow_products),
        has_categories=bool(report_data.category_margins),
        has_payment_mix=bool(report_data.payment_mix),
        has_expiry=bool(report_data.expiry_buckets) or any((_kpi_val(report_data, k) or 0) > 0 for k in ("near_expiry_total", "expired_stock_value", "expiring_value_30d")),
        has_suppliers=bool(report_data.supplier_payables) or ((_kpi_val(report_data, "supplier_payable_total") or 0) > 0),
        has_dead_stock=bool(has_stock_cols and (report_data.dead_stock_items or ((_kpi_val(report_data, "dead_stock_value") or 0) > 0))),
        has_stock_levels=bool(has_stock_cols and (report_data.reorder_alerts or report_data.dead_stock_items)),
        has_reorder_alerts=bool(report_data.reorder_alerts),
        has_cashiers=bool(report_data.cashier_performance or report_data.cashier_discount_audit),
        has_debtors=bool(report_data.top_debtors),
        has_hourly_traffic=bool(report_data.hourly_traffic),
        has_daily_traffic=bool(report_data.daily_traffic),
        has_refunds=bool(report_data.refund_offenders) or ((_kpi_val(report_data, "total_refunds_ecom") or _kpi_val(report_data, "total_refunds") or 0) > 0),
        has_discounts=bool(report_data.executive_metrics.discounts_total > 0 or (_kpi_val(report_data, "total_discounts_applied") or 0) > 0),
        has_customers=bool(report_data.executive_metrics.unique_customers > 0 or _kpi_val(report_data, "unique_customers_count")),
        has_repeat_customers=bool(report_data.customer_retention_breakdown) or (_kpi_val(report_data, "repeat_customer_rate_pct") is not None),
        has_fulfillment=bool(report_data.fulfillment_metrics),
        has_reviews=_kpi_val(report_data, "avg_customer_rating") is not None,
        has_anomalies=bool(report_data.anomalies),
    )


# ---------------------------------------------------------------------------
# 3. Focus Weighting & Dynamic Section Builder
# ---------------------------------------------------------------------------

_FOCUS_BOOSTS: Dict[str, Dict[str, float]] = {
    "auto": {},
    "executive_overview": {
        "revenue_performance": 20.0,
        "ecommerce_waterfall": 20.0,
        "branch_performance": 12.0,
        "product_portfolio": 12.0,
    },
    "inventory_working_capital": {
        "expiry_action_queue": 28.0,
        "reorder_stockout_queue": 26.0,
        "dead_stock_capital": 24.0,
        "supplier_payables": 20.0,
        "product_portfolio": 14.0,
    },
    "profitability_margins": {
        "ecommerce_waterfall": 26.0,
        "category_profitability": 25.0,
        "discount_cashier_audit": 20.0,
        "product_portfolio": 18.0,
        "revenue_performance": 15.0,
    },
    "risk_audit": {
        "refund_root_cause": 28.0,
        "shrinkage_and_anomalies": 28.0,
        "expiry_action_queue": 24.0,
        "credit_collections": 22.0,
        "discount_cashier_audit": 18.0,
        "fulfillment_operations": 18.0,
    },
}


def _build_kpi_cards(report_data: ReportData, currency: str) -> List[KPICard]:
    dom = str(report_data.domain or "").strip().lower()
    is_ecom = dom == "ecommerce"
    is_fin = dom in ("finance", "home_finance")
    comp = report_data.period_comparison or {}

    def _delta_for(key: str) -> Optional[float]:
        entry = comp.get(key)
        if isinstance(entry, dict) and entry.get("change_pct") is not None:
            return float(entry["change_pct"])
        return None

    if is_ecom:
        specs = [
            ("gmv", "Gross Merchandise Value", "currency", True),
            ("ecommerce_net_sales", "Net Sales", "currency", True),
            ("total_orders", "Total Orders", "count", True),
            ("average_order_value_ecom", "Avg Order Value", "currency", True),
            ("ecom_gross_profit", "Gross Profit", "currency", True),
            ("ecom_gross_margin_pct", "Gross Margin", "percent", True),
            ("refund_rate_pct_ecom", "Refund Rate", "percent", False),
            ("repeat_customer_rate_pct", "Repeat Customer Rate", "percent", True),
            ("avg_customer_rating", "Avg Customer Rating", "stars", True),
            ("slow_moving_skus_count", "Slow-Moving SKUs", "count", False),
        ]
    elif is_fin:
        specs = [
            ("total_income", "Total Income", "currency", True),
            ("total_revenue", "Total Revenue", "currency", True),
            ("total_expenses", "Total Expenses", "currency", False),
            ("operating_balance", "Operating Balance", "currency", True),
            ("ebitda", "EBITDA", "currency", True),
            ("net_savings", "Net Savings", "currency", True),
            ("savings_rate", "Savings Rate", "percent", True),
            ("expense_ratio_pct", "Expense Ratio", "percent", False),
            ("tax_collected", "Tax Collected", "currency", True),
            ("transaction_count", "Transactions", "count", True),
        ]
    else:
        specs = [
            ("total_revenue", "Total Revenue", "currency", True),
            ("gross_profit", "Gross Profit", "currency", True),
            ("gross_margin_pct", "Gross Margin", "percent", True),
            ("transaction_count", "Transactions", "count", True),
            ("average_transaction_value", "Avg Bill Value", "currency", True),
            ("near_expiry_total", "Near-Expiry Risk", "currency", False),
            ("expired_stock_value", "Expired Stock", "currency", False),
            ("supplier_payable_total", "Supplier Payables", "currency", False),
            ("dead_stock_value", "Dead Stock Capital", "currency", False),
            ("low_stock_item_count", "Low-Stock SKUs", "count", False),
        ]

    cards: List[KPICard] = []
    for key, label, kind, higher_is_good in specs:
        val = _kpi_val(report_data, key)
        if val is None:
            continue
        if kind == "currency":
            fmt = _fmt_money(val, currency)
            unit = currency
        elif kind == "percent":
            fmt = _fmt_pct(val)
            unit = "percent"
        elif kind == "stars":
            fmt = f"{val:.2f} / 5"
            unit = "stars"
        else:
            fmt = f"{int(round(val)):,}"
            unit = "count"

        delta = _delta_for(key)
        status = "neutral"
        if delta is not None:
            if (delta >= 0 and higher_is_good) or (delta < 0 and not higher_is_good):
                status = "positive"
            elif abs(delta) >= 5.0:
                status = "negative"
            else:
                status = "warning"
        elif not higher_is_good and val > 0:
            status = "warning"

        cards.append(KPICard(
            key=key,
            label=label,
            value_formatted=fmt,
            raw_value=val,
            unit=unit,
            delta_pct=round(delta, 1) if delta is not None else None,
            delta_label=_fmt_delta(delta),
            status=status,
        ))
        if len(cards) >= 8:
            break

    # Fallback to display KPIs if registry returned custom keys
    if not cards:
        for lbl, disp in report_data.get_display_kpis(limit=8):
            cards.append(KPICard(key=lbl.lower().replace(" ", "_"), label=lbl, value_formatted=disp))
    return cards


def build_offline_dynamic_blueprint(
    report_data: ReportData,
    *,
    source_df: Optional[pd.DataFrame] = None,
    raw_df: Optional[pd.DataFrame] = None,
    report_focus: str = "auto",
    range_preset: str = "all",
    generation_mode: str = "offline_dynamic",
) -> ReportBlueprint:
    """
    Dynamically plan, score, order, and populate a complete `ReportBlueprint`
    strictly from verified deterministic data (100% offline).
    """
    compute_domain_enrichments(report_data, source_df=source_df, raw_df=raw_df)
    caps = detect_capabilities(report_data, source_df=source_df, raw_df=raw_df)
    curr = caps.currency or "PKR"
    dom_l = str(report_data.domain or "").strip().lower()
    is_ecom = dom_l == "ecommerce"
    is_fin = dom_l in ("finance", "home_finance")
    focus = (report_focus or "auto").strip().lower()
    boosts = _FOCUS_BOOSTS.get(focus, {})

    kpi_cards = _build_kpi_cards(report_data, curr)
    sections: List[BlueprintSection] = []
    actions: List[ActionItem] = []
    risks: List[str] = []
    top_cited: List[str] = []

    primary_rev = (
        _kpi_val(report_data, "ecommerce_net_sales") or _kpi_val(report_data, "gmv")
        if is_ecom
        else (
            _kpi_val(report_data, "total_income") or _kpi_val(report_data, "total_revenue")
            if is_fin
            else _kpi_val(report_data, "total_revenue")
        )
    ) or report_data.executive_metrics.total_revenue or 0.0

    # =========================================================================
    # SECTION CANDIDATES — FINANCE / ACCOUNTING
    # =========================================================================
    if is_fin:
        fin_income = _kpi_val(report_data, "total_income") or _kpi_val(report_data, "total_revenue")
        fin_expenses = _kpi_val(report_data, "total_expenses")
        fin_op_bal = _kpi_val(report_data, "operating_balance") or _kpi_val(report_data, "net_savings")
        fin_ebitda = _kpi_val(report_data, "ebitda")
        fin_sav_rate = _kpi_val(report_data, "savings_rate")
        fin_exp_ratio = _kpi_val(report_data, "expense_ratio_pct")
        if any(v is not None for v in (fin_income, fin_expenses, fin_op_bal, fin_ebitda)):
            fin_rows = []
            cited_fin = []
            if fin_income is not None:
                fin_rows.append(["Total Income / Inflows", _fmt_exact_money(fin_income, curr), "100.0%"])
                cited_fin.append("total_income" if "total_income" in report_data.kpis else "total_revenue")
            if fin_expenses is not None:
                exp_share = f"{(fin_expenses / fin_income * 100.0):.1f}%" if fin_income else "—"
                fin_rows.append(["Total Operating Expenses", _fmt_exact_money(fin_expenses, curr), exp_share])
                cited_fin.append("total_expenses")
            if fin_op_bal is not None:
                bal_share = f"{(fin_op_bal / fin_income * 100.0):.1f}%" if fin_income else "—"
                fin_rows.append(["Net Operating Balance / Savings", _fmt_exact_money(fin_op_bal, curr), bal_share])
                cited_fin.append("operating_balance" if "operating_balance" in report_data.kpis else "net_savings")
            if fin_ebitda is not None:
                eb_share = f"{(fin_ebitda / fin_income * 100.0):.1f}%" if fin_income else "—"
                fin_rows.append(["EBITDA", _fmt_exact_money(fin_ebitda, curr), eb_share])
                cited_fin.append("ebitda")
            is_deficit = fin_op_bal is not None and fin_op_bal < 0
            high_burn = fin_exp_ratio is not None and fin_exp_ratio >= 85.0
            prio = PRIORITY_CRITICAL if is_deficit else (PRIORITY_WATCH if high_burn else PRIORITY_HEALTHY)
            urg = 90.0 if is_deficit else (72.0 if high_burn else 62.0)
            hl_fin = (
                f"Operating deficit of {_fmt_exact_money(abs(fin_op_bal), curr)} as expenses exceeded inflows."
                if is_deficit and fin_op_bal is not None
                else (
                    f"Recorded {_fmt_exact_money(fin_income or 0.0, curr)} in inflows against {_fmt_exact_money(fin_expenses or 0.0, curr)} in expenses"
                    + (f", yielding {_fmt_exact_money(fin_op_bal, curr)} net balance." if fin_op_bal is not None else ".")
                )
            )
            narr_fin = "Ledger-grounded cash-flow summary comparing verified inflows, outflows, and operating surplus."
            if fin_sav_rate is not None:
                narr_fin += f" Net savings rate stands at {fin_sav_rate:.1f}%."
            elif fin_exp_ratio is not None:
                narr_fin += f" Expense-to-income ratio stands at {fin_exp_ratio:.1f}%."
            sections.append(BlueprintSection(
                section_id="finance_cashflow_summary",
                title="Income, Expense Structure & Operating Cash Flow",
                subtitle="Verified inflows, operating outflows, and net operating surplus/deficit",
                priority=prio,
                urgency_score=urg + boosts.get("finance_cashflow_summary", 0.0),
                headline_insight=hl_fin,
                narrative=narr_fin,
                recommended_actions=[
                    "Audit largest recurring expense categories and eliminate non-essential cash leakage." if (is_deficit or high_burn)
                    else "Maintain expense discipline and allocate operating surplus toward reserves or high-return operations.",
                    "Reconcile accounts receivable, payable maturities, and tax accruals before period close.",
                ],
                chart_keys=["monthly_trend", "payment_mix"],
                tables=[TableBlock(title="Cash-Flow & Operating Summary", headers=["Line Item", "Amount", "% of Inflows"], rows=fin_rows)],
                cited_fact_ids=cited_fin,
                callout_tone="red" if is_deficit else ("orange" if high_burn else "green"),
            ))
            if is_deficit:
                actions.append(ActionItem(
                    priority="P0",
                    horizon="Immediate (24-48h)",
                    focus_area="Cash Flow & Solvency",
                    title="Close operating cash-flow deficit",
                    evidence=hl_fin,
                    quantified_impact=f"Reversing {_fmt_exact_money(abs(fin_op_bal or 0.0), curr)} deficit restores positive cash flow",
                    recommended_action="Freeze discretionary spend, accelerate receivable collections, and renegotiate top vendor outflows.",
                    cited_fact_ids=cited_fin[:3],
                ))
                risks.append(hl_fin)

    # =========================================================================
    # SECTION CANDIDATES — E-COMMERCE
    # =========================================================================
    if is_ecom:
        wf = report_data.ecommerce_waterfall
        if wf:
            disc_leak = float(wf.get("discount_leakage_pct") or 0.0)
            ref_leak = float(wf.get("refund_leakage_pct") or 0.0)
            total_leak = disc_leak + ref_leak
            prio = PRIORITY_HIGH if total_leak >= 12.0 else (PRIORITY_WATCH if total_leak >= 6.0 else PRIORITY_HEALTHY)
            urg = 78.0 if total_leak >= 12.0 else (64.0 if total_leak >= 6.0 else 55.0)
            wf_rows = [
                ["Gross Merchandise Value (GMV)", _fmt_exact_money(wf["gmv"], curr), "100.0%"],
                ["Discounts Applied", f"-{_fmt_exact_money(wf['discounts'], curr)}", f"-{disc_leak:.1f}%"],
                ["Refunds & Returns", f"-{_fmt_exact_money(wf['refunds'], curr)}", f"-{ref_leak:.1f}%"],
                ["Net Sales", _fmt_exact_money(wf["net_sales"], curr), f"{(wf['net_sales'] / wf['gmv'] * 100.0) if wf['gmv'] else 0.0:.1f}%"],
            ]
            if wf.get("cogs") is not None:
                wf_rows.append(["Realized COGS", f"-{_fmt_exact_money(wf['cogs'], curr)}", f"-{(wf['cogs'] / wf['gmv'] * 100.0):.1f}%"])
            if wf.get("gross_profit") is not None:
                wf_rows.append(["Gross Profit", _fmt_exact_money(wf["gross_profit"], curr), f"{wf.get('gross_margin_pct') or 0.0:.1f}% GM"])

            sections.append(BlueprintSection(
                section_id="ecommerce_waterfall",
                title="Gross-to-Net Revenue Waterfall & Margin Leakage",
                subtitle="How GMV converts into net revenue and realized gross profit",
                priority=prio,
                urgency_score=urg + boosts.get("ecommerce_waterfall", 0.0),
                headline_insight=(
                    f"Discounts ({disc_leak:.1f}%) and refunds ({ref_leak:.1f}%) absorbed "
                    f"{_fmt_exact_money(wf['discounts'] + wf['refunds'], curr)} from {_fmt_exact_money(wf['gmv'], curr)} GMV."
                ),
                narrative=(
                    f"Store GMV reached {_fmt_exact_money(wf['gmv'], curr)}, yielding {_fmt_exact_money(wf['net_sales'], curr)} "
                    f"in net sales after {_fmt_exact_money(wf['discounts'], curr)} in promotional discounts and "
                    f"{_fmt_exact_money(wf['refunds'], curr)} in refunds."
                    + (
                        f" On order lines with verified historical cost, gross profit stood at {_fmt_exact_money(wf['gross_profit'], curr)} "
                        f"({wf['gross_margin_pct']:.1f}% gross margin)."
                        if wf.get("gross_profit") is not None
                        else ""
                    )
                ),
                recommended_actions=[
                    "Audit promotional codes driving the highest discount leakage and replace site-wide coupons with minimum-basket thresholds."
                    if disc_leak >= 5.0
                    else "Maintain current promotional discipline and test tiered bundles to expand Average Order Value.",
                    "Track net realized margin after refunds per SKU before scaling paid acquisition.",
                ],
                chart_keys=["revenue_waterfall", "period_comparison"] if caps.has_period_comparison else ["revenue_waterfall"],
                tables=[TableBlock(title="Gross-to-Net Conversion Breakdown", headers=["Stage", "Amount", "% of GMV"], rows=wf_rows)],
                cited_fact_ids=[k for k in ("gmv", "total_discounts_applied", "total_refunds_ecom", "ecommerce_net_sales", "ecom_gross_profit", "ecom_gross_margin_pct") if k in report_data.kpis],
                callout_tone="orange" if prio == PRIORITY_HIGH else "gold",
            ))
            top_cited.extend(["gmv", "ecommerce_net_sales"])

        # Refund & Return Root-Cause
        ref_rate = _kpi_val(report_data, "refund_rate_pct_ecom")
        ref_amt = _kpi_val(report_data, "total_refunds_ecom")
        if report_data.refund_offenders or (ref_amt is not None and ref_amt > 0):
            top_off = report_data.refund_offenders[0] if report_data.refund_offenders else None
            is_crit = (ref_rate is not None and ref_rate >= 8.0) or (top_off is not None and top_off["refund_rate_pct"] >= 20.0)
            is_high = (ref_rate is not None and ref_rate >= 4.0) or bool(report_data.refund_offenders)
            prio = PRIORITY_CRITICAL if is_crit else (PRIORITY_HIGH if is_high else PRIORITY_WATCH)
            urg = 92.0 if is_crit else (76.0 if is_high else 55.0)
            top3_share = sum(r["share_of_refunds_pct"] for r in report_data.refund_offenders[:3])
            rows = [
                [
                    r["product"],
                    _fmt_exact_money(r["refund_amount"], curr),
                    f"{r['refund_rate_pct']:.1f}%",
                    f"{r['share_of_refunds_pct']:.1f}%",
                    f"{r['avg_rating']:.2f} / 5" if r.get("avg_rating") is not None else "—",
                ]
                for r in report_data.refund_offenders[:8]
            ]
            hl = (
                f"{top_off['product']} drove {top_off['share_of_refunds_pct']:.1f}% of all refunds "
                f"({_fmt_exact_money(top_off['refund_amount'], curr)}, {top_off['refund_rate_pct']:.1f}% return rate)."
                if top_off
                else f"Store refunds totaled {_fmt_exact_money(ref_amt, curr)} ({ref_rate or 0.0:.1f}% of GMV)."
            )
            sections.append(BlueprintSection(
                section_id="refund_root_cause",
                title="Refund & Return Risk Concentration",
                subtitle="High-return SKUs eroding net sales and fulfillment margin",
                priority=prio,
                urgency_score=urg + boosts.get("refund_root_cause", 0.0),
                headline_insight=hl,
                narrative=(
                    f"Recorded refunds reached {_fmt_exact_money(ref_amt, curr)}"
                    + (f" ({ref_rate:.1f}% of GMV)" if ref_rate is not None else "")
                    + (
                        f". {top_off['product']} alone accounted for {top_off['share_of_refunds_pct']:.1f}% of total refund value, "
                        "indicating concentrated product/sizing/listing friction rather than store-wide failure."
                        if top_off
                        else "."
                    )
                ),
                recommended_actions=[
                    f"Inspect sizing charts, product photos, and supplier QC on {top_off['product']} immediately before running further ads."
                    if top_off
                    else "Audit return reason codes on recent refunded orders.",
                    "Confirm returned inventory is reconciled back to sellable stock or written off accurately.",
                ],
                chart_keys=["refund_offenders"],
                tables=[TableBlock(
                    title="Top Refunded SKUs & Return Rates",
                    headers=["Product / SKU", "Refund Value", "SKU Refund Rate", "Share of Refunds", "Avg Rating"],
                    rows=rows,
                )] if rows else [],
                cited_fact_ids=[k for k in ("total_refunds_ecom", "refund_rate_pct_ecom") if k in report_data.kpis],
                callout_tone="red" if is_crit else "orange",
            ))
            if ref_amt and ref_amt > 0:
                actions.append(ActionItem(
                    priority="P1" if is_crit else "P2",
                    horizon="Immediate (24-48h)" if is_crit else "This Week",
                    focus_area="Refund Reduction",
                    title=f"Fix return root cause on {top_off['product']}" if top_off else "Audit store refund drivers",
                    evidence=hl,
                    quantified_impact=f"Up to {_fmt_exact_money(ref_amt, curr)} in recoverable sales leakage",
                    recommended_action="Audit product description accuracy, packaging damage, and supplier batch defects on top-refunded SKUs.",
                    cited_fact_ids=["total_refunds_ecom", "refund_rate_pct_ecom"],
                ))
                if is_crit:
                    risks.append(f"Elevated refund exposure ({ref_rate:.1f}% of GMV, {_fmt_exact_money(ref_amt, curr)}) directly compresses realized margin.")

        # Fulfillment & Payment Gateways
        fm = report_data.fulfillment_metrics
        if fm or report_data.payment_mix:
            canc_rate = float(fm.get("cancellation_rate_pct") or 0.0) if fm else 0.0
            unful = int(fm.get("unfulfilled_orders") or 0) if fm else 0
            is_high_f = canc_rate >= 8.0 or unful >= 10
            prio = PRIORITY_HIGH if is_high_f else PRIORITY_INFO
            urg = 74.0 if is_high_f else 50.0
            tables_fp: List[TableBlock] = []
            if fm:
                tables_fp.append(TableBlock(
                    title="Order Fulfillment & Cancellation Health",
                    headers=["Metric", "Orders", "Share"],
                    rows=[
                        ["Fulfilled / Delivered", f"{fm['fulfilled_orders']:,}", f"{fm['fulfillment_rate_pct']:.1f}%"],
                        ["Unfulfilled / Pending", f"{fm['unfulfilled_orders']:,}", f"{(fm['unfulfilled_orders'] / fm['total_orders'] * 100.0) if fm['total_orders'] else 0.0:.1f}%"],
                        ["Cancelled", f"{fm['cancelled_orders']:,}", f"{fm['cancellation_rate_pct']:.1f}%"],
                    ],
                ))
            if report_data.payment_mix:
                tot_pm = sum(float(p.get("revenue") or p.get("amount") or 0.0) for p in report_data.payment_mix) or 1.0
                pm_rows = [
                    [
                        str(p.get("payment_method") or p.get("client_type") or "Gateway"),
                        _fmt_exact_money(float(p.get("revenue") or p.get("amount") or 0.0), curr),
                        f"{float(p.get('share_pct') or (float(p.get('revenue') or 0.0) / tot_pm * 100.0)):.1f}%",
                        f"{int(p.get('orders') or p.get('invoices') or p.get('count') or 0):,}",
                    ]
                    for p in report_data.payment_mix[:8]
                ]
                tables_fp.append(TableBlock(
                    title="Payment Gateway Settlement Mix",
                    headers=["Gateway / Method", "Revenue", "Share", "Orders"],
                    rows=pm_rows,
                ))
            top_gw = report_data.payment_mix[0] if report_data.payment_mix else None
            hl = (
                f"Fulfillment rate is {fm['fulfillment_rate_pct']:.1f}% with {fm['unfulfilled_orders']:,} pending and {fm['cancelled_orders']:,} cancelled orders."
                if fm
                else f"{top_gw.get('payment_method') or top_gw.get('client_type')} leads payment settlement at {_fmt_exact_money(float(top_gw.get('revenue') or 0.0), curr)}."
            )
            sections.append(BlueprintSection(
                section_id="fulfillment_operations",
                title="Fulfillment Velocity & Payment Gateway Mix",
                subtitle="Dispatch SLA health, cancellation drag, and checkout settlement channels",
                priority=prio,
                urgency_score=urg + boosts.get("fulfillment_operations", 0.0),
                headline_insight=hl,
                narrative=(
                    f"Across {fm['total_orders']:,} recorded orders, {fm['fulfillment_rate_pct']:.1f}% are fulfilled and "
                    f"{fm['cancellation_rate_pct']:.1f}% were cancelled."
                    if fm
                    else "Payment gateway revenue distribution highlights checkout channel concentration and settlement dependencies."
                ),
                recommended_actions=[
                    f"Clear the {unful:,} unfulfilled order backlog to prevent cancellation spikes and negative delivery reviews."
                    if unful > 0
                    else "Verify carrier dispatch SLAs remain consistent during peak promotional days.",
                    "Compare COD return/cancellation rates against prepaid gateway orders to tune checkout confirmation steps.",
                ],
                chart_keys=["payment_mix"] if report_data.payment_mix else [],
                tables=tables_fp,
                cited_fact_ids=[k for k in ("total_orders",) if k in report_data.kpis],
                callout_tone="orange" if is_high_f else "gold",
            ))

        # Customer Retention & Review Sentiment
        ret = report_data.customer_retention_breakdown
        rep_rate = ret.get("repeat_rate_pct") if ret else _kpi_val(report_data, "repeat_customer_rate_pct")
        avg_rat = _kpi_val(report_data, "avg_customer_rating")
        if rep_rate is not None or avg_rat is not None:
            low_rep = rep_rate is not None and rep_rate < 25.0
            low_rat = avg_rat is not None and avg_rat < 3.8
            prio = PRIORITY_HIGH if low_rat else (PRIORITY_WATCH if low_rep else PRIORITY_HEALTHY)
            urg = 72.0 if low_rat else (58.0 if low_rep else 46.0)
            ret_rows = []
            if ret:
                ret_rows.extend([
                    ["Total Identified Customers", f"{ret['total_customers']:,}"],
                    ["Repeat Buyers (2+ Orders)", f"{ret['repeat_customers']:,} ({ret['repeat_rate_pct']:.1f}%)"],
                    ["First-Time Buyers", f"{ret['new_customers']:,}"],
                    ["Repeat Buyer Revenue Share", f"{ret['repeat_revenue_share_pct']:.1f}%"],
                ])
            elif rep_rate is not None:
                ret_rows.append(["Repeat Customer Rate", f"{rep_rate:.1f}%"])
            if avg_rat is not None:
                ret_rows.append(["Average Customer Rating", f"{avg_rat:.2f} / 5.0"])
            sections.append(BlueprintSection(
                section_id="customer_retention",
                title="Customer Retention & Review Sentiment",
                subtitle="Repeat purchase loyalty and post-delivery product quality signal",
                priority=prio,
                urgency_score=urg + boosts.get("customer_retention", 0.0),
                headline_insight=(
                    f"Repeat buyers represent {rep_rate:.1f}% of identified customers"
                    + (f" and drive {ret['repeat_revenue_share_pct']:.1f}% of store revenue." if ret else ".")
                    if rep_rate is not None
                    else f"Average customer rating stands at {avg_rat:.2f} / 5.0."
                ),
                narrative=(
                    "Expanding repeat purchase frequency lowers blended customer acquisition cost and stabilizes revenue between promotional campaigns."
                    + (f" Current product rating ({avg_rat:.2f} / 5.0) should be monitored alongside SKU return rates." if avg_rat is not None else "")
                ),
                recommended_actions=[
                    "Launch a 14-day post-delivery cross-sell / replenishment sequence targeting first-time buyers of top categories.",
                    "Escalate 1-star and 2-star reviews to merchandising weekly to intercept quality issues before refund rates rise.",
                ],
                chart_keys=[],
                tables=[TableBlock(title="Retention & Sentiment Summary", headers=["Metric", "Observed Value"], rows=ret_rows)],
                cited_fact_ids=[k for k in ("repeat_customer_rate_pct", "unique_customers_count", "avg_customer_rating") if k in report_data.kpis],
                callout_tone="green" if prio == PRIORITY_HEALTHY else "gold",
            ))

    # =========================================================================
    # SECTION CANDIDATES — PHARMACY
    # =========================================================================
    if not is_ecom:
        # 1. Expiry Loss Action Queue (30/60/90d)
        eb = report_data.expiry_buckets
        if eb and float(eb.get("total_exposure") or 0.0) > 0:
            exp_total = float(eb["total_exposure"])
            exp_ratio = (exp_total / primary_rev * 100.0) if primary_rev > 0 else 0.0
            is_crit = float(eb.get("expired") or 0.0) > 0 or float(eb.get("days_0_30") or 0.0) > 0 and exp_ratio >= 3.0
            prio = PRIORITY_CRITICAL if is_crit else PRIORITY_HIGH
            urg = 94.0 if is_crit else 80.0
            bucket_rows = [
                ["Already Expired (Quarantine)", _fmt_exact_money(eb.get("expired"), curr), "Immediate quarantine & supplier credit claim"],
                ["0–30 Days to Expiry", _fmt_exact_money(eb.get("days_0_30"), curr), "Priority distributor return / branch transfer"],
                ["31–60 Days to Expiry", _fmt_exact_money(eb.get("days_31_60"), curr), "FEFO shelf push & controlled promotional bundle"],
                ["61–90 Days to Expiry", _fmt_exact_money(eb.get("days_61_90"), curr), "Pause reorder & monitor sell-through velocity"],
            ]
            tables_exp = [TableBlock(title="Expiry Exposure by Urgency Window", headers=["Window", "Capital at Risk", "Recommended Disposition"], rows=bucket_rows)]
            if eb.get("top_at_risk_batches"):
                b_rows = [
                    [
                        b["name"],
                        b["batch_no"],
                        b["expiry_date"],
                        f"{b['days_to_expiry']}d" if b.get("days_to_expiry") is not None else "—",
                        _fmt_exact_money(b["value"], curr),
                    ]
                    for b in eb["top_at_risk_batches"][:8]
                ]
                tables_exp.append(TableBlock(
                    title="Top At-Risk Batches Action Queue",
                    headers=["Medicine", "Batch", "Expiry Date", "Days Left", "At-Risk Value"],
                    rows=b_rows,
                ))
            sections.append(BlueprintSection(
                section_id="expiry_action_queue",
                title="Expiry Loss Exposure & Batch Action Queue",
                subtitle="Capital at risk across expired and 30/60/90-day maturity windows",
                priority=prio,
                urgency_score=urg + boosts.get("expiry_action_queue", 0.0),
                headline_insight=(
                    f"{_fmt_exact_money(exp_total, curr)} in inventory is exposed to expiry loss "
                    f"({_fmt_exact_money(eb.get('expired'), curr)} expired; {_fmt_exact_money(eb.get('days_0_30'), curr)} within 30 days)."
                ),
                narrative=(
                    f"Immediate batch disposition is required to protect margin: {_fmt_exact_money(eb.get('days_0_30'), curr)} "
                    f"matures within 30 days and {_fmt_exact_money(eb.get('expired'), curr)} is already past expiry."
                ),
                recommended_actions=[
                    "Quarantine all expired batches today and submit distributor credit-note claims before cut-off windows close.",
                    "Initiate distributor return-for-replacement or inter-branch transfers for 0–30 day stock before markdowns become unavoidable.",
                    "Enforce FEFO (First-Expired, First-Out) shelf rotation and freeze new purchase orders on flagged molecules.",
                ],
                chart_keys=["expiry_buckets", "expiry"],
                tables=tables_exp,
                cited_fact_ids=[k for k in ("expired_stock_value", "expiring_value_30d", "near_expiry_total") if k in report_data.kpis],
                callout_tone="red" if is_crit else "orange",
            ))
            actions.append(ActionItem(
                priority="P1",
                horizon="Immediate (24-48h)",
                focus_area="Expiry Prevention",
                title="Recover near-expiry & expired batch capital",
                evidence=f"Expired: {_fmt_exact_money(eb.get('expired'), curr)}; 0–30d: {_fmt_exact_money(eb.get('days_0_30'), curr)}",
                quantified_impact=f"{_fmt_exact_money(exp_total, curr)} inventory capital at risk",
                recommended_action="Quarantine expired stock, submit distributor returns for 0–30d batches, and freeze reorders on affected SKUs.",
                cited_fact_ids=[k for k in ("expired_stock_value", "expiring_value_30d", "near_expiry_total") if k in report_data.kpis],
            ))
            risks.append(f"Expiry exposure totals {_fmt_exact_money(exp_total, curr)} across expired and near-term batches.")

        # 2. Stockout & Priority Reorder Queue
        if report_data.reorder_alerts:
            critical_ra = [r for r in report_data.reorder_alerts if r.get("days_until_stockout") is not None and float(r["days_until_stockout"]) <= 3.0]
            prio = PRIORITY_CRITICAL if critical_ra else PRIORITY_HIGH
            urg = 90.0 if critical_ra else 75.0
            ra_rows = []
            for ra in report_data.reorder_alerts[:10]:
                dos = ra.get("days_until_stockout")
                dos_str = f"{float(dos):.1f} days" if dos is not None else "Stock snapshot"
                stock = float(ra.get("current_stock") or 0.0)
                vel = float(ra.get("daily_sales_velocity") or 0.0)
                rq = float(ra.get("reorder_qty") or ra.get("recommended_reorder_qty") or 0.0)
                ra_rows.append([
                    str(ra.get("product_name") or ra.get("product_id")),
                    f"{stock:,.0f}",
                    f"{vel:,.1f}/day" if vel > 0 else "—",
                    dos_str,
                    f"{rq:,.0f} units",
                ])
            top_names = ", ".join(str(r.get("product_name") or r.get("product_id")) for r in (critical_ra or report_data.reorder_alerts)[:3])
            sections.append(BlueprintSection(
                section_id="reorder_stockout_queue",
                title="Stockout Risk & Priority Replenishment Queue",
                subtitle="Fast-moving medicines approaching depletion ranked by days of supply",
                priority=prio,
                urgency_score=urg + boosts.get("reorder_stockout_queue", 0.0),
                headline_insight=(
                    f"Critical low cover flagged for {top_names} — immediate replenishment review required."
                    if critical_ra
                    else f"Replenishment alerts triggered for priority SKUs led by {top_names}."
                ),
                narrative=(
                    "Stockouts on high-velocity prescription and OTC medicines directly reduce walk-in conversion and push repeat patients to competing pharmacies."
                ),
                recommended_actions=[
                    f"Issue priority distributor purchase orders today for: {top_names}.",
                    "Verify physical shelf count before finalizing quantities to rule out POS stock-sync drift.",
                ],
                chart_keys=[],
                tables=[TableBlock(
                    title="Priority Reorder Schedule",
                    headers=["Medicine", "On-Hand", "Velocity", "Days of Supply", "Suggested Reorder"],
                    rows=ra_rows,
                )],
                cited_fact_ids=[k for k in ("low_stock_item_count",) if k in report_data.kpis],
                callout_tone="red" if critical_ra else "gold",
            ))
            actions.append(ActionItem(
                priority="P1" if critical_ra else "P2",
                horizon="Immediate (24-48h)" if critical_ra else "This Week",
                focus_area="Replenishment",
                title="Reorder at-risk medicines nearing stockout",
                evidence=f"Lead urgent items: {top_names}",
                quantified_impact="Protects daily walk-in sales & chronic-refill retention",
                recommended_action="Confirm physical shelf stock and dispatch priority POs to primary distributors.",
                cited_fact_ids=[],
            ))

        # 3. Supplier Payables & Trade Credit
        supp_total = _kpi_val(report_data, "supplier_payable_total")
        if report_data.supplier_payables or (supp_total and supp_total > 0):
            top_sp = report_data.supplier_payables[0] if report_data.supplier_payables else None
            total_sp_val = supp_total or sum(float(s.get("total_payable") or s.get("payable_amount") or s.get("amount") or 0.0) for s in report_data.supplier_payables)
            sp_rows = [
                [
                    str(s.get("supplier_name") or s.get("supplier") or s.get("supplier_id") or "Supplier"),
                    _fmt_exact_money(float(s.get("total_payable") or s.get("payable_amount") or s.get("amount") or 0.0), curr),
                    str(s.get("earliest_due_date") or s.get("due_date") or "Prompt"),
                ]
                for s in report_data.supplier_payables[:8]
            ]
            lead_name = str(top_sp.get("supplier_name") or top_sp.get("supplier") or top_sp.get("supplier_id")) if top_sp else "primary distributor"
            lead_amt = float(top_sp.get("total_payable") or top_sp.get("payable_amount") or top_sp.get("amount") or 0.0) if top_sp else total_sp_val
            sections.append(BlueprintSection(
                section_id="supplier_payables",
                title="Supplier Credit & Accounts Payable Maturity",
                subtitle="Distributor balances, concentration, and upcoming settlement commitments",
                priority=PRIORITY_HIGH if (primary_rev > 0 and total_sp_val > primary_rev * 0.5) else PRIORITY_WATCH,
                urgency_score=72.0 + boosts.get("supplier_payables", 0.0),
                headline_insight=(
                    f"Total recorded supplier payables stand at {_fmt_exact_money(total_sp_val, curr)}, "
                    f"led by {lead_name} ({_fmt_exact_money(lead_amt, curr)})."
                ),
                narrative=(
                    "Aligning distributor settlements with daily counter cash generation preserves trade credit limits and protects early-payment purchase rebates."
                ),
                recommended_actions=[
                    f"Schedule payment verification for {lead_name} against its earliest due date before placing discretionary restock orders.",
                    "Negotiate return-for-credit offsets against open payables for near-expiry or dead-stock items from the same distributor.",
                ],
                chart_keys=["supplier_payables"],
                tables=[TableBlock(title="Distributor Payables Schedule", headers=["Supplier", "Payable Balance", "Earliest Due Date"], rows=sp_rows)] if sp_rows else [],
                cited_fact_ids=[k for k in ("supplier_payable_total",) if k in report_data.kpis],
                callout_tone="gold",
            ))

        # 4. Dead Stock & Dormant Working Capital
        dead_val = _kpi_val(report_data, "dead_stock_value")
        if caps.has_dead_stock and (report_data.dead_stock_items or (dead_val and dead_val > 0)):
            total_dead = dead_val or sum(float(d.get("tied_up_value") or d.get("dead_stock_value") or d.get("value") or 0.0) for d in report_data.dead_stock_items)
            ds_rows = [
                [
                    str(d.get("product_name") or d.get("name") or d.get("product_id") or "Product"),
                    _fmt_exact_money(float(d.get("tied_up_value") or d.get("dead_stock_value") or d.get("value") or d.get("amount") or 0.0), curr),
                    f"{float(d.get('quantity') or d.get('stock') or 0.0):,.0f}",
                    f"{int(d['days_since_sale'])}d" if d.get("days_since_sale") is not None else "—",
                ]
                for d in report_data.dead_stock_items[:8]
            ]
            sections.append(BlueprintSection(
                section_id="dead_stock_capital",
                title="Dead Stock & Dormant Working Capital",
                subtitle="Non-moving inventory locking up cash flow and shelf capacity",
                priority=PRIORITY_HIGH if total_dead > 0 else PRIORITY_WATCH,
                urgency_score=70.0 + boosts.get("dead_stock_capital", 0.0),
                headline_insight=f"{_fmt_exact_money(total_dead, curr)} in working capital is locked in dormant slow/non-moving inventory.",
                narrative=(
                    "Dormant inventory ties up working capital that could fund fast-moving A-class medicines and increases future expiry write-off risk."
                ),
                recommended_actions=[
                    "Block automated replenishment on all listed dead-stock SKUs immediately.",
                    "Request distributor credit swaps or bundle non-prescription items with high-traffic OTC categories.",
                ],
                chart_keys=["dead_stock"],
                tables=[TableBlock(title="Top Dormant Inventory Items", headers=["Product", "Tied-Up Capital", "Units", "Days Idle"], rows=ds_rows)] if ds_rows else [],
                cited_fact_ids=[k for k in ("dead_stock_value",) if k in report_data.kpis],
                callout_tone="orange",
            ))
            actions.append(ActionItem(
                priority="P2",
                horizon="This Week",
                focus_area="Working Capital",
                title="Liquidate or swap dormant dead-stock SKUs",
                evidence=f"{_fmt_exact_money(total_dead, curr)} tied up in non-moving stock",
                quantified_impact=f"Frees up to {_fmt_exact_money(total_dead, curr)} for fast-moving restocks",
                recommended_action="Freeze reorders on dead-stock items and negotiate distributor returns or inter-branch transfers.",
                cited_fact_ids=[k for k in ("dead_stock_value",) if k in report_data.kpis],
            ))

        # 5. Customer Credit & Top Debtors
        if report_data.top_debtors:
            tot_debt = sum(float(d.get("balance") or 0.0) for d in report_data.top_debtors)
            top_d = report_data.top_debtors[0]
            debt_rows = [
                [str(d.get("customer") or "Account"), _fmt_exact_money(float(d.get("balance") or 0.0), curr)]
                for d in report_data.top_debtors[:8]
            ]
            sections.append(BlueprintSection(
                section_id="credit_collections",
                title="Customer Credit Exposure & Collections Priority",
                subtitle="Outstanding receivable balances concentrated in top accounts",
                priority=PRIORITY_HIGH if tot_debt > primary_rev * 0.15 else PRIORITY_WATCH,
                urgency_score=68.0 + boosts.get("credit_collections", 0.0),
                headline_insight=(
                    f"Top {len(report_data.top_debtors)} credit accounts carry {_fmt_exact_money(tot_debt, curr)} in unpaid balances, "
                    f"led by {top_d.get('customer')} ({_fmt_exact_money(float(top_d.get('balance') or 0.0), curr)})."
                ),
                narrative=(
                    "Concentrated receivables create liquidity drag even when sales appear healthy. Prioritized outreach to the largest accounts delivers the fastest cash recovery."
                ),
                recommended_actions=[
                    f"Send itemized account statements and set collection dates with the top {min(5, len(report_data.top_debtors))} debtors this week.",
                    "Enforce hard credit ceilings on repeat overdue accounts until prior balances clear.",
                ],
                chart_keys=["top_debtors"],
                tables=[TableBlock(title="Top Outstanding Customer Balances", headers=["Customer / Account", "Outstanding Balance"], rows=debt_rows)],
                cited_fact_ids=[],
                callout_tone="orange",
            ))

        # 6. Cashier Performance & Discount Control
        if report_data.cashier_discount_audit or report_data.cashier_performance:
            rows_c = []
            if report_data.cashier_discount_audit:
                top_disc = report_data.cashier_discount_audit[0]
                rows_c = [
                    [
                        c["cashier"],
                        _fmt_exact_money(c["revenue"], curr),
                        f"{c['invoices']:,}",
                        _fmt_exact_money(c["discounts"], curr),
                        f"{c['discount_rate_pct']:.1f}%",
                    ]
                    for c in report_data.cashier_discount_audit[:8]
                ]
                hl_c = f"{top_disc['cashier']} recorded the highest discount rate at {top_disc['discount_rate_pct']:.1f}% ({_fmt_exact_money(top_disc['discounts'], curr)})."
                headers_c = ["Cashier / Staff", "Revenue", "Bills", "Discounts", "Discount %"]
            else:
                top_cash = report_data.cashier_performance[0]
                rows_c = [
                    [
                        str(c.get("cashier") or "Staff"),
                        _fmt_exact_money(float(c.get("revenue") or 0.0), curr),
                        f"{int(c.get('invoices') or 0):,}",
                    ]
                    for c in report_data.cashier_performance[:8]
                ]
                hl_c = f"{top_cash.get('cashier')} processed the highest checkout volume at {_fmt_exact_money(float(top_cash.get('revenue') or 0.0), curr)} across {int(top_cash.get('invoices') or 0):,} bills."
                headers_c = ["Cashier / Staff", "Revenue", "Bills"]

            sections.append(BlueprintSection(
                section_id="discount_cashier_audit",
                title="Staff Throughput & Discount Governance",
                subtitle="Counter productivity and cashier-level discounting consistency",
                priority=PRIORITY_WATCH if report_data.cashier_discount_audit else PRIORITY_INFO,
                urgency_score=56.0 + boosts.get("discount_cashier_audit", 0.0),
                headline_insight=hl_c,
                narrative="Monitoring both checkout throughput and discount variance across staff protects gross margin while ensuring peak-hour counters are staffed by top operators.",
                recommended_actions=[
                    "Review discount authorization thresholds for staff exceeding the store average discount rate.",
                    "Pair highest-throughput operators with peak afternoon checkout windows.",
                ],
                chart_keys=["cashier_performance"] if report_data.cashier_performance else [],
                tables=[TableBlock(title="Cashier Performance & Discount Audit", headers=headers_c, rows=rows_c)],
                cited_fact_ids=[],
                callout_tone="gold",
            ))

    # =========================================================================
    # SHARED HIGH-VALUE SECTIONS (BOTH DOMAINS WHEN DATA EXISTS)
    # =========================================================================

    # S1. Revenue Trajectory & Period-over-Period Bridge
    if caps.has_period_comparison or report_data.monthly_trend:
        rb = report_data.revenue_bridge
        rev_chg = rb.get("revenue_change_pct") if rb else None
        is_drop = rev_chg is not None and rev_chg <= -5.0
        prio = PRIORITY_HIGH if is_drop else (PRIORITY_HEALTHY if (rev_chg is not None and rev_chg >= 5.0) else PRIORITY_INFO)
        urg = 84.0 if is_drop else 62.0
        comp_rows = []
        for key, metric in (report_data.period_comparison or {}).items():
            if not isinstance(metric, dict) or metric.get("current") is None or metric.get("previous") is None:
                continue
            is_pct_k = "pct" in key or "margin" in key
            is_cnt_k = "count" in key or "orders" in key
            fmt_fn = (lambda v: f"{v:.1f}%") if is_pct_k else ((lambda v: f"{int(round(v)):,}") if is_cnt_k else (lambda v: _fmt_exact_money(v, curr)))
            chg = metric.get("change_pct")
            comp_rows.append([
                key.replace("_", " ").title(),
                fmt_fn(float(metric["current"])),
                fmt_fn(float(metric["previous"])),
                f"{float(chg):+.1f}%" if chg is not None else "—",
            ])
        hl_rev = (
            f"Revenue moved {rev_chg:+.1f}% vs. the prior window, primarily driven by {rb['primary_driver']}."
            if rev_chg is not None
            else f"Recorded sales across the active period totaled {_fmt_exact_money(primary_rev, curr)}."
        )
        charts_rev = []
        if caps.has_period_comparison:
            charts_rev.append("period_comparison")
        if report_data.monthly_trend or report_data.get_kpi("revenue_trend"):
            charts_rev.append("monthly_trend")
        sections.append(BlueprintSection(
            section_id="revenue_performance",
            title="Revenue Trajectory & Period-over-Period Bridge",
            subtitle="Decomposing sales movement across volume, basket size, and historical trend",
            priority=prio,
            urgency_score=urg + boosts.get("revenue_performance", 0.0),
            headline_insight=hl_rev,
            narrative=(
                f"Sales changed by {rev_chg:+.1f}% compared with the prior baseline"
                + (
                    f" (volume {rb['volume_change_pct']:+.1f}%, average basket {rb['ticket_change_pct']:+.1f}%)."
                    if rb.get("volume_change_pct") is not None and rb.get("ticket_change_pct") is not None
                    else "."
                )
                if rev_chg is not None
                else "Monthly trend history provides baseline seasonality for inventory replenishment and staffing."
            ),
            recommended_actions=[
                "Target the specific driver behind the sales decline (availability/traffic vs. basket size) instead of applying margin-eroding blanket discounts."
                if is_drop
                else "Replicate winning category/SKU mix from peak weeks and align purchasing lead times ahead of historical seasonal upticks.",
            ],
            chart_keys=charts_rev,
            tables=[TableBlock(title="Current vs. Previous Period Comparison", headers=["Measure", "Current", "Previous", "Change"], rows=comp_rows)] if comp_rows else [],
            cited_fact_ids=[k for k in ("total_revenue", "gmv", "ecommerce_net_sales", "gross_profit", "ecom_gross_profit") if k in report_data.kpis],
            callout_tone="orange" if is_drop else "green",
        ))
        if is_drop:
            actions.append(ActionItem(
                priority="P1",
                horizon="This Week",
                focus_area="Revenue Recovery",
                title="Reverse period-over-period sales dip",
                evidence=hl_rev,
                quantified_impact=f"Closing the {abs(rev_chg):.1f}% gap restores prior-period run rate",
                recommended_action=f"Audit {rb['primary_driver']} across top categories and check for stockouts or pricing friction.",
                cited_fact_ids=["total_revenue" if not is_ecom else "ecommerce_net_sales", "revenue_bridge:revenue_change_pct", "revenue_bridge:revenue_change_pct_abs"],
            ))

    # S2. Category Profitability & Margin Matrix (or Revenue Share Mix when unit cost is unavailable)
    if report_data.category_margins:
        is_share_only = all(bool(r.get("is_revenue_share")) for r in report_data.category_margins)
        if is_share_only:
            ranked_cm = sorted(
                report_data.category_margins,
                key=lambda r: float(r.get("revenue") or r.get("amount") or 0.0),
                reverse=True,
            )
            best_c, worst_c = ranked_cm[0], ranked_cm[-1]
            best_s = float(best_c.get("share_pct") or best_c.get("margin_pct") or 0.0)
            worst_s = float(worst_c.get("share_pct") or worst_c.get("margin_pct") or 0.0)
            cm_rows = []
            for cm in ranked_cm[:10]:
                rev = float(cm.get("revenue") or cm.get("amount") or 0.0)
                sp = float(cm.get("share_pct") or cm.get("margin_pct") or 0.0)
                role = "Core Revenue Driver" if sp >= 25.0 else ("Mid-Tier Contributor" if sp >= 10.0 else "Long-Tail Category")
                cm_rows.append([str(cm.get("category") or cm.get("name") or "Category"), _fmt_exact_money(rev, curr), f"{sp:.1f}%", role])
            sections.append(BlueprintSection(
                section_id="category_profitability",
                title="Category Revenue Mix & Concentration",
                subtitle="Revenue distribution across product categories (cost-level gross margin not provided in source)",
                priority=PRIORITY_WATCH if best_s >= 50.0 else PRIORITY_INFO,
                urgency_score=65.0 + boosts.get("category_profitability", 0.0),
                headline_insight=(
                    f"{best_c.get('category') or best_c.get('name')} accounts for {best_s:.1f}% of category revenue, "
                    f"while {worst_c.get('category') or worst_c.get('name')} contributes {worst_s:.1f}%."
                ),
                narrative=(
                    "Revenue concentration across categories shows where demand is anchored. "
                    "Add unit cost / COGS fields to unlock category-level gross margin quadrants."
                ),
                recommended_actions=[
                    f"Protect stock availability and merchandising focus on lead category {best_c.get('category') or best_c.get('name')}.",
                    f"Evaluate cross-sell bundles or assortment curation for lower-share categories such as {worst_c.get('category') or worst_c.get('name')}.",
                ],
                chart_keys=["category_margin_vs_revenue", "category_margin"],
                tables=[TableBlock(title="Category Revenue Share Breakdown", headers=["Category", "Revenue", "Revenue Share %", "Portfolio Role"], rows=cm_rows)],
                cited_fact_ids=[k for k in ("category_revenue_mix_ecom", "ecommerce_net_sales", "gmv") if k in report_data.kpis],
                callout_tone="green",
            ))
        else:
            ranked_cm = sorted(
                report_data.category_margins,
                key=lambda r: float(r.get("margin_pct") or r.get("gross_margin_pct") or r.get("margin") or 0.0),
                reverse=True,
            )
            best_c, worst_c = ranked_cm[0], ranked_cm[-1]
            best_m = float(best_c.get("margin_pct") or best_c.get("gross_margin_pct") or best_c.get("margin") or 0.0)
            worst_m = float(worst_c.get("margin_pct") or worst_c.get("gross_margin_pct") or worst_c.get("margin") or 0.0)
            spread = best_m - worst_m
            cm_rows = []
            med_rev = sorted([float(r.get("revenue") or r.get("amount") or 0.0) for r in ranked_cm])[len(ranked_cm) // 2]
            med_m = sorted([float(r.get("margin_pct") or r.get("gross_margin_pct") or r.get("margin") or 0.0) for r in ranked_cm])[len(ranked_cm) // 2]
            for cm in ranked_cm[:10]:
                rev = float(cm.get("revenue") or cm.get("amount") or 0.0)
                mp = float(cm.get("margin_pct") or cm.get("gross_margin_pct") or cm.get("margin") or 0.0)
                if rev >= med_rev and mp >= med_m:
                    quad = "Star (Protect & Grow)"
                elif rev >= med_rev and mp < med_m:
                    quad = "Traffic Driver (Optimize Cost)"
                elif rev < med_rev and mp >= med_m:
                    quad = "Hidden Gem (Promote)"
                else:
                    quad = "Margin Drag (Rationalize)"
                cm_rows.append([str(cm.get("category") or cm.get("name") or "Category"), _fmt_exact_money(rev, curr), f"{mp:.1f}%", quad])
            sections.append(BlueprintSection(
                section_id="category_profitability",
                title="Category Profitability & Margin Quadrant",
                subtitle="Balancing revenue scale against gross margin retention across product lines",
                priority=PRIORITY_WATCH if spread >= 15.0 else PRIORITY_INFO,
                urgency_score=65.0 + boosts.get("category_profitability", 0.0),
                headline_insight=(
                    f"{best_c.get('category') or best_c.get('name')} leads at {best_m:.1f}% margin, "
                    f"while {worst_c.get('category') or worst_c.get('name')} trails at {worst_m:.1f}%."
                ),
                narrative=(
                    "Classifying categories by both revenue volume and margin reveals where shelf space and promotional spend yield the highest gross profit dollars."
                ),
                recommended_actions=[
                    f"Protect full stock availability and prime placement for high-margin leaders like {best_c.get('category') or best_c.get('name')}.",
                    f"Renegotiate supplier pricing or trim discounting on low-margin lines such as {worst_c.get('category') or worst_c.get('name')}.",
                ],
                chart_keys=["category_margin_vs_revenue", "category_margin"],
                tables=[TableBlock(title="Category Margin vs. Volume Matrix", headers=["Category", "Revenue", "Margin %", "Strategic Role"], rows=cm_rows)],
                cited_fact_ids=[k for k in ("gross_margin_pct", "ecom_gross_margin_pct") if k in report_data.kpis],
                callout_tone="green",
            ))

    # S3. Product Portfolio & ABC Pareto Concentration
    if report_data.top_products:
        abc = report_data.abc_inventory
        top_p = report_data.top_products[0]
        conc_share = float(abc.get("top_10_pct_revenue_share") or 0.0) if abc else 0.0
        high_conc = conc_share >= 50.0
        p_rows = [
            [str(p.get("name") or "Product"), _fmt_exact_money(float(p.get("amount") or 0.0), curr)]
            for p in report_data.top_products[:10]
        ]
        tables_p = [TableBlock(title="Top Revenue-Driving Products", headers=["Product / SKU", "Revenue"], rows=p_rows)]
        if report_data.slow_products:
            s_rows = [
                [str(p.get("name") or "Product"), _fmt_exact_money(float(p.get("amount") or 0.0), curr)]
                for p in report_data.slow_products[:8]
            ]
            tables_p.append(TableBlock(title="Lowest-Velocity SKUs (Rationalization Candidates)", headers=["Product / SKU", "Revenue"], rows=s_rows))
        hl_p = (
            f"Top {abc['top_10_pct_sku_count']} lead SKUs generate {conc_share:.1f}% of revenue; "
            f"{top_p.get('name')} leads at {_fmt_exact_money(float(top_p.get('amount') or 0.0), curr)}."
            if abc
            else f"{top_p.get('name')} led product sales at {_fmt_exact_money(float(top_p.get('amount') or 0.0), curr)}."
        )
        sections.append(BlueprintSection(
            section_id="product_portfolio",
            title="Product Portfolio & ABC Revenue Concentration",
            subtitle="Pareto revenue drivers, catalog concentration risk, and slow-mover tail",
            priority=PRIORITY_WATCH if high_conc else PRIORITY_INFO,
            urgency_score=60.0 + boosts.get("product_portfolio", 0.0),
            headline_insight=hl_p,
            narrative=(
                f"ABC classification identifies {abc['class_a_count']} Class-A SKUs driving {abc['class_a_rev_share_pct']:.1f}% of revenue, "
                f"{abc['class_b_count']} Class-B SKUs, and {abc['class_c_count']} long-tail Class-C SKUs."
                if abc
                else "Protecting availability of top revenue SKUs while trimming tail inventory improves cash conversion."
            ),
            recommended_actions=[
                f"Maintain safety stock buffers on Class-A leaders starting with {top_p.get('name')} to eliminate lost-sale stockouts.",
                "Audit Class-C slow movers quarterly and avoid restocking variants with minimal turnover.",
            ],
            chart_keys=["top_products", "slow_products"] if report_data.slow_products else ["top_products"],
            tables=tables_p,
            cited_fact_ids=[],
            callout_tone="gold",
        ))

    # S4. Branch / Location Benchmarking
    if len(report_data.branch_performance) > 1:
        ranked_b = sorted(report_data.branch_performance, key=lambda r: float(r.get("revenue") or 0.0), reverse=True)
        lead_b, tail_b = ranked_b[0], ranked_b[-1]
        b_rows = [
            [
                str(b.get("branch") or "Branch"),
                _fmt_exact_money(float(b.get("revenue") or 0.0), curr),
                f"{int(b.get('invoices') or 0):,}",
                _fmt_exact_money(float(b.get("avg_bill") or 0.0), curr),
            ]
            for b in ranked_b[:10]
        ]
        sections.append(BlueprintSection(
            section_id="branch_performance",
            title="Multi-Branch / Location Performance Benchmark",
            subtitle="Comparing turnover, footfall, and average basket across locations",
            priority=PRIORITY_INFO,
            urgency_score=58.0 + boosts.get("branch_performance", 0.0),
            headline_insight=(
                f"{lead_b.get('branch')} led at {_fmt_exact_money(float(lead_b.get('revenue') or 0.0), curr)} "
                f"vs. {tail_b.get('branch')} at {_fmt_exact_money(float(tail_b.get('revenue') or 0.0), curr)}."
            ),
            narrative="Benchmarking average bill size alongside transaction counts separates traffic-constrained locations from assortment-constrained branches.",
            recommended_actions=[
                f"Compare stock depth and peak-hour staffing at {tail_b.get('branch')} against {lead_b.get('branch')} before reallocating inventory.",
            ],
            chart_keys=["branch_performance"],
            tables=[TableBlock(title="Branch Performance Scorecard", headers=["Branch / Location", "Revenue", "Transactions", "Avg Bill"], rows=b_rows)],
            cited_fact_ids=[],
            callout_tone="navy",
        ))

    # S5. Payment Channel Mix (Pharmacy)
    if not is_ecom and report_data.payment_mix:
        tot_pm = sum(float(p.get("revenue") or p.get("amount") or 0.0) for p in report_data.payment_mix) or 1.0
        top_pm = max(report_data.payment_mix, key=lambda p: float(p.get("revenue") or p.get("amount") or 0.0))
        top_pm_name = str(top_pm.get("payment_method") or top_pm.get("client_type") or "Primary Channel")
        top_pm_val = float(top_pm.get("revenue") or top_pm.get("amount") or 0.0)
        top_pm_pct = float(top_pm.get("share_pct") or (top_pm_val / tot_pm * 100.0))
        pm_rows = [
            [
                str(p.get("payment_method") or p.get("client_type") or "Method"),
                _fmt_exact_money(float(p.get("revenue") or p.get("amount") or 0.0), curr),
                f"{float(p.get('share_pct') or (float(p.get('revenue') or 0.0) / tot_pm * 100.0)):.1f}%",
                f"{int(p.get('invoices') or p.get('count') or 0):,}",
            ]
            for p in report_data.payment_mix[:8]
        ]
        sections.append(BlueprintSection(
            section_id="payment_channel_mix",
            title="Payment Channel & Settlement Liquidity",
            subtitle="Counter cash velocity vs. card, digital, and credit panel volume",
            priority=PRIORITY_INFO,
            urgency_score=52.0 + boosts.get("payment_channel_mix", 0.0),
            headline_insight=f"{top_pm_name} accounted for {top_pm_pct:.1f}% of settled sales ({_fmt_exact_money(top_pm_val, curr)}).",
            narrative="Balancing immediate cash/card settlement against panel/credit volume ensures reliable working capital for weekly supplier obligations.",
            recommended_actions=[
                "Reconcile daily POS settlement totals against bank/merchant deposits and track credit-panel aging weekly.",
            ],
            chart_keys=["payment_mix"],
            tables=[TableBlock(title="Settlement Channel Breakdown", headers=["Channel", "Revenue", "Share", "Invoices"], rows=pm_rows)],
            cited_fact_ids=[],
            callout_tone="gold",
        ))

    # S6. Shopping Hours & Day-of-Week Traffic
    if report_data.hourly_traffic or report_data.daily_traffic:
        peak_h = max(report_data.hourly_traffic, key=lambda r: int(r.get("count") or 0)) if report_data.hourly_traffic else None
        tot_h = sum(int(r.get("count") or 0) for r in report_data.hourly_traffic) or 1
        peak_d = max(report_data.daily_traffic, key=lambda r: float(r.get("revenue") or 0.0)) if report_data.daily_traffic else None
        hl_t = (
            f"Peak checkout hour is {int(peak_h['hour']):02d}:00 ({int(peak_h['count']):,} bills)."
            if peak_h
            else f"{peak_d['day']} generated the highest weekday revenue at {_fmt_exact_money(float(peak_d['revenue']), curr)}."
        )
        charts_t = []
        if report_data.hourly_traffic:
            charts_t.append("hourly_traffic")
        if report_data.daily_traffic:
            charts_t.append("daily_traffic")
        sections.append(BlueprintSection(
            section_id="traffic_patterns",
            title="Customer Traffic Timing & Staffing Alignment",
            subtitle="Hourly rush windows and day-of-week demand distribution",
            priority=PRIORITY_INFO,
            urgency_score=48.0 + boosts.get("traffic_patterns", 0.0),
            headline_insight=hl_t,
            narrative="Aligning staff shift handovers and shelf restocking ahead of measured peak windows reduces queue abandonment and speeds checkout.",
            recommended_actions=[
                f"Schedule peak counter staffing and pre-restock top sellers before {int(peak_h['hour']):02d}:00."
                if peak_h
                else f"Ensure full inventory and promotional readiness ahead of {peak_d['day']}.",
            ],
            chart_keys=charts_t,
            tables=[],
            cited_fact_ids=[],
            callout_tone="gold",
        ))

    # S7. Shrinkage & Flagged Anomalies (Priority-Ranked)
    if report_data.anomalies:
        high_anoms = [a for a in report_data.anomalies if isinstance(a, dict) and str(a.get("severity") or "").lower() == "high"]
        shrinkage = [a for a in report_data.anomalies if isinstance(a, dict) and (a.get("metric_name") == "stock_movement_mismatch" or a.get("anomaly_type") == "stock_movement_mismatch")]
        prio = PRIORITY_CRITICAL if (high_anoms or shrinkage) else PRIORITY_WATCH
        urg = 88.0 if (high_anoms or shrinkage) else 66.0
        kpi_anom = report_data.kpis.get("anomaly_count")
        kpi_anom_val = getattr(kpi_anom, "value", None) if kpi_anom is not None else None
        anom_total = int(
            kpi_anom_val
            if isinstance(kpi_anom_val, (int, float)) and kpi_anom_val > 0
            else (
                (report_data.anomaly_scan or {}).get("total_anomalies")
                or (report_data.anomaly_scan or {}).get("total_count")
                or len(report_data.anomalies)
            )
        )
        sections.append(BlueprintSection(
            section_id="shrinkage_and_anomalies",
            title="Integrity Audit, Shrinkage & Flagged Exceptions",
            subtitle="Deterministic statistical outliers, stock-movement gaps, and pricing/refund anomalies",
            priority=prio,
            urgency_score=urg + boosts.get("shrinkage_and_anomalies", 0.0),
            headline_insight=(
                f"Audit detected {anom_total} flagged exceptions across the active reporting scope"
                + (" including high-severity stock or ledger flags." if (high_anoms or shrinkage) else ".")
            ),
            narrative="Each flagged exception below includes observed vs. expected baselines and exact source record provenance for immediate reconciliation.",
            recommended_actions=[
                "Reconcile high-severity anomalies first against physical stock counts, refund receipts, and till logs.",
                "Investigate any stock movement mismatch where inventory dropped faster than recorded sales.",
            ],
            chart_keys=[],
            tables=[],
            cited_fact_ids=["anomaly_count"],
            callout_tone="red" if high_anoms else "orange",
        ))
        if high_anoms:
            actions.append(ActionItem(
                priority="P1",
                horizon="Immediate (24-48h)",
                focus_area="Risk & Integrity",
                title="Reconcile high-severity audit flags",
                evidence=f"{anom_total} total exceptions flagged by deterministic detectors",
                quantified_impact="Prevents recurring leakage, shrinkage, or billing errors",
                recommended_action="Inspect the Flagged Anomalies evidence table and verify source rows against POS/ERP logs.",
                cited_fact_ids=["anomaly_count"],
            ))
            risks.append(f"{anom_total} operational/data exceptions require audit reconciliation.")

    # S8. Forward Demand & Revenue Forecast Outlook (when deterministic forecast KPI succeeded)
    fc_kpi = report_data.get_forecast_kpi()
    if fc_kpi is not None and getattr(fc_kpi, "value", None) is not None:
        fc_val = float(fc_kpi.value)
        fc_method = getattr(getattr(fc_kpi, "provenance", None), "method", None) or "time-series projection"
        fc_rows = []
        for row in (getattr(fc_kpi, "breakdown", None) or [])[:6]:
            if isinstance(row, dict):
                p_lbl = str(row.get("period") or row.get("month") or row.get("date") or "Next Period")
                p_val = float(row.get("forecast") or row.get("predicted") or row.get("value") or 0.0)
                fc_rows.append([p_lbl, _fmt_exact_money(p_val, curr)])
        sections.append(BlueprintSection(
            section_id="forecast_outlook",
            title="Forward Demand & Revenue Forecast Outlook",
            subtitle=f"Deterministic baseline projection ({fc_method})",
            priority=PRIORITY_INFO,
            urgency_score=54.0 + boosts.get("forecast_outlook", 0.0),
            headline_insight=f"Baseline next-period projection is {_fmt_exact_money(fc_val, curr)} based on historical ledger trajectory.",
            narrative="Projection is computed strictly from recorded time-series history and serves as a planning baseline subject to seasonality and stock availability.",
            recommended_actions=[
                "Align upcoming purchase orders and working capital reserves with the projected baseline.",
                "Monitor weekly run-rate variance against forecast to catch demand shifts early.",
            ],
            chart_keys=["forecast", "monthly_trend"],
            tables=[TableBlock(title="Projected Periods", headers=["Period", "Forecast"], rows=fc_rows)] if fc_rows else [],
            cited_fact_ids=[k for k in ("revenue_forecast", "expense_forecast") if k in report_data.kpis],
            callout_tone="navy",
        ))

    # Dynamically sort sections by urgency_score descending
    sections.sort(key=lambda s: s.urgency_score, reverse=True)

    # Ensure at least one prioritized action exists
    if not actions and sections:
        top_s = sections[0]
        actions.append(ActionItem(
            priority="P2",
            horizon="This Week",
            focus_area=top_s.title,
            title=f"Act on top finding: {top_s.title}",
            evidence=top_s.headline_insight,
            quantified_impact="Improves operational margin and working capital velocity",
            recommended_action=top_s.recommended_actions[0] if top_s.recommended_actions else "Review section details and execute follow-up.",
            cited_fact_ids=list(top_s.cited_fact_ids),
        ))

    # Build Executive Headline & Summary strictly from verified metrics
    em = report_data.executive_metrics
    period_str = em.reporting_period
    if report_data.period is not None:
        ps = getattr(report_data.period, "start", None)
        pe = getattr(report_data.period, "end", None)
        if ps and pe:
            period_str = f"{ps} to {pe}"

    rev_bridge = report_data.revenue_bridge
    if sections and sections[0].priority in (PRIORITY_CRITICAL, PRIORITY_HIGH):
        exec_headline = f"Top Priority — {sections[0].title}: {sections[0].headline_insight}"
    elif rev_bridge and rev_bridge.get("revenue_change_pct") is not None:
        exec_headline = (
            f"{report_data.business_name} generated {_fmt_exact_money(primary_rev, curr)} "
            f"({rev_bridge['revenue_change_pct']:+.1f}% vs. prior period), led by {rev_bridge['primary_driver']}."
        )
    else:
        exec_headline = (
            f"{report_data.business_name} recorded {_fmt_exact_money(primary_rev, curr)} across "
            f"{em.total_invoices:,} {'orders' if is_ecom else 'transactions'}."
        )

    summary_parts: List[str] = []
    if primary_rev > 0:
        gm_val = _kpi_val(report_data, "ecom_gross_margin_pct" if is_ecom else "gross_margin_pct")
        gp_val = _kpi_val(report_data, "ecom_gross_profit" if is_ecom else "gross_profit")
        p1 = f"During {period_str}, {report_data.business_name} generated {_fmt_exact_money(primary_rev, curr)} across {em.total_invoices:,} {'orders' if is_ecom else 'transactions'}"
        if gp_val is not None and gm_val is not None:
            p1 += f", delivering {_fmt_exact_money(gp_val, curr)} in gross profit ({gm_val:.1f}% gross margin)"
        elif gm_val is not None:
            p1 += f" at a {gm_val:.1f}% gross margin"
        p1 += "."
        summary_parts.append(p1)

    if rev_bridge and rev_bridge.get("revenue_change_pct") is not None:
        p2 = f"Compared to the prior period, revenue shifted by {rev_bridge['revenue_change_pct']:+.1f}%, primarily driven by {rev_bridge['primary_driver']}."
        summary_parts.append(p2)

    if sections:
        top_titles = ", ".join(s.title for s in sections[:3])
        summary_parts.append(
            f"Based on the selected source's available data dimensions, "
            f"this dynamic report prioritizes: {top_titles}."
        )

    focus_label = focus.replace("_", " ").title() if focus != "auto" else "Dynamic Executive"
    domain_label = "E-Commerce" if is_ecom else ("Finance & Accounting" if is_fin else "Pharmacy")
    subtitle = f"{domain_label} {focus_label} Intelligence Report"

    methodology_notes = list(report_data.coverage_notes or [])
    if report_data.source_data_warning:
        methodology_notes.insert(0, report_data.source_data_warning)
    methodology_notes.append(
        f"Dynamically assembled {len(sections)} data-supported sections across {len(caps.active_dimensions())} detected dimensions."
    )

    return ReportBlueprint(
        report_title=report_data.report_title or f"{report_data.business_name} — {subtitle}",
        report_subtitle=subtitle,
        business_name=report_data.business_name,
        domain=report_data.domain,
        currency=curr,
        reporting_period=period_str,
        source_label=em.source_filename,
        generation_mode=generation_mode,
        report_focus=focus,
        range_preset=range_preset,
        executive_headline=exec_headline,
        executive_summary=" ".join(summary_parts) if summary_parts else "Verified performance metrics and operational insights computed from the selected dataset.",
        revenue_bridge_note=(
            f"Primary sales driver: {rev_bridge['primary_driver']} "
            f"(revenue {rev_bridge['revenue_change_pct']:+.1f}%"
            + (f", volume {rev_bridge['volume_change_pct']:+.1f}%" if rev_bridge.get("volume_change_pct") is not None else "")
            + (f", avg ticket {rev_bridge['ticket_change_pct']:+.1f}%" if rev_bridge.get("ticket_change_pct") is not None else "")
            + ")."
        ) if rev_bridge and rev_bridge.get("revenue_change_pct") is not None else None,
        kpi_cards=kpi_cards,
        sections=sections,
        action_plan=actions[:8],
        risks_and_watchouts=risks,
        methodology_notes=methodology_notes,
        capability_profile=caps,
        cited_fact_ids=list(dict.fromkeys(top_cited)),
    )
