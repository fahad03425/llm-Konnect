"""Normalization helpers for DRAP batch numbers, medicine names, and HTML text."""
import html
import re
from typing import List


_DOSAGE_STOPWORDS = {
    "tablet", "tablets", "tab", "tabs", "capsule", "capsules", "cap", "caps",
    "syrup", "syp", "suspension", "susp", "injection", "inj", "injecition",
    "drops", "cream", "ointment", "gel", "soft", "gels", "vaccine", "dragees",
}


def strip_html(raw_html: str) -> str:
    """Convert WordPress/HTML content to clean, readable plain text."""
    if not raw_html:
        return ""
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw_html, flags=re.I | re.S)
    text = re.sub(r"<br\s*/?>|</p>|</tr>|</li>|</h[1-6]>", "\n", text, flags=re.I)
    text = re.sub(r"<td[^>]*>|<th[^>]*>", " | ", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    lines = [re.sub(r"\s+", " ", line).strip(" |\t") for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def normalize_batch(batch_str: str) -> str:
    """Normalize batch/lot identifiers for deterministic matching."""
    if not batch_str:
        return ""
    return re.sub(r"[^A-Z0-9]", "", str(batch_str).upper())


def normalize_drug_name(name: str) -> str:
    """Normalize medicine brand/salt strings for deterministic + fuzzy lookup."""
    if not name:
        return ""
    cleaned = re.sub(r"[^a-z0-9\s]", " ", str(name).casefold())
    tokens = [t for t in cleaned.split() if t and t not in _DOSAGE_STOPWORDS]
    return " ".join(tokens).strip()


def extract_batches_from_text(text: str) -> List[str]:
    """Extract batch/lot numbers from DRAP recall titles and notice bodies."""
    if not text:
        return []
    patterns = [
        r"(?:batch|lot)\s*(?:no\.?|number|#|nos\.?)?\s*[:#-]?\s*([A-Z0-9][A-Z0-9\-/]{2,24})",
        r"\bbatch\s+([A-Z0-9][A-Z0-9\-/]{3,24})\b",
    ]
    found: List[str] = []
    seen = set()
    for pat in patterns:
        for match in re.finditer(pat, text, flags=re.I):
            candidate = match.group(1).strip(" .,:;)")
            norm = normalize_batch(candidate)
            if len(norm) >= 3 and any(ch.isdigit() for ch in norm) and norm not in seen:
                seen.add(norm)
                found.append(candidate.upper())
    return found


def extract_recall_class(text: str) -> str:
    """Extract DRAP recall class (Class I, Class II, Class III) if present."""
    m = re.search(r"\bclass\s*(I{1,3}|[1-3])\b", text or "", flags=re.I)
    if not m:
        return "Alert"
    val = m.group(1).upper().replace("1", "I").replace("2", "II").replace("3", "III")
    return f"Class {val}"
