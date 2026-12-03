"""Plain-text preparation and segmentation for offline Read Aloud (TTS).

Strips markdown/formatting syntax and link destinations while preserving
figures, currency amounts, units, dates, SKU/batch identifiers, and caveats.
"""
from __future__ import annotations

import re
from typing import List

_URDU_SCRIPT_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((?:https?://|file://|mailto:|/)[^)]+\)")
_RAW_URL_RE = re.compile(r"(?:https?://|file://|www\.)\S+", re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"```[a-zA-Z0-9_-]*\n?(.*?)```", re.DOTALL)
_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{3,}[\s|:-]*$")
_WORD_RE = re.compile(r"[a-zA-Z]+")

# Unambiguously Roman Urdu tokens (rare/absent in standard English business prose)
_STRONG_ROMAN_URDU_WORDS = frozenset({
    "hai", "hain", "hoon", "hun", "aap", "mujhe", "mujh", "mera", "meri", "mere",
    "tumhein", "tumhe", "tumhara", "zyada", "ziyada", "sabse", "batao", "batayein",
    "batain", "bataye", "dawa", "dawai", "dawaiyan", "dawaiyaan", "bik", "bikne",
    "bikri", "farokht", "nahi", "nahin", "haan", "kya", "kaun", "kaunsi", "kaunsa",
    "kitni", "kitna", "kitne", "samajh", "raha", "rahi", "rahe", "thaa", "thi",
    "mein", "liye", "wala", "wali", "wale", "sakta", "sakti", "sakte", "hoga",
    "hogi", "honge", "pehle", "baad", "aaj", "kal", "mahine", "hafte", "hafta",
    "munafa", "nuqsan", "qeemat", "tadad", "shukriya", "salam", "assalam", "walaikum",
    "ji", "g", "bhai", "yahan", "wahan", "kyun", "kaise", "kaisa", "kaisi", "abhi",
    "pichle", "aglay", "agle", "dinon", "rupay", "rupee", "chahiye", "karna", "karein",
    "karo", "dekhein", "dikhao", "bataya", "hua", "hui", "hue", "gaya", "gayi",
})
# Secondary Roman Urdu particles (only counted alongside other Roman Urdu words)
_WEAK_ROMAN_URDU_WORDS = frozenset({
    "ka", "ki", "ke", "ko", "se", "par", "pe", "aur", "ya", "lekin", "magar",
    "jo", "wo", "woh", "ye", "yeh", "is", "us", "in", "un", "ek", "do", "teen",
    "sab", "kam", "kul", "kar", "ho", "na", "hi", "bhi", "tak", "tha", "the",
})


def is_roman_urdu_text(text: str) -> bool:
    """Return True when Latin-script text is predominantly Roman Urdu (not standard English)."""
    if not text:
        return False
    tokens = [w.lower() for w in _WORD_RE.findall(text)]
    if not tokens:
        return False
    strong_hits = sum(1 for t in tokens if t in _STRONG_ROMAN_URDU_WORDS)
    if strong_hits >= 2:
        return True
    if strong_hits == 1:
        weak_hits = sum(1 for t in tokens if t in _WEAK_ROMAN_URDU_WORDS)
        if weak_hits >= 1 or len(tokens) <= 4:
            return True
    return False


def detect_speech_language(text: str) -> str:
    """Return 'ur' for Arabic/Urdu script OR Roman Urdu text, otherwise 'en'."""
    if _URDU_SCRIPT_RE.search(text or ""):
        return "ur"
    if is_roman_urdu_text(text):
        return "ur"
    return "en"


def clean_text_for_speech(raw: str) -> str:
    """Convert rendered assistant markdown into natural speakable plain text."""
    if not raw:
        return ""

    text = raw.replace("\r\n", "\n").replace("\r", "\n")

    # Remove fenced code markers while preserving inner text
    text = _CODE_FENCE_RE.sub(lambda m: " " + m.group(1).strip() + " ", text)

    # Convert markdown links [Label](url) -> Label; drop raw URLs
    text = _MD_LINK_RE.sub(r"\1", text)
    text = _RAW_URL_RE.sub("", text)

    cleaned_lines: List[str] = []
    lines = text.split("\n")
    idx = 0
    while idx < len(lines):
        line = lines[idx].strip()
        if not line:
            idx += 1
            continue

        # Handle markdown tables cleanly: read row cells paired with headers
        if (
            idx + 1 < len(lines)
            and "|" in line
            and _TABLE_SEP_RE.match(lines[idx + 1].strip())
        ):
            headers = [c.strip() for c in line.strip("|").split("|")]
            idx += 2
            while idx < len(lines) and "|" in lines[idx]:
                row_cells = [c.strip() for c in lines[idx].strip().strip("|").split("|")]
                pairs = []
                for h_i, cell in enumerate(row_cells):
                    if not cell or cell in {"—", "-", "N/A", "None", "null"}:
                        continue
                    hdr = headers[h_i] if h_i < len(headers) else ""
                    if hdr:
                        pairs.append(f"{hdr}: {cell}")
                    else:
                        pairs.append(cell)
                if pairs:
                    cleaned_lines.append(", ".join(pairs) + ".")
                idx += 1
            continue

        # Strip heading markers, blockquote markers, and list bullets
        line = re.sub(r"^#{1,6}\s+", "", line)
        line = re.sub(r"^>\s*", "", line)
        line = re.sub(r"^[•\-*]\s+", "", line)

        # Strip inline markdown emphasis and code ticks without touching digits/units/identifiers
        line = re.sub(r"\*\*([^*]+)\*\*", r"\1", line)
        line = re.sub(r"__([^_]+)__", r"\1", line)
        line = re.sub(r"(?<!\w)\*([^*\n]+)\*(?!\w)", r"\1", line)
        line = re.sub(r"(?<!\w)_([^_\n]+)_(?!\w)", r"\1", line)
        line = re.sub(r"`([^`]+)`", r"\1", line)

        # Normalize visual separators into natural pauses
        line = line.replace(" · ", ", ").replace(" — ", ", ").replace(" | ", ", ")
        line = re.sub(r"\s+", " ", line).strip()
        if line:
            cleaned_lines.append(line)
        idx += 1

    joined = " ".join(cleaned_lines)
    joined = re.sub(r"\s+([.,!?;:])", r"\1", joined)
    joined = re.sub(r"\.{2,}", ".", joined)
    return re.sub(r"\s+", " ", joined).strip()


def segment_text_for_tts(
    text: str,
    *,
    first_chunk_max: int = 220,
    chunk_max: int = 480,
) -> List[str]:
    """Split speakable text into bounded chunks with a short first chunk for fast first audio."""
    cleaned = clean_text_for_speech(text)
    if not cleaned:
        return []
    if len(cleaned) <= first_chunk_max:
        return [cleaned]

    sentences = [s.strip() for s in re.split(r"(?<=[.!?۔؟])\s+", cleaned) if s.strip()]
    chunks: List[str] = []
    current = ""

    def _limit() -> int:
        return first_chunk_max if not chunks else chunk_max

    for sent in sentences:
        limit = _limit()
        if len(sent) > limit:
            if current:
                chunks.append(current)
                current = ""
            words = sent.split(" ")
            part = ""
            for w in words:
                part_limit = _limit()
                if part and len(part) + 1 + len(w) > part_limit:
                    chunks.append(part)
                    part = w
                else:
                    part = f"{part} {w}".strip() if part else w
            if part:
                current = part
            continue

        if current and len(current) + 1 + len(sent) > limit:
            chunks.append(current)
            current = sent
        else:
            current = f"{current} {sent}".strip() if current else sent

    if current:
        chunks.append(current)
    return chunks
