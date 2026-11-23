"""PDF text extraction (PyMuPDF) with automatic RapidOCR fallback for scanned DRAP notices."""
import logging
import re
import threading
import time
from typing import List, Tuple

logger = logging.getLogger(__name__)

_OCR_LOCK = threading.Lock()
_OCR_ENGINE = None
_OCR_INIT_FAILED = False

_PDF_HREF_RE = re.compile(r"""href\s*=\s*["']([^"']+\.pdf(?:\?[^"']*)?)["']""", re.I)
_IMG_SRC_RE = re.compile(r"""src\s*=\s*["']([^"']+\.(?:png|jpe?g|webp)(?:\?[^"']*)?)["']""", re.I)


def _get_ocr_engine():
    """Lazily initialize a thread-safe RapidOCR singleton only when scanned content is encountered."""
    global _OCR_ENGINE, _OCR_INIT_FAILED
    if _OCR_ENGINE is not None:
        return _OCR_ENGINE
    if _OCR_INIT_FAILED:
        return None
    with _OCR_LOCK:
        if _OCR_ENGINE is not None:
            return _OCR_ENGINE
        try:
            from rapidocr_onnxruntime import RapidOCR

            _OCR_ENGINE = RapidOCR()
            return _OCR_ENGINE
        except Exception as exc:
            _OCR_INIT_FAILED = True
            logger.warning("RapidOCR unavailable, scanned PDF OCR disabled: %s", exc)
            return None


def _run_ocr_bytes(img_bytes: bytes) -> str:
    engine = _get_ocr_engine()
    if engine is None or not img_bytes:
        return ""
    try:
        with _OCR_LOCK:
            result, _ = engine(img_bytes)
        if not result:
            return ""
        lines = [str(item[1]).strip() for item in result if len(item) >= 2 and str(item[1]).strip()]
        return "\n".join(lines)
    except Exception as exc:
        logger.debug("OCR failed on image bytes: %s", exc)
        return ""


def extract_media_links(html_text: str) -> Tuple[List[str], List[str]]:
    """Return deduplicated (pdf_urls, notice_image_urls) from WordPress post HTML."""
    if not html_text:
        return [], []
    pdfs: List[str] = []
    seen_pdf = set()
    for url in _PDF_HREF_RE.findall(html_text):
        clean = url.strip()
        if clean and clean not in seen_pdf:
            seen_pdf.add(clean)
            pdfs.append(clean)

    imgs: List[str] = []
    seen_img = set()
    for url in _IMG_SRC_RE.findall(html_text):
        clean = url.strip()
        low = clean.lower()
        if not clean or clean in seen_img:
            continue
        if any(skip in low for skip in ("logo", "icon", "avatar", "emoji", "cropped-", "site-icon")):
            continue
        seen_img.add(clean)
        imgs.append(clean)
    return pdfs, imgs


def extract_text_from_pdf_bytes(
    pdf_bytes: bytes,
    max_pages: int = 12,
    max_ocr_pages: int = 3,
    max_chars: int = 25000,
    max_ocr_seconds: float = 8.0,
) -> str:
    """Extract text from PDF bytes using PyMuPDF, falling back to RapidOCR on scanned pages."""
    if not pdf_bytes:
        return ""
    try:
        import pymupdf as fitz
    except ImportError:
        logger.warning("PyMuPDF not installed; skipping PDF extraction")
        return ""

    chunks: List[str] = []
    total_len = 0
    ocr_pages_used = 0
    ocr_elapsed = 0.0
    try:
        with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
            page_count = min(len(doc), max_pages)
            for idx in range(page_count):
                page = doc.load_page(idx)
                text = (page.get_text("text") or "").strip()
                if len(text) < 40 and ocr_pages_used < max_ocr_pages and ocr_elapsed < max_ocr_seconds:
                    # Scanned/image PDF page -> render at 120 DPI and run RapidOCR within time budget
                    t0 = time.monotonic()
                    pix = page.get_pixmap(dpi=120)
                    ocr_text = _run_ocr_bytes(pix.tobytes("png")).strip()
                    ocr_elapsed += time.monotonic() - t0
                    ocr_pages_used += 1
                    if ocr_text:
                        text = ocr_text
                if text:
                    chunks.append(text)
                    total_len += len(text)
                    if total_len >= max_chars:
                        break
    except Exception as exc:
        logger.debug("Failed to parse PDF bytes: %s", exc)
        return ""

    return "\n\n".join(chunks)[:max_chars].strip()


def extract_text_from_image_bytes(img_bytes: bytes, max_chars: int = 12000) -> str:
    """Run OCR on a standalone notice image (PNG/JPG/WEBP)."""
    return _run_ocr_bytes(img_bytes)[:max_chars].strip()
