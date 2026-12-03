"""Offline general Urdu-script & Devanagari to Roman Urdu transliterator.

Uses local eSpeak NG's built-in Urdu (`-v ur`) and Hindi (`-v hi`) linguistic
phonemizers (`--ipa`, ~75 ms, ~8 MB RAM, 0 MB VRAM) to convert ANY Urdu/Hindi
word into natural, vowelized Pakistani Roman Urdu without loading an extra ML
model or maintaining a large hardcoded dictionary.

Works identically in both online and offline chat modes, preserves Latin text,
medicine names, SKUs, batch codes, ISO dates, and numerals verbatim, and falls
back cleanly to pure-Python phonetic rules if eSpeak NG is not installed.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Dict, List, Optional

from app.core.config import settings

_URDU_SCRIPT_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]")
_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_NON_ASCII_DIGIT_TABLE = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩०१२३४५६७८९",
    "012345678901234567890123456789",
)
_URDU_CHAR_NORM = str.maketrans({
    "ك": "ک",
    "ي": "ی",
    "ى": "ی",
    "ة": "ہ",
    "ۀ": "ہ",
    "أ": "ا",
    "إ": "ا",
    "ؤ": "و",
    "ئ": "ی",
})
_URDU_DIACRITICS_RE = re.compile(r"[\u064B-\u065F\u0670\u06D6-\u06ED\u200C\u200D]")

# Small set of English loanwords/brands that Whisper spells phonetically in Urdu/Devanagari
# script (e.g. اسٹاک -> stock instead of istaak) so pharmacy/retail analytics routing matches cleanly.
_ENGLISH_LOANWORDS: Dict[str, str] = {
    "اسٹاک": "stock",
    "سٹاک": "stock",
    "स्टॉक": "stock",
    "انوینٹری": "inventory",
    "ایکسپائر": "expire",
    "एक्सपायर": "expire",
    "ایکسپائری": "expiry",
    "एक्सपायरी": "expiry",
    "سیل": "sale",
    "सेल": "sale",
    "سیلز": "sales",
    "सेल्स": "sales",
    "بل": "bill",
    "बिल": "bill",
    "بلز": "bills",
    "انوائس": "invoice",
    "انوائسز": "invoices",
    "فارمیسی": "pharmacy",
    "رپورٹ": "report",
    "ڈیٹا": "data",
    "ریکارڈ": "record",
    "ریکارڈز": "records",
    "آرڈر": "order",
    "آرڈرز": "orders",
    "سپلائر": "supplier",
    "سپلائرز": "suppliers",
    "کسٹمر": "customer",
    "پروڈکٹ": "product",
    "پروڈکٹس": "products",
    "بیچ": "batch",
    "پیک": "pack",
    "پیکس": "packs",
    "یونٹ": "unit",
    "یونٹس": "units",
    "ڈسکاؤنٹ": "discount",
    "ریفنڈ": "refund",
    "ٹیکس": "tax",
    "ریٹ": "rate",
    "چیک": "check",
    "لسٹ": "list",
    "اسٹور": "store",
    "سٹور": "store",
    "برانچ": "branch",
    "بزنس": "business",
    "बिजनेस": "business",
    "بیزنس": "business",
    "کیٹیگری": "category",
    "کیٹگری": "category",
    "کیٹیگریز": "categories",
    "कैटेगरी": "category",
    "پرافٹ": "profit",
    "مارجن": "margin",
    "کسٹمرز": "customers",
    "سجیشن": "suggestion",
    "سجیشنز": "suggestions",
    "ایڈوائس": "advice",
    "آئیڈیا": "idea",
    "آئیڈیاز": "ideas",
    "گرو": "grow",
    "امپروو": "improve",
    "میڈیسن": "medicine",
    "میڈیسنز": "medicines",
    "سپیسیفک": "specific",
    "سپیسفک": "specific",
    "اسپیسیفک": "specific",
    "ٹاپ": "top",
    "بیسٹ": "best",
    "سیلنگ": "selling",
    "پرائس": "price",
    "کوانٹٹی": "quantity",
    "ٹوٹل": "total",
    "ایوریج": "average",
    "منتھلی": "monthly",
    "ویکلی": "weekly",
    "ڈیلی": "daily",
    "ریونیو": "revenue",
    "ڈیمانڈ": "demand",
    "سپلائی": "supply",
    "پیناڈول": "Panadol",
    "پینڈول": "Panadol",
    "بروفن": "Brufen",
    "ڈسپرین": "Disprin",
    "آگمنٹن": "Augmentin",
    "اوگمنٹن": "Augmentin",
    "فلیجل": "Flagyl",
    "کیلاموکس": "Calamox",
    "ریجکس": "Rigix",
    "پیراسیٹامول": "Paracetamol",
    "اموکسسلن": "Amoxicillin",
    "میٹفورمن": "Metformin",
    "انسولین": "Insulin",
}

_KUL_NEXT_WORDS = {
    "فروخت", "سیلز", "سیل", "بکری", "رقم", "منافع", "نفع", "نقصان", "خرچہ", "اخراجات",
    "تعداد", "مقدار", "اسٹاک", "سٹاک", "انوینٹری", "بل", "بلز", "انوائس", "انوائسز",
    "آمدنی", "کمائی", "خریداری", "آرڈر", "آرڈرز", "یونٹس", "دوائیاں", "پروڈکٹس", "قیمت",
    "sales", "sale", "revenue", "profit", "stock", "quantity", "amount", "bills", "invoices",
}

# Ordered IPA -> Pakistani Roman Urdu phoneme mapping (single-pass longest-match regex
# so replaced ASCII 'j' in 'jh'/'j' is NEVER re-matched by the IPA palatal 'j' -> 'y' rule!)
_IPA_PHONEME_RULES = (
    ("tʃʰ", "chh"), ("tɕʰ", "chh"), ("cʰ", "chh"), ("tʃ", "ch"), ("tɕ", "ch"),
    ("dʒʰ", "jh"), ("dʒʱ", "jh"), ("dʑʰ", "jh"), ("dʑʱ", "jh"), ("ɟʰ", "jh"), ("ɟʱ", "jh"),
    ("dʒ", "j"), ("dʑ", "j"),
    ("pʰ", "ph"), ("t̪ʰ", "th"), ("tʰ", "th"), ("ʈʰ", "th"),
    ("kʰ", "kh"), ("bʰ", "bh"), ("bʱ", "bh"), ("d̪ʰ", "dh"), ("d̪ʱ", "dh"),
    ("dʰ", "dh"), ("dʱ", "dh"), ("ɖʰ", "dh"), ("ɖʱ", "dh"),
    ("ɡʰ", "gh"), ("ɡʱ", "gh"), ("gʰ", "gh"), ("gʱ", "gh"),
    ("ɽʰ", "rh"), ("ɽʱ", "rh"), ("rʰ", "rh"), ("rʱ", "rh"),
    ("aː̃", "aan"), ("ɑː̃", "aan"), ("oː̃", "oon"), ("uː̃", "oon"), ("eː̃", "ein"), ("iː̃", "in"),
    ("ẽː", "ein"), ("ĩː", "in"), ("ãː", "aan"), ("õː", "oon"), ("ũː", "oon"),
    ("ẽ", "ein"), ("ɛ̃", "ain"), ("ĩ", "in"), ("ɪ̃", "in"), ("ã", "an"), ("ʌ̃", "an"),
    ("õ", "on"), ("ũ", "un"), ("ʊ̃", "un"),
    ("aɪ", "ai"), ("aʊ", "au"), ("əɪ", "ai"), ("əʊ", "au"), ("oɪ", "oi"),
    ("iː", "i"), ("uː", "oo"), ("eː", "e"), ("oː", "o"),
    ("ɛ", "ai"), ("ɔ", "au"), ("ʌ", "a"), ("ə", "a"), ("ɪ", "i"), ("ʊ", "u"), ("ɑ", "a"),
    ("t̪", "t"), ("d̪", "d"), ("ʈ", "t"), ("ɖ", "d"), ("ɽ", "r"), ("ɾ", "r"), ("ɹ", "r"),
    ("ʃ", "sh"), ("ʂ", "sh"), ("ʒ", "zh"), ("ŋ", "ng"), ("ɲ", "n"), ("ɳ", "n"),
    ("x", "kh"), ("ɣ", "gh"), ("q", "q"), ("ʋ", "w"), ("v", "w"), ("j", "y"), ("ɦ", "h"), ("ʱ", "h"),
    ("c", "ch"), ("ɟ", "j"), ("ɡ", "g"), ("ʔ", ""), ("ˈ", ""), ("ˌ", ""), ("̃", "n"),
)
_IPA_PHONEME_MAP = dict(_IPA_PHONEME_RULES)
_IPA_TOKEN_RE = re.compile(
    "|".join(re.escape(src) for src, _ in sorted(_IPA_PHONEME_RULES, key=lambda kv: len(kv[0]), reverse=True))
)


def _creation_flags() -> int:
    if os.name == "nt":
        return getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return 0


def _find_espeak_binary() -> Optional[Path]:
    if settings.speech_espeak_path:
        p = Path(settings.speech_espeak_path).expanduser().resolve()
        return p if p.is_file() else None
    speech_root = Path(settings.speech_dir).expanduser().resolve()
    candidates = [
        speech_root / "espeak-ng" / "espeak-ng.exe",
        speech_root / "espeak-ng" / "eSpeak NG" / "espeak-ng.exe",
        Path(r"C:\Program Files\eSpeak NG\espeak-ng.exe"),
        Path(r"C:\Program Files (x86)\eSpeak NG\espeak-ng.exe"),
    ]
    for cand in candidates:
        if cand.is_file():
            return cand.resolve()
    found = shutil.which("espeak-ng")
    return Path(found).resolve() if found else None


def _ipa_word_to_roman(ipa_word: str) -> str:
    s = re.sub(r"\([a-z]{2,3}\)", "", ipa_word).strip()
    if not s:
        return ""
    # Strip stress marks first so word-initial long-a detection works cleanly
    s = s.replace("ˈ", "").replace("ˌ", "")
    # Word-initial long 'aː' -> 'aa' (aaj, aa, aawaz); medial/final 'aː' -> 'a' (mera, dawa, bukhar)
    if s.startswith(("aː", "ɑː")):
        s = "AA_INIT" + s[2:]
    s = s.replace("aː", "a").replace("ɑː", "a")
    s = _IPA_TOKEN_RE.sub(lambda m: _IPA_PHONEME_MAP[m.group(0)], s)
    s = s.replace("AA_INIT", "aa").replace("ː", "").replace(".", "")
    # Clean up consonant/vowel edge artifacts
    s = re.sub(r"chh+", "chh", s)
    s = re.sub(r"([aeiou])\1{2,}", r"\1\1", s)
    # Common natural Pakistani Roman Urdu endings for single-syllable auxiliaries
    if s == "ho" and ipa_word.endswith(("õ", "oː̃")):
        return "hoon"
    if s == "hein":
        return "hain"
    if s == "aihmad":
        return "ahmad"
    return s


def _phonemize_words_with_espeak(words: List[str], voice: str) -> Optional[List[str]]:
    """Run one batched eSpeak NG --ipa call for all Urdu/Hindi words in the transcript."""
    if not words:
        return []
    espeak = _find_espeak_binary()
    if espeak is None:
        return None
    cmd = [str(espeak)]
    portable_data = espeak.parent / "espeak-ng-data"
    if portable_data.is_dir():
        cmd.extend(["--path", str(espeak.parent)])
    cmd.extend(["-v", voice, "-q", "--ipa", "--stdin"])

    # Terminate each word with a period so eSpeak NG emits one unambiguous IPA line per word
    payload = ("\n".join(f"{w}." for w in words) + "\n").encode("utf-8")
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(espeak.parent),
            input=payload,
            capture_output=True,
            timeout=3.0,
            creationflags=_creation_flags(),
        )
        if proc.returncode != 0:
            return None
        lines = [ln.strip() for ln in proc.stdout.decode("utf-8", errors="replace").splitlines() if ln.strip()]
        if len(lines) == len(words):
            return [_ipa_word_to_roman(line) for line in lines]
        # Fallback: split single joined line by whitespace if counts match
        joined_tokens = " ".join(lines).split()
        if len(joined_tokens) == len(words):
            return [_ipa_word_to_roman(tok) for tok in joined_tokens]
        return None
    except Exception:
        return None


# Pure-Python phonetic fallback used ONLY if eSpeak NG is not installed on the machine
_FALLBACK_COMMON_URDU_WORDS: Dict[str, str] = {
    "تمہیں": "tumhein", "میری": "meri", "میرا": "mera", "میرے": "mere",
    "ہے": "hai", "ہیں": "hain", "ہوں": "hoon", "تھا": "tha", "تھی": "thi", "تھے": "the",
    "کیا": "kya", "کس": "kis", "کون": "kaun", "کیسے": "kaise", "کیوں": "kyun", "کب": "kab", "کہاں": "kahan",
    "کتنا": "kitna", "کتنی": "kitni", "کتنے": "kitne",
    "میں": "mein", "آپ": "aap", "ہم": "hum", "تم": "tum", "وہ": "woh", "یہ": "yeh",
    "مجھے": "mujhe", "اپنے": "apne", "اپنی": "apni", "اپنا": "apna",
    "اور": "aur", "تک": "tak", "سب": "sab", "سے": "se", "کو": "ko", "کا": "ka", "کی": "ki", "کے": "ke",
    "کم": "kam", "زیادہ": "zyada", "دوا": "dawa", "دوائی": "dawai", "دوائیاں": "dawaiyan",
    "سمجھ": "samajh", "رہا": "raha", "رہی": "rahi", "رہے": "rahe",
    "پچھلے": "pichhle", "ہفتے": "hafte", "مہینے": "mahine", "فروخت": "farokht",
    "ہاں": "haan", "نہیں": "nahin", "ایک": "ek", "کر": "kar", "سکتا": "sakta", "سکتی": "sakti",
}
_FALLBACK_URDU_DIGRAPHS: Dict[str, str] = {
    "بھ": "bh", "پھ": "ph", "تھ": "th", "ٹھ": "th", "جھ": "jh", "چھ": "chh",
    "دھ": "dh", "ڈھ": "dh", "ڑھ": "rh", "کھ": "kh", "گھ": "gh", "نھ": "nh", "مھ": "mh", "لھ": "lh",
}
_FALLBACK_URDU_CHARS: Dict[str, str] = {
    "آ": "aa", "ا": "a", "ب": "b", "پ": "p", "ت": "t", "ٹ": "t", "ث": "s",
    "ج": "j", "چ": "ch", "ح": "h", "خ": "kh", "د": "d", "ڈ": "d", "ذ": "z",
    "ر": "r", "ڑ": "r", "ز": "z", "ژ": "zh", "س": "s", "ش": "sh", "ص": "s",
    "ض": "z", "ط": "t", "ظ": "z", "ع": "a", "غ": "gh", "ف": "f", "ق": "q",
    "ک": "k", "گ": "g", "ل": "l", "م": "m", "ن": "n", "ں": "n", "و": "o",
    "ہ": "h", "ھ": "h", "ء": "", "ی": "i", "ے": "e",
}
_VOWELS = set("aeiou")


def _fallback_urdu_word(word: str) -> str:
    if word in _FALLBACK_COMMON_URDU_WORDS:
        return _FALLBACK_COMMON_URDU_WORDS[word]
    tokens = []
    i = 0
    n = len(word)
    while i < n:
        if i + 1 < n and word[i : i + 2] in _FALLBACK_URDU_DIGRAPHS:
            tokens.append((_FALLBACK_URDU_DIGRAPHS[word[i : i + 2]], False))
            i += 2
            continue
        ch = word[i]
        if ch == "آ":
            tokens.append(("aa", True))
        elif ch == "ا":
            tokens.append(("a", True))
        elif ch == "و":
            # Between two 'a'/'aa' vowels (e.g. آواز) or word-initial -> 'w'
            prev_is_a = i > 0 and word[i - 1] in ("آ", "ا")
            next_is_a = i + 1 < n and word[i + 1] in ("آ", "ا")
            if i == 0 or (prev_is_a and next_is_a):
                tokens.append(("w", False))
            else:
                tokens.append(("o", True))
        elif ch == "ی":
            tokens.append(("y" if i == 0 else "i", i != 0))
        elif ch == "ے":
            tokens.append(("e", True))
        elif ch == "ہ" and i == n - 1 and n > 2:
            tokens.append(("a", True))
        elif ch in _FALLBACK_URDU_CHARS:
            mapped = _FALLBACK_URDU_CHARS[ch]
            tokens.append((mapped, bool(mapped and mapped[0] in _VOWELS)))
        else:
            tokens.append((ch, False))
        i += 1

    out = []
    consec = 0
    for idx, (piece, is_v) in enumerate(tokens):
        if not piece:
            continue
        if is_v:
            out.append(piece)
            consec = 0
        else:
            if consec >= 1 and idx < len(tokens) - 1:
                prev = out[-1] if out else ""
                if not (prev in {"n", "r", "s", "m"} and piece in {"t", "d", "k", "p", "g"}):
                    out.append("a")
                    consec = 0
            out.append(piece)
            consec += 1
    return "".join(out)


_DEVA_VOWELS = {"अ": "a", "आ": "aa", "इ": "i", "ई": "i", "उ": "u", "ऊ": "oo", "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au", "ऋ": "ri"}
_DEVA_MATRAS = {"ा": "a", "ि": "i", "ी": "i", "ु": "u", "ू": "oo", "े": "e", "ै": "ai", "ो": "o", "ौ": "au", "ृ": "ri"}
_DEVA_CONSONANTS = {
    "क": "k", "क़": "q", "ख": "kh", "ख़": "kh", "ग": "g", "ग़": "gh", "घ": "gh", "ङ": "n",
    "च": "ch", "छ": "chh", "ज": "j", "ज़": "z", "झ": "jh", "ञ": "n",
    "ट": "t", "ठ": "th", "ड": "d", "ड़": "r", "ढ": "dh", "ढ़": "rh", "ण": "n",
    "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "प": "p", "फ": "ph", "फ़": "f", "ब": "b", "भ": "bh", "म": "m",
    "य": "y", "र": "r", "ल": "l", "व": "w", "श": "sh", "ष": "sh", "स": "s", "ह": "h",
}


def _fallback_devanagari_word(word: str) -> str:
    out = []
    i = 0
    n = len(word)
    while i < n:
        pair = word[i : i + 2] if i + 1 < n and word[i + 1] == "़" else None
        if pair and pair in _DEVA_CONSONANTS:
            base = _DEVA_CONSONANTS[pair]
            i += 2
        elif word[i] in _DEVA_CONSONANTS:
            base = _DEVA_CONSONANTS[word[i]]
            i += 1
        elif word[i] in _DEVA_VOWELS:
            out.append(_DEVA_VOWELS[word[i]])
            i += 1
            continue
        elif word[i] in ("ं", "ँ"):
            if out and out[-1].endswith("e"):
                out.append("in")
            else:
                out.append("n")
            i += 1
            continue
        else:
            out.append(word[i])
            i += 1
            continue

        if i < n and word[i] == "्":
            out.append(base)
            i += 1
        elif i < n and word[i] in _DEVA_MATRAS:
            out.append(base + _DEVA_MATRAS[word[i]])
            i += 1
        else:
            out.append(base + "a" if i < n else base)
    return "".join(out)


_TOKEN_RE = re.compile(
    r"[\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF]+|[\u0900-\u097F]+|[^\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFF\u0900-\u097F]+"
)


def contains_urdu_or_devanagari(text: str) -> bool:
    return bool(_URDU_SCRIPT_RE.search(text or "") or _DEVANAGARI_RE.search(text or ""))


def transliterate_to_roman_urdu(text: str) -> str:
    """Convert Urdu-script or Devanagari spans to natural Roman Urdu using eSpeak NG phonemizer.

    Preserves Latin text, medicine names, SKUs, batch codes, ISO dates, and ASCII numbers verbatim.
    """
    if not text:
        return ""
    if not contains_urdu_or_devanagari(text):
        return text

    normalized = text.translate(_NON_ASCII_DIGIT_TABLE)
    normalized = normalized.replace("؟", "?").replace("۔", ".").replace("،", ",").replace("।", ".")

    tokens = _TOKEN_RE.findall(normalized)
    resolved: List[Optional[str]] = [None] * len(tokens)
    ur_indices: List[int] = []
    ur_words: List[str] = []
    hi_indices: List[int] = []
    hi_words: List[str] = []

    for idx, tok in enumerate(tokens):
        if _URDU_SCRIPT_RE.match(tok):
            clean = _URDU_DIACRITICS_RE.sub("", tok.translate(_URDU_CHAR_NORM))
            if not clean:
                resolved[idx] = ""
            elif clean == "کل":
                next_word = ""
                for nxt in tokens[idx + 1 :]:
                    s = nxt.strip()
                    if s:
                        next_word = _URDU_DIACRITICS_RE.sub("", s.translate(_URDU_CHAR_NORM)).casefold()
                        break
                resolved[idx] = "kul" if next_word in _KUL_NEXT_WORDS else "kal"
            elif clean in _ENGLISH_LOANWORDS:
                resolved[idx] = _ENGLISH_LOANWORDS[clean]
            else:
                ur_indices.append(idx)
                ur_words.append(clean)
        elif _DEVANAGARI_RE.match(tok):
            if tok in _ENGLISH_LOANWORDS:
                resolved[idx] = _ENGLISH_LOANWORDS[tok]
            else:
                hi_indices.append(idx)
                hi_words.append(tok)
        else:
            resolved[idx] = tok

    # Batch-phonemize all Urdu words in one fast eSpeak NG call (~75 ms total)
    if ur_words:
        ur_roman = _phonemize_words_with_espeak(ur_words, "ur")
        if ur_roman is not None:
            for pos, rom in zip(ur_indices, ur_roman):
                resolved[pos] = rom or _fallback_urdu_word(tokens[pos])
        else:
            for pos, w in zip(ur_indices, ur_words):
                resolved[pos] = _fallback_urdu_word(w)

    if hi_words:
        hi_roman = _phonemize_words_with_espeak(hi_words, "hi")
        if hi_roman is not None:
            for pos, rom in zip(hi_indices, hi_roman):
                resolved[pos] = rom or _fallback_devanagari_word(tokens[pos])
        else:
            for pos, w in zip(hi_indices, hi_words):
                resolved[pos] = _fallback_devanagari_word(w)

    result = "".join(part or "" for part in resolved)
    result = re.sub(r"\s+([?,.;:!])", r"\1", result)
    result = re.sub(r"\s{2,}", " ", result).strip()
    return result
