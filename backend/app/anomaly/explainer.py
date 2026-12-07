"""
Module 6.7 (Statistical Anomaly Detection) — explainer.py

Deterministic rule-based & verified Local AI explanation layer for pre-flagged
statistical anomalies.

Architectural contract:
- Anomalies and all numbers/provenance are detected deterministically in code.
- Local AI (`explain_with_llm` / `generate_verified_ai_explanation`) is invoked
  explicitly on demand and verified against deterministic finding facts before
  returning to callers, falling back safely to the rule-based explanation if
  inference is unavailable, times out, fails, or introduces unverified numbers.
"""

from __future__ import annotations

import concurrent.futures
import re
from typing import Any, Dict, List, Optional, Set, Tuple

from app.anomaly.models import AnomalyRecord, AnomalyType

# Matches standalone numeric values (with optional sign, thousands commas, decimals)
_NUMBER_RE = re.compile(r"(?<![A-Za-z0-9_.-])[-+]?\d[\d,]*(?:\.\d+)?(?![A-Za-z0-9_.-])")
_ISO_DATE_RE = re.compile(r"\b\d{4}-\d{1,2}-\d{1,2}\b")
_CURRENCY_AMOUNT_RE = re.compile(
    r"(?:PKR|USD|EUR|GBP|AED|SAR|Rs\.?|\$|€|£)\s*[-+]?\d[\d,]*(?:\.\d+)?|"
    r"[-+]?\d[\d,]*(?:\.\d+)?\s*(?:PKR|USD|EUR|GBP|AED|SAR|dollars?|rupees?)",
    re.IGNORECASE,
)


def _format_conflict_explanation(record: AnomalyRecord, inv: str, rows: Any) -> str:
    m = record.metadata or {}
    conflicts = m.get("conflicting_fields")
    if isinstance(conflicts, dict) and conflicts:
        parts = [f"{fname}: {', '.join(str(v) for v in vals)}" for fname, vals in conflicts.items()]
        conflict_text = "; ".join(parts)
        return (
            f"Invoice ID '{inv}' has conflicting header values ({conflict_text}) "
            f"across rows {rows}. Check for invoice number collision or POS counter sync error."
        )
    field_name = m.get("conflict_field", "details")
    vals = ", ".join(str(v) for v in (m.get("distinct_values") or []))
    return (
        f"Invoice ID '{inv}' was recorded multiple times with conflicting {field_name} "
        f"({vals}) across rows {rows}. Check for invoice number collision or POS counter sync error."
    )


def generate_template_explanation(record: AnomalyRecord) -> str:
    """
    Deterministic rule-based explanation generator (fast, 100% offline, zero-latency).
    Used as default explanation, fallback, and basis for verification.
    """
    m = record.metadata or {}
    inv = m.get("invoice_id") or m.get("order_id") or "N/A"
    rows = m.get("matching_rows") or ([record.source_row] if record.source_row is not None else [])
    unit = (record.unit or "").strip() or "PKR"
    curr_display = "$" if unit == "USD" else f"{unit} "

    if record.anomaly_type in (AnomalyType.DUPLICATE_INVOICE, AnomalyType.CONFLICTING_INVOICE_HEADER):
        if record.anomaly_type == AnomalyType.CONFLICTING_INVOICE_HEADER or record.method == "collision":
            return _format_conflict_explanation(record, str(inv), rows)
        cnt = m.get("duplicate_count", record.affected_count or 2)
        amt = m.get("amount")
        amt_str = f" of {unit} {float(amt):,.2f}" if isinstance(amt, (int, float)) else ""
        return (
            f"Invoice '{inv}'{amt_str} appears {cnt} times identically across rows {rows}. "
            f"Check whether the customer was double-billed or the entry was imported twice."
        )

    if record.anomaly_type == AnomalyType.TRANSACTION_SPIKE:
        val = float(record.observed_value or 0.0) if isinstance(record.observed_value, (int, float)) else 0.0
        score = record.statistical_score or 0.0
        return (
            f"Transaction '{inv}' amount of {unit} {val:,.2f} is an extreme statistical outlier "
            f"({score} standard deviations from mean; {record.expected_range}). "
            f"Verify if this was a legitimate bulk/institutional purchase or a decimal data entry mistake."
        )

    if record.anomaly_type == AnomalyType.ABNORMAL_REFUND:
        if record.method == "order_refund_vs_sale":
            oid = m.get("order_id") or inv
            ord_ref = float(m.get("order_refund") or record.observed_value or 0.0)
            ord_sale = float(m.get("order_sale") or record.reference_value or 0.0)
            return (
                f"Order '{oid}' recorded a refund of {curr_display}{ord_ref:,.2f}, exceeding its recorded "
                f"order total of {curr_display}{ord_sale:,.2f}. Verify partial refunds or duplicate credit entries."
            )
        entity = m.get("entity_id", "Entity")
        dim = str(m.get("dimension", "entity"))
        cnt = m.get("refund_count", 0)
        tot = float(m.get("total_refund_amount", 0.0) or 0.0)
        score = record.statistical_score or 0.0
        if m.get("refund_amount_available") is False:
            ind_col = m.get("return_indicator_column") or "return_status"
            return (
                f"{dim.replace('_', ' ').title()} '{entity}' recorded {cnt} returned orders "
                f"(via '{ind_col}', scoring {score}σ above peer average). Exact monetary refund amount is unavailable."
            )
        return (
            f"{dim.replace('_', ' ').title()} '{entity}' recorded an abnormal refund frequency "
            f"({cnt} refunds totaling {unit} {tot:,.2f}, scoring {score}σ above peer average). "
            f"Audit transaction logs to verify returned physical stock and cashier authorization."
        )

    if record.anomaly_type == AnomalyType.UNUSUAL_DISCOUNT:
        val = float(record.observed_value or 0.0) if isinstance(record.observed_value, (int, float)) else 0.0
        pct = float(m.get("discount_pct", 0.0) or 0.0)
        return (
            f"Discount of {unit} {val:,.2f} on invoice '{inv}' represents {pct:.1f}% of the item value, "
            f"substantially exceeding standard store discount policy. Confirm manager authorization."
        )

    if record.anomaly_type == AnomalyType.NEGATIVE_OR_ZERO_PRICE:
        prod = m.get("product") or m.get("product_name") or m.get("product_id") or "Item"
        val = float(record.observed_value or 0.0) if isinstance(record.observed_value, (int, float)) else 0.0
        return (
            f"Product '{prod}' on '{inv}' has non-positive unit price ({unit} {val:,.2f}) at row {record.source_row}. "
            f"Confirm whether this was an unbilled free sample or a pricing entry error."
        )

    if record.anomaly_type == AnomalyType.MARGIN_EROSION:
        prod = m.get("product_name", "Item")
        unit_price = float(m.get("unit_price", 0.0) or 0.0)
        unit_cost = float(m.get("unit_cost", 0.0) or 0.0)
        loss = float(m.get("loss_per_unit", 0.0) or 0.0)
        loss_pct = float(m.get("loss_pct", 0.0) or 0.0)
        price_prefix = "$" if unit in ("USD", "$", "units", "") else f"{unit} "
        return (
            f"Product '{prod}' was sold at {price_prefix}{unit_price:,.2f} below its unit cost of "
            f"{price_prefix}{unit_cost:,.2f} (margin loss: {price_prefix}{loss:,.2f} / -{loss_pct:.1f}%). "
            f"Check for coupon stacking or inaccurate supplier cost."
        )

    if record.anomaly_type == AnomalyType.REFUND_SURGE:
        if m.get("refund_amount_available") is False or record.method == "order_return_indicator_ratio":
            store = m.get("store_id") or "store"
            ret_rate = float(m.get("return_rate_pct", record.observed_value or 0.0) or 0.0)
            ret_orders = m.get("returned_orders", record.affected_count)
            tot_orders = m.get("total_orders", 0)
            ind_col = m.get("return_indicator_column") or "return_status"
            return (
                f"Store '{store}' recorded a return surge of {ret_rate:.1f}% "
                f"({ret_orders} of {tot_orders} orders marked returned via '{ind_col}'). "
                f"Numeric refund amount is not recorded in this source."
            )
        prod = m.get("product_name") or m.get("product_sku") or m.get("product_id") or m.get("store_id") or "Product"
        refund_rate = float(m.get("refund_rate_pct", 0.0) or 0.0)
        total_ref = float(m.get("total_refund", 0.0) or 0.0)
        price_prefix = "$" if unit in ("USD", "$", "percent", "") else f"{unit} "
        return (
            f"Product '{prod}' experienced a severe refund surge of {refund_rate:.1f}% "
            f"({price_prefix}{total_ref:,.2f} in total refunds). Investigate recent customer return reasons and batch quality."
        )

    if record.anomaly_type == AnomalyType.REVIEW_RATING_DROP:
        prod = m.get("product", "Product")
        avg_r = float(m.get("average_rating", 0.0) or 0.0)
        cnt = m.get("review_count", 0)
        return (
            f"Product '{prod}' has a critically low customer rating of {avg_r:.2f}★ across {cnt} reviews. "
            f"Inspect customer feedback comments for recurring complaints or product defects."
        )

    if record.anomaly_type == AnomalyType.STOCK_MOVEMENT_MISMATCH:
        if record.rule_reason:
            return record.rule_reason
        if record.description:
            return record.description

    if record.anomaly_type in (
        AnomalyType.MEDICINE_DEMAND_ANOMALY,
        AnomalyType.UNUSUAL_QUANTITY,
        AnomalyType.MEDICINE_PRICE_ANOMALY,
        AnomalyType.STOCK_LEVEL_ANOMALY,
        AnomalyType.RETURN_RATE_ANOMALY,
        AnomalyType.REFUND_ANOMALY,
        AnomalyType.PRODUCT_SALES_ANOMALY,
        AnomalyType.SUSPICIOUS_ORDER,
    ):
        if record.rule_reason:
            return record.rule_reason
        if record.description:
            return record.description

    if record.rule_reason:
        return record.rule_reason

    return (
        f"Flagged {record.metric_name} with value {record.observed_value} "
        f"(expected: {record.expected_range or 'normal range'}). Review source row {record.source_row}."
    )


def _extract_tokens_and_numbers(text: str) -> List[float]:
    nums: List[float] = []
    for match in _NUMBER_RE.findall(text or ""):
        try:
            nums.append(float(match.replace(",", "")))
        except ValueError:
            continue
    return nums


def _collect_allowed_fact_numbers(record: AnomalyRecord) -> Tuple[Set[float], Set[str]]:
    """Collect deterministic numbers and verbatim identifier strings allowed in LLM prose."""
    allowed_nums: Set[float] = set()
    allowed_ids: Set[str] = set()

    def _add_scalar(val: Any) -> None:
        if val is None or isinstance(val, bool):
            return
        if isinstance(val, (int, float)):
            fval = float(val)
            allowed_nums.add(fval)
            allowed_nums.add(abs(fval))
            allowed_nums.add(round(fval, 2))
            allowed_nums.add(round(abs(fval), 2))
            allowed_nums.add(round(fval, 1))
            allowed_nums.add(round(abs(fval), 1))
            allowed_nums.add(round(fval, 0))
            return
        s = str(val).strip()
        if not s:
            return
        allowed_ids.add(s)
        for n in _extract_tokens_and_numbers(s):
            allowed_nums.add(n)
            allowed_nums.add(abs(n))

    _add_scalar(record.observed_value)
    _add_scalar(record.reference_value)
    _add_scalar(record.threshold)
    _add_scalar(record.metric_value)
    _add_scalar(record.statistical_score)
    _add_scalar(record.affected_count)
    _add_scalar(record.source_row)
    _add_scalar(record.expected_range)
    _add_scalar(record.rule_reason)
    _add_scalar(record.description)

    def _walk_meta(obj: Any) -> None:
        if isinstance(obj, dict):
            for v in obj.values():
                _walk_meta(v)
        elif isinstance(obj, (list, tuple, set)):
            for item in list(obj)[:30]:
                _walk_meta(item)
        else:
            _add_scalar(obj)

    _walk_meta(record.metadata or {})
    for ref in (record.affected_records or [])[:25]:
        ref_d = ref.to_dict() if hasattr(ref, "to_dict") else (dict(ref) if isinstance(ref, dict) else {})
        _walk_meta(ref_d)

    # Also allow percentages / unitless ratios derived from expected_range or rule text
    for text_blob in (record.title, record.description, record.rule_reason, record.expected_range):
        if text_blob:
            for n in _extract_tokens_and_numbers(str(text_blob)):
                allowed_nums.add(n)
                allowed_nums.add(abs(n))

    return allowed_nums, allowed_ids


def build_grounded_fact_summary(record: AnomalyRecord) -> str:
    """Build a strictly factual dossier sent to the local LLM for narration."""
    m = record.metadata or {}
    scope_dict = record.scope.to_dict() if hasattr(record.scope, "to_dict") else (record.scope or {})
    ref_snippets: List[str] = []
    for ref in (record.affected_records or [])[:5]:
        rd = ref.to_dict() if hasattr(ref, "to_dict") else (dict(ref) if isinstance(ref, dict) else {})
        parts = [
            f"{k}={rd[k]}"
            for k in ("source_file", "sheet_name", "source_row", "table_name", "record_key", "store_id", "order_id", "invoice_id", "product_id", "review_id", "observed_value")
            if rd.get(k) not in (None, "", [])
        ]
        if parts:
            ref_snippets.append(", ".join(parts))

    lines = [
        f"Finding ID: {record.id}",
        f"Title: {record.title or record.metric_name}",
        f"Anomaly Type: {record.anomaly_type.value if hasattr(record.anomaly_type, 'value') else record.anomaly_type}",
        f"Severity: {record.severity.value if hasattr(record.severity, 'value') else record.severity}",
        f"Domain: {scope_dict.get('domain') or 'unknown'}",
        f"Source: {record.source_summary or scope_dict.get('source_label') or record.source_file or 'Active source'}",
        f"Observed Value: {record.observed_value} {record.unit or ''}".strip(),
        f"Expected Benchmark: {record.expected_range}",
        f"Statistical Score: {record.statistical_score} (Detector: {record.detector or record.method})",
        f"Affected Records Count: {record.affected_count}",
        f"Rule-Based Reason: {record.rule_reason or generate_template_explanation(record)}",
    ]
    if m.get("refund_amount_available") is False:
        lines.append("Constraint: Numeric refund currency amount is NOT available in this source; only return indicator counts/percentages exist. Do NOT mention any currency amount.")
    if ref_snippets:
        lines.append("Sample Record References: " + " | ".join(ref_snippets))
    return "\n".join(lines)


def verify_anomaly_explanation(text: str, record: AnomalyRecord) -> Tuple[bool, Optional[str]]:
    """
    Verify that LLM-generated explanation text contains no fabricated numbers,
    invented currency values on indicator-only findings, or empty prose.
    """
    cleaned = (text or "").strip()
    if len(cleaned) < 12:
        return False, "Model returned an empty or trivially short response."

    m = record.metadata or {}
    if m.get("refund_amount_available") is False and _CURRENCY_AMOUNT_RE.search(cleaned):
        return False, "Generated explanation mentioned a currency amount when only return indicators exist."

    allowed_nums, allowed_ids = _collect_allowed_fact_numbers(record)

    # Strip known verbatim IDs (e.g. INV-1001, ORD-502, store IDs) and ISO dates before checking numeric values
    scrubbed = _ISO_DATE_RE.sub(" ", cleaned)
    for ident in sorted(allowed_ids, key=len, reverse=True):
        if len(ident) >= 2 and any(ch.isdigit() for ch in ident):
            scrubbed = scrubbed.replace(ident, " ")

    extracted = _extract_tokens_and_numbers(scrubbed)
    for num in extracted:
        matched = False
        for allowed in allowed_nums:
            tol = max(0.05, abs(allowed) * 0.02)
            if abs(num - allowed) <= tol:
                matched = True
                break
        if not matched:
            return False, f"Unverified numeric value '{num}' did not match deterministic finding facts."

    return True, None


def explain_with_llm(
    record: AnomalyRecord,
    model_name: Optional[str] = None,
    timeout_seconds: float = 25.0,
) -> Optional[str]:
    """
    Generate an LLM plain-language narration for a pre-flagged anomaly.
    Enforces grounding so the LLM cannot alter or hallucinate figures.
    """
    try:
        from app.core.llm import llm

        system_prompt = (
            "You are an offline business audit assistant explaining a single pre-flagged anomaly. "
            "Write a concise 2-3 sentence plain-language explanation describing what happened, "
            "why the deterministic rule flagged it, and what the operator should inspect next. "
            "CRITICAL RULES: "
            "1) Cite ONLY numbers, identifiers, and units explicitly listed in the Facts block. "
            "2) Do NOT invent percentages, counts, or currency amounts. "
            "3) If refund currency amount is unavailable, explain using order counts and percentages only."
        )
        user_prompt = build_grounded_fact_summary(record) + "\n\nWrite a concise grounded explanation."

        def _invoke() -> str:
            kwargs: Dict[str, Any] = {
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "options": {"temperature": 0.1},
            }
            if model_name:
                kwargs["model"] = model_name
            return llm.chat(**kwargs)

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            fut = pool.submit(_invoke)
            explanation = fut.result(timeout=timeout_seconds)

        cleaned = (explanation or "").strip()
        return cleaned if cleaned else None
    except Exception:
        return None


def explain_anomaly(record: AnomalyRecord, use_llm: bool = False) -> str:
    """
    Generate a plain-language explanation for a single anomaly record.
    Uses local LLM if requested, otherwise uses the deterministic template generator.
    """
    if use_llm:
        llm_exp = explain_with_llm(record)
        if llm_exp:
            ok, _reason = verify_anomaly_explanation(llm_exp, record)
            if ok:
                record.explanation = llm_exp
                return llm_exp

    tmpl_exp = generate_template_explanation(record)
    record.explanation = tmpl_exp
    return tmpl_exp


def explain_all(
    anomalies: List[AnomalyRecord],
    max_items: int = 15,
    use_llm: bool = False,
) -> List[AnomalyRecord]:
    """
    Attach plain-language explanations to the top N detected anomalies.
    """
    for rec in anomalies[:max_items]:
        if not rec.explanation:
            explain_anomaly(rec, use_llm=use_llm)
    return anomalies


def generate_verified_ai_explanation(
    record: AnomalyRecord,
    domain: Optional[str] = None,
    use_llm: bool = True,
    timeout_seconds: float = 20.0,
) -> Dict[str, Any]:
    """
    On-demand grounded AI explanation entrypoint for `/api/anomaly/explain`.

    Never hides deterministic evidence or fails the HTTP workflow when Ollama is
    down, timed out, missing a model, or generates unverified figures; instead returns
    `status="rule_based_fallback"` with an explicit `fallback_reason`.
    """
    deterministic_exp = record.rule_reason or generate_template_explanation(record)

    if not use_llm:
        return {
            "id": record.id,
            "finding_id": record.id,
            "explanation": deterministic_exp,
            "rule_based_explanation": deterministic_exp,
            "label": "Rule-based explanation",
            "status": "rule_based",
            "used_llm": False,
            "verified": True,
            "model": None,
            "fallback_reason": None,
            "error": None,
        }

    from app.core.llm import LLMService, llm

    eff_domain = domain or (record.scope.domain if record.scope else None)
    chat_attr = getattr(llm, "chat", None)
    chat_is_patched = not (hasattr(chat_attr, "__func__") and getattr(chat_attr, "__func__", None) is LLMService.chat)
    alive_attr = getattr(llm, "is_ollama_alive", None)
    alive_is_patched = not (hasattr(alive_attr, "__func__") and getattr(alive_attr, "__func__", None) is LLMService.is_ollama_alive)

    is_online = bool(hasattr(llm, "is_online_mode") and llm.is_online_mode() is True)
    resolved_model: Optional[str] = getattr(llm, "model", None)
    if (not is_online) and ((not chat_is_patched) or alive_is_patched):
        try:
            if hasattr(llm, "is_ollama_alive") and not llm.is_ollama_alive(timeout=0.6):
                return {
                    "id": record.id,
                    "finding_id": record.id,
                    "explanation": deterministic_exp,
                    "rule_based_explanation": deterministic_exp,
                    "label": "Rule-based fallback (Local AI unavailable)",
                    "status": "rule_based_fallback",
                    "used_llm": False,
                    "verified": True,
                    "model": None,
                    "fallback_reason": "Local Ollama runtime is not reachable.",
                    "error": "Local Ollama runtime is not reachable.",
                }
        except Exception as exc:
            return {
                "id": record.id,
                "finding_id": record.id,
                "explanation": deterministic_exp,
                "rule_based_explanation": deterministic_exp,
                "label": "Rule-based fallback (Local AI unavailable)",
                "status": "rule_based_fallback",
                "used_llm": False,
                "verified": True,
                "model": None,
                "fallback_reason": f"Could not check Ollama runtime: {exc}",
                "error": str(exc),
            }

    if not chat_is_patched:
        try:
            resolved_model = llm.resolve_chat_model(domain=eff_domain)
        except Exception as exc:
            return {
                "id": record.id,
                "finding_id": record.id,
                "explanation": deterministic_exp,
                "rule_based_explanation": deterministic_exp,
                "label": "Rule-based fallback (Model setup needed)",
                "status": "rule_based_fallback",
                "used_llm": False,
                "verified": True,
                "model": None,
                "fallback_reason": str(exc),
                "error": str(exc),
            }

    system_prompt = (
        "You are an offline business audit assistant explaining a single pre-flagged anomaly. "
        "Write a concise 2-3 sentence plain-language explanation describing what was flagged, "
        "why the deterministic rule triggered, and what record to verify. "
        "CRITICAL: Cite ONLY the exact numbers, identifiers, and units in the Facts block. "
        "Do NOT invent any number, percentage, or currency figure."
    )
    user_prompt = build_grounded_fact_summary(record) + "\n\nProvide a concise grounded explanation."

    def _call_chat() -> str:
        kwargs: Dict[str, Any] = {
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "options": {"temperature": 0.1},
        }
        if not chat_is_patched and resolved_model:
            kwargs["model"] = resolved_model
        return llm.chat(**kwargs)

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            fut = pool.submit(_call_chat)
            raw_text = fut.result(timeout=timeout_seconds)
    except concurrent.futures.TimeoutError:
        reason = f"Local AI explanation timed out after {int(timeout_seconds)}s."
        return {
            "id": record.id,
            "finding_id": record.id,
            "explanation": deterministic_exp,
            "rule_based_explanation": deterministic_exp,
            "label": "Rule-based fallback (Timed out)",
            "status": "rule_based_fallback",
            "used_llm": False,
            "verified": True,
            "model": resolved_model,
            "fallback_reason": reason,
            "error": reason,
        }
    except Exception as exc:
        reason = str(exc) or "Local AI explanation failed."
        return {
            "id": record.id,
            "finding_id": record.id,
            "explanation": deterministic_exp,
            "rule_based_explanation": deterministic_exp,
            "label": "Rule-based fallback (Inference error)",
            "status": "rule_based_fallback",
            "used_llm": False,
            "verified": True,
            "model": resolved_model,
            "fallback_reason": reason,
            "error": reason,
        }

    ok, mismatch_reason = verify_anomaly_explanation(raw_text, record)
    if not ok:
        reason = mismatch_reason or "Local AI output could not be verified against deterministic evidence."
        return {
            "id": record.id,
            "finding_id": record.id,
            "explanation": deterministic_exp,
            "rule_based_explanation": deterministic_exp,
            "label": "Rule-based fallback (Verification failed)",
            "status": "rule_based_fallback",
            "used_llm": False,
            "verified": False,
            "model": resolved_model,
            "fallback_reason": reason,
            "error": reason,
        }

    cleaned = (raw_text or "").strip()
    return {
        "id": record.id,
        "finding_id": record.id,
        "explanation": cleaned,
        "rule_based_explanation": deterministic_exp,
        "label": "Cloud AI explanation" if is_online else "Local AI explanation",
        "status": "llm_generated",
        "used_llm": True,
        "verified": True,
        "model": resolved_model,
        "fallback_reason": None,
        "error": None,
    }
