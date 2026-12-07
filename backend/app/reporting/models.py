"""
Module 6.8 (Verified Report Generator) — models.py

Typed data structures for Module 6.8.
Enforces the core contract:
"Code computes. The LLM narrates. A verifier checks."

`ReportData` is the SINGLE SOURCE OF TRUTH for everything rendered in a report
(charts, tables, AI narrative grounding, claim verification, and audit trail).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

try:
    from app.analytics.models import KPIResult, Period, UNIT_CURRENCY, UNIT_PERCENT, UNIT_COUNT
except ImportError:
    KPIResult = Any  # type: ignore[assignment,misc]
    Period = Any     # type: ignore[assignment,misc]
    UNIT_CURRENCY = "PKR"
    UNIT_PERCENT = "percent"
    UNIT_COUNT = "count"

from app.core.config import get_default_domain


@dataclass
class ExecutiveMetrics:
    """Pre-aggregated executive dashboard figures."""
    total_revenue: float = 0.0
    total_invoices: int = 0
    avg_bill_value: float = 0.0
    unique_customers: int = 0
    unique_products_count: int = 0
    yoy_growth_pct: Optional[float] = None
    discounts_total: float = 0.0
    discounts_pct: float = 0.0
    outstanding_balance: float = 0.0
    line_items_count: int = 0
    branches_list: List[str] = field(default_factory=list)
    cashiers_list: List[str] = field(default_factory=list)
    reporting_period: str = "Date range unavailable"
    source_filename: str = "Dataset.xlsx"


@dataclass
class ReportData:
    """
    Consolidated single source of truth for an analytics report.

    Attributes
    ----------
    kpis:
        Dict[str, KPIResult] produced by KPIEngine.compute_all().
    domain:
        The active business domain (e.g. "pharmacy", "retail").
    business_name:
        Display name of the store/business (e.g. "Al-Shifa Family Pharmacy").
    period:
        Date range covered by the source data.
    filters:
        Dictionary of active filters applied to the dataset.
    anomalies:
        Optional list of anomaly dictionaries from Module 6.7.
    sections:
        List of section keys to render (core + domain-pack contributed).
    generated_at:
        Timestamp when the data was gathered.
    executive_metrics:
        Rich dimensional aggregates for multi-section executive reports.
    branch_performance:
        List of branch revenue, invoice count, and avg bill.
    monthly_trend:
        List of monthly revenue records (with year/month).
    payment_mix:
        List of revenue share by client/payment type.
    top_products:
        Top selling products by revenue.
    slow_products:
        Lowest revenue products.
    hourly_traffic:
        Transaction count by hour of day.
    daily_traffic:
        Revenue by day of week.
    cashier_performance:
        Revenue and bills per cashier.
    top_debtors:
        Top customers by outstanding balance.
    """

    kpis: Dict[str, Any] = field(default_factory=dict)
    domain: str = field(default_factory=get_default_domain)
    business_name: str = "Business Performance Report"
    report_title: str = "Business Performance & Growth Report"
    period_comparison: Dict[str, Any] = field(default_factory=dict)
    period: Optional[Any] = None
    filters: Dict[str, Any] = field(default_factory=dict)
    anomalies: Optional[List[Dict[str, Any]]] = None
    anomaly_scan: Optional[Dict[str, Any]] = None
    source_path: Optional[str] = None
    source_revision: Optional[str] = None
    source_data_complete: bool = True
    source_data_warning: Optional[str] = None
    sections: List[str] = field(default_factory=list)
    generated_at: datetime = field(default_factory=datetime.now)

    # Rich dimensional payloads
    executive_metrics: ExecutiveMetrics = field(default_factory=ExecutiveMetrics)
    branch_performance: List[Dict[str, Any]] = field(default_factory=list)
    monthly_trend: List[Dict[str, Any]] = field(default_factory=list)
    payment_mix: List[Dict[str, Any]] = field(default_factory=list)
    top_products: List[Dict[str, Any]] = field(default_factory=list)
    slow_products: List[Dict[str, Any]] = field(default_factory=list)
    hourly_traffic: List[Dict[str, Any]] = field(default_factory=list)
    daily_traffic: List[Dict[str, Any]] = field(default_factory=list)
    cashier_performance: List[Dict[str, Any]] = field(default_factory=list)
    top_debtors: List[Dict[str, Any]] = field(default_factory=list)

    # Extended pharmacy credit, inventory, and margin fields
    supplier_payables: List[Dict[str, Any]] = field(default_factory=list)
    dead_stock_items: List[Dict[str, Any]] = field(default_factory=list)
    category_margins: List[Dict[str, Any]] = field(default_factory=list)
    reorder_alerts: List[Dict[str, Any]] = field(default_factory=list)
    category_trend_note: Optional[str] = None
    currency: str = "PKR"
    store_timezone: Optional[str] = None
    coverage_notes: List[str] = field(default_factory=list)

    # Dynamic BI enrichment fields (populated by planner / domain diagnostics)
    revenue_bridge: Dict[str, Any] = field(default_factory=dict)
    expiry_buckets: Dict[str, Any] = field(default_factory=dict)
    abc_inventory: Dict[str, Any] = field(default_factory=dict)
    ecommerce_waterfall: Dict[str, Any] = field(default_factory=dict)
    refund_offenders: List[Dict[str, Any]] = field(default_factory=list)
    fulfillment_metrics: Dict[str, Any] = field(default_factory=dict)
    customer_retention_breakdown: Dict[str, Any] = field(default_factory=dict)
    cashier_discount_audit: List[Dict[str, Any]] = field(default_factory=list)
    drilldown_facts: Dict[str, Tuple[float, str, str]] = field(default_factory=dict)

    def get_currency(self) -> str:
        """Resolve active monetary currency code from computed KPIs or fallback."""
        is_ecommerce = str(self.domain).strip().lower() == "ecommerce"
        if self.currency and self.currency != "PKR":
            return self.currency
        for key in (
            "gmv",
            "ecommerce_net_sales",
            "average_order_value_ecom",
            "total_refunds_ecom",
            "ecom_gross_profit",
            "total_revenue",
            "gross_profit",
        ):
            if is_ecommerce and key in ("total_revenue", "gross_profit"):
                continue
            res = self.kpis.get(key)
            if res is None:
                continue
            unit = getattr(res, "unit", "") if not isinstance(res, dict) else res.get("unit", "")
            status = getattr(res, "status", "ok") if not isinstance(res, dict) else res.get("status", "ok")
            if status == "ok" and unit and unit not in ("percent", "count", "stars", "days"):
                return str(unit)
        return self.currency if is_ecommerce else self.currency or "PKR"

    def get_kpi(self, key: str) -> Optional[Any]:
        """Fetch a KPI by key, returning None if missing."""
        return self.kpis.get(key)

    def get_headline_kpis(self) -> Dict[str, Any]:
        """Return primary financial and operational headline KPIs."""
        if str(self.domain).strip().lower() == "ecommerce":
            ecom_headline_keys = [
                "gmv",
                "ecommerce_net_sales",
                "total_orders",
                "average_order_value_ecom",
                "total_discounts_applied",
                "total_tax_ecom",
                "total_shipping_ecom",
                "total_collected_cash_ecom",
                "total_refunds_ecom",
                "merchandise_refunds_ecom",
                "unallocated_refunds_ecom",
                "refund_rate_pct_ecom",
                "refunded_order_pct_ecom",
                "ecom_cogs",
                "ecom_gross_profit",
                "ecom_gross_margin_pct",
                "unique_customers_count",
                "repeat_customer_rate_pct",
                "avg_customer_rating",
                "positive_review_share_pct",
                "slow_moving_skus_count",
                "sell_through_rate_ecom",
            ]
            found = {k: self.kpis[k] for k in ecom_headline_keys if k in self.kpis}
            if found:
                return found
        headline_keys = [
            "total_revenue",
            "net_profit",
            "gross_profit",
            "gross_margin_pct",
            "net_margin_pct",
            "total_expenses",
            "total_refunds",
            "refund_rate_pct",
            "transaction_count",
            "average_transaction_value",
            "near_expiry_total",
            "expired_stock_value",
            "supplier_payable_total",
            "dead_stock_value",
        ]
        return {k: self.kpis[k] for k in headline_keys if k in self.kpis}

    def get_display_kpis(self, limit: int = 8) -> List[Tuple[str, str]]:
        """Return only computed, available KPI values for the report summary."""
        if str(self.domain).strip().lower() == "ecommerce":
            priority = [
                "gmv",
                "ecommerce_net_sales",
                "total_orders",
                "average_order_value_ecom",
                "total_refunds_ecom",
                "refund_rate_pct_ecom",
                "ecom_gross_profit",
                "ecom_gross_margin_pct",
                "repeat_customer_rate_pct",
                "unique_customers_count",
                "avg_customer_rating",
                "slow_moving_skus_count",
                "total_discounts_applied",
                "sell_through_rate_ecom",
            ]
        else:
            priority = [
                "total_revenue", "gross_profit", "gross_margin_pct",
                "transaction_count", "average_transaction_value", "near_expiry_total",
                "expired_stock_value", "supplier_payable_total", "dead_stock_value",
                "refund_rate_pct", "low_stock_item_count",
            ]
        # Keep headline cards interpretable and owner-relevant. In particular,
        # purchases are not operating expenses and must not appear as net profit.
        ordered = [key for key in priority if key in self.kpis]
        for key in self.kpis:
            if key not in ordered:
                ordered.append(key)
        cards: List[Tuple[str, str]] = []
        for key in ordered:
            if key in {"net_profit", "net_margin_pct"}:
                continue
            result = self.kpis[key]
            value = getattr(result, "value", None) if not isinstance(result, dict) else result.get("value")
            status = getattr(result, "status", "ok") if not isinstance(result, dict) else result.get("status", "ok")
            if value is None or status != "ok":
                continue
            name = getattr(result, "name", key.replace("_", " ").title()) if not isinstance(result, dict) else result.get("name", key.replace("_", " ").title())
            unit = getattr(result, "unit", "") if not isinstance(result, dict) else result.get("unit", "")
            try:
                number = float(value)
            except (TypeError, ValueError):
                continue
            if unit == "PKR":
                display = f"PKR {number:,.0f}"
            elif unit in ("USD", "EUR", "GBP", "AED", "SAR", "CAD", "AUD"):
                display = f"{unit} {number:,.2f}"
            elif unit == "percent":
                display = f"{number:.1f}%"
            elif unit == "stars":
                display = f"{number:.2f} / 5"
            elif unit == "count":
                display = f"{int(round(number)):,}" if abs(number - round(number)) < 1e-6 else f"{number:,.2f}"
            else:
                display = f"{number:,.2f}".rstrip("0").rstrip(".")
            cards.append((str(name), display))
            if len(cards) >= limit:
                break
        return cards

    def get_all_display_kpis(self) -> List[Tuple[str, str]]:
        """Return every available computed KPI for domain-neutral report tables."""
        rows: List[Tuple[str, str]] = []
        for key, result in self.kpis.items():
            value = getattr(result, "value", None) if not isinstance(result, dict) else result.get("value")
            status = getattr(result, "status", "ok") if not isinstance(result, dict) else result.get("status", "ok")
            if value is None or status != "ok":
                continue
            name = getattr(result, "name", key.replace("_", " ").title()) if not isinstance(result, dict) else result.get("name", key.replace("_", " ").title())
            unit = getattr(result, "unit", "") if not isinstance(result, dict) else result.get("unit", "")
            try:
                number = float(value)
            except (TypeError, ValueError):
                continue
            if unit in ("PKR", "USD", "EUR", "GBP"):
                display = f"{unit} {number:,.2f}"
            elif unit in ("AED", "SAR", "CAD", "AUD"):
                display = f"{unit} {number:,.2f}"
            elif unit == "percent":
                display = f"{number:.2f}%"
            elif unit == "stars":
                display = f"{number:.2f} stars"
            else:
                display = f"{number:,.4g}" + (f" {unit}" if unit else "")
            rows.append((str(name), display))
        return rows

    def get_owner_insights(self, limit: int = 10) -> List[Dict[str, str]]:
        """Build actionable, source-grounded owner insights from computed results."""
        active_curr = self.get_currency()

        def value(key: str) -> Optional[float]:
            result = self.kpis.get(key)
            if result is None:
                return None
            status = getattr(result, "status", "ok") if not isinstance(result, dict) else result.get("status", "ok")
            raw = getattr(result, "value", None) if not isinstance(result, dict) else result.get("value")
            if status != "ok" or raw is None:
                return None
            try:
                return float(raw)
            except (TypeError, ValueError):
                return None

        def money(number: Optional[float]) -> str:
            if number is None:
                return "not available"
            if active_curr == "PKR":
                return f"PKR {number:,.0f}"
            return f"{active_curr} {number:,.2f}"

        insights: List[Dict[str, str]] = []
        if str(self.domain).strip().lower() == "ecommerce":
            gmv_val = value("gmv")
            net_sales_val = value("ecommerce_net_sales")
            orders_val = value("total_orders")
            aov_val = value("average_order_value_ecom")
            refunds_val = value("total_refunds_ecom")
            refund_rate = value("refund_rate_pct_ecom")
            gp_val = value("ecom_gross_profit")
            gm_pct = value("ecom_gross_margin_pct")
            repeat_pct = value("repeat_customer_rate_pct")
            avg_rating = value("avg_customer_rating")
            slow_skus = value("slow_moving_skus_count")

            gmv_comp = self.period_comparison.get("gmv") or self.period_comparison.get("ecommerce_net_sales") or {}
            if isinstance(gmv_comp, dict) and gmv_comp.get("current") is not None and gmv_comp.get("previous") is not None:
                cur_v = float(gmv_comp["current"])
                prev_v = float(gmv_comp["previous"])
                chg = gmv_comp.get("change_pct")
                finding = f"Store GMV was {money(cur_v)} in the current window compared with {money(prev_v)} in the prior window."
                if chg is not None:
                    finding += f" That is a {abs(float(chg)):.1f}% {'increase' if float(chg) >= 0 else 'decrease'}."
                insights.append({
                    "title": "Store revenue trajectory",
                    "finding": finding,
                    "action": "Compare order count, AOV, and top-selling SKUs across both windows before adjusting ad spend or site-wide discounts.",
                })
            elif gmv_val is not None:
                net_clause = f" and net sales reached {money(net_sales_val)}" if net_sales_val is not None else ""
                ord_clause = f" across {int(round(orders_val)):,} eligible orders (AOV {money(aov_val)})" if orders_val is not None and aov_val is not None else ""
                insights.append({
                    "title": "Merchandise & net sales performance",
                    "finding": f"Recorded Gross Merchandise Value (GMV) is {money(gmv_val)}{net_clause}{ord_clause}.",
                    "action": "Protect inventory availability on top-converting variants and monitor discount leakage between gross merchandise value and net sales.",
                })

            if refund_rate is not None and refund_rate > 0:
                insights.append({
                    "title": "Refund & return exposure",
                    "finding": f"Recorded refunds totaled {money(refunds_val)} ({refund_rate:.1f}% of GMV).",
                    "action": "Audit high-return SKUs for sizing, description, or fulfillment quality issues and verify whether refunded items were restocked.",
                })

            if gp_val is not None or gm_pct is not None:
                insights.append({
                    "title": "Gross profitability",
                    "finding": f"Gross profit is {money(gp_val)} ({f'{gm_pct:.1f}%' if gm_pct is not None else 'margin unavailable'} gross margin) on lines with verified historical cost.",
                    "action": "Ensure historical unit cost is captured on all order lines so margin tracking reflects realized COGS rather than mutable catalog cost.",
                })
            else:
                cogs_res = self.kpis.get("ecom_gross_profit") or self.kpis.get("ecom_cogs")
                reason = getattr(cogs_res, "reason", None) if cogs_res is not None else None
                if reason:
                    insights.append({
                        "title": "Historical cost coverage",
                        "finding": f"Gross profit is withheld: {reason}",
                        "action": "Include order-line historical unit cost in your export or Shopify sync; catalog cost is not substituted as historical COGS.",
                    })

            if self.top_products:
                top = self.top_products[0]
                insights.append({
                    "title": "Top revenue driver",
                    "finding": f"{top.get('name', 'Top product')} led store sales at {money(float(top.get('amount', 0) or 0))}.",
                    "action": "Verify on-hand inventory across fulfillment locations for this SKU to prevent stockouts.",
                })

            if repeat_pct is not None:
                insights.append({
                    "title": "Customer retention",
                    "finding": f"Repeat customers accounted for {repeat_pct:.1f}% of identified buyers.",
                    "action": "Use post-purchase follow-ups and replenishment bundles to convert first-time buyers into repeat customers.",
                })

            if avg_rating is not None:
                insights.append({
                    "title": "Product review sentiment",
                    "finding": f"Average customer rating is {avg_rating:.2f} / 5.0 stars.",
                    "action": "Inspect 1-star and 2-star product reviews alongside refund reasons to address product quality defects early.",
                })

            if slow_skus is not None and slow_skus > 0:
                insights.append({
                    "title": "Slow-moving catalog items",
                    "finding": f"{int(round(slow_skus))} SKUs recorded low sales velocity or dormant on-hand stock.",
                    "action": "Bundle slow-moving variants with bestsellers or pause restocking until existing inventory sells through.",
                })

            if self.anomalies:
                insights.append({
                    "title": "Exceptions & anomalies flagged",
                    "finding": f"The deterministic audit flagged {len(self.anomalies)} unusual order, refund, fulfillment, or inventory patterns.",
                    "action": "Review the anomaly table below and reconcile high-severity refund spikes, reconciliation gaps, or oversold variants.",
                })

            return insights[:limit]
        sales = self.period_comparison.get("total_revenue", {})
        orders = self.period_comparison.get("transaction_count", {})
        basket = self.period_comparison.get("average_transaction_value", {})
        revenue_change = sales.get("change_pct") if isinstance(sales, dict) else None
        if isinstance(sales, dict) and sales.get("current") is not None:
            current = float(sales["current"])
            previous = sales.get("previous")
            if previous is not None:
                previous = float(previous)
                change = float(revenue_change) if revenue_change is not None else None
                finding = f"Sales were {money(current)} this week, compared with {money(previous)} in the previous week."
                if change is not None:
                    finding += f" That is a {abs(change):.1f}% {'increase' if change >= 0 else 'decrease'}."
                action = "Use the branch, product, and transaction comparisons below to identify where the change came from before changing purchasing or promotion plans."
                if change is not None and change < 0:
                    action = "Check stock availability, customer count, and the weakest branch or product group first; target the cause before applying a broad discount."
                insights.append({"title": "Sales movement", "finding": finding, "action": action})

        if isinstance(orders, dict) and isinstance(basket, dict):
            order_change = orders.get("change_pct")
            basket_change = basket.get("change_pct")
            if order_change is not None and basket_change is not None:
                if float(order_change) < -2 and float(basket_change) >= -2:
                    insights.append({"title": "Customer traffic", "finding": f"Transactions changed by {float(order_change):+.1f}% while average bill value changed by {float(basket_change):+.1f}%.", "action": "Focus on repeat visits and local demand capture; average basket value held up, so a blanket basket discount may unnecessarily reduce margin."})
                elif float(basket_change) < -2:
                    insights.append({"title": "Basket value", "finding": f"Average bill value changed by {float(basket_change):+.1f}% while transaction count changed by {float(order_change):+.1f}%.", "action": "Review product mix and availability of commonly paired items; test relevant add-on recommendations and track margin as well as sales."})

        margin = value("gross_margin_pct")
        gross_profit = value("gross_profit")
        if margin is not None or gross_profit is not None:
            insights.append({"title": "Gross margin", "finding": f"Recorded gross profit is {money(gross_profit)} with a gross margin of {f'{margin:.1f}%' if margin is not None else 'not available'} for the selected period.", "action": "Compare item-level selling prices and purchase costs, then protect availability of products and categories that combine healthy margin with reliable demand. Gross margin does not include operating overhead."})

        if len(self.branch_performance) > 1:
            ranked = sorted(self.branch_performance, key=lambda row: float(row.get("revenue", 0) or 0), reverse=True)
            lead, tail = ranked[0], ranked[-1]
            insights.append({"title": "Branch opportunity", "finding": f"{lead.get('branch')} led recorded branch sales at {money(float(lead.get('revenue', 0) or 0))}; {tail.get('branch')} recorded {money(float(tail.get('revenue', 0) or 0))}.", "action": "Compare hours, stock availability, and transaction counts at the lower-sales branch with the leader before reallocating stock or staffing."})

        if self.top_products:
            top = self.top_products[0]
            amount = float(top.get("amount", 0) or 0)
            insights.append({"title": "Product availability", "finding": f"{top.get('name', 'Top product')} generated the highest recorded product sales at {money(amount)}.", "action": "Check its current stock and supplier lead time; avoid a stockout on a proven seller, while reviewing the full product list before expanding order quantities."})

        critical = [row for row in self.reorder_alerts if row.get("days_until_stockout") is not None and float(row.get("days_until_stockout") or 0) <= 3]
        if critical:
            names = ", ".join(str(row.get("product_name") or row.get("product_id")) for row in critical[:4])
            insights.append({"title": "Confirmed replenishment risks", "finding": f"Observed stock and sales velocity indicate critically low cover for: {names}.", "action": "Confirm physical quantities and supplier availability, then prioritize these products using the recorded reorder quantities."})
        elif self.reorder_alerts:
            known = [row for row in self.reorder_alerts if row.get("days_until_stockout") is not None]
            if not known:
                insights.append({"title": "Stock data limitation", "finding": "Inventory quantities are present, but there is not enough dated sales history to calculate days of supply.", "action": "Treat the reorder list as a stock snapshot, not a stockout forecast; include dated sales and on-hand quantities in the POS data to enable demand-based replenishment."})

        declining_result = self.kpis.get("top_declining_products")
        declining = getattr(declining_result, "breakdown", None) if declining_result is not None else None
        if declining:
            first = declining[0]
            product = first.get("product_id") or first.get("name") or "A product"
            insights.append({"title": "Demand change to investigate", "finding": f"{product} appears among products with the sharpest measured sales decline in the source trend analysis.", "action": "Check whether the change reflects stockouts, seasonality, price changes, or discontinued demand before adjusting its shelf allocation."})

        if self.category_margins:
            def margin_pct(row: Dict[str, Any]) -> Optional[float]:
                raw = row.get("margin_pct", row.get("gross_margin_pct", row.get("margin")))
                try:
                    return float(raw) if raw is not None else None
                except (TypeError, ValueError):
                    return None
            ranked_categories = sorted(
                (row for row in self.category_margins if margin_pct(row) is not None),
                key=lambda row: float(margin_pct(row) or 0),
            )
            if ranked_categories:
                low = ranked_categories[0]
                high = ranked_categories[-1]
                insights.append({
                    "title": "Category mix opportunity",
                    "finding": f"Recorded category margins range from {low.get('category', 'lowest-margin category')} at {float(margin_pct(low)):.1f}% to {high.get('category', 'highest-margin category')} at {float(margin_pct(high)):.1f}%.",
                    "action": "Review supplier costs and selling prices in the lower-margin categories, while protecting stock depth in categories that combine stronger margins with repeat demand.",
                })

        for key, title, action in (
            ("near_expiry_total", "Near-expiry stock", "Review affected batches for transfers, supplier returns, or controlled promotions before they expire."),
            ("expired_stock_value", "Expired stock", "Quarantine and reconcile the affected batches; confirm write-off and supplier-credit eligibility."),
            ("dead_stock_value", "Capital tied up in dormant stock", "Review item-level age and demand before reordering; pursue returns or a controlled markdown where appropriate."),
        ):
            amount = value(key)
            if amount is not None and amount > 0:
                insights.append({"title": title, "finding": f"Recorded exposure is {money(amount)}.", "action": action})

        if self.supplier_payables:
            first_supplier = self.supplier_payables[0]
            supplier_name = first_supplier.get("supplier_name") or first_supplier.get("supplier") or first_supplier.get("supplier_id")
            payable = first_supplier.get("total_payable") or first_supplier.get("payable_amount") or first_supplier.get("amount")
            if supplier_name and payable is not None:
                insights.append({"title": "Supplier cash planning", "finding": f"Largest recorded supplier balance is {money(float(payable))} with {supplier_name}.", "action": "Confirm its due date and compare the balance with current cash availability before placing discretionary orders."})

        if self.top_debtors:
            debtor = self.top_debtors[0]
            balance = debtor.get("balance")
            if balance is not None and float(balance) > 0:
                insights.append({"title": "Collections opportunity", "finding": f"Largest recorded customer balance is {money(float(balance))} for {debtor.get('customer', 'an account')}.", "action": "Reconcile the account and agree a follow-up date; review credit limits for repeat late balances."})

        discount_pct = value("discount_rate_pct") or value("discount_pct")
        if discount_pct is not None and discount_pct > 0:
            insights.append({"title": "Discount control", "finding": f"Recorded discounts are {discount_pct:.1f}% of the applicable sales base.", "action": "Review discounting by item and cashier to make sure promotions are increasing profitable sales rather than reducing margin on regular purchases."})

        anomaly_count = value("anomaly_count")
        if anomaly_count is not None and anomaly_count > 0:
            insights.append({"title": "Exceptions to review", "finding": f"The analytics scan flagged {anomaly_count:,.0f} unusual records for review.", "action": "Start with the highest-value exceptions and reconcile them against invoices, refunds, stock movements, and till records before treating them as losses."})

        assumptions = []
        for key in ("total_revenue", "gross_profit", "gross_margin_pct", "transaction_count"):
            result = self.kpis.get(key)
            provenance = getattr(result, "provenance", None) if result is not None else None
            assumptions.extend(getattr(provenance, "assumptions", []) or [])
        if assumptions:
            insights.append({"title": "Data quality to improve", "finding": "Some reported calculations rely on source assumptions: " + "; ".join(dict.fromkeys(assumptions[:3])) + ".", "action": "Standardize invoice, transaction type, item cost, date, and stock fields in the POS export to improve margin, trend, and replenishment decisions."})
        priority = {
            "Confirmed replenishment risks": 0, "Expired stock": 1, "Near-expiry stock": 2,
            "Collections opportunity": 3, "Supplier cash planning": 4, "Sales movement": 5,
            "Customer traffic": 6, "Basket value": 7, "Gross margin": 8,
            "Category mix opportunity": 9, "Branch opportunity": 10,
            "Product availability": 11, "Demand change to investigate": 12,
            "Capital tied up in dormant stock": 13, "Stock data limitation": 14,
            "Discount control": 15, "Exceptions to review": 16, "Data quality to improve": 17,
        }
        insights.sort(key=lambda insight: priority.get(insight["title"], 99))
        return insights[:limit]

    def get_expiry_kpis(self) -> Dict[str, Any]:
        """Return pharmacy expiry-specific KPIs if present."""
        expiry_keys = [
            "near_expiry_total",
            "near_expiry_item_count",
            "expired_stock_value",
            "expired_item_count",
            "expiring_value_30d",
            "expiring_value_60d",
            "expiring_value_90d",
            "expiring_items_30d",
            "expiring_items_60d",
            "expiring_items_90d",
        ]
        return {k: self.kpis[k] for k in expiry_keys if k in self.kpis}

    def get_forecast_kpi(self) -> Optional[Any]:
        """Return the primary revenue or demand forecast KPI if present and available."""
        res = self.kpis.get("revenue_forecast") or self.kpis.get("demand_forecast")
        if res and getattr(res, "is_available", getattr(res, "status", "") == "ok"):
            return res
        return None

    def get_all_verifiable_numbers(self) -> List[Tuple[str, float, str]]:
        """
        Extract every valid ground-truth number computed in this ReportData.
        Returns a list of (context_label, value, unit) tuples.
        """
        ground_truth: List[Tuple[str, float, str]] = []

        # 1. Top-level KPIs
        for key, res in self.kpis.items():
            val = getattr(res, "value", None)
            if val is None and isinstance(res, dict):
                val = res.get("value")
            unit = getattr(res, "unit", "") or (res.get("unit", "") if isinstance(res, dict) else "")

            if val is not None:
                try:
                    ground_truth.append((key, float(val), unit))
                except (ValueError, TypeError):
                    pass

            # Check breakdowns
            breakdown = getattr(res, "breakdown", None)
            if breakdown is None and isinstance(res, dict):
                breakdown = res.get("breakdown")
            if isinstance(breakdown, list):
                for i, row in enumerate(breakdown):
                    if isinstance(row, dict):
                        for col, v in row.items():
                            if isinstance(v, (int, float)) and not isinstance(v, bool):
                                row_label = str(row.get("name") or row.get("product_id") or row.get("category") or f"{key}_{i}")
                                ground_truth.append((f"{key}:{row_label}:{col}", float(v), unit or UNIT_CURRENCY))

            # Check forecasts
            forecast = getattr(res, "forecast", None)
            if forecast is None and isinstance(res, dict):
                forecast = res.get("forecast")
            if isinstance(forecast, list):
                for pt in forecast:
                    if isinstance(pt, dict):
                        period_label = str(pt.get("period") or "")
                        for f_field, f_val in pt.items():
                            if f_field in ("estimate", "lower", "upper", "value") and isinstance(f_val, (int, float)):
                                ground_truth.append((f"{key}:forecast:{period_label}:{f_field}", float(f_val), unit or UNIT_CURRENCY))

        # 2. Executive Metrics numbers
        active_curr = self.get_currency() if str(self.domain).strip().lower() == "ecommerce" else UNIT_CURRENCY
        em = self.executive_metrics
        if em.total_revenue > 0:
            ground_truth.append(("executive_revenue", float(em.total_revenue), active_curr))
        if em.total_invoices > 0:
            ground_truth.append(("executive_invoices", float(em.total_invoices), UNIT_COUNT))
        if em.avg_bill_value > 0:
            ground_truth.append(("executive_avg_bill", float(em.avg_bill_value), active_curr))
        if em.unique_customers > 0:
            ground_truth.append(("executive_customers", float(em.unique_customers), UNIT_COUNT))
        if em.unique_products_count > 0:
            ground_truth.append(("executive_products", float(em.unique_products_count), UNIT_COUNT))
        if em.yoy_growth_pct is not None:
            ground_truth.append(("executive_growth", float(em.yoy_growth_pct), UNIT_PERCENT))
        if em.discounts_total > 0:
            ground_truth.append(("executive_discounts", float(em.discounts_total), active_curr))
        if em.discounts_pct > 0:
            ground_truth.append(("executive_discounts_pct", float(em.discounts_pct), UNIT_PERCENT))
        if em.outstanding_balance > 0:
            ground_truth.append(("executive_balance", float(em.outstanding_balance), active_curr))

        # 3. Branch performance numbers
        for bp in self.branch_performance:
            b_name = str(bp.get("branch", "branch"))
            if "revenue" in bp:
                ground_truth.append((f"branch:{b_name}:revenue", float(bp["revenue"]), active_curr))
            if "invoices" in bp:
                ground_truth.append((f"branch:{b_name}:invoices", float(bp["invoices"]), UNIT_COUNT))
            if "avg_bill" in bp:
                ground_truth.append((f"branch:{b_name}:avg_bill", float(bp["avg_bill"]), active_curr))

        # 4. Top products numbers
        for tp in self.top_products:
            p_name = str(tp.get("name", "prod"))
            if "amount" in tp:
                ground_truth.append((f"product:{p_name}:revenue", float(tp["amount"]), active_curr))

        # 5. Top debtors numbers
        for td in self.top_debtors:
            c_name = str(td.get("customer", "cust"))
            if "balance" in td:
                ground_truth.append((f"debtor:{c_name}:balance", float(td["balance"]), active_curr))

        # 5a. Observed transaction volume by hour
        for traffic in self.hourly_traffic:
            hour = traffic.get("hour")
            count = traffic.get("count")
            if isinstance(hour, (int, float)):
                ground_truth.append((f"hourly_traffic:{int(hour)}:hour", float(hour), UNIT_COUNT))
            if isinstance(count, (int, float)):
                ground_truth.append((f"hourly_traffic:{hour}:transactions", float(count), UNIT_COUNT))

        # 5b. Observed revenue by day of week (only when populated)
        for dtraffic in self.daily_traffic:
            day = str(dtraffic.get("day") or "day")
            rev = dtraffic.get("revenue")
            if isinstance(rev, (int, float)) and not isinstance(rev, bool):
                ground_truth.append((f"daily_traffic:{day}:revenue", float(rev), active_curr))

        # 6. Anomalies count
        if self.anomalies is not None:
            ground_truth.append(("anomaly_count", float(len(self.anomalies)), UNIT_COUNT))

        # 7. Payment mix numbers
        tot_pm = sum(
            float(p.get("revenue") or p.get("amount") or 0.0)
            for p in self.payment_mix
            if isinstance(p.get("revenue") or p.get("amount"), (int, float))
        )
        for pm in self.payment_mix:
            m_name = str(pm.get("payment_method") or pm.get("client_type") or pm.get("method") or pm.get("name", "payment"))
            for col, v in pm.items():
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    unit = UNIT_PERCENT if any(w in col for w in ("pct", "percent", "share")) else (UNIT_COUNT if "count" in col else active_curr)
                    ground_truth.append((f"payment_mix:{m_name}:{col}", float(v), unit))
            if tot_pm > 0 and not any(k in pm for k in ("share_pct", "pct", "percent", "share")):
                pm_rev = pm.get("revenue") or pm.get("amount")
                if isinstance(pm_rev, (int, float)) and not isinstance(pm_rev, bool):
                    ground_truth.append((f"payment_mix:{m_name}:share_pct", round((float(pm_rev) / tot_pm) * 100.0, 2), UNIT_PERCENT))

        # 8. Supplier payables numbers
        for sp in self.supplier_payables:
            s_name = str(sp.get("supplier_name") or sp.get("supplier") or sp.get("supplier_id", "supplier"))
            for col, v in sp.items():
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    unit = UNIT_PERCENT if ("pct" in col or "percent" in col) else (UNIT_COUNT if any(w in col for w in ("count", "days", "invoices")) else active_curr)
                    ground_truth.append((f"supplier:{s_name}:{col}", float(v), unit))

        # 9. Dead stock items numbers
        for ds in self.dead_stock_items:
            p_name = str(ds.get("product_name") or ds.get("name") or ds.get("product_id", "product"))
            for col, v in ds.items():
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    unit = UNIT_COUNT if any(w in col for w in ("count", "qty", "days", "quantity")) else active_curr
                    ground_truth.append((f"dead_stock:{p_name}:{col}", float(v), unit))

        # 10. Category margins numbers
        for cm in self.category_margins:
            c_name = str(cm.get("category") or cm.get("name", "category"))
            for col, v in cm.items():
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    unit = UNIT_PERCENT if any(w in col for w in ("pct", "percent", "margin")) else (UNIT_COUNT if "count" in col else active_curr)
                    ground_truth.append((f"category_margin:{c_name}:{col}", float(v), unit))

        # 11. Reorder alerts numbers
        for ra in self.reorder_alerts:
            p_name = str(ra.get("product_name") or ra.get("name") or ra.get("product_id", "product"))
            for col, v in ra.items():
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    unit = UNIT_COUNT if any(w in col for w in ("days", "count", "qty", "stock", "units")) else (UNIT_PERCENT if "pct" in col else active_curr)
                    ground_truth.append((f"reorder_alert:{p_name}:{col}", float(v), unit))

        # 12. Period comparison numbers (only when populated)
        for comp_key, comp_val in (self.period_comparison or {}).items():
            if isinstance(comp_val, dict):
                is_pct_k = "pct" in comp_key or "margin" in comp_key
                is_cnt_k = "count" in comp_key or "orders" in comp_key
                c_unit = UNIT_PERCENT if is_pct_k else (UNIT_COUNT if is_cnt_k else active_curr)
                for field_name in ("current", "previous", "change_pct"):
                    fv = comp_val.get(field_name)
                    if isinstance(fv, (int, float)) and not isinstance(fv, bool):
                        fu = UNIT_PERCENT if field_name == "change_pct" else c_unit
                        ground_truth.append((f"comparison:{comp_key}:{field_name}", float(fv), fu))

        # 13. Dynamic BI enrichment numbers (only when populated)
        if self.revenue_bridge:
            for rk, rv in self.revenue_bridge.items():
                if isinstance(rv, (int, float)) and not isinstance(rv, bool):
                    ru = UNIT_PERCENT if "pct" in rk else active_curr
                    ground_truth.append((f"revenue_bridge:{rk}", float(rv), ru))
                    if float(rv) < 0:
                        ground_truth.append((f"revenue_bridge:{rk}_abs", abs(float(rv)), ru))

        if self.expiry_buckets:
            for ek, ev in self.expiry_buckets.items():
                if isinstance(ev, (int, float)) and not isinstance(ev, bool):
                    ground_truth.append((f"expiry_bucket:{ek}", float(ev), active_curr))
            for idx, b in enumerate(self.expiry_buckets.get("top_at_risk_batches") or []):
                if isinstance(b, dict):
                    bname = str(b.get("name") or f"batch_{idx}")
                    if isinstance(b.get("value"), (int, float)):
                        ground_truth.append((f"expiry_batch:{bname}:value", float(b["value"]), active_curr))
                    if isinstance(b.get("days_to_expiry"), (int, float)):
                        ground_truth.append((f"expiry_batch:{bname}:days", float(b["days_to_expiry"]), UNIT_COUNT))

        if self.abc_inventory:
            for ak, av in self.abc_inventory.items():
                if isinstance(av, (int, float)) and not isinstance(av, bool):
                    au = UNIT_PERCENT if ("share" in ak or "pct" in ak) else (active_curr if "total" in ak and "sku" not in ak else UNIT_COUNT)
                    ground_truth.append((f"abc:{ak}", float(av), au))

        if self.ecommerce_waterfall:
            for wk, wv in self.ecommerce_waterfall.items():
                if isinstance(wv, (int, float)) and not isinstance(wv, bool):
                    wu = UNIT_PERCENT if "pct" in wk else active_curr
                    ground_truth.append((f"waterfall:{wk}", float(wv), wu))

        for ro in self.refund_offenders:
            pname = str(ro.get("product") or "sku")
            for col, v in ro.items():
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    unit = UNIT_PERCENT if "pct" in col else (UNIT_COUNT if col == "orders" else ("stars" if "rating" in col else active_curr))
                    ground_truth.append((f"refund_offender:{pname}:{col}", float(v), unit))

        if self.fulfillment_metrics:
            for fk, fv in self.fulfillment_metrics.items():
                if isinstance(fv, (int, float)) and not isinstance(fv, bool):
                    fu = UNIT_PERCENT if "pct" in fk else UNIT_COUNT
                    ground_truth.append((f"fulfillment:{fk}", float(fv), fu))

        if self.customer_retention_breakdown:
            for ck, cv in self.customer_retention_breakdown.items():
                if isinstance(cv, (int, float)) and not isinstance(cv, bool):
                    cu = UNIT_PERCENT if "pct" in ck else UNIT_COUNT
                    ground_truth.append((f"retention:{ck}", float(cv), cu))

        for ca in self.cashier_discount_audit:
            cname = str(ca.get("cashier") or "staff")
            for col, v in ca.items():
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    unit = UNIT_PERCENT if "pct" in col else (UNIT_COUNT if col == "invoices" else active_curr)
                    ground_truth.append((f"cashier_audit:{cname}:{col}", float(v), unit))

        for fid, entry in (self.drilldown_facts or {}).items():
            if isinstance(entry, (tuple, list)) and len(entry) >= 2:
                try:
                    ground_truth.append((str(fid), float(entry[0]), str(entry[1] or active_curr)))
                except (ValueError, TypeError):
                    pass

        return ground_truth

    def to_dict(self) -> Dict[str, Any]:
        """Serialize ReportData to a plain JSON-compatible dictionary."""
        serialized_kpis: Dict[str, Any] = {}
        for k, v in self.kpis.items():
            if hasattr(v, "to_dict"):
                serialized_kpis[k] = v.to_dict()
            elif isinstance(v, dict):
                serialized_kpis[k] = v
            else:
                serialized_kpis[k] = str(v)

        return {
            "domain": self.domain,
            "business_name": self.business_name,
            "report_title": self.report_title,
            "period_comparison": self.period_comparison,
            "period": self.period.to_dict() if hasattr(self.period, "to_dict") else self.period,
            "filters": self.filters,
            "anomalies": self.anomalies,
            "anomaly_scan": self.anomaly_scan,
            "source_path": self.source_path,
            "source_revision": self.source_revision,
            "source_data_complete": self.source_data_complete,
            "source_data_warning": self.source_data_warning,
            "sections": self.sections,
            "generated_at": self.generated_at.isoformat(),
            "kpi_count": len(self.kpis),
            "kpis": serialized_kpis,
            "branch_performance": self.branch_performance,
            "top_products": self.top_products,
            "cashier_performance": self.cashier_performance,
            "top_debtors": self.top_debtors,
            "payment_mix": self.payment_mix,
            "supplier_payables": self.supplier_payables,
            "dead_stock_items": self.dead_stock_items,
            "category_margins": self.category_margins,
            "reorder_alerts": self.reorder_alerts,
            "category_trend_note": self.category_trend_note,
            "currency": self.get_currency(),
            "store_timezone": self.store_timezone,
            "coverage_notes": list(self.coverage_notes),
            "revenue_bridge": self.revenue_bridge,
            "expiry_buckets": self.expiry_buckets,
            "abc_inventory": self.abc_inventory,
            "ecommerce_waterfall": self.ecommerce_waterfall,
            "refund_offenders": self.refund_offenders,
            "fulfillment_metrics": self.fulfillment_metrics,
            "customer_retention_breakdown": self.customer_retention_breakdown,
            "cashier_discount_audit": self.cashier_discount_audit,
        }
