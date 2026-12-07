"""
Module 6.8 — Online Dynamic Report Engine (Phase 2).

When Online Mode (`llm.is_online_mode()`) is active, uses the configured cloud
LLM (`OnlineLLMManager`) to:
1. Inspect a compact, PII-redacted Fact & Signal Dossier of the selected source.
2. Optionally execute up to 2 safe read-only SQLite drill-down queries on SQL
   sources to investigate root causes behind the sharpest business signals.
3. Dynamically design a tailored `ReportBlueprint` (executive storyline, custom
   prioritized sections, cross-metric diagnostic insights, and a quantified
   Immediate / This Week / This Month action plan).
4. Strictly verify every numeric claim against the deterministic Fact Catalog
   (with 1 targeted self-correction retry + surgical claim sanitization), and
   fall back gracefully to Offline Dynamic Mode on any API failure.
"""

from __future__ import annotations

import json
import logging
import re
from copy import deepcopy
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.core.llm import llm
from app.core.online_llm import redact_pii_text
from app.reporting.blueprint import (
    PRIORITY_CRITICAL,
    PRIORITY_HEALTHY,
    PRIORITY_HIGH,
    PRIORITY_INFO,
    PRIORITY_WATCH,
    ActionItem,
    BlueprintSection,
    ReportBlueprint,
    TableBlock,
)
from app.reporting.grounding import fact_catalog
from app.reporting.models import ReportData
from app.reporting.verifier import (
    STATUS_VERIFIED,
    VerificationReport,
    sanitize_unverified_blueprint_claims,
    verify_report_blueprint,
)

logger = logging.getLogger(__name__)

_VALID_PRIORITIES = {PRIORITY_CRITICAL, PRIORITY_HIGH, PRIORITY_WATCH, PRIORITY_HEALTHY, PRIORITY_INFO}


def _extract_json_object(raw: str) -> Optional[Dict[str, Any]]:
    text = (raw or "").strip()
    if not text:
        return None
    fenced = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", text, re.IGNORECASE)
    if fenced:
        text = fenced.group(1).strip()
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            text = text[start : end + 1]
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except ValueError:
        return None


def _should_redact_pii() -> bool:
    try:
        cfg = llm.get_online_config()
        return bool(cfg.get("pii_redaction", True))
    except Exception:
        return True


def _safe_text(text: str) -> str:
    return redact_pii_text(text) if _should_redact_pii() else text


def build_fact_dossier(
    report_data: ReportData,
    offline_blueprint: ReportBlueprint,
    *,
    custom_instructions: Optional[str] = None,
) -> Tuple[str, Dict[str, Tuple[float, str, str]]]:
    """
    Build a concise, PII-redacted Fact & Signal Dossier containing every
    verifiable figure and available deterministic chart/table artifact key.
    """
    curr = report_data.get_currency() or "PKR"
    catalog = fact_catalog(report_data)
    lines: List[str] = [
        f"Business: {report_data.business_name}",
        f"Domain: {report_data.domain}",
        f"Currency: {curr}",
        f"Reporting Period: {offline_blueprint.reporting_period}",
        f"Source: {offline_blueprint.source_label}",
        f"Report Focus: {offline_blueprint.report_focus}",
        f"Active Data Dimensions: {', '.join(offline_blueprint.capability_profile.active_dimensions()) or 'basic metrics'}",
    ]
    if custom_instructions and custom_instructions.strip():
        lines.append(f"User Custom Guidance: {custom_instructions.strip()}")
    if report_data.source_data_warning:
        lines.append(f"Data Completeness Warning: {report_data.source_data_warning}")

    # 1. Core KPIs
    lines.append("\n[VERIFIED KPIs (use exact fact_id)]")
    for k, res in report_data.kpis.items():
        val = getattr(res, "value", None) if not isinstance(res, dict) else res.get("value")
        status = getattr(res, "status", "ok") if not isinstance(res, dict) else res.get("status", "ok")
        name = getattr(res, "name", k) if not isinstance(res, dict) else res.get("name", k)
        unit = getattr(res, "unit", "") if not isinstance(res, dict) else res.get("unit", "")
        if status == "ok" and val is not None:
            try:
                fval = float(val)
                if unit == "percent":
                    lines.append(f"- {k} ({name}): {fval:.2f}%")
                elif unit in ("PKR", "USD", "EUR", "GBP", "AED", "SAR", "CAD", "AUD"):
                    lines.append(f"- {k} ({name}): {unit} {fval:,.2f}")
                else:
                    lines.append(f"- {k} ({name}): {fval:,.2f} {unit}".strip())
            except (TypeError, ValueError):
                pass

    # 2. Period Comparison & Revenue Bridge
    if report_data.period_comparison:
        lines.append("\n[PERIOD COMPARISON (Current vs Previous)]")
        for ck, metric in report_data.period_comparison.items():
            if isinstance(metric, dict) and metric.get("current") is not None and metric.get("previous") is not None:
                chg = metric.get("change_pct")
                chg_str = f"{float(chg):+.1f}%" if chg is not None else "N/A"
                lines.append(
                    f"- comparison:{ck}: current={float(metric['current']):,.2f}, "
                    f"previous={float(metric['previous']):,.2f}, change={chg_str}"
                )
    if report_data.revenue_bridge:
        rb = report_data.revenue_bridge
        lines.append(f"- Revenue Bridge Driver: {rb.get('primary_driver')} (rev={rb.get('revenue_change_pct')}%, vol={rb.get('volume_change_pct')}%, ticket={rb.get('ticket_change_pct')}%)")

    # 3. Domain-Specific Diagnostics
    if report_data.ecommerce_waterfall:
        wf = report_data.ecommerce_waterfall
        lines.append("\n[E-COMMERCE GROSS-TO-NET WATERFALL]")
        lines.append(
            f"- GMV={curr} {wf['gmv']:,.2f}, Discounts={curr} {wf['discounts']:,.2f} ({wf['discount_leakage_pct']:.1f}%), "
            f"Refunds={curr} {wf['refunds']:,.2f} ({wf['refund_leakage_pct']:.1f}%), Net Sales={curr} {wf['net_sales']:,.2f}"
            + (f", Gross Profit={curr} {wf['gross_profit']:,.2f} ({wf['gross_margin_pct']:.1f}%)" if wf.get("gross_profit") is not None else "")
        )

    if report_data.refund_offenders:
        lines.append("\n[TOP REFUNDED SKUs]")
        for r in report_data.refund_offenders[:6]:
            lines.append(
                f"- {r['product']}: refund={curr} {r['refund_amount']:,.2f} ({r['refund_rate_pct']:.1f}% SKU refund rate, "
                f"{r['share_of_refunds_pct']:.1f}% of all refunds"
                + (f", rating={r['avg_rating']:.2f}/5" if r.get("avg_rating") is not None else "")
                + ")"
            )

    if report_data.fulfillment_metrics:
        fm = report_data.fulfillment_metrics
        lines.append(
            f"\n[FULFILLMENT] total={fm['total_orders']}, fulfilled={fm['fulfilled_orders']} ({fm['fulfillment_rate_pct']:.1f}%), "
            f"unfulfilled={fm['unfulfilled_orders']}, cancelled={fm['cancelled_orders']} ({fm['cancellation_rate_pct']:.1f}%)"
        )

    if report_data.customer_retention_breakdown:
        ret = report_data.customer_retention_breakdown
        lines.append(
            f"\n[CUSTOMER RETENTION] total={ret['total_customers']}, repeat={ret['repeat_customers']} ({ret['repeat_rate_pct']:.1f}%), "
            f"repeat_revenue_share={ret['repeat_revenue_share_pct']:.1f}%"
        )

    if report_data.expiry_buckets:
        eb = report_data.expiry_buckets
        lines.append("\n[PHARMACY EXPIRY EXPOSURE]")
        lines.append(
            f"- Expired={curr} {eb.get('expired', 0):,.2f}, 0-30d={curr} {eb.get('days_0_30', 0):,.2f}, "
            f"31-60d={curr} {eb.get('days_31_60', 0):,.2f}, 61-90d={curr} {eb.get('days_61_90', 0):,.2f}, "
            f"Total={curr} {eb.get('total_exposure', 0):,.2f}"
        )
        for b in (eb.get("top_at_risk_batches") or [])[:5]:
            lines.append(f"  * {b['name']} (exp {b['expiry_date']}, {b.get('days_to_expiry')}d): {curr} {b['value']:,.2f}")

    if report_data.reorder_alerts:
        lines.append("\n[PRIORITY REORDER / STOCKOUT ALERTS]")
        for ra in report_data.reorder_alerts[:6]:
            dos = ra.get("days_until_stockout")
            lines.append(
                f"- {ra.get('product_name') or ra.get('product_id')}: "
                + (f"{float(dos):.1f} days left" if dos is not None else "low stock")
                + f", stock={float(ra.get('current_stock') or 0):.0f}, reorder={float(ra.get('reorder_qty') or 0):.0f}"
            )

    if report_data.supplier_payables:
        lines.append("\n[SUPPLIER PAYABLES]")
        for sp in report_data.supplier_payables[:5]:
            sname = sp.get("supplier_name") or sp.get("supplier") or sp.get("supplier_id")
            amt = float(sp.get("total_payable") or sp.get("payable_amount") or sp.get("amount") or 0.0)
            due = sp.get("earliest_due_date") or sp.get("due_date") or "N/A"
            lines.append(f"- {sname}: {curr} {amt:,.2f} (due {due})")

    if report_data.dead_stock_items:
        lines.append("\n[DEAD STOCK ITEMS]")
        for ds in report_data.dead_stock_items[:5]:
            pname = ds.get("product_name") or ds.get("name") or ds.get("product_id")
            val = float(ds.get("tied_up_value") or ds.get("dead_stock_value") or ds.get("value") or ds.get("amount") or 0.0)
            lines.append(f"- {pname}: {curr} {val:,.2f}")

    if report_data.category_margins:
        is_share_only = all(bool(cm.get("is_revenue_share")) for cm in report_data.category_margins)
        lines.append("\n[CATEGORY REVENUE SHARE]" if is_share_only else "\n[CATEGORY MARGINS]")
        for cm in report_data.category_margins[:8]:
            cat = cm.get("category") or cm.get("name")
            rev = float(cm.get("revenue") or cm.get("amount") or 0.0)
            if is_share_only or cm.get("is_revenue_share"):
                sp = float(cm.get("share_pct") or cm.get("margin_pct") or 0.0)
                lines.append(f"- {cat}: revenue_share={sp:.1f}%, revenue={curr} {rev:,.2f}")
            else:
                mp = float(cm.get("margin_pct") or cm.get("gross_margin_pct") or cm.get("margin") or 0.0)
                lines.append(f"- {cat}: margin={mp:.1f}%, revenue={curr} {rev:,.2f}")

    if report_data.top_products:
        lines.append("\n[TOP PRODUCTS]")
        for p in report_data.top_products[:6]:
            lines.append(f"- {p.get('name')}: {curr} {float(p.get('amount') or 0.0):,.2f}")

    if report_data.abc_inventory:
        abc = report_data.abc_inventory
        lines.append(
            f"\n[ABC CONCENTRATION] total_skus={abc['total_skus']}, class_a={abc['class_a_count']} ({abc['class_a_rev_share_pct']:.1f}% rev), "
            f"top_10pct_skus={abc['top_10_pct_sku_count']} ({abc['top_10_pct_revenue_share']:.1f}% rev)"
        )

    if len(report_data.branch_performance) > 1:
        lines.append("\n[BRANCH PERFORMANCE]")
        for b in report_data.branch_performance[:6]:
            lines.append(
                f"- {b.get('branch')}: {curr} {float(b.get('revenue') or 0.0):,.2f} "
                f"({int(b.get('invoices') or 0)} tx, avg={curr} {float(b.get('avg_bill') or 0.0):,.2f})"
            )

    if report_data.payment_mix:
        lines.append("\n[PAYMENT MIX]")
        for pm in report_data.payment_mix[:6]:
            name = pm.get("payment_method") or pm.get("client_type") or "Channel"
            lines.append(f"- {name}: {curr} {float(pm.get('revenue') or pm.get('amount') or 0.0):,.2f}")

    if report_data.top_debtors:
        lines.append("\n[TOP CUSTOMER DEBTORS (ANONYMIZED)]")
        for d_idx, d in enumerate(report_data.top_debtors[:5], start=1):
            raw_cust = str(d.get("customer") or "")
            redacted_cust = _safe_text(raw_cust)
            redacted_tags = re.findall(r"\[REDACTED_[A-Z_]+\]", redacted_cust)
            tag_suffix = f" ({' '.join(redacted_tags)})" if redacted_tags else ""
            lines.append(f"- Debtor #{d_idx}{tag_suffix}: {curr} {float(d.get('balance') or 0.0):,.2f}")

    if report_data.anomalies:
        lines.append(f"\n[FLAGGED ANOMALIES] total={len(report_data.anomalies)}")
        for a in report_data.anomalies[:6]:
            if isinstance(a, dict):
                lines.append(
                    f"- [{str(a.get('severity') or 'medium').upper()}] {a.get('title') or a.get('anomaly_type')}: "
                    f"observed={a.get('observed_value') or a.get('metric_value')} — {str(a.get('explanation') or '')[:140]}"
                )

    # 4. Verified Drill-Down Facts (if already run)
    if report_data.drilldown_facts:
        lines.append("\n[SQL DRILL-DOWN VERIFIED FACTS]")
        for fid, (val, unit, label) in list(report_data.drilldown_facts.items())[:25]:
            lines.append(f"- {fid} ({label}): {val:,.2f} {unit}".strip())

    # 5. Available Deterministic Section IDs & Chart Keys
    lines.append("\n[AVAILABLE DETERMINISTIC SECTION ARTIFACTS (reuse these section_ids to attach real charts & tables)]")
    for sec in offline_blueprint.sections:
        lines.append(
            f"- section_id='{sec.section_id}' | default_title='{sec.title}' | priority={sec.priority} | "
            f"charts={sec.chart_keys} | tables={len(sec.tables)}"
        )

    dossier = _safe_text("\n".join(lines))
    return dossier, catalog


def run_online_sql_drilldowns(
    report_data: ReportData,
    dossier_text: str,
    *,
    source_path: Optional[str],
    domain: str,
    custom_instructions: Optional[str] = None,
    max_queries: int = 2,
) -> List[TableBlock]:
    """
    Optionally ask the online LLM for up to `max_queries` safe read-only SQLite
    drill-down queries when the selected source is backed by SQLite tables.
    Executes them deterministically, registers verified facts on `report_data.drilldown_facts`,
    and returns formatted `TableBlock`s.
    """
    if not source_path or not isinstance(source_path, str):
        return []
    # Only attempt on structured DB / SQLite / ingested table sources
    if not (source_path.startswith("db://") or source_path.startswith("sql://") or source_path.lower().endswith((".db", ".sqlite", ".sqlite3"))):
        return []

    try:
        from app.rag.dynamic_sql_analyst import (
            _build_schema_context,
            _execute_readonly_sql,
            _resolve_db_tables,
        )
        from app.analytics.sql_reasoning import sanitize_sqlite_syntax
    except Exception:
        return []

    try:
        db_paths, db_tables = _resolve_db_tables(None, [source_path], domain=domain)
        if not db_paths:
            return []
        schema_ctx = _safe_text(_build_schema_context(db_paths, db_tables)[:5000])
    except Exception as exc:
        logger.debug("online_report drill-down skipped (no resolved SQLite tables): %s", exc)
        return []

    prompt = (
        f"You are preparing a {domain} executive report. Review the Dossier and Schema below and propose up to {max_queries} "
        "short, high-value read-only SQLite SELECT queries to uncover root causes behind the sharpest business signals "
        "(e.g., top products driving a revenue dip, highest-discount items, or branch/category outliers).\n"
        "Return ONLY JSON: {\"queries\": [{\"title\": \"...\", \"sql\": \"SELECT ... LIMIT 8\"}]}.\n"
        "Rules: ONLY read-only SELECT/WITH queries using exact table & column names from Schema; LIMIT <= 10; return {\"queries\": []} if no drill-down adds value.\n\n"
        f"Schema:\n{schema_ctx}\n\n"
        f"Dossier:\n{dossier_text[:3500]}"
        + (f"\n\nUser Custom Guidance: {_safe_text(custom_instructions)}" if custom_instructions else "")
    )

    try:
        raw = llm.chat(
            messages=[
                {"role": "system", "content": "Return ONLY valid JSON with safe read-only SQLite SELECT queries."},
                {"role": "user", "content": prompt},
            ],
            options={"temperature": 0.0, "max_tokens": 500},
            format="json",
        )
    except Exception as exc:
        logger.debug("online_report drill-down planner skipped: %s", exc)
        return []

    parsed = _extract_json_object(raw)
    if not parsed or not isinstance(parsed.get("queries"), list):
        return []

    curr = report_data.get_currency() or "PKR"
    tables: List[TableBlock] = []
    for q_idx, item in enumerate(parsed["queries"][:max_queries]):
        if not isinstance(item, dict):
            continue
        sql = sanitize_sqlite_syntax(str(item.get("sql") or "").strip())
        title = str(item.get("title") or f"Deep-Dive Analysis {q_idx + 1}").strip()
        if not sql or not re.match(r"^\s*(?:SELECT|WITH)\b", sql, re.IGNORECASE):
            continue
        # Block any write/DDL keywords defensively
        if re.search(r"\b(?:INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|ATTACH|PRAGMA|REPLACE)\b", sql, re.IGNORECASE):
            continue
        try:
            cols, rows = _execute_readonly_sql(db_paths, sql, selected_tables=db_tables)
            if not cols or not rows:
                continue
            display_rows: List[List[str]] = []
            for r_idx, row in enumerate(rows[:10]):
                formatted_row: List[str] = []
                row_label = str(row[0]) if row else f"row_{r_idx}"
                for c_idx, val in enumerate(row):
                    col_name = str(cols[c_idx]) if c_idx < len(cols) else f"col_{c_idx}"
                    if isinstance(val, (int, float)) and not isinstance(val, bool):
                        fval = float(val)
                        unit = "percent" if ("pct" in col_name.lower() or "rate" in col_name.lower() or "margin" in col_name.lower()) else (
                            "count" if any(w in col_name.lower() for w in ("count", "qty", "orders", "bills", "units")) else curr
                        )
                        fid = f"drilldown:q{q_idx + 1}:{row_label}:{col_name}"
                        report_data.drilldown_facts[fid] = (fval, unit, f"{title} — {row_label} {col_name}")
                        formatted_row.append(f"{fval:,.2f}" if not float(fval).is_integer() else f"{int(fval):,}")
                    else:
                        formatted_row.append(str(val) if val is not None else "—")
                display_rows.append(formatted_row)
            tables.append(TableBlock(
                title=title,
                headers=[str(c).replace("_", " ").title() for c in cols],
                rows=display_rows,
                caption="Verified read-only SQL drill-down executed against selected source.",
            ))
        except Exception as exc:
            logger.debug("online_report drill-down SQL %d failed: %s", q_idx + 1, exc)
            continue

    return tables


def _build_online_system_prompt(domain: str, currency: str) -> str:
    dom = str(domain or "").strip().lower()
    is_ecom = dom == "ecommerce"
    is_fin = dom in ("finance", "home_finance")
    domain_role = (
        "Chief E-Commerce Merchandising & Growth Strategist"
        if is_ecom
        else (
            "Chief Financial Officer (CFO) & SME Accounting Controller"
            if is_fin
            else "Senior Pharmacy Operations, Inventory & Retail Finance Director"
        )
    )
    domain_focus_hints = (
        "Connect GMV, discount leakage, refund concentration on specific SKUs, fulfillment friction, "
        "repeat-buyer loyalty, product ratings, and SKU profitability into sharp commercial decisions."
        if is_ecom
        else (
            "Connect income vs. operating expenses, EBITDA, net savings rate, cash-flow balance, "
            "tax/GST exposure, vendor concentration, and ledger anomalies into decisive financial controller actions."
            if is_fin
            else "Connect revenue/margin movement, near-expiry capital risk, stockout urgency, dead stock working capital, "
            "supplier credit maturities, branch/cashier execution, and receivables into decisive pharmacy owner actions."
        )
    )
    return (
        f"You are a {domain_role} writing a high-impact, dynamic executive business report.\n"
        f"{domain_focus_hints}\n\n"
        "Respond with ONLY a valid JSON object matching this exact structure:\n"
        "{\n"
        '  "report_subtitle": "Short tailored subtitle reflecting the key theme of this dataset",\n'
        '  "executive_headline": "One sharp, data-backed headline stating the #1 business finding",\n'
        '  "executive_summary": "2-3 cohesive paragraphs connecting performance, root causes, and top strategic priorities.",\n'
        '  "cited_fact_ids": ["exact fact_id from Dossier", ...],\n'
        '  "dynamic_sections": [\n'
        "    {\n"
        '      "section_id": "MUST match an available section_id from Dossier when attaching charts/tables, OR use a unique custom id for a cross-cutting synthesis section",\n'
        '      "title": "Sharp, decision-oriented section title tailored to THIS dataset",\n'
        '      "subtitle": "Concise 1-line analytical angle",\n'
        '      "priority": "critical | high | watch | healthy | info",\n'
        '      "headline_insight": "1 sentence quantified diagnostic finding",\n'
        '      "narrative": "2-4 sentences of deep cross-metric business interpretation explaining WHY it matters",\n'
        '      "recommended_actions": ["Specific owner action 1", "Specific owner action 2"],\n'
        '      "cited_fact_ids": ["exact fact_id", ...]\n'
        "    }\n"
        "  ],\n"
        '  "strategic_recommendations": [\n'
        "    {\n"
        '      "priority": "P1 | P2 | P3",\n'
        '      "horizon": "Immediate (24-48h) | This Week | This Month",\n'
        '      "focus_area": "Category/Domain area",\n'
        '      "title": "Actionable recommendation title",\n'
        '      "evidence": "Exact observed metric/entity from Dossier",\n'
        '      "quantified_impact": "Quantified financial or operational upside strictly grounded in Dossier numbers (or qualitative impact if no exact figure)",\n'
        '      "recommended_action": "Concrete step-by-step owner instruction",\n'
        '      "cited_fact_ids": ["exact fact_id", ...]\n'
        "    }\n"
        "  ],\n"
        '  "risks_and_watchouts": ["Concrete operational/financial risk or data caveat 1", ...]\n'
        "}\n\n"
        "STRICT ZERO-HALLUCINATION & QUALITY RULES:\n"
        "1. EVERY number, currency amount, percentage, or count you write anywhere in the JSON MUST come verbatim (or standard rounded display) from the Dossier below. NEVER invent estimates, percentages, targets, or projections (e.g., never write 'could increase sales by 15%' if 15% is not in the Dossier).\n"
        f"2. Use '{currency}' for monetary values. Never switch currencies.\n"
        "3. Order `dynamic_sections` by real business urgency for THIS dataset (most urgent risk or highest-value opportunity first). Only include sections backed by real data in the Dossier.\n"
        "4. Write specific, high-value owner insights — ZERO generic textbook advice or filler.\n"
        "5. Return ONLY valid JSON with no markdown outside the JSON object."
    )


def _merge_online_plan_into_blueprint(
    plan: Dict[str, Any],
    offline_blueprint: ReportBlueprint,
    drilldown_tables: List[TableBlock],
    *,
    provider_used: Optional[str],
    model_used: Optional[str],
) -> ReportBlueprint:
    """Merge validated Online LLM JSON plan with deterministic charts & tables."""
    bp = deepcopy(offline_blueprint)
    bp.generation_mode = "online_dynamic"
    bp.provider_used = provider_used
    bp.model_used = model_used
    bp.drilldown_tables = list(drilldown_tables)

    if isinstance(plan.get("report_subtitle"), str) and plan["report_subtitle"].strip():
        bp.report_subtitle = plan["report_subtitle"].strip()
    if isinstance(plan.get("executive_headline"), str) and plan["executive_headline"].strip():
        bp.executive_headline = plan["executive_headline"].strip()
    if isinstance(plan.get("executive_summary"), str) and plan["executive_summary"].strip():
        bp.executive_summary = plan["executive_summary"].strip()
    if isinstance(plan.get("cited_fact_ids"), list):
        bp.cited_fact_ids = [str(x) for x in plan["cited_fact_ids"] if isinstance(x, str) and x.strip()]

    # Map deterministic offline sections by ID so we preserve real charts & tables
    offline_by_id = {s.section_id: s for s in offline_blueprint.sections}
    raw_sections = plan.get("dynamic_sections")
    if isinstance(raw_sections, list) and raw_sections:
        merged_sections: List[BlueprintSection] = []
        used_ids: set[str] = set()
        for idx, rs in enumerate(raw_sections):
            if not isinstance(rs, dict):
                continue
            sid = str(rs.get("section_id") or f"online_section_{idx + 1}").strip()
            if sid in used_ids:
                continue
            used_ids.add(sid)
            base = offline_by_id.get(sid)
            prio = str(rs.get("priority") or (base.priority if base else PRIORITY_INFO)).strip().lower()
            if prio not in _VALID_PRIORITIES:
                prio = base.priority if base else PRIORITY_INFO
            tone = (
                "red" if prio == PRIORITY_CRITICAL else
                ("orange" if prio == PRIORITY_HIGH else
                 ("green" if prio == PRIORITY_HEALTHY else "gold"))
            )
            recs = [str(a).strip() for a in (rs.get("recommended_actions") or []) if str(a).strip()]
            if not recs and base:
                recs = list(base.recommended_actions)
            cited = [str(f).strip() for f in (rs.get("cited_fact_ids") or []) if str(f).strip()]
            if not cited and base:
                cited = list(base.cited_fact_ids)
            merged_sections.append(BlueprintSection(
                section_id=sid,
                title=str(rs.get("title") or (base.title if base else sid.replace("_", " ").title())).strip(),
                subtitle=str(rs.get("subtitle") or (base.subtitle if base else "")).strip(),
                priority=prio,
                urgency_score=max(10.0, 100.0 - idx * 6.0),
                headline_insight=str(rs.get("headline_insight") or (base.headline_insight if base else "")).strip(),
                narrative=str(rs.get("narrative") or (base.narrative if base else "")).strip(),
                key_points=list(base.key_points) if base else [],
                recommended_actions=recs[:4],
                chart_keys=list(base.chart_keys) if base else [],
                tables=list(base.tables) if base else [],
                cited_fact_ids=cited,
                callout_tone=tone,
            ))
        if merged_sections:
            bp.sections = merged_sections

    # Attach drill-down tables as a dedicated verified section if present
    if drilldown_tables:
        bp.sections.append(BlueprintSection(
            section_id="online_sql_drilldowns",
            title="Targeted Root-Cause SQL Drill-Downs",
            subtitle="Read-only database queries executed to investigate top signals",
            priority=PRIORITY_INFO,
            urgency_score=40.0,
            headline_insight=f"Executed {len(drilldown_tables)} verified read-only analytical drill-down {'query' if len(drilldown_tables) == 1 else 'queries'} against the selected database.",
            narrative="The tables below were queried directly against the selected database to substantiate the root-cause findings above.",
            recommended_actions=[],
            chart_keys=[],
            tables=list(drilldown_tables),
            cited_fact_ids=[],
            callout_tone="navy",
        ))

    raw_recs = plan.get("strategic_recommendations")
    if isinstance(raw_recs, list) and raw_recs:
        merged_actions: List[ActionItem] = []
        for r in raw_recs[:8]:
            if not isinstance(r, dict):
                continue
            prio = str(r.get("priority") or "P2").strip().upper()
            if prio not in ("P1", "P2", "P3"):
                prio = "P2"
            horizon = str(r.get("horizon") or "This Week").strip()
            merged_actions.append(ActionItem(
                priority=prio,
                horizon=horizon,
                focus_area=str(r.get("focus_area") or "Operations").strip(),
                title=str(r.get("title") or "Recommended Action").strip(),
                evidence=str(r.get("evidence") or "").strip(),
                quantified_impact=str(r.get("quantified_impact") or "Improves operational efficiency").strip(),
                recommended_action=str(r.get("recommended_action") or "").strip(),
                cited_fact_ids=[str(f) for f in (r.get("cited_fact_ids") or []) if str(f).strip()],
            ))
        if merged_actions:
            bp.action_plan = merged_actions

    raw_risks = plan.get("risks_and_watchouts")
    if isinstance(raw_risks, list) and raw_risks:
        clean_risks = [str(x).strip() for x in raw_risks if str(x).strip()]
        if clean_risks:
            bp.risks_and_watchouts = clean_risks[:6]

    bp.methodology_notes.append(
        f"Online dynamic report structured and synthesized by {provider_used or 'online'}/{model_used or 'cloud LLM'} with deterministic claim verification."
    )
    return bp


def build_online_dynamic_blueprint(
    report_data: ReportData,
    offline_blueprint: ReportBlueprint,
    *,
    source_path: Optional[str] = None,
    custom_instructions: Optional[str] = None,
    max_regeneration_attempts: int = 1,
    progress_callback: Optional[Callable[[int, str], None]] = None,
) -> Tuple[ReportBlueprint, VerificationReport, bool, List[str]]:
    """
    Generate, verify, and (if needed) self-correct an Online LLM Dynamic ReportBlueprint.

    Returns:
      (blueprint, verification_report, regenerated, warnings)
    Falls back cleanly to `offline_blueprint` with `generation_mode="offline_fallback"`
    on any network/API/JSON error.
    """
    warnings: List[str] = []
    regenerated = False

    provider_used: Optional[str] = None
    model_used: Optional[str] = None
    try:
        cfg = llm.get_online_config()
        provider_used = str(cfg.get("provider_label") or cfg.get("provider") or "Online LLM")
        model_used = str(cfg.get("model") or llm.get_active_online_model() or "")
    except Exception:
        provider_used = "Online LLM"
        model_used = ""

    if progress_callback:
        progress_callback(56, "Preparing PII-redacted business dossier for Online AI analysis")

    dossier, _ = build_fact_dossier(
        report_data,
        offline_blueprint,
        custom_instructions=custom_instructions,
    )

    # Optional safe SQL drill-downs on SQLite sources
    drilldown_tables: List[TableBlock] = []
    if source_path:
        if progress_callback:
            progress_callback(62, "Running targeted read-only SQL drill-downs on top signals")
        drilldown_tables = run_online_sql_drilldowns(
            report_data,
            dossier,
            source_path=source_path,
            domain=report_data.domain,
            custom_instructions=custom_instructions,
            max_queries=2,
        )
        if drilldown_tables:
            # Rebuild dossier with verified drill-down facts included
            dossier, _ = build_fact_dossier(
                report_data,
                offline_blueprint,
                custom_instructions=custom_instructions,
            )

    curr = report_data.get_currency() or "PKR"
    system_prompt = _build_online_system_prompt(report_data.domain, curr)

    def _call_online_planner(correction_note: Optional[str] = None) -> Dict[str, Any]:
        user_msg = f"Verified Fact & Signal Dossier:\n\n{dossier}"
        if correction_note:
            user_msg += (
                "\n\nCORRECTION REQUIRED — The previous draft contained numbers that did not match the Dossier:\n"
                f"{correction_note}\n"
                "Regenerate the JSON using ONLY exact numbers present in the Dossier (remove any invented percentages or estimates)."
            )
        raw = llm.chat(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_msg},
            ],
            options={"temperature": 0.2, "max_tokens": 2600},
            format="json",
        )
        parsed = _extract_json_object(raw)
        if not parsed:
            raise ValueError("Online LLM did not return a valid JSON report blueprint.")
        return parsed

    try:
        if progress_callback:
            progress_callback(70, f"Generating dynamic executive report via {provider_used}")
        plan_json = _call_online_planner()
        online_bp = _merge_online_plan_into_blueprint(
            plan_json,
            offline_blueprint,
            drilldown_tables,
            provider_used=provider_used,
            model_used=model_used,
        )

        if progress_callback:
            progress_callback(82, "Verifying every numeric claim in Online AI report")
        vr = verify_report_blueprint(online_bp, report_data)

        if not vr.all_verified and max_regeneration_attempts > 0:
            regenerated = True
            failed_lines = [
                f"- {c.matched_text}: {c.reason}"
                for c in vr.claims
                if c.status != STATUS_VERIFIED
            ][:10]
            if progress_callback:
                progress_callback(86, "Self-correcting unverified numeric claims via Online AI")
            try:
                plan_json_retry = _call_online_planner(correction_note="\n".join(failed_lines))
                online_bp = _merge_online_plan_into_blueprint(
                    plan_json_retry,
                    offline_blueprint,
                    drilldown_tables,
                    provider_used=provider_used,
                    model_used=model_used,
                )
                vr = verify_report_blueprint(online_bp, report_data)
            except Exception as retry_exc:
                logger.warning("online_report retry failed: %s", retry_exc)

        if not vr.all_verified:
            online_bp, sanitized_count = sanitize_unverified_blueprint_claims(
                online_bp, offline_blueprint, report_data
            )
            if sanitized_count > 0:
                warnings.append(
                    f"Sanitized {sanitized_count} unverified numeric statement(s) in Online AI prose with deterministic verified text."
                )
                vr = verify_report_blueprint(online_bp, report_data)

        return online_bp, vr, regenerated, warnings

    except Exception as exc:
        logger.warning("Online dynamic report generation failed; falling back to offline dynamic engine: %s", exc)
        fallback_bp = deepcopy(offline_blueprint)
        fallback_bp.generation_mode = "offline_fallback"
        fallback_bp.methodology_notes.append(
            f"Online AI report generation was unavailable ({exc}); automatically completed using the Offline Dynamic Engine."
        )
        warnings.append(f"Online AI report unavailable ({exc}); completed using Offline Dynamic Engine.")
        vr = verify_report_blueprint(fallback_bp, report_data)
        return fallback_bp, vr, False, warnings
