"""
Grounded narrative parsing, fact cataloging, and verification primitives.
Ensures report narratives strictly reference deterministically computed figures.
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple, Union


class GroundedNarrative(str):
    """
    A string wrapper carrying metadata about structured fact IDs and commentary.
    """
    fact_ids: List[str]
    commentary: List[str]
    claims_meta: List[Dict[str, Any]]
    error: Optional[str]
    prose_mode: bool

    def __new__(
        cls,
        content: str,
        fact_ids: Optional[List[str]] = None,
        commentary: Optional[List[str]] = None,
        error: Optional[str] = None,
        claims_meta: Optional[List[Dict[str, Any]]] = None,
        prose_mode: bool = False,
    ):
        inst = super().__new__(cls, content)
        inst.fact_ids = fact_ids or []
        inst.commentary = commentary or []
        inst.claims_meta = claims_meta or []
        inst.error = error
        inst.prose_mode = prose_mode
        return inst


def fact_catalog(ground_truth: Any) -> Dict[str, Tuple[float, str, str]]:
    """
    Extract a normalized lookup table mapping fact_id -> (value, unit, display_name).
    """
    catalog: Dict[str, Tuple[float, str, str]] = {}

    if hasattr(ground_truth, "get_all_verifiable_numbers"):
        for entry in ground_truth.get_all_verifiable_numbers():
            key = entry[0]
            val = float(entry[1])
            unit = entry[2] if len(entry) > 2 else ""
            catalog[key] = (val, unit, key)

    kpis = getattr(ground_truth, "kpis", ground_truth if isinstance(ground_truth, dict) else {})
    default_currency = getattr(ground_truth, "get_currency", lambda: "PKR")() if hasattr(ground_truth, "get_currency") else "PKR"
    if isinstance(kpis, dict):
        for k, res in kpis.items():
            val = getattr(res, "value", None) if not isinstance(res, dict) else res.get("value")
            unit = getattr(res, "unit", "") if not isinstance(res, dict) else res.get("unit", "")
            name = getattr(res, "name", k) if not isinstance(res, dict) else res.get("name", k)
            if val is not None:
                try:
                    catalog[k] = (float(val), unit or default_currency, name)
                except (ValueError, TypeError):
                    pass

    # Include verified online SQL drill-down facts if present on ReportData
    drilldown_facts = getattr(ground_truth, "drilldown_facts", None)
    if isinstance(drilldown_facts, dict):
        for fid, entry in drilldown_facts.items():
            if isinstance(entry, (tuple, list)) and len(entry) >= 2:
                try:
                    val = float(entry[0])
                    unit = str(entry[1] or "")
                    label = str(entry[2]) if len(entry) >= 3 else str(fid)
                    catalog[str(fid)] = (val, unit, label)
                except (ValueError, TypeError):
                    pass

    return catalog


def render(fact_ids: List[str], commentary: List[str], catalog: Dict[str, Tuple[float, str, str]]) -> str:
    """
    Render deterministic prose from verified fact IDs and optional commentary.
    """
    sections: List[str] = []

    fact_lines: List[str] = []
    for fid in fact_ids:
        if fid not in catalog:
            raise KeyError(f"Fact '{fid}' not found in ground truth catalog")
        val, unit, name = catalog[fid]
        if unit in ("PKR", "USD", "EUR", "GBP"):
            fact_lines.append(f"{name}: {unit} {val:,.2f}")
        elif unit in ("AED", "SAR", "CAD", "AUD"):
            fact_lines.append(f"{name}: {unit} {val:,.2f}")
        elif unit == "percent":
            fact_lines.append(f"{name}: {val:.2f}%")
        else:
            fact_lines.append(f"{name}: {val:,.4g} {unit}".strip())

    if fact_lines:
        sections.append(". ".join(fact_lines) + ".")

    if commentary:
        valid_comments = [c.strip() for c in commentary if c and c.strip()]
        # The model may add qualitative interpretation, but every quantitative
        # statement must be emitted from a catalog fact ID. Otherwise a number
        # in commentary could bypass verification while the referenced fact is
        # valid, making the report appear verified despite a fabricated claim.
        if any(has_quantity(comment) for comment in valid_comments):
            raise ValueError("Narrative commentary must not contain numeric claims; cite a fact ID instead")
        if valid_comments:
            sections.append(" ".join(valid_comments))

    return "\n\n".join(sections).strip()


def has_quantity(text: str) -> bool:
    """Check if free-form text contains any numeric quantities or currency amounts."""
    if not text:
        return False
    # Catch spelled-out quantities too, so commentary cannot bypass the fact
    # catalog with a phrase such as "five percent growth".
    number_words = (
        "zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
        "thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|"
        "thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|"
        "million|billion|first|second|third|fourth|fifth|sixth|seventh|"
        "eighth|ninth|tenth|half|quarter"
    )
    return bool(re.search(r"\d|\b(?:" + number_words + r")\b", text, re.IGNORECASE))


# ---------------------------------------------------------------------------
# Structured Prose Claim Extraction & Grounding Verification
# ---------------------------------------------------------------------------

_CURRENCIES_RE = r"(?:PKR|Rs\.?|USD|EUR|GBP|AED|SAR|CAD|AUD|\$|€|£)"

# Patterns to mask before extracting quantitative claims (dates, times, IDs, horizons, buckets)
_NON_CLAIM_PATTERNS = (
    # ISO dates like 2026-03-10 or 2026/03/10
    re.compile(r"\b\d{4}[-/]\d{2}[-/]\d{2}\b"),
    # Year-month like 2026-03
    re.compile(r"\b\d{4}-\d{2}\b"),
    # Times like 14:00, 1:30 PM, 1-5 PM
    re.compile(r"\b\d{1,2}:\d{2}(?:\s*[AP]M)?\b", re.IGNORECASE),
    re.compile(r"\b\d{1,2}\s*(?:[-–]\s*\d{1,2})?\s*[AP]M\b", re.IGNORECASE),
    # Priority codes P1 / P2 / P3, Q1..Q4
    re.compile(r"\b[PQ][1-4]\b"),
    # Horizon / bucket descriptors (24-48h, 7-day, 30-day, 60-day, 90-day, 30/60/90-day, 30d, 60d, 90d, 0-30d, 31-60d, 61-90d)
    re.compile(r"\b\d{1,2}\s*[-–/]\s*\d{1,2}(?:\s*[-–/]\s*\d{1,2})?[-\s]*(?:h|hr|hrs|hours?|d|days?|weeks?|months?)\b", re.IGNORECASE),
    re.compile(r"\b(?:7|14|24|28|30|48|60|90)[-\s]?(?:day|days|d|hour|hours|hr|hrs|month|months)\b", re.IGNORECASE),
    # GraphQL / URI identifiers (e.g. gid://shopify/Product/301)
    re.compile(r"\bgid://[^\s,;)]+", re.IGNORECASE),
    # Review rating tier descriptors ("1-star", "2-star", "5-star")
    re.compile(r"\b[1-5]-star\b", re.IGNORECASE),
    # SKU / Batch / Invoice / Product codes containing digits attached to letters or hyphens (e.g. SKU-101, INV-1001, B101, 500mg, 625mg, F-8)
    re.compile(r"\b[A-Za-z]{1,6}[-_#]\d+[A-Za-z0-9-]*\b"),
    re.compile(r"\b\d+(?:\.\d+)?\s*(?:mg|ml|mcg|gm|g|iu|tab|tabs|cap|caps|pack|packs)\b", re.IGNORECASE),
    re.compile(r"\b[A-Za-z]+\d+[A-Za-z0-9]*\b"),
    # Standalone calendar years (2015..2035)
    re.compile(r"\b20[1-3]\d\b"),
    # Star rating denominator "/ 5" or "/5.0"
    re.compile(r"/\s*5(?:\.0)?\b"),
)

_NUMERIC_CLAIM_RE = re.compile(
    r"(?:(?P<curr>" + _CURRENCIES_RE + r")\s*)?"
    r"(?P<sign>[+-])?"
    r"(?P<num>\d{1,3}(?:,\d{3})+|\d+)(?:\.(?P<dec>\d+))?"
    r"(?P<mult>[KkMmBb](?=\b|\s|[^A-Za-z]))?"
    r"(?P<pct>%)?"
)

_CURR_SYMBOL_MAP = {
    "$": "USD",
    "€": "EUR",
    "£": "GBP",
    "RS": "PKR",
    "RS.": "PKR",
}


def _strip_non_claims(text: str) -> str:
    cleaned = text
    for pat in _NON_CLAIM_PATTERNS:
        cleaned = pat.sub(lambda m: " " * len(m.group(0)), cleaned)
    return cleaned


_INLINE_FACT_TAG_RE = re.compile(r"\[fact:([A-Za-z0-9_.:/\-\s]+?)\]", re.IGNORECASE)


def strip_fact_tags(text: str) -> str:
    """Remove inline `[fact:<id>]` grounding tags before final HTML/PDF display."""
    if not text:
        return text
    cleaned = re.sub(r"[ \t]*\[fact:[A-Za-z0-9_.:/\-\s]+?\]", "", text, flags=re.IGNORECASE)
    cleaned = re.sub(r"[ \t]+([.,;:!?])", r"\1", cleaned)
    return re.sub(r"[ \t]{2,}", " ", cleaned).strip()


# Semantic metric-family rules so a numeric claim attributed to one metric
# (e.g. "Total revenue was USD 120.00") cannot be falsely verified against an
# unrelated metric (e.g. total_expenses = 120.00).
_METRIC_FAMILY_CUES: Tuple[Tuple[str, re.Pattern], ...] = (
    ("margin", re.compile(r"\b(?:gross\s+margin|net\s+margin|profit\s+margin|margin\s*(?:%|pct|rate)?)\b", re.IGNORECASE)),
    ("gross_profit", re.compile(r"\b(?:gross\s+profit|net\s+profit|profitability|profit\s+(?:of|was|is|reached|margin)?|operating\s+profit)\b", re.IGNORECASE)),
    ("refunds", re.compile(r"\b(?:refunds?|refunded|refund\s+rate|returns?|returned|return\s+rate|chargebacks?|return\s+loss(?:es)?)\b", re.IGNORECASE)),
    ("discounts", re.compile(r"\b(?:promotional\s+discounts?|promo(?:tion)?\s+discounts?|discounts?|discounted|discount\s+rate|markdowns?)\b", re.IGNORECASE)),
    ("expenses", re.compile(r"\b(?:total\s+expenses?|expenses?|operating\s+expenses?|expenditures?|overheads?|cogs|cost\s+of\s+goods|purchase\s+cost|procurement\s+(?:cost|spend|bill))\b", re.IGNORECASE)),
    ("payables", re.compile(r"\b(?:payables?|supplier\s+payables?|amount\s+owed|owed\s+to|dues?\s+to\s+suppliers?)\b", re.IGNORECASE)),
    ("receivables", re.compile(r"\b(?:receivables?|outstanding\s+balance|debtors?|khata|credit\s+balance|unpaid\s+customer)\b", re.IGNORECASE)),
    ("expiry_inventory", re.compile(r"\b(?:expiring|near[\s-]expiry|expired\s+stock|dead\s+stock|at[\s-]risk\s+stock|inventory\s+value|stock\s+value|stockout|days\s+of\s+supply|reorder)\b", re.IGNORECASE)),
    ("avg_ticket", re.compile(r"\b(?:average\s+(?:order|bill|transaction|ticket)\s*(?:value)?|avg\.?\s*(?:order|bill|ticket)|aov|atv)\b", re.IGNORECASE)),
    ("revenue", re.compile(r"\b(?:total\s+revenue|gross\s+revenue|net\s+revenue|revenue|gmv|gross\s+merchandise\s+value|net\s+sales|gross\s+sales|total\s+sales|sales\s+value|turnover)\b", re.IGNORECASE)),
    ("orders_transactions", re.compile(r"\b(?:orders?|transactions?|invoices?|bills?|receipts?|checkouts?)\b", re.IGNORECASE)),
    ("customers", re.compile(r"\b(?:customers?|buyers?|patients?|clients?|repeat\s+customers?|retention\s+rate)\b", re.IGNORECASE)),
    ("rating", re.compile(r"\b(?:rating|ratings|stars?|review\s+score|avg\s+rating)\b", re.IGNORECASE)),
    ("anomalies", re.compile(r"\b(?:anomal(?:y|ies)|flagged\s+exceptions?|exceptions?|audit\s+flags?|alerts?)\b", re.IGNORECASE)),
)

# Metric families that are mutually compatible (e.g., revenue <-> net_sales/gmv)
# vs conflicting (e.g., revenue vs expenses/refunds/gross_profit).
_COMPATIBLE_FAMILIES: Dict[str, set] = {
    "revenue": {"revenue"},
    "expenses": {"expenses"},
    "gross_profit": {"gross_profit"},
    "margin": {"margin"},
    "refunds": {"refunds"},
    "discounts": {"discounts"},
    "payables": {"payables"},
    "receivables": {"receivables"},
    "expiry_inventory": {"expiry_inventory"},
    "avg_ticket": {"avg_ticket"},
    "orders_transactions": {"orders_transactions"},
    "customers": {"customers"},
    "rating": {"rating"},
    "anomalies": {"anomalies"},
}

# Explicit period token pattern (YYYY-MM, YYYY-MM-DD, Q1..Q4 YYYY, or standalone 20xx)
_CLAUSE_YEAR_MONTH_RE = re.compile(r"\b(20[1-3]\d)-(0[1-9]|1[0-2])\b")
_CLAUSE_YEAR_RE = re.compile(r"\b(20[1-3]\d)\b")


def _classify_fact_family(fact_id: str, display_name: str = "", unit: str = "") -> Optional[str]:
    """Infer canonical metric family for a ground-truth catalog fact."""
    leaf = str(fact_id or "").rsplit(":", 1)[-1].strip().lower()
    if leaf in ("revenue", "sales_amount", "amount", "sales", "gmv", "net_sales", "gross_sales", "share_pct"):
        return "revenue"
    if leaf in ("margin_pct", "gross_margin_pct", "margin"):
        return "margin"
    if leaf in ("refund_amount", "refund_rate_pct", "return_rate_pct"):
        return "refunds"
    probe = f"{fact_id} {display_name}".lower()
    # Order matters: check more specific metrics before generic 'revenue'/'sales'
    if any(k in probe for k in ("margin", "margin_pct")):
        return "margin"
    if any(k in probe for k in ("gross_profit", "net_profit", "ecom_gross_profit", "profit")):
        return "gross_profit"
    if any(k in probe for k in ("refund", "return_rate", "returned")):
        return "refunds"
    if any(k in probe for k in ("discount",)):
        return "discounts"
    if any(k in probe for k in ("expense", "cogs", "cost_of_goods", "total_cost", "overhead")):
        return "expenses"
    if any(k in probe for k in ("payable", "supplier_payable")):
        return "payables"
    if any(k in probe for k in ("debtor", "receivable", "outstanding_balance", "executive_balance", "credit_balance")):
        return "receivables"
    if any(k in probe for k in ("expir", "dead_stock", "reorder", "stockout", "stock_value", "inventory")):
        return "expiry_inventory"
    if any(k in probe for k in ("avg_bill", "average_order", "average_transaction", "aov", "atv", "avg_ticket")):
        return "avg_ticket"
    if any(k in probe for k in ("rating", "review_score")):
        return "rating"
    if any(k in probe for k in ("anomal", "exception", "flag")):
        return "anomalies"
    if any(k in probe for k in ("customer", "repeat_customer", "retention")):
        return "customers"
    if any(k in probe for k in ("order", "invoice", "transaction", "bill", "hourly_traffic")):
        # Avoid classifying 'average_order_value' or 'order_revenue' as count
        if str(unit or "").upper() not in ("PKR", "USD", "EUR", "GBP", "AED", "SAR", "CAD", "AUD", "PERCENT"):
            return "orders_transactions"
    if any(k in probe for k in ("revenue", "gmv", "net_sales", "gross_sales", "sales", "turnover", "growth", "trend", "forecast", "bridge")):
        return "revenue"
    return None


def _extract_clause_metric_family(
    text: str,
    token_start: int,
    token_end: int,
    prev_token_end: int,
    next_token_start: int,
    unit_hint: Optional[str],
) -> Optional[str]:
    """
    Determine the metric family attributed to a numeric token by inspecting the
    immediate local segment bounded by sentence punctuation and adjacent numbers.
    """
    # Bound left & right to the current sentence/clause and neighboring numeric tokens
    seg_left_bound = max(0, prev_token_end, token_start - 72)
    seg_right_bound = min(len(text), next_token_start, token_end + 48)

    left_slice = text[seg_left_bound:token_start]
    right_slice = text[token_end:seg_right_bound]

    # Trim left_slice at the last sentence/clause break
    left_break = re.search(r"[.;!?\n](?=[^.;!?\n]*$)", left_slice)
    if left_break:
        left_slice = left_slice[left_break.end():]
    # Also trim at strong clause/operand boundaries (e.g. ", but ", " after ", " minus ", " versus ")
    # so "USD 365.00 in net sales after USD 35.00 in promotional discounts" does not carry "net sales"
    # across "after" onto USD 35.00.
    contrast_matches = list(re.finditer(r"(?:,?\s+\b(?:but|while|whereas|however|and|after|before|minus|plus|less|versus|vs\.?)\b\s+)", left_slice, re.IGNORECASE))
    if contrast_matches:
        tail = left_slice[contrast_matches[-1].end():]
        left_slice = tail

    # Trim right_slice at the first sentence/clause break
    right_break = re.search(r"[.;!?\n]", right_slice)
    if right_break:
        right_slice = right_slice[:right_break.start()]
    right_contrast = re.search(r"(?:,?\s+\b(?:but|while|whereas|however|after|minus|plus|versus|vs\.?)\b)", right_slice, re.IGNORECASE)
    if right_contrast:
        right_slice = right_slice[:right_contrast.start()]

    best_family: Optional[str] = None
    best_dist = 10_000

    # For percentage tokens, ignore denominator phrases like "% of store GMV" or "% of total sales"
    # so "42.9% of store GMV" is not misattributed to 'revenue' instead of 'refunds'.
    right_for_cues = right_slice
    if (unit_hint or "").upper() == "PERCENT":
        right_for_cues = re.sub(
            r"^\s*of\s+(?:the\s+|store\s+|total\s+|gross\s+|net\s+)?(?:gmv|revenue|sales|orders|inventory)\b",
            " ",
            right_slice,
            flags=re.IGNORECASE,
        )

    for family, pat in _METRIC_FAMILY_CUES:
        for m in pat.finditer(left_slice):
            dist = len(left_slice) - m.end()
            # Slightly prefer direct pre-subject cues (within 36 chars)
            if dist <= 56 and dist < best_dist:
                best_dist = dist
                best_family = family
        for m in pat.finditer(right_for_cues):
            dist = m.start()
            # Immediate post-modifiers ("USD 150.00 refund", "41.0% gross margin", "4 orders")
            # get a tiny tie-break preference when directly adjacent.
            weighted = dist - 1 if dist <= 12 else dist + 2
            if dist <= 36 and weighted < best_dist:
                best_dist = weighted
                best_family = family

    return best_family


def _extract_clause_periods(text: str, token_start: int, token_end: int) -> Tuple[set, set]:
    """Return explicit (year_months, years) mentioned in the same sentence as the token."""
    sent_start = max(0, text.rfind(".", 0, token_start) + 1, text.rfind("\n", 0, token_start) + 1)
    next_dot = text.find(".", token_end)
    next_nl = text.find("\n", token_end)
    ends = [p for p in (next_dot, next_nl) if p != -1]
    sent_end = min(ends) if ends else len(text)
    sentence = text[sent_start:sent_end]
    yms = {f"{m.group(1)}-{m.group(2)}" for m in _CLAUSE_YEAR_MONTH_RE.finditer(sentence)}
    years = {m.group(1) for m in _CLAUSE_YEAR_RE.finditer(sentence)}
    return yms, years


def _period_compatible(
    clause_yms: set,
    clause_years: set,
    fact_id: str,
    report_period: Optional[str],
) -> bool:
    """Reject claims explicitly attributing a number to a different year/month than the report & fact."""
    if not report_period or (not clause_yms and not clause_years):
        return True
    rp = str(report_period)
    rp_yms = {f"{m.group(1)}-{m.group(2)}" for m in _CLAUSE_YEAR_MONTH_RE.finditer(rp)}
    rp_years = {m.group(1) for m in _CLAUSE_YEAR_RE.finditer(rp)}
    if not rp_years:
        return True
    fid_str = str(fact_id or "")
    # If the clause specifies concrete year-months (e.g. 2024-01), at least one must match
    # either the report period OR the fact_id itself (e.g. forecast/trend series period).
    if clause_yms:
        for ym in clause_yms:
            if ym in rp_yms or ym in fid_str:
                continue
            # Also allow if ym falls within start..end YYYY-MM range
            if len(rp_yms) >= 2:
                lo, hi = min(rp_yms), max(rp_yms)
                if lo <= ym <= hi:
                    continue
            return False
    elif clause_years:
        for yr in clause_years:
            if yr in rp_years or yr in fid_str:
                continue
            if len(rp_years) >= 2 and min(rp_years) <= yr <= max(rp_years):
                continue
            return False
    return True


def _extract_numeric_tokens_with_spans(text: str) -> List[Tuple[str, float, Optional[str], int, int, Optional[str]]]:
    """
    Internal helper returning (matched_text, value, unit_hint, start, end, explicit_fact_id)
    with spans in the masked string so verify_grounded_prose can inspect local metric context.
    """
    if not text:
        return []

    masked = _strip_non_claims(text)
    tokens: List[Tuple[str, float, Optional[str], int, int, Optional[str]]] = []

    for m in _NUMERIC_CLAIM_RE.finditer(masked):
        raw_match = m.group(0).strip()
        num_str = m.group("num").replace(",", "")
        if m.group("dec"):
            num_str = f"{num_str}.{m.group('dec')}"
        try:
            val = float(num_str)
        except ValueError:
            continue

        mult = (m.group("mult") or "").upper()
        if mult == "K":
            val *= 1_000.0
        elif mult == "M":
            val *= 1_000_000.0
        elif mult == "B":
            val *= 1_000_000_000.0

        if m.group("sign") == "-":
            val = -val

        curr = (m.group("curr") or "").strip()
        is_pct = bool(m.group("pct"))
        unit_hint: Optional[str] = None
        if is_pct:
            unit_hint = "percent"
        elif curr:
            unit_hint = _CURR_SYMBOL_MAP.get(curr.upper(), curr.upper())

        # Skip bare tiny structural counts like "Top 3", "1." list indices, "2" when not currency/%
        if unit_hint is None and mult == "" and not m.group("dec") and 0 <= abs(val) <= 5:
            start = max(0, m.start() - 16)
            prefix = masked[start:m.start()].lower()
            if re.search(r"(?:top|bottom|first|next|step|tier|phase|priority|bucket|item|pillar|point)\s*$", prefix):
                continue

        # Check for an explicit inline [fact:<fact_id>] tag immediately following the number
        explicit_fid: Optional[str] = None
        after = text[m.end():m.end() + 96]
        tag_m = re.match(r"\s*\[fact:([A-Za-z0-9_.:/\-\s]+?)\]", after, re.IGNORECASE)
        if tag_m:
            explicit_fid = tag_m.group(1).strip()

        tokens.append((raw_match, val, unit_hint, m.start(), m.end(), explicit_fid))
    return tokens


def extract_numeric_tokens(text: str) -> List[Tuple[str, float, Optional[str]]]:
    """
    Extract quantitative claims from grounded prose as (matched_text, value, unit_hint).
    Ignores dates, times, SKU/dosage tokens, calendar years, and standard window labels.
    """
    return [(raw, val, unit) for raw, val, unit, _, _, _ in _extract_numeric_tokens_with_spans(text)]


def number_matches_fact(
    extracted: float,
    unit_hint: Optional[str],
    fact_val: float,
    fact_unit: str,
    *,
    is_abbreviated: bool = False,
) -> bool:
    """Check whether an extracted number matches a catalog ground-truth fact."""
    fu = (fact_unit or "").strip().upper()
    uh = (unit_hint or "").strip().upper()

    # Unit compatibility check when both sides declare a unit
    if uh and fu:
        if uh == "PERCENT" and fu != "PERCENT":
            return False
        if fu == "PERCENT" and uh != "PERCENT":
            return False
        currency_codes = {"PKR", "USD", "EUR", "GBP", "AED", "SAR", "CAD", "AUD"}
        if uh in currency_codes and fu in currency_codes and uh != fu:
            return False

    # Compare both signed and magnitude (e.g. "decreased by 12.4%" vs fact -12.4%)
    rel_tol = 0.015 if is_abbreviated else 0.008
    abs_tol = 0.15 if fu == "PERCENT" else 0.55

    for candidate in (extracted, abs(extracted)):
        target = fact_val if candidate == extracted else abs(fact_val)
        if abs(candidate - target) <= max(abs_tol, abs(target) * rel_tol):
            return True
    return False


def verify_grounded_prose(
    text: str,
    cited_fact_ids: List[str],
    catalog: Dict[str, Tuple[float, str, str]],
    *,
    report_period: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Verify every numeric token in `text` against `catalog`, enforcing metric-family,
    explicit inline `[fact:...]` binding, and period consistency in addition to
    numeric & unit tolerance.

    Returns (verified_claims, failed_claims).
    """
    masked = _strip_non_claims(text)
    tokens_with_spans = _extract_numeric_tokens_with_spans(text)
    verified: List[Dict[str, Any]] = []
    failed: List[Dict[str, Any]] = []

    cited_entries = [(fid, catalog[fid]) for fid in cited_fact_ids if fid in catalog]
    all_entries = list(catalog.items())

    # Pre-classify catalog entries once for O(1) semantic compatibility checks
    fact_families: Dict[str, Optional[str]] = {
        fid: _classify_fact_family(fid, fname, funit)
        for fid, (_, funit, fname) in all_entries
    }

    def _semantic_compatible(clause_family: Optional[str], fid: str) -> bool:
        if not clause_family:
            return True
        ff = fact_families.get(fid)
        if not ff:
            return True
        return ff in _COMPATIBLE_FAMILIES.get(clause_family, {clause_family})

    for idx, (matched_text, val, unit_hint, t_start, t_end, explicit_fid) in enumerate(tokens_with_spans):
        is_abbrev = bool(re.search(r"[KkMmBb]$", matched_text.strip()))
        prev_end = tokens_with_spans[idx - 1][4] if idx > 0 else 0
        next_start = tokens_with_spans[idx + 1][3] if (idx + 1) < len(tokens_with_spans) else len(masked)

        clause_family = _extract_clause_metric_family(
            masked, t_start, t_end, prev_end, next_start, unit_hint
        )
        # Extract raw period tokens from the ORIGINAL unmasked text around approximate span
        clause_yms, clause_years = _extract_clause_periods(text, min(t_start, len(text)), min(t_end, len(text)))

        # 0. Explicit inline `[fact:<fact_id>]` binding takes absolute precedence
        if explicit_fid:
            if explicit_fid not in catalog:
                failed.append({
                    "matched_text": matched_text,
                    "extracted_value": val,
                    "matched_kpi_key": explicit_fid,
                    "expected_value": None,
                    "reason": f"Inline fact binding '[fact:{explicit_fid}]' does not exist in ground-truth catalog.",
                })
                continue
            fval, funit, _ = catalog[explicit_fid]
            if not number_matches_fact(val, unit_hint, fval, funit, is_abbreviated=is_abbrev):
                failed.append({
                    "matched_text": matched_text,
                    "extracted_value": val,
                    "matched_kpi_key": explicit_fid,
                    "expected_value": fval,
                    "reason": f"Numeric claim '{matched_text}' ({val}) does not match bound fact '{explicit_fid}' ({fval}).",
                })
                continue
            if not _semantic_compatible(clause_family, explicit_fid):
                failed.append({
                    "matched_text": matched_text,
                    "extracted_value": val,
                    "matched_kpi_key": explicit_fid,
                    "expected_value": fval,
                    "reason": f"Metric mismatch: prose describes '{clause_family}' but binds fact '{explicit_fid}' ({fact_families.get(explicit_fid)}).",
                })
                continue
            if not _period_compatible(clause_yms, clause_years, explicit_fid, report_period):
                failed.append({
                    "matched_text": matched_text,
                    "extracted_value": val,
                    "matched_kpi_key": explicit_fid,
                    "expected_value": fval,
                    "reason": f"Period mismatch: claim '{matched_text}' references a period outside report scope '{report_period}'.",
                })
                continue
            verified.append({
                "matched_text": matched_text,
                "extracted_value": val,
                "matched_kpi_key": explicit_fid,
                "expected_value": fval,
            })
            continue

        matched_key: Optional[str] = None
        expected_val: Optional[float] = None
        rejected_wrong_metric: Optional[Tuple[str, float, Optional[str]]] = None
        rejected_wrong_period: Optional[Tuple[str, float]] = None

        def _try_match(entries: List[Tuple[str, Tuple[float, str, str]]]) -> None:
            nonlocal matched_key, expected_val, rejected_wrong_metric, rejected_wrong_period
            for fid, (fval, funit, _) in entries:
                if not number_matches_fact(val, unit_hint, fval, funit, is_abbreviated=is_abbrev):
                    continue
                if not _semantic_compatible(clause_family, fid):
                    if rejected_wrong_metric is None:
                        rejected_wrong_metric = (fid, fval, fact_families.get(fid))
                    continue
                if not _period_compatible(clause_yms, clause_years, fid, report_period):
                    if rejected_wrong_period is None:
                        rejected_wrong_period = (fid, fval)
                    continue
                matched_key = fid
                expected_val = fval
                return

        # 1. Prefer explicitly cited facts first (with semantic + period checks)
        _try_match(cited_entries)

        # 2. Fall back to semantically compatible catalog entries
        if matched_key is None:
            _try_match(all_entries)

        if matched_key is not None:
            verified.append({
                "matched_text": matched_text,
                "extracted_value": val,
                "matched_kpi_key": matched_key,
                "expected_value": expected_val,
            })
        else:
            # Find expected ground truth for the clause's actual metric family first,
            # then fall back to nearest cited fact for actionable retry diagnostics.
            nearest_key = None
            nearest_val = None
            if clause_family:
                for pool in (cited_entries, all_entries):
                    for fid, (fval, _, _) in pool:
                        if _semantic_compatible(clause_family, fid):
                            nearest_key = fid
                            nearest_val = fval
                            break
                    if nearest_key is not None:
                        break
            if nearest_key is None:
                best_diff = float("inf")
                for fid, (fval, _, _) in cited_entries:
                    diff = abs(abs(val) - abs(fval))
                    if diff < best_diff:
                        best_diff = diff
                        nearest_key = fid
                        nearest_val = fval

            if rejected_wrong_metric is not None:
                wrong_fid, _, wrong_fam = rejected_wrong_metric
                reason = (
                    f"Metric mismatch: claim '{matched_text}' ({val}) is attributed to '{clause_family}', "
                    f"but that value belongs to '{wrong_fid}' ({wrong_fam})"
                    + (f"; expected '{nearest_key}' = {nearest_val}" if nearest_key else "")
                )
            elif rejected_wrong_period is not None:
                p_fid, p_val = rejected_wrong_period
                reason = (
                    f"Period mismatch: claim '{matched_text}' ({val}) references a period outside "
                    f"report scope '{report_period}' (fact '{p_fid}' = {p_val})"
                )
            else:
                reason = (
                    f"Numeric claim '{matched_text}' ({val}) does not match any verified ground-truth figure"
                    + (f" (closest cited fact '{nearest_key}' = {nearest_val})" if nearest_key else "")
                )
            failed.append({
                "matched_text": matched_text,
                "extracted_value": val,
                "matched_kpi_key": nearest_key,
                "expected_value": nearest_val,
                "reason": reason,
            })

    return verified, failed


def parse_response(raw_text: str, ground_truth: Any) -> Union[GroundedNarrative, str]:
    """
    Parse an LLM response (JSON or structured block) into a GroundedNarrative.
    Supports both:
    - Legacy strict catalog mode: {"fact_ids": [...], "commentary": [...]}
    - Grounded prose mode: {"fact_ids": [...], "prose": "..."} (all numbers verified against catalog)
    """
    if not raw_text or not isinstance(raw_text, str):
        return GroundedNarrative("", [], [], error="Empty response")

    text = raw_text.strip()

    # Try extracting JSON object if fenced or surrounded by prose
    json_str = None
    if text.startswith("{") and text.endswith("}"):
        json_str = text
    else:
        fenced = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", text, re.IGNORECASE)
        if fenced:
            json_str = fenced.group(1)
        else:
            match = re.search(r"\{[\s\S]*\}", text)
            if match:
                json_str = match.group(0)

    if json_str:
        try:
            data = json.loads(json_str)
            if isinstance(data, dict) and ("fact_ids" in data or "claims" in data or "prose" in data):
                raw_facts = data.get("fact_ids", [])
                raw_claims = data.get("claims", [])
                fact_ids: List[str] = []
                claims_meta: List[Dict[str, Any]] = []
                for item in raw_facts:
                    if isinstance(item, str):
                        fact_ids.append(item)
                    elif isinstance(item, dict) and item.get("fact_id"):
                        fid = str(item["fact_id"])
                        fact_ids.append(fid)
                        claims_meta.append(item)
                for item in raw_claims:
                    if isinstance(item, dict) and item.get("fact_id"):
                        fid = str(item["fact_id"])
                        if fid not in fact_ids:
                            fact_ids.append(fid)
                        claims_meta.append(item)

                prose = data.get("prose") or data.get("narrative") or data.get("summary")
                if isinstance(prose, str) and prose.strip():
                    return GroundedNarrative(
                        prose.strip(),
                        fact_ids=fact_ids,
                        commentary=[],
                        claims_meta=claims_meta,
                        prose_mode=True,
                    )

                commentary = data.get("commentary", [])
                catalog = fact_catalog(ground_truth)
                rendered = render(fact_ids, commentary, catalog)
                return GroundedNarrative(rendered, fact_ids=fact_ids, commentary=commentary, claims_meta=claims_meta)
        except Exception as exc:
            return GroundedNarrative(text, [], [], error=str(exc))

    # Return plain string / narrative without grounding wrapper for ungrounded prose
    return text
