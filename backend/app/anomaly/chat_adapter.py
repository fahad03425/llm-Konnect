"""Deterministic Anomaly Detection Chat Adapter.

Routes natural-language audit / fraud / anomaly questions in chat directly to
the unified deterministic anomaly engine (`run_unified_anomaly_scan`), across
all domains (pharmacy, ecommerce, finance), without letting small local LLMs
invent SQL or hallucinate audit findings.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Set, Tuple

import pandas as pd

from app.anomaly.models import AnomalyRecord, AnomalyType
from app.anomaly.service import run_unified_anomaly_scan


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


def detect_anomaly_chat_intent(question: str) -> Optional[str]:
    """Classify natural-language anomaly/audit queries into deterministic scan categories."""
    q = (question or "").casefold().strip()
    if not q:
        return None

    # 1. Duplicate invoices / conflicting invoice headers
    if re.search(
        r"\b(duplicate\s+(?:invoices?|bills?|receipts?|orders?|transactions?|entries|payments?)|"
        r"conflicting\s+(?:invoice|bill|order)\s+(?:totals?|headers?|amounts?)|"
        r"double[- ]?(?:billing|billed|charged|invoices?))\b",
        q,
    ):
        return "duplicates"

    # 2. Inventory shrinkage / stock movement mismatch
    if re.search(
        r"\b(inventory\s+shrinkage|stock\s+shrinkage|shrinkage|"
        r"stock\s+movement\s+mismatch\w*|inventory\s+mismatch\w*|"
        r"stock\s+discrepanc\w*|unrecorded\s+stock\s+loss|pilferage)\b",
        q,
    ):
        return "shrinkage"

    # 3. Unusual discounts, zero pricing, negative pricing
    if re.search(
        r"\b(unusual\s+discounts?|abnormal\s+discounts?|excessive\s+discounts?|"
        r"zero\s+pric(?:ing|es?)|negative\s+pric(?:ing|es?)|"
        r"pricing\s+anomal\w*|negative\s+or\s+zero\s+pric\w*)\b",
        q,
    ):
        return "pricing_and_discounts"

    # 4. Transaction spikes, abnormal refund surges, expense spikes
    if re.search(
        r"\b(unusual\s+(?:transaction\s+)?spikes?|transaction\s+spikes?|"
        r"abnormal\s+refund\w*|refund\s+surges?|return\s+surges?|"
        r"(?:expenses?|spending|costs?)\s+spik(?:e|ed|ing)|"
        r"spike\s+in\s+(?:sales?|transactions?|refunds?|returns?|expenses?|costs?))\b",
        q,
    ):
        return "spikes_and_refunds"

    # 5. General anomaly / fraud / audit scan
    if re.search(
        r"\b(anomal(?:y|ies)|suspicious\s+(?:transactions?|invoices?|orders?|activity)|"
        r"fraud(?:ulent)?\s+(?:transactions?|flags?|alerts?|activity)|"
        r"audit\s+(?:flags?|alerts?|anomal\w*)|statistical\s+outliers?)\b",
        q,
    ):
        return "general"

    return None


def _target_types_for_intent(intent: str) -> Optional[Set[AnomalyType]]:
    if intent == "duplicates":
        return {AnomalyType.DUPLICATE_INVOICE, AnomalyType.CONFLICTING_INVOICE_HEADER}
    if intent == "shrinkage":
        return {AnomalyType.STOCK_MOVEMENT_MISMATCH, AnomalyType.STOCK_LEVEL_ANOMALY}
    if intent == "pricing_and_discounts":
        return {
            AnomalyType.UNUSUAL_DISCOUNT,
            AnomalyType.NEGATIVE_OR_ZERO_PRICE,
            AnomalyType.MEDICINE_PRICE_ANOMALY,
        }
    if intent == "spikes_and_refunds":
        return {
            AnomalyType.TRANSACTION_SPIKE,
            AnomalyType.ABNORMAL_REFUND,
            AnomalyType.REFUND_SURGE,
            AnomalyType.RETURN_RATE_ANOMALY,
            AnomalyType.REFUND_ANOMALY,
        }
    return None


def _intent_title(intent: str) -> str:
    return {
        "duplicates": "Duplicate Invoices & Conflicting Invoice Totals Audit",
        "shrinkage": "Inventory Shrinkage & Stock Movement Mismatch Audit",
        "pricing_and_discounts": "Unusual Discounts, Zero & Negative Pricing Audit",
        "spikes_and_refunds": "Transaction Spikes, Expense Spikes & Refund Surges Audit",
        "general": "Deterministic Statistical Anomaly Audit",
    }.get(intent, "Deterministic Anomaly Audit")


def _extract_month_filter(question: str) -> Optional[Tuple[str, int]]:
    q = (question or "").casefold()
    for name, num in _MONTH_MAP.items():
        if re.search(rf"\b{name}\b", q):
            return name.capitalize(), num
    return None


def _expense_spike_detail(question: str, df: pd.DataFrame) -> Optional[Tuple[str, List[Dict[str, Any]], Dict[str, Any]]]:
    """Handle targeted expense-spike questions (e.g., software/operating expenses in a specific month)."""
    q = (question or "").casefold()
    if not re.search(r"\b(expense|expenses|operating|software|electricity|rent|payroll|utilities)\b", q):
        return None
    month_info = _extract_month_filter(q)
    if df is None or df.empty:
        return None

    work = df.copy()
    date_col = next((c for c in ("date", "transaction_date", "invoice_date", "order_date") if c in work.columns), None)
    amt_col = next((c for c in ("amount", "total", "grand_total", "revenue", "net_amount") if c in work.columns), None)
    text_cols = [c for c in ("category", "description", "product", "product_name", "item_name", "txn_type", "notes") if c in work.columns]

    # Identify expense rows if txn_type or category marks them
    expense_mask = pd.Series(False, index=work.index)
    if "txn_type" in work.columns:
        expense_mask |= work["txn_type"].astype(str).str.casefold().str.contains(r"expense|cost|overhead|bill", regex=True, na=False)
    for c in text_cols:
        expense_mask |= work[c].astype(str).str.casefold().str.contains(
            r"expense|software|operating|electricity|rent|utility|utilities|salary|payroll|overhead|subscription",
            regex=True,
            na=False,
        )

    exp_df = work[expense_mask].copy()
    if month_info and date_col:
        month_name, month_num = month_info
        parsed = pd.to_datetime(exp_df[date_col], errors="coerce") if not exp_df.empty else pd.Series(dtype="datetime64[ns]")
        month_exp = exp_df[parsed.dt.month == month_num] if not exp_df.empty else exp_df

        all_dates = pd.to_datetime(work[date_col], errors="coerce").dropna()
        date_span = (
            f"{all_dates.min().strftime('%Y-%m-%d')} to {all_dates.max().strftime('%Y-%m-%d')}"
            if not all_dates.empty
            else "unknown date range"
        )
        if month_exp.empty:
            total_exp_rows = len(exp_df)
            note = (
                f"No software or operating expense records were found for **{month_name}** in the currently active dataset "
                f"(active data covers `{date_span}`, with {total_exp_rows} expense-like row(s) overall).\n\n"
                f"To investigate a {month_name} expense spike, connect or select the ledger/CSV/Excel file containing your {month_name} expense entries."
            )
            return note, [], {
                "status": "no_matching_records",
                "anomaly_intent": "expense_spike",
                "requested_month": month_name,
                "active_date_span": date_span,
                "expense_rows_total": total_exp_rows,
            }
        # Summarize matching expense rows in that month
        if amt_col:
            month_exp["_amt"] = pd.to_numeric(month_exp[amt_col], errors="coerce").fillna(0.0)
            total_amt = float(month_exp["_amt"].sum())
            top_rows = month_exp.sort_values("_amt", ascending=False).head(8)
            label_col = next((c for c in ("product", "description", "category", "product_name") if c in top_rows.columns), None)
            curr_unit = "PKR"
            if "currency" in month_exp.columns and month_exp["currency"].dropna().any():
                curr_unit = str(month_exp["currency"].dropna().iloc[0]).strip().upper() or "PKR"
            lines = [
                f"**{month_name} Expense Spike Breakdown** (Total: **{curr_unit} {total_amt:,.2f}** across {len(month_exp)} record(s)):",
                "",
                f"| Date | Item / Category | Amount ({curr_unit}) |",
                "| --- | --- | ---: |",
            ]
            for _, row in top_rows.iterrows():
                d_str = str(row.get(date_col, ""))[:10]
                lbl = str(row.get(label_col, "Expense")) if label_col else "Expense"
                lines.append(f"| {d_str} | {lbl} | {float(row['_amt']):,.2f} |")
            return "\n".join(lines), [], {
                "status": "ok",
                "anomaly_intent": "expense_spike",
                "requested_month": month_name,
                "total_amount": total_amt,
                "record_count": len(month_exp),
            }
    return None


def answer_anomaly_chat_question(
    question: str,
    df: Optional[pd.DataFrame],
    *,
    domain: str,
    source_path: Optional[str] = None,
) -> Optional[Tuple[str, List[Dict[str, Any]], Dict[str, Any]]]:
    """Run deterministic anomaly scan and format a grounded markdown audit answer."""
    intent = detect_anomaly_chat_intent(question)
    if not intent:
        return None

    # Targeted expense-spike check (e.g., "Why did my software/operating expenses spike in February?")
    if intent == "spikes_and_refunds" and df is not None and not df.empty:
        exp_res = _expense_spike_detail(question, df)
        if exp_res is not None:
            return exp_res

    if df is None or df.empty:
        return (
            "No active transactional records are loaded to audit for anomalies. "
            "Please connect or select a dataset first.",
            [],
            {"anomaly_intent": intent, "status": "no_data", "total_anomalies": 0},
        )

    scan = run_unified_anomaly_scan(
        df,
        domain=domain,
        source_path=source_path,
        include_explanations=True,
    )
    target_types = _target_types_for_intent(intent)
    all_anomalies: List[AnomalyRecord] = list(scan.anomalies or [])
    matched: List[AnomalyRecord] = (
        [a for a in all_anomalies if a.anomaly_type in target_types]
        if target_types is not None
        else all_anomalies
    )

    title = _intent_title(intent)
    lines: List[str] = [f"**{title}**", ""]

    # Coverage summary for relevant checks (map AnomalyType values to coverage check_ids)
    _type_to_check_ids = {
        "duplicate_invoice": {"duplicate_invoice", "duplicate_and_header_integrity"},
        "conflicting_invoice_header": {"conflicting_invoice_header", "duplicate_and_header_integrity"},
        "transaction_spike": {"transaction_spike", "transaction_spikes"},
        "abnormal_refund": {"abnormal_refund", "abnormal_refunds"},
        "unusual_discount": {"unusual_discount", "unusual_discounts"},
    }
    target_check_ids = None
    if target_types is not None:
        target_check_ids = set()
        for t in target_types:
            target_check_ids.add(t.value)
            target_check_ids.update(_type_to_check_ids.get(t.value, set()))
    relevant_checks = [
        c for c in (scan.coverage or [])
        if target_check_ids is None or c.check_id in target_check_ids
    ]
    high_count = int((scan.by_severity or {}).get("high", 0))
    medium_count = int((scan.by_severity or {}).get("medium", 0))
    low_count = int((scan.by_severity or {}).get("low", 0))

    if not matched:
        lines.append(
            f"Audited **{scan.total_records_scanned:,}** record(s) in the `{domain}` domain — "
            f"**0 matching anomalies detected** for this check."
        )
        if relevant_checks:
            lines.append("")
            lines.append("**Checks Performed:**")
            for chk in relevant_checks:
                status_lbl = chk.status.replace("_", " ").title()
                reason_str = f" — {chk.reason}" if chk.reason else ""
                lines.append(f"- **{chk.label}**: {status_lbl} ({chk.flagged_count} findings){reason_str}")
        if all_anomalies and target_types is not None:
            lines.append("")
            lines.append(
                f"*Note: {len(all_anomalies)} other anomaly alert(s) exist in other categories "
                f"(High: {high_count}, Medium: {medium_count}, Low: {low_count}). "
                f"Ask \"Show all anomalies\" to view the full audit.*"
            )
    else:
        sev_counts = {"high": 0, "medium": 0, "low": 0}
        for a in matched:
            sev_key = str(a.severity.value if hasattr(a.severity, "value") else a.severity).lower()
            sev_counts[sev_key] = sev_counts.get(sev_key, 0) + 1

        lines.append(
            f"Audited **{scan.total_records_scanned:,}** record(s) — found **{len(matched)}** matching anomaly alert(s) "
            f"(**{sev_counts['high']} High**, **{sev_counts['medium']} Medium**, **{sev_counts['low']} Low**)."
        )
        lines.append("")
        lines.append("| Severity | Type | Summary | Impact / Detail |")
        lines.append("| --- | --- | --- | --- |")
        for a in matched[:12]:
            sev = str(a.severity.value if hasattr(a.severity, "value") else a.severity).upper()
            atype = str(a.anomaly_type.value if hasattr(a.anomaly_type, "value") else a.anomaly_type).replace("_", " ").title()
            desc = (a.description or "").replace("|", "/").replace("\n", " ").strip()
            expl = (a.explanation or "").replace("|", "/").replace("\n", " ").strip()
            if len(desc) > 120:
                desc = desc[:117] + "..."
            if len(expl) > 140:
                expl = expl[:137] + "..."
            lines.append(f"| **{sev}** | {atype} | {desc} | {expl or '—'} |")

        if len(matched) > 12:
            lines.append("")
            lines.append(f"*Showing top 12 of {len(matched)} alerts. Open the **Anomalies** page for full row-level drill-down.*")

    sources: List[Dict[str, Any]] = []
    seen_sources: Set[str] = set()
    for a in matched[:10]:
        for ref in (getattr(a, "affected_records", None) or [])[:2]:
            sf = ref.source_file or (scan.scope.source_label if scan.scope else "Active Dataset")
            key = f"{sf}:{ref.source_row}"
            if key in seen_sources:
                continue
            seen_sources.add(key)
            sources.append({
                "source_file": sf,
                "source_row": ref.source_row,
                "label": ref.invoice_id or ref.product_id or ref.record_key or a.title or "Anomaly Record",
            })

    computed_vals = {
        "status": "ok",
        "intent": f"anomaly_{intent}",
        "anomaly_intent": intent,
        "total_rows_scanned": scan.total_records_scanned,
        "matched_anomalies": len(matched),
        "total_anomalies": len(all_anomalies),
        "high_count": high_count,
        "medium_count": medium_count,
        "low_count": low_count,
    }
    return "\n".join(lines), sources, computed_vals
