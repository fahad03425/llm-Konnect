"""Concurrent, incremental, offline-first DRAP (dra.gov.pk) scraper & PDF/OCR sync worker."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import logging
import re
import threading
from typing import Any, Dict, List, Optional, Tuple
import httpx

from app.regulatory.drap_store import (
    DRAP_DB_PATH,
    get_doc_sync_markers,
    get_drap_status,
    init_drap_schema,
    record_sync_meta,
    upsert_document,
    upsert_mrp_rows,
    upsert_recalls,
)
from app.regulatory.normalization import (
    extract_batches_from_text,
    extract_recall_class,
    strip_html,
)
from app.regulatory.pdf_ocr import (
    extract_media_links,
    extract_text_from_image_bytes,
    extract_text_from_pdf_bytes,
)

logger = logging.getLogger(__name__)

DRAP_WP_POSTS_URL = "https://www.dra.gov.pk/wp-json/wp/v2/posts"
DRAP_WP_CATEGORIES_URL = "https://www.dra.gov.pk/wp-json/wp/v2/categories"
DRAP_PRICE_URL = "https://e.dra.gov.pk/public/price"

_MAX_PDF_BYTES = 8 * 1024 * 1024
_MAX_IMG_BYTES = 4 * 1024 * 1024

_JOB_LOCK = threading.Lock()
_JOB_STATE: Dict[str, Any] = {
    "running": False,
    "phase": "idle",
    "pages_done": 0,
    "pages_total": 0,
    "pdfs_processed": 0,
    "started_at": None,
    "finished_at": None,
    "last_error": None,
}


def get_drap_sync_job_state() -> Dict[str, Any]:
    """Return a snapshot of the background DRAP sync job progress."""
    with _JOB_LOCK:
        return dict(_JOB_STATE)


def _update_job(**kwargs: Any) -> None:
    with _JOB_LOCK:
        _JOB_STATE.update(kwargs)


def _classify_post_category(title: str, url: str, cat_names: List[str]) -> str:
    joined = f"{title} {url} {' '.join(cat_names)}".casefold()
    if "recall" in joined or "rapid-alert" in joined or "spurious" in joined or "substandard" in joined:
        return "recall"
    if "safety" in joined or "vigilance" in joined or "pharmacovigilance" in joined:
        return "safety_alert"
    if "guideline" in joined or "publication" in joined:
        return "guideline"
    if "price" in joined or "mrp" in joined or "notification" in joined or "rules" in joined:
        return "mrp_sro"
    return "regulatory_update"


def _extract_product_from_recall_title(title: str) -> str:
    cleaned = re.sub(r"^\d+\.\s*", "", title or "").strip()
    cleaned = re.sub(r"^(?:rapid\s+alert|recall\s+alert)\s*[:\-]?\s*", "", cleaned, flags=re.I)
    cleaned = re.sub(r"^(?:spurious/falsified|spurious|falsified|substandard|adulterated|unregistered)\s+", "", cleaned, flags=re.I)
    cleaned = re.sub(r"\(?\s*batch\s*(?:no\.?|number|#)?\s*[:#-]?\s*[A-Z0-9\-/]+\s*\)?", "", cleaned, flags=re.I)
    return re.sub(r"\s+", " ", cleaned).strip(" -,:;") or title


def _parse_price_number(raw: str) -> Optional[float]:
    m = re.search(r"([0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?)", raw or "")
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except ValueError:
        return None


def _parse_price_table(html_text: str, source_url: str) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html_text, flags=re.I | re.S):
        cells = [strip_html(td).replace("\n", " ").strip() for td in re.findall(r"<td[^>]*>(.*?)</td>", tr, flags=re.I | re.S)]
        if len(cells) >= 6:
            pname = cells[0]
            if not pname or pname.lower() == "product name":
                continue
            mrp_raw = cells[5]
            rows.append(
                {
                    "product_name": pname,
                    "reg_no": cells[1],
                    "manufacturer": cells[2],
                    "category": cells[3],
                    "pack_size": cells[4],
                    "mrp_pkr": _parse_price_number(mrp_raw),
                    "mrp_raw": mrp_raw,
                    "effective_from": cells[6] if len(cells) > 6 else "",
                    "source_url": source_url,
                }
            )
    return rows


def _detect_max_price_page(html_text: str) -> int:
    pages = [int(p) for p in re.findall(r"[?&]page=(\d+)", html_text or "")]
    return max(pages) if pages else 1


def _fetch_post_attachments(
    client: httpx.Client,
    pdf_urls: List[str],
    img_urls: List[str],
) -> str:
    """Download and extract text (PyMuPDF + RapidOCR fallback) from up to 2 PDFs or 1 image."""
    req_timeout = httpx.Timeout(15.0, connect=8.0, read=12.0)
    extracted_parts: List[str] = []
    for pdf_url in pdf_urls[:2]:
        try:
            res = client.get(pdf_url, timeout=req_timeout)
            if res.status_code != 200 or len(res.content) > _MAX_PDF_BYTES:
                continue
            text = extract_text_from_pdf_bytes(res.content)
            if text:
                fname = pdf_url.rsplit("/", 1)[-1].split("?")[0]
                extracted_parts.append(f"[PDF Attachment: {fname}]\n{text}")
        except Exception as exc:
            logger.debug("PDF fetch failed (%s): %s", pdf_url, exc)

    if not extracted_parts and img_urls:
        for img_url in img_urls[:1]:
            try:
                res = client.get(img_url, timeout=req_timeout)
                if res.status_code != 200 or len(res.content) > _MAX_IMG_BYTES:
                    continue
                text = extract_text_from_image_bytes(res.content)
                if text:
                    fname = img_url.rsplit("/", 1)[-1].split("?")[0]
                    extracted_parts.append(f"[Image Notice: {fname}]\n{text}")
            except Exception as exc:
                logger.debug("Image OCR fetch failed (%s): %s", img_url, exc)

    return "\n\n".join(extracted_parts)


def _persist_post_item(item: Dict[str, Any]) -> Tuple[int, int]:
    """Persist a single DRAP post + extracted recalls to SQLite immediately. Returns (docs_inc, recalls_inc)."""
    full_text = (
        f"{item['base_text']}\n\n{item['att_text']}".strip()
        if item.get("att_text")
        else item["base_text"]
    )
    sha = hashlib.sha256(f"{item['mod_date']}:{full_text}".encode("utf-8", errors="ignore")).hexdigest()
    docs_inc = 1 if upsert_document(
        item["doc_id"],
        item["title"],
        item["category"],
        item["pub_date"],
        item["mod_date"],
        item["url"],
        sha,
        full_text,
    ) else 0

    recalls_inc = 0
    if item["category"] == "recall" or "batch" in full_text.casefold():
        batches = extract_batches_from_text(f"{item['title']}\n{full_text}")
        if batches:
            prod = _extract_product_from_recall_title(item["title"])
            r_class = extract_recall_class(full_text)
            summary = item["body_text"][:400]
            recall_rows = [
                {
                    "doc_id": item["doc_id"],
                    "product_name": prod,
                    "batch_no": b,
                    "recall_class": r_class,
                    "alert_date": item["pub_date"],
                    "title": item["title"],
                    "summary": summary,
                    "source_url": item["url"],
                }
                for b in batches
            ]
            recalls_inc = upsert_recalls(recall_rows)
    return docs_inc, recalls_inc


def sync_drap_data(
    *,
    max_wp_pages: int = 25,
    per_page: int = 50,
    max_price_pages: int = 1200,
    extract_pdfs: bool = True,
    timeout: float = 20.0,
) -> Dict[str, Any]:
    """
    Fetch DRAP recalls, safety alerts, regulatory notifications (with PDF/OCR extraction),
    and the full MRP table into the isolated SQLite + FTS5 store. Safe to call offline.
    """
    from app.core.offline_policy import require_network_feature
    require_network_feature("Regulatory refresh")
    init_drap_schema(DRAP_DB_PATH)
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    headers = {"User-Agent": "LLM-Konnect-Regulatory-Sync/1.1"}
    limits = httpx.Limits(max_connections=20, max_keepalive_connections=20)

    docs_updated = 0
    recalls_saved = 0
    mrps_saved = 0
    pdfs_processed = 0
    errors: List[str] = []

    _update_job(
        running=True,
        phase="wp_posts",
        pages_done=0,
        pages_total=0,
        pdfs_processed=0,
        started_at=now_iso,
        finished_at=None,
        last_error=None,
    )

    try:
        with httpx.Client(headers=headers, follow_redirects=True, timeout=timeout, limits=limits) as client:
            # 1. Fetch WordPress category map
            cat_map: Dict[int, str] = {}
            try:
                cat_res = client.get(DRAP_WP_CATEGORIES_URL, params={"per_page": 100})
                if cat_res.status_code == 200:
                    for c in cat_res.json():
                        if isinstance(c, dict) and "id" in c:
                            cat_map[int(c["id"])] = str(c.get("name") or c.get("slug") or "")
            except Exception as exc:
                logger.debug("DRAP category lookup skipped: %s", exc)

            # 2. Fetch all WordPress posts concurrently
            total_posts_seen = 0
            all_posts: List[Dict[str, Any]] = []
            try:
                first_res = client.get(DRAP_WP_POSTS_URL, params={"per_page": per_page, "page": 1})
                first_res.raise_for_status()
                first_posts = first_res.json()
                if isinstance(first_posts, list):
                    all_posts.extend(first_posts)
                wp_total_pages = int(first_res.headers.get("X-WP-TotalPages", "1") or "1")
                target_wp_pages = min(max_wp_pages, wp_total_pages)
                _update_job(phase="wp_posts", pages_done=1, pages_total=target_wp_pages)

                if target_wp_pages > 1:
                    def _fetch_wp_page(pg: int) -> List[Dict[str, Any]]:
                        r = client.get(DRAP_WP_POSTS_URL, params={"per_page": per_page, "page": pg})
                        if r.status_code == 400:
                            return []
                        r.raise_for_status()
                        data = r.json()
                        return data if isinstance(data, list) else []

                    with ThreadPoolExecutor(max_workers=6) as pool:
                        futs = {pool.submit(_fetch_wp_page, pg): pg for pg in range(2, target_wp_pages + 1)}
                        done_wp = 1
                        for fut in as_completed(futs):
                            done_wp += 1
                            _update_job(pages_done=done_wp)
                            try:
                                all_posts.extend(fut.result())
                            except Exception as exc:
                                errors.append(f"WP page {futs[fut]} error: {exc}")

                total_posts_seen = len(all_posts)
                doc_markers = get_doc_sync_markers(DRAP_DB_PATH)

                # Prepare posts & identify which ones need PDF/OCR extraction
                prepared: List[Dict[str, Any]] = []
                pdf_jobs: List[Tuple[int, List[str], List[str]]] = []

                for p in all_posts:
                    doc_id = f"wp-{p.get('id')}"
                    title = strip_html(str(p.get("title", {}).get("rendered", ""))).strip()
                    url = str(p.get("link") or "https://www.dra.gov.pk/")
                    pub_date = str(p.get("date") or "")[:10]
                    mod_date = str(p.get("modified") or "")
                    raw_html = str(p.get("content", {}).get("rendered", ""))
                    body_text = strip_html(raw_html)
                    excerpt_text = strip_html(str(p.get("excerpt", {}).get("rendered", "")))
                    base_text = "\n".join(part for part in (title, body_text or excerpt_text) if part).strip()
                    if not base_text:
                        continue
                    cat_names = [cat_map.get(int(cid), "") for cid in (p.get("categories") or [])]
                    category = _classify_post_category(title, url, cat_names)
                    pdf_urls, img_urls = extract_media_links(raw_html)

                    prev_mod, prev_has_att = doc_markers.get(doc_id, ("", False))
                    needs_att = (
                        extract_pdfs
                        and (pdf_urls or img_urls)
                        and (category in ("recall", "safety_alert", "mrp_sro") or len(body_text) < 300)
                        and not (prev_mod == mod_date and prev_has_att)
                    )

                    idx = len(prepared)
                    prepared.append(
                        {
                            "doc_id": doc_id,
                            "title": title,
                            "category": category,
                            "pub_date": pub_date,
                            "mod_date": mod_date,
                            "url": url,
                            "body_text": body_text or excerpt_text,
                            "base_text": base_text,
                            "att_text": "",
                            "skip_upsert": (prev_mod == mod_date and (prev_has_att or not needs_att) and doc_id in doc_markers),
                        }
                    )
                    if needs_att:
                        pdf_jobs.append((idx, pdf_urls, img_urls))

                # Persist all base WP posts immediately so documents & title-level recalls are available right away
                for item in prepared:
                    if item["skip_upsert"]:
                        continue
                    d_inc, r_inc = _persist_post_item(item)
                    docs_updated += d_inc
                    recalls_saved += r_inc

                record_sync_meta("drap_wp_posts", DRAP_WP_POSTS_URL, total_posts_seen, "ok", now_iso)
            except Exception as exc:
                msg = f"DRAP posts sync error: {exc}"
                logger.warning(msg)
                errors.append(msg)
                record_sync_meta("drap_wp_posts", DRAP_WP_POSTS_URL, total_posts_seen, "error", now_iso)
                prepared = []
                pdf_jobs = []

            # 3. Fetch Full Official Public Price / MRP Table concurrently in 50-page batches
            total_mrp_seen = 0
            try:
                p1_res = client.get(DRAP_PRICE_URL)
                p1_res.raise_for_status()
                p1_rows = _parse_price_table(p1_res.text, DRAP_PRICE_URL)
                detected_max = _detect_max_price_page(p1_res.text)
                target_price_pages = min(max_price_pages, max(1, detected_max))
                _update_job(phase="mrp_catalog", pages_done=1, pages_total=target_price_pages)

                if p1_rows:
                    total_mrp_seen += len(p1_rows)
                    mrps_saved += upsert_mrp_rows(p1_rows)

                def _fetch_price_page(pg: int) -> List[Dict[str, Any]]:
                    u = f"{DRAP_PRICE_URL}?page={pg}"
                    r = client.get(u, timeout=httpx.Timeout(15.0, connect=8.0, read=12.0))
                    r.raise_for_status()
                    return _parse_price_table(r.text, u)

                batch_size = 50
                for start_pg in range(2, target_price_pages + 1, batch_size):
                    end_pg = min(start_pg + batch_size - 1, target_price_pages)
                    batch_rows: List[Dict[str, Any]] = []
                    with ThreadPoolExecutor(max_workers=10) as pool:
                        futs = {pool.submit(_fetch_price_page, pg): pg for pg in range(start_pg, end_pg + 1)}
                        for fut in as_completed(futs):
                            try:
                                batch_rows.extend(fut.result())
                            except Exception as exc:
                                logger.debug("Price page %s failed: %s", futs[fut], exc)
                    if batch_rows:
                        total_mrp_seen += len(batch_rows)
                        mrps_saved += upsert_mrp_rows(batch_rows)
                    _update_job(pages_done=end_pg)

                record_sync_meta("drap_public_price", DRAP_PRICE_URL, total_mrp_seen, "ok", now_iso)
            except Exception as exc:
                msg = f"DRAP price portal sync error: {exc}"
                logger.warning(msg)
                errors.append(msg)
                record_sync_meta("drap_public_price", DRAP_PRICE_URL, total_mrp_seen, "error", now_iso)

            # 4. Enrich Recall / Safety / SRO / Short posts with PDF & OCR text (persisting each immediately)
            if pdf_jobs:
                _update_job(phase="pdf_ocr", pages_done=0, pages_total=len(pdf_jobs))
                pool = ThreadPoolExecutor(max_workers=12)
                try:
                    futs = {
                        pool.submit(_fetch_post_attachments, client, pdfs, imgs): idx
                        for idx, pdfs, imgs in pdf_jobs
                    }
                    done_pdf = 0
                    try:
                        for fut in as_completed(futs, timeout=900):
                            done_pdf += 1
                            idx = futs[fut]
                            try:
                                att_text = fut.result()
                                if att_text:
                                    prepared[idx]["att_text"] = att_text
                                    d_inc, r_inc = _persist_post_item(prepared[idx])
                                    docs_updated += d_inc
                                    recalls_saved += r_inc
                                    pdfs_processed += 1
                            except Exception as exc:
                                logger.debug("Attachment worker failed: %s", exc)
                            _update_job(pages_done=done_pdf, pdfs_processed=pdfs_processed)
                    except TimeoutError:
                        logger.warning("DRAP PDF/OCR phase hit 900s cap at %d/%d; continuing with saved items", done_pdf, len(pdf_jobs))
                finally:
                    pool.shutdown(wait=False, cancel_futures=True)

        status = get_drap_status(DRAP_DB_PATH)
        status.update(
            {
                "docs_updated": docs_updated,
                "recalls_saved": recalls_saved,
                "mrps_saved": mrps_saved,
                "pdfs_processed": pdfs_processed,
                "errors": errors,
            }
        )
        _update_job(
            running=False,
            phase="done",
            finished_at=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            last_error=errors[0] if errors else None,
        )
        return status
    except Exception as exc:
        _update_job(
            running=False,
            phase="error",
            finished_at=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            last_error=str(exc),
        )
        raise


def start_drap_sync_background(
    *,
    max_wp_pages: int = 25,
    max_price_pages: int = 1200,
    extract_pdfs: bool = True,
) -> Dict[str, Any]:
    """Launch sync_drap_data in a daemon thread if not already running; returns current status."""
    from app.core.offline_policy import require_network_feature
    require_network_feature("Regulatory refresh")
    with _JOB_LOCK:
        if _JOB_STATE["running"]:
            status = get_drap_status(DRAP_DB_PATH)
            status["sync_job"] = dict(_JOB_STATE)
            status["started"] = False
            return status
        _JOB_STATE.update(
            {
                "running": True,
                "phase": "starting",
                "pages_done": 0,
                "pages_total": 0,
                "pdfs_processed": 0,
                "started_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
                "finished_at": None,
                "last_error": None,
            }
        )

    def _runner() -> None:
        try:
            sync_drap_data(
                max_wp_pages=max_wp_pages,
                max_price_pages=max_price_pages,
                extract_pdfs=extract_pdfs,
            )
        except Exception as exc:
            logger.exception("Background DRAP sync failed: %s", exc)

    t = threading.Thread(target=_runner, name="drap-sync-worker", daemon=True)
    t.start()
    status = get_drap_status(DRAP_DB_PATH)
    status["sync_job"] = get_drap_sync_job_state()
    status["started"] = True
    return status
