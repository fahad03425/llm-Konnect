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
    re.compile(r"\b\d{1,2}\s*[-–/]\s*\d{1,2}(?:\s*[-–/]\s*\d{1,2})?\s*(?:h|hr|hrs|hours?|d|days?|weeks?|months?)\b", re.IGNORECASE),
    re.compile(r"\b(?:7|14|24|28|30|48|60|90)[-\s]?(?:day|days|d|hour|hours|hr|hrs|month|months)\b", re.IGNORECASE),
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
        cleaned = pat.sub(" ", cleaned)
    return cleaned


def extract_numeric_tokens(text: str) -> List[Tuple[str, float, Optional[str]]]:
    """
    Extract quantitative claims from grounded prose as (matched_text, value, unit_hint).
    Ignores dates, times, SKU/dosage tokens, calendar years, and standard window labels.
    """
    if not text:
        return []

    masked = _strip_non_claims(text)
    tokens: List[Tuple[str, float, Optional[str]]] = []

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
            # Check if preceded by structural phrasing in original slice
            start = max(0, m.start() - 16)
            prefix = masked[start:m.start()].lower()
            if re.search(r"(?:top|bottom|first|next|step|tier|phase|priority|bucket|item|pillar|point)\s*$", prefix):
                continue

        tokens.append((raw_match, val, unit_hint))
    return tokens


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
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Verify every numeric token in `text` against `catalog`, prioritizing `cited_fact_ids`.
    Returns (verified_claims, failed_claims).
    """
    tokens = extract_numeric_tokens(text)
    verified: List[Dict[str, Any]] = []
    failed: List[Dict[str, Any]] = []

    cited_entries = [(fid, catalog[fid]) for fid in cited_fact_ids if fid in catalog]
    all_entries = list(catalog.items())

    for matched_text, val, unit_hint in tokens:
        is_abbrev = bool(re.search(r"[KkMmBb]$", matched_text.strip()))
        matched_key: Optional[str] = None
        expected_val: Optional[float] = None

        # 1. Prefer explicitly cited facts first
        for fid, (fval, funit, _) in cited_entries:
            if number_matches_fact(val, unit_hint, fval, funit, is_abbreviated=is_abbrev):
                matched_key = fid
                expected_val = fval
                break

        # 2. Fall back to full deterministic catalog (only if cited_fact_ids were supplied or catalog matches exact figure)
        if matched_key is None:
            for fid, (fval, funit, _) in all_entries:
                if number_matches_fact(val, unit_hint, fval, funit, is_abbreviated=is_abbrev):
                    matched_key = fid
                    expected_val = fval
                    break

        if matched_key is not None:
            verified.append({
                "matched_text": matched_text,
                "extracted_value": val,
                "matched_kpi_key": matched_key,
                "expected_value": expected_val,
            })
        else:
            # Find nearest candidate from cited facts for diagnostic feedback
            nearest_key = None
            nearest_val = None
            best_diff = float("inf")
            for fid, (fval, funit, _) in cited_entries:
                diff = abs(abs(val) - abs(fval))
                if diff < best_diff:
                    best_diff = diff
                    nearest_key = fid
                    nearest_val = fval
            failed.append({
                "matched_text": matched_text,
                "extracted_value": val,
                "matched_kpi_key": nearest_key,
                "expected_value": nearest_val,
                "reason": (
                    f"Numeric claim '{matched_text}' ({val}) does not match any verified ground-truth figure"
                    + (f" (closest cited fact '{nearest_key}' = {nearest_val})" if nearest_key else "")
                ),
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
