# Module 6.4 — Knowledge Base & Vector Ingestion Architecture

The Knowledge Base (KB) handles document/record indexing, local embedding generation, domain-scoped semantic search, and real-time SQL synchronization.

> **Core Invariant**: **Retrieval finds records; it never computes aggregates.** Financial sums, counts, rankings, and cross-table joins are handled by the Analytics & SQL layer (Module 6.6 / `online_router.py`), never by summing vector search results.

---

## 1. File Map (`backend/app/ingestion/` & `backend/app/api/kb.py`)

| File | Responsibility |
|---|---|
| `ingestion/store.py` | `KnowledgeBase` — chunk serialization, local embedding calls, semantic search with exact-ID metadata reranking, structured record reconstruction |
| `ingestion/chroma_process.py` | Process-isolated ChromaDB worker (`chroma_process_isolation=True`, startup timeout 180s, op timeout 600s, queue timeout 30s) — prevents native SQLite/HNSW crashes from bringing down FastAPI |
| `ingestion/chroma_metadata.py` | Metadata sanitization & filter translation for Chroma `where` clauses |
| `ingestion/registry.py` | `file_registry` — tracks every ingested file/SQL table (`file_id`, `file_path`, `domain`, `chunk_count`, `status`, `group_name`, `table_name`) and cleans up stale processing states on startup |
| `ingestion/domain_scope.py` | `require_source_domain()` — enforces strict `pharmacy` vs. `ecommerce` isolation across chat, files, and KB APIs |
| `ingestion/safety.py` | Atomic temporary-collection staging, local backup, shared collection lock, rollback on exception/cancellation, safe deletion isolation |
| `ingestion/sync_worker.py` | `sync_worker` — background real-time synchronization for connected SQL databases (reuses confirmed schema profiles; pauses unreviewed new tables) |
| `core/embedding_warmup.py` | Background CPU pre-warming of `intfloat/multilingual-e5-small` during FastAPI startup so API boot is non-blocking |
| `api/kb.py` | REST routes: `GET /api/kb/stats`, `GET /api/kb/sources`, `POST /api/kb/ingest-database`, `POST /api/kb/search`, `DELETE /api/kb/sources/{file_id}` |

---

## 2. Chunking, Serialization & Metadata Split

1. **Row-Oriented Default**: Structured tables (CSV, Excel, SQL POS ledgers) default to **row-by-row** chunking. Each row is serialized into a domain-aware natural-language sentence (via the active `DomainPack`) and tagged with exact provenance (`file_id`, `source_file`, `table_name`, `source_row`, `invoice_id`, `batch_no`, `product_id`, `date`, `amount`, `domain`).
2. **Merged Invoice Chunks**: Optional grouping by a real invoice/bill key stores all original rows in an encrypted JSON payload so structured reads can expand every line item without overlap duplication. Falls back to row-by-row when no valid key exists.
3. **Free-Text Documents**: Unstructured documents (PDF/text/policies) are chunked using the embedding model's tokenizer (`chunk_size=512`, `chunk_overlap=0.15`) with room reserved for e5 prefixes and special tokens.
4. **Metadata Split**: Searchable text is embedded into vectors; exact filter fields (`domain`, `date`, `txn_type`, `amount`, `product_id`, `batch_no`, `invoice_id`) are stored as Chroma metadata for exact filtering and ID-boosted reranking.

---

## 3. Local Embeddings (`intfloat/multilingual-e5-small`)

- Runs **100% locally on CPU** (`embedding_device="cpu"`) to reserve GPU VRAM for Ollama and guarantee offline continuity (`HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`).
- Automatically prepends `"passage: "` on ingestion and `"query: "` on search per E5 conventions.
- Works identically in both Offline Mode and Online Mode (embeddings never leave the machine).

---

## 4. Atomic Replacement, Rollback & Live Sync

- **Staged Publication**: File imports embed into a temporary collection first; only after 100% completion does publication swap under a shared lock with backup + rollback on error or user cancellation.
- **Exact Deletion Isolation**: Deletion targets exact `file_id` or `file_path` so files sharing a basename in different directories are never accidentally removed.
- **Idempotency**: Deterministic chunk IDs derived from domain + source identity + window index allow safe re-imports without duplicates.
- **Regression Suite**: `backend/tests/test_ingestion_safety.py` verifies real local Sentence-Transformers, isolated Chroma collections, English/Urdu/Chinese token bounds, rollback, cancellation, deletion isolation, and SQL sync.
