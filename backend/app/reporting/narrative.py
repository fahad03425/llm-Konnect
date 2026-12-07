"""
Module 6.8 — Report narrative generator.

Role in the pipeline
--------------------
"Code computes. The LLM narrates. A verifier checks."

The KPI engine and analytics layers compute every figure deterministically.
This module formats a compact summary of ground-truth figures and asks the local
or online LLM to produce structured, fact-ID-grounded business prose — strictly
forbidding the model from calculating, estimating, or fabricating figures.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Union

from app.core.config import settings, get_default_domain
from app.core.llm import llm
from app.reporting.grounding import parse_response

try:
    from app.analytics.models import KPIResult
except ImportError:
    KPIResult = None  # type: ignore[assignment,misc]

try:
    from app.reporting.models import ReportData
except ImportError:
    ReportData = None  # type: ignore[assignment,misc]

_SYSTEM_PROMPT_TEMPLATE = """\
You are a senior executive {domain_label} retail analyst and report writer for {business_name}.

You are writing the grounded executive summary of a verified performance report.
Your output MUST be a valid JSON object matching this exact schema:
{{
  "fact_ids": ["<exact fact_id from Ground Truth Data>", ...],
  "prose": "<2 concise executive paragraphs summarizing business performance, key drivers, and priority owner actions using ONLY numbers from the cited fact_ids>"
}}

═══════════════════════════════════════════════
EXECUTIVE WRITING & GROUNDING RULES
═══════════════════════════════════════════════

1. NARRATE BUSINESS PERFORMANCE & ACTIONS — DO NOT DEFINE METRICS.
   Explain what happened, why it matters financially, and what the owner should do next.
   DO NOT define what metrics mean or output metric checklists.

2. ABSOLUTE GROUNDING — NEVER CALCULATE OR INVENT NUMBERS.
   Every single number, currency amount, percentage, and count in `prose` MUST come
   directly from the "Ground Truth Data" block below, and its exact `fact_id` MUST be
   listed in `fact_ids`. Never invent estimates, projections, or unprovided numbers.

3. UNAVAILABLE MEANS OMIT CLEANLY.
   If a metric is missing from Ground Truth, omit it cleanly rather than guessing or writing zero.

4. FORMATTING & TONE.
   - Return ONLY valid JSON (no markdown commentary outside the JSON object).
   - Use "{currency}" before monetary amounts.
   - Maintain a direct, actionable executive tone for business leadership.
"""

_USER_PROMPT_TEMPLATE = """\
Ground Truth Data (computed deterministically from the selected ledger):

{ground_truth_summary}

{correction_block}
Return ONLY the valid JSON object with `fact_ids` and `prose` now.
"""

_WEEKLY_PHARMACY_SYSTEM_PROMPT_TEMPLATE = """\
You are a senior pharmacy retail performance analyst writing for {business_name}.

Write a concise, owner-facing executive insight for the selected dataset helping the owner
decide what to do next to improve sales, margin, cash flow, stock availability, and working capital.

Your output MUST be a valid JSON object matching this exact schema:
{{
  "fact_ids": ["<exact fact_id from Ground Truth Data>", ...],
  "prose": "<2 short owner-facing paragraphs identifying the most material result, explaining why it matters, and giving concrete next steps>"
}}

═══════════════════════════════════════════════
WEEKLY LEAD WRITING & GROUNDING RULES
═══════════════════════════════════════════════

1. ABSOLUTE GROUNDING — NARRATE, DO NOT CALCULATE OR INVENT.
   Every single number, currency amount, percentage, and count in `prose` MUST come
   directly from the "Ground Truth Data" block below, and its exact `fact_id` MUST appear in `fact_ids`.

2. CONDITIONAL OMISSION — OMIT MISSING FACTS CLEANLY.
   If a fact (e.g., supplier payables or near-expiry stock) is absent from Ground Truth, skip it cleanly.

3. FORMATTING & TONE.
   - Return ONLY valid JSON.
   - Use "PKR" before monetary amounts.
   - Prioritize actions by magnitude and urgency shown in the data.
"""

_WEEKLY_PHARMACY_USER_PROMPT_TEMPLATE = """\
Ground Truth Data (computed deterministically from the POS ledger):

{ground_truth_summary}

{correction_block}
Return ONLY the valid JSON object with `fact_ids` and `prose` now.
"""

_FALLBACK_MESSAGE = (
    "This report analyzes point-of-sale data across your operations. "
    "All computed KPI metrics and dimensional charts are detailed below."
)


def _format_ground_truth_summary(data: Union[Dict[str, Any], Any], domain: str) -> str:
    """Format a compact, readable ground truth summary with explicit fact_ids for the prompt."""
    lines: List[str] = []
    active_curr = getattr(data, "get_currency", lambda: "PKR")() if hasattr(data, "get_currency") else "PKR"

    # If it's a ReportData instance
    em = getattr(data, "executive_metrics", None)
    if em and getattr(em, "total_revenue", 0.0) > 0:
        lines.append("[Executive Performance Summary]")
        lines.append(f"• Reporting Period: {em.reporting_period}")
        lines.append(f"• Total Revenue (fact_id: executive_revenue): {active_curr} {em.total_revenue:,.2f}")
        lines.append(f"• Total Invoices / Orders (fact_id: executive_invoices): {em.total_invoices:,}")
        lines.append(f"• Average Bill / Order Value (fact_id: executive_avg_bill): {active_curr} {em.avg_bill_value:,.2f}")
        if em.unique_customers > 0:
            lines.append(f"• Unique Customers Served (fact_id: executive_customers): {em.unique_customers:,}")
        if em.unique_products_count > 0:
            lines.append(f"• Products Sold (SKUs) (fact_id: executive_products): {em.unique_products_count}")
        if em.yoy_growth_pct is not None:
            lines.append(f"• Year-on-Year Growth (fact_id: executive_growth): {em.yoy_growth_pct:+.2f}%")
        if em.discounts_total > 0:
            lines.append(f"• Discounts Given (fact_id: executive_discounts): {active_curr} {em.discounts_total:,.2f} ({em.discounts_pct:.1f}%)")
        if em.outstanding_balance > 0 or str(domain).strip().lower() != "ecommerce":
            lines.append(f"• Outstanding Balance (Debtors) (fact_id: executive_balance): {active_curr} {em.outstanding_balance:,.2f}")

    if hasattr(data, "branch_performance") and data.branch_performance:
        lines.append("\n[Branch / Store Performance]")
        for b in data.branch_performance[:5]:
            bname = b.get("branch")
            lines.append(
                f"• {bname} (fact_id: branch:{bname}:revenue): {active_curr} {float(b.get('revenue', 0)):,.2f} "
                f"({int(b.get('invoices', 0)):,} orders/invoices, Avg: {active_curr} {float(b.get('avg_bill', 0)):,.2f})"
            )

    if hasattr(data, "top_products") and data.top_products:
        lines.append("\n[Top Products by Revenue]")
        for p in data.top_products[:5]:
            pname = p.get("name")
            lines.append(f"• {pname} (fact_id: product:{pname}:revenue): {active_curr} {float(p.get('amount', 0)):,.2f}")

    if hasattr(data, "hourly_traffic") and data.hourly_traffic:
        peak_hour = max(data.hourly_traffic, key=lambda row: int(row.get("count", 0)))
        hr = int(peak_hour.get("hour", 0))
        lines.append("\n[Customer Footfall & Timing]")
        lines.append(f"• Busiest observed hour: {hr:02d}:00 with {int(peak_hour.get('count', 0))} recorded transactions (fact_id: hourly_traffic:{hr}:transactions)")

    if hasattr(data, "top_debtors") and data.top_debtors:
        lines.append("\n[Top Outstanding Accounts]")
        for d in data.top_debtors[:3]:
            cname = d.get("customer")
            lines.append(f"• {cname} (fact_id: debtor:{cname}:balance): {active_curr} {float(d.get('balance', 0)):,.2f}")

    if hasattr(data, "kpis"):
        kpis = data.kpis
    else:
        kpis = data

    if kpis:
        lines.append("\n[Computed Ledger Totals]")
        for k, res in kpis.items():
            val = getattr(res, "value", None) if not isinstance(res, dict) else res.get("value")
            status = getattr(res, "status", "ok") if not isinstance(res, dict) else res.get("status", "ok")
            name = getattr(res, "name", k) if not isinstance(res, dict) else res.get("name", k)
            unit = getattr(res, "unit", "") if not isinstance(res, dict) else res.get("unit", "")

            if status == "ok" and val is not None:
                if unit in ("PKR", "USD", "EUR", "GBP", "AED", "SAR", "CAD", "AUD"):
                    lines.append(f"• {name} (fact_id: {k}): {unit} {float(val):,.2f}")
                elif unit == "percent":
                    lines.append(f"• {name} (fact_id: {k}): {float(val):,.2f}%")
                else:
                    lines.append(f"• {name} (fact_id: {k}): {float(val):,.4g} {unit}".strip())

    return "\n".join(lines)


def _format_weekly_ground_truth_summary(data: Union[Dict[str, Any], Any]) -> str:
    """Format key weekly focal points (profit, at-risk stock, stockout, payables)."""
    lines: List[str] = []
    kpis = getattr(data, "kpis", data if isinstance(data, dict) else {})

    profit_kpi = kpis.get("gross_profit")
    if profit_kpi:
        v = getattr(profit_kpi, "value", None) if not isinstance(profit_kpi, dict) else profit_kpi.get("value")
        if v is not None:
            name = getattr(profit_kpi, "name", "Profit") if not isinstance(profit_kpi, dict) else profit_kpi.get("name", "Profit")
            lines.append(f"• Current-period {name} (fact_id: gross_profit): PKR {float(v):,.2f} (before operating overhead)")

    rev_kpi = kpis.get("total_revenue")
    if rev_kpi:
        v = getattr(rev_kpi, "value", None) if not isinstance(rev_kpi, dict) else rev_kpi.get("value")
        if v is not None:
            lines.append(f"• Weekly Revenue (fact_id: total_revenue): PKR {float(v):,.2f}")

    at_risk: List[str] = []
    for k in ("near_expiry_total", "expired_stock_value", "dead_stock_value"):
        res = kpis.get(k)
        if res:
            v = getattr(res, "value", None) if not isinstance(res, dict) else res.get("value")
            name = getattr(res, "name", k) if not isinstance(res, dict) else res.get("name", k)
            if v is not None and float(v) > 0:
                at_risk.append(f"{name} (fact_id: {k}): PKR {float(v):,.2f}")
    if at_risk:
        lines.append(f"• Stock Needing Attention: {', '.join(at_risk)}")

    alerts = getattr(data, "reorder_alerts", [])
    if alerts:
        top_alert = alerts[0]
        p_name = top_alert.get("product_name") or top_alert.get("product_id")
        days = top_alert.get("days_until_stockout")
        if days is not None:
            lines.append(f"• Running Out (fact_id: reorder_alert:{p_name}:days_until_stockout): {p_name} has {float(days):.1f} days of supply remaining")
        else:
            lines.append(f"• Running Out: {p_name} is at critical reorder point")

    payables = getattr(data, "supplier_payables", [])
    if payables:
        top_sp = payables[0]
        s_name = top_sp.get("supplier_name") or top_sp.get("supplier_id")
        amt = top_sp.get("total_payable") or top_sp.get("payable_amount")
        due = top_sp.get("earliest_due_date")
        if amt is not None:
            due_str = f", due {due}" if due else ""
            lines.append(f"• Supplier Payable (fact_id: supplier:{s_name}:total_payable): Owe {s_name} PKR {float(amt):,.2f}{due_str}")

    std_summary = _format_ground_truth_summary(data, "pharmacy")
    if std_summary:
        lines.append("\n[All Available Ledger Figures]")
        lines.append(std_summary)

    return "\n".join(lines)


def _invoke_narrative_llm(
    prompt: str,
    system_prompt: str,
    *,
    domain: Optional[str] = None,
    model: Optional[str] = None,
) -> str:
    try:
        return llm.generate(
            prompt=prompt,
            system_prompt=system_prompt,
            keep_alive=settings.llm_keep_alive,
            model=model,
            domain=domain,
        )
    except TypeError:
        return llm.generate(
            prompt=prompt,
            system_prompt=system_prompt,
            keep_alive=settings.llm_keep_alive,
        )


def generate_weekly_executive_lead(
    report_data_or_kpis: Union[Dict[str, Any], Any],
    domain: Optional[str] = None,
    business_name: Optional[str] = None,
    correction_feedback: Optional[str] = None,
    model: Optional[str] = None,
) -> str:
    """
    Generate a grounded plain-language weekly executive lead
    focused on profit, at-risk stock, reorder alerts, and supplier payables.
    """
    eff_default = get_default_domain()
    if hasattr(report_data_or_kpis, "kpis"):
        kpis = report_data_or_kpis.kpis
        effective_domain = getattr(report_data_or_kpis, "domain", domain) or domain or eff_default
        effective_name = getattr(report_data_or_kpis, "business_name", business_name) or business_name
    else:
        kpis = report_data_or_kpis
        effective_domain = domain or eff_default
        effective_name = business_name

    has_available = False
    for res in kpis.values():
        v = getattr(res, "value", None) if not isinstance(res, dict) else res.get("value")
        s = getattr(res, "status", "") if not isinstance(res, dict) else res.get("status")
        if s == "ok" and v is not None:
            has_available = True
            break

    if not has_available:
        return "This weekly pharmacy summary analyzes point-of-sale and inventory movements across your operations."

    biz_name = effective_name or f"the {effective_domain.title()} business"

    system_prompt = _WEEKLY_PHARMACY_SYSTEM_PROMPT_TEMPLATE.format(
        business_name=biz_name,
        domain=effective_domain,
    )

    ground_truth_summary = _format_weekly_ground_truth_summary(report_data_or_kpis)

    correction_block = ""
    if correction_feedback:
        correction_block = (
            f"CORRECTION REQUIRED FROM PREVIOUS ATTEMPT:\n"
            f"{correction_feedback}\n"
            f"You MUST return valid JSON with exact `fact_ids` from Ground Truth and ONLY numbers matching those facts.\n"
        )

    user_prompt = _WEEKLY_PHARMACY_USER_PROMPT_TEMPLATE.format(
        ground_truth_summary=ground_truth_summary,
        correction_block=correction_block,
    )

    try:
        lead = _invoke_narrative_llm(
            prompt=user_prompt,
            system_prompt=system_prompt,
            domain=effective_domain,
            model=model,
        )
    except Exception as exc:
        raise RuntimeError(
            f"Weekly executive lead generation failed — Ollama inference error: {exc}"
        ) from exc

    return parse_response(lead.strip(), report_data_or_kpis)


def build_deterministic_verified_narrative(report_data_or_kpis: Union[Dict[str, Any], Any]) -> str:
    """
    Build a deterministic GroundedNarrative strictly from computed fact_ids when
    the local LLM is offline or unavailable, ensuring verified grounded reporting.
    """
    from app.reporting.grounding import GroundedNarrative, fact_catalog, render

    catalog = fact_catalog(report_data_or_kpis)
    domain = str(getattr(report_data_or_kpis, "domain", "") or "").strip().lower()
    if domain == "ecommerce":
        preferred = [
            "gmv",
            "ecommerce_net_sales",
            "total_orders",
            "average_order_value_ecom",
            "total_refunds_ecom",
            "refund_rate_pct_ecom",
            "ecom_gross_profit",
            "ecom_gross_margin_pct",
            "repeat_customer_rate_pct",
            "avg_customer_rating",
            "slow_moving_skus_count",
        ]
    else:
        preferred = [
            "total_revenue",
            "gross_profit",
            "gross_margin_pct",
            "transaction_count",
            "average_transaction_value",
            "near_expiry_total",
            "expired_stock_value",
            "supplier_payable_total",
            "dead_stock_value",
        ]
    chosen = [fid for fid in preferred if fid in catalog][:8]
    if not chosen:
        chosen = [fid for fid in catalog.keys() if ":" not in fid][:6]
    if not chosen:
        return GroundedNarrative(_FALLBACK_MESSAGE, fact_ids=[], commentary=[])
    commentary = [
        "All figures above were computed deterministically from the selected local dataset and verified against the source ledger."
    ]
    rendered = render(chosen, commentary, catalog)
    return GroundedNarrative(rendered, fact_ids=chosen, commentary=commentary)


def generate_narrative(
    report_data_or_kpis: Union[Dict[str, Any], Any],
    domain: Optional[str] = None,
    business_name: Optional[str] = None,
    correction_feedback: Optional[str] = None,
    report_type: str = "standard",
    model: Optional[str] = None,
) -> str:
    """
    Generate a grounded, LLM-written business narrative from computed analytics.
    """
    if report_type == "weekly_pharmacy":
        return generate_weekly_executive_lead(
            report_data_or_kpis,
            domain=domain,
            business_name=business_name,
            correction_feedback=correction_feedback,
            model=model,
        )

    eff_default = get_default_domain()
    if hasattr(report_data_or_kpis, "kpis"):
        kpis = report_data_or_kpis.kpis
        effective_domain = getattr(report_data_or_kpis, "domain", domain) or domain or eff_default
        effective_name = getattr(report_data_or_kpis, "business_name", business_name) or business_name
    else:
        kpis = report_data_or_kpis
        effective_domain = domain or eff_default
        effective_name = business_name

    has_available = False
    for res in kpis.values():
        v = getattr(res, "value", None) if not isinstance(res, dict) else res.get("value")
        s = getattr(res, "status", "") if not isinstance(res, dict) else res.get("status")
        if s == "ok" and v is not None:
            has_available = True
            break

    if not has_available:
        return _FALLBACK_MESSAGE

    biz_name = effective_name or f"the {effective_domain.title()} business"
    active_curr = getattr(report_data_or_kpis, "get_currency", lambda: "PKR")() if hasattr(report_data_or_kpis, "get_currency") else "PKR"
    eff_dom_low = str(effective_domain).strip().lower()
    domain_label = (
        "e-commerce"
        if eff_dom_low == "ecommerce"
        else ("finance and accounting" if eff_dom_low in ("finance", "home_finance") else "pharmaceutical")
    )

    system_prompt = _SYSTEM_PROMPT_TEMPLATE.format(
        business_name=biz_name,
        domain=effective_domain,
        domain_label=domain_label,
        currency=active_curr,
    )

    ground_truth_summary = _format_ground_truth_summary(report_data_or_kpis, effective_domain)

    correction_block = ""
    if correction_feedback:
        correction_block = (
            f"CORRECTION REQUIRED FROM PREVIOUS ATTEMPT:\n"
            f"{correction_feedback}\n"
            f"You MUST return valid JSON with exact `fact_ids` from Ground Truth and ONLY numbers matching those facts.\n"
        )

    user_prompt = _USER_PROMPT_TEMPLATE.format(
        ground_truth_summary=ground_truth_summary,
        correction_block=correction_block,
    )

    try:
        narrative = _invoke_narrative_llm(
            prompt=user_prompt,
            system_prompt=system_prompt,
            domain=effective_domain,
            model=model,
        )
    except Exception as exc:
        raise RuntimeError(
            f"Narrative generation failed — Ollama inference error: {exc}"
        ) from exc

    return parse_response(narrative.strip(), report_data_or_kpis)
