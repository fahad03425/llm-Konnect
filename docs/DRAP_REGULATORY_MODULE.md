# DRAP Regulatory Safety, Recall & MRP Comparison Module

> **Scope**: Technical reference for LLM-Konnect's deterministic **DRAP (`dra.gov.pk`)** regulatory lookup, batch recall cross-check, and Maximum Retail Price (MRP) compliance audit for the Pharmacy domain.

---

## 1. Overview & Safety Philosophy

In pharmacy operations, regulatory recalls and official DRAP Maximum Retail Prices (MRPs) must **never** be hallucinated by an LLM. LLM-Konnect handles DRAP queries **deterministically before any LLM runs** inside `RAGChat._try_drap_answer()`:

1. **Zero-Latency Intent Detection**: `detect_drap_intent()` classifies recall/spurious/substandard alerts, MRP price lookups, MRP overpricing comparisons against POS inventory, and general DRAP regulatory/pharmacovigilance queries.
2. **Local SQLite + FTS5 Cache**: All DRAP recalls, safety alerts, regulatory circulars, and official MRP schedules are stored locally in SQLite with FTS5 full-text indexing — works 100% offline once synced (and ships with a bundled seed database `backend/app/regulatory/seed/drap_seed.sqlite3`).
3. **POS Inventory Cross-Checking**:
   - **Recall Cross-Check**: Extracts batch/lot numbers from the active pharmacy inventory DataFrame and matches them against known DRAP recalled/substandard/spurious batches (`find_recalls_by_batches()`).
   - **MRP Overpricing Audit**: Compares the pharmacy's POS selling prices against official DRAP MRP notifications (`mrp_comparison.py`) to flag potentially overpriced SKUs.
4. **Mandatory Regulatory Disclaimer**: Every answer appends the sync timestamp and states that official DRAP (`dra.gov.pk`) notifications remain the final regulatory authority.

---

## 2. File Map

### Backend (`backend/app/regulatory/` & `backend/app/api/regulatory.py`)

| File | Responsibility |
|---|---|
| `app/api/regulatory.py` | FastAPI router (`/api/regulatory`): `GET /drap/status` (record counts, freshness timestamp, sync job progress) and `POST /drap/sync` (incremental sync with background execution and optional PDF/OCR extraction) |
| `app/regulatory/drap_service.py` | High-level deterministic Q&A: `detect_drap_intent()` (`recall`, `mrp_comparison`, `mrp`, `regulatory`), `_extract_inventory_batches()`, and `answer_drap_question()` |
| `app/regulatory/drap_store.py` | Local SQLite + FTS5 persistence (`DRAP_DB_PATH`), bundled seed bootstrap, `get_drap_status()`, `find_recalls_by_batches()`, `search_recalls_by_text()`, `search_mrp()`, `search_documents()` |
| `app/regulatory/drap_sync.py` | Incremental scraper/sync client for `dra.gov.pk` (WordPress recall/alert pages, MRP catalog pages, background job state tracking via `start_drap_sync_background()`, `get_drap_sync_job_state()`) |
| `app/regulatory/mrp_comparison.py` | Deterministic POS selling price vs. official DRAP MRP matcher (`compare_prices()`) with pack-size/strength normalization and overpricing variance reporting |
| `app/regulatory/normalization.py` | Drug name, strength, dosage form, and batch/lot normalization (`normalize_batch()`, `extract_batches_from_text()`) |
| `app/regulatory/pdf_ocr.py` | PDF text & OCR extraction for scanned DRAP recall/rapid-alert PDF circulars |
| `app/regulatory/seed/drap_seed.sqlite3` | Pre-packaged local DRAP seed database for out-of-the-box offline lookup |

### Frontend (`desktop/src/`)

| File | Responsibility |
|---|---|
| `components/regulatory/DrapSafetyCard.tsx` | Pharmacy UI card displaying local DRAP cache freshness, recall/MRP record counts, and one-click **Check DRAP Updates** (`POST /api/regulatory/drap/sync`) with live background sync progress |

---

## 3. REST API Endpoints (`/api/regulatory`)

| Method & Path | Parameters | Behavior |
|---|---|---|
| `GET /api/regulatory/drap/status` | None | Returns cache availability, `last_synced_at`, recall/MRP/document counts, and `sync_job` progress |
| `POST /api/regulatory/drap/sync` | `max_wp_pages=25`, `max_price_pages=1200`, `extract_pdfs=true`, `background=true` | Triggers an incremental sync from `dra.gov.pk` (async background job by default; synchronous when `background=false`) |

---

## 4. Verification & Tests

Run the DRAP MRP comparison & regulatory test suite:
```powershell
cd llm-Konnect/backend
.\venv\Scripts\python.exe -m pytest tests/test_drap_mrp_comparison.py -q
```
