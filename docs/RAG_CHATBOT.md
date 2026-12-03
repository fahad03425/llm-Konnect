# Module 6.5 — RAG Chatbot Architecture (Offline & Online Dual-Mode)

This module implements the conversational analytics & RAG chatbot for LLM-Konnect, strictly enforcing **"Code computes. The LLM narrates. A verifier checks."**

> **Related Docs**: For deep details on Online Cloud Mode's single-pass LLM router, see [ONLINE_LLM_MODE_ARCHITECTURE.md](ONLINE_LLM_MODE_ARCHITECTURE.md). For SQL execution & KPIs, see [ANALYTICS.md](ANALYTICS.md).

---

## 1. Key Files & Responsibilities

| File | Responsibility |
|---|---|
| `backend/app/api/chat.py` | FastAPI endpoints (`POST /api/chat`, `POST /api/chat/stream`, `GET /api/chat/models`, session CRUD), domain-scope validation (`validate_chat_scope`), NDJSON streaming wrapper with 15s keepalive heartbeats (`_with_chat_keepalive`) |
| `backend/app/rag/chat.py` | Core `RAGChat` orchestrator (`ask()`, `ask_stream()`, `_try_online_router()`, `_asaan_semantic_pilot()`, `_try_pharmacy_priority_sql()`, `_rewrite_follow_up()`, `_protected_question_answer()`, `_try_drap_answer()`) |
| `backend/app/core/online_router.py` | Online Mode Single-Pass Unified JSON Router (`route_and_answer_online()`, `_synthesize_sql_insight()`) — zero hardcoded regex routing |
| `backend/app/rag/router.py` | Offline Mode deterministic intent router (`classify_route`, `extract_filters`, `is_advice_question`, `AnalyticsRouter`, `RouteType`) |
| `backend/app/rag/intent.py` | Offline intent guards (`analytics_request_guard`, `is_dataset_overview_question`, `is_knowledge_question`, `is_procedural_how_to_question`, `supplier_ranking_request`) |
| `backend/app/rag/history.py` | Encrypted session persistence (`session_manager`), strict source-scope signature (`scope_signature`, `get_history(session_id, scope=...)`) |
| `backend/app/rag/customer_purchase.py` | Customer purchase RAG evidence builder & Roman Urdu enforcement |
| `backend/app/language/roman_urdu.py` & `pharmacy_vocabulary.py` | Roman Urdu intent normalization, Urdu/Indic digit normalization, pharmacy synonym expansion |
| `backend/app/regulatory/drap_service.py` | Deterministic DRAP recall & MRP lookup (runs before any LLM in pharmacy domain) |

---

## 2. Dual-Mode Execution Pipeline

Every chat request enters `RAGChat.ask()` (non-streaming) or `RAGChat.ask_stream()` (NDJSON streaming) in `backend/app/rag/chat.py`:

### Step 0 — Input Normalization & Hard Safety Rails (Both Modes)
1. **Normalize**: `_normalize_question()` normalizes Urdu/Indic digits (`۰-۹` → `0-9`), fixes common analytics typos (`forcast` → `forecast`, `yestarday` → `yesterday`), and applies `normalize_pharmacy_vocabulary()`.
2. **DRAP Regulatory Lookup**: `_try_drap_answer()` handles pharmacy DRAP recall/MRP regulatory queries deterministically.
3. **Protected High-Risk Fail-Closed**: `_protected_question_answer()` immediately refuses bank/credential requests, unverified official recall claims, jurisdiction-free legal requirements, and patient-specific dosing advice (in English, Roman Urdu, or Urdu script).

### Branch A — Online Cloud Mode (`llm.is_online_mode() == True`)
Completely bypasses offline regex routing and calls `RAGChat._try_online_router()` → `online_router.route_and_answer_online()`:
1. Builds pruned SQLite/tabular schema (`max_tables=12`, always retaining core fact & dated tables) + last 4 scope-filtered turns of conversation history.
2. Executes **one** structured JSON call (`format="json"`, `num_predict=380`) returning `{"action", "sql", "answer", "needs_insight"}`:
   - `sql`: Runs read-only SQLite locally (`_execute_readonly_sql`), auto-repairs once with full schema if SQLite errors, formats Markdown table + citations, and if `needs_insight=true`, appends grounded **Key Insights & Recommendations** (`_synthesize_sql_insight`).
   - `clarify`: Returns plain-English Markdown option table (`| # | Metric | Description |`).
   - `chat`: Returns concise schema-grounded answer for greetings, capability questions, or general advice.
   - `unsupported`: Fails closed cleanly for external/missing fields.
   - `rag`: Returns `None` so `RAGChat` falls through to ChromaDB vector retrieval + online LLM RAG narration.

### Branch B — Offline Local Ollama Mode (`llm.is_online_mode() == False`)
1. **Fast Deterministic Intercepts**: `_supplier_ranking()`, `_tabular_overview()`, `_capability_reply()`.
2. **Follow-Up Context Carryover (`_rewrite_follow_up`)**:
   - Strict source-switch isolation: if the user switched selected files/databases (`scope_signature` changed), prior filters/entities are never carried over.
   - 0ms deterministic resolvers for numbered clarification choices (`"1"`, `"option 2"`, `"first"`), bare time swaps (`"what about October 2026?"`), and bare time filters (`"last 30 days"`).
   - Optional local Ollama rewrite (`_llm_rewrite_with_context`) for complex fragments.
3. **Local Fine-Tuned Planner (`_asaan_semantic_pilot`)**: Active when a local `pharmacy-planner-v11` / `v13` model is selected; uses `fine_tuned_chat.py` + `dynamic_sql_analyst.py`.
4. **Priority SQL & Commerce Handlers**: `_try_pharmacy_priority_sql()`, `_commerce_analysis()`, `_customer_purchase_rag()`.
5. **Deterministic Router (`classify_route`)**:
   - `RouteType.ANALYTICS`: Computes exact metrics via `AnalyticsRouter` / `KPIEngine`, then injects unalterable facts into the local LLM for narration.
   - `RouteType.RAG`: Retrieves top-K chunks from local ChromaDB (`retrieval_top_k=5`) with exact metadata ID reranking, and constrains the local LLM to answer only from retrieved records.
   - `RouteType.CHITCHAT`: Instant localized greeting/capability response (`_get_fast_chitchat_response`) with 0ms LLM cost.

---

## 3. Streaming & Contention Control (`POST /api/chat/stream`)

- Uses a background producer thread (`chat-stream-worker`) feeding a queue inside `app/api/chat.py`.
- Tracks active foreground chat via `foreground_tracker.track_chat()` (`app/home/contention.py`) so background dashboard materialization pauses and never starves interactive chat.
- Emits NDJSON keepalive heartbeats (`{"type":"keepalive","status":"Analyzing selected data..."}`) every 5–15s so desktop/browser HTTP clients never time out during cold ChromaDB startup or long SQL/LLM work.
- Streams tokens as `{"chunk": "...", "route": "...", "sources": [...], "computed_values": {...}}`.

---

## 4. Memory, VRAM & Language Controls

- **Local 4GB VRAM Controls**: `llm_keep_alive_chat="30m"`, `llm_num_predict=256`, `retrieval_top_k=5`, `llm_chat_history_size=3`, and `<think>...</think>` stripping (`LLMService._clean_output` & `_filter_stream`).
- **Roman Urdu & Urdu Script**: `_detect_query_language()` detects English, Roman Urdu, or Urdu script. For Roman Urdu, a script-safety guard ensures the assistant never leaks Arabic/Urdu script when Latin-script Roman Urdu was requested, and `_clean_roman_urdu_vocabulary()` removes unintended Hindi lexical drift.
- **Grounding & Citations**: Every RAG and SQL response attaches structured `SourceReference` objects (`source_file`, `source_row`, `label`, `table_name`, `period`) for one-click auditability in the UI.

---

## 5. Isolated E-Commerce RAG Chatbot (`domain="ecommerce"`)

`domain="ecommerce"` dispatches at the very top of `RAGChat.ask()` and `RAGChat.ask_stream()` into `backend/app/rag/ecommerce_chat.py`, before any pharmacy normalization, DRAP lookup, POS planner, customer-purchase handler, or pharmacy `online_router` can execute.
- **Offline Mode**: Uses Layer 0 typo/synonym normalization (`ecommerce_planner.py`), deterministic `commerce_queries.py` / `domains/ecommerce.py` KPIs, and an optional local non-planner Ollama typed-intent planner.
- **Isolated E-Commerce Online Mode** (`ecommerce_online_router.py`): When Online Cloud Mode (e.g. Groq) is enabled, sends ONLY a PII-free schema summary + scoped history + question to the online LLM, executes validated read-only SQLite locally over the scoped in-memory `commerce_records` DataFrame (auto-repairing once on error), and optionally appends grounded **Key Insights & Recommendations**, falling back to scoped review retrieval for `action="rag"`.

- **Approved Data Paths & Isolation**:
  - `POST /api/chat` and `POST /api/chat/stream` validate `domain="ecommerce"` via `validate_ecommerce_chat_scope()` before loading history, caches, or records.
  - Sources must be registered in `file_registry` under `domain="ecommerce"` (approved CSV/XLSX uploads or published local Shopify snapshots) or belong to the trusted `data/samples/` ecommerce allowlist. Mixed-domain selections, unknown IDs, spoofed paths, and legacy unverified sessions are rejected with `404`.
  - Explicitly empty or omitted selections never expand to all sources; the chatbot prompts for an approved ecommerce source.
  - Ecommerce vectors are stored in a dedicated Chroma partition (`<collection_name>_ecommerce`) with `domain`, exact `file_id`, `store_id`, and `source_revision` enforced at query time.
- **Supported Questions (English, Roman Urdu, Urdu Script)**:
  - **Deterministic Analytics & Lookups**: GMV, discounts, net merchandise sales, order count, AOV, tax, shipping, monetary/merchandise/unallocated refunds (distinguishing `refund_date` vs `order_cohort`), exact order/SKU/variant lookups preserving leading zeros (`#0001`, `SKU 001`), inventory observations with as-of dates/locations, period comparisons, relative windows (`last month`), and follow-ups (`aur February ka?`, `only the blue variant`).
  - **Scoped Retrieval & Mixed Answers**: Qualitative review/complaint summaries with exact entity resolution, duplicate deduplication, prompt-injection sanitization, and PII scrubbing. Mixed answers combine full-set computed metrics with bounded cited review excerpts framed as leads for investigation.
  - **Suggestions & Read-Only Next Actions**: `GET /api/chat/suggestions?domain=ecommerce&file_ids=...` and `"What can I ask?"` test executable capabilities of the selected snapshot; `"What should I investigate?"` ranks evidence-backed read-only merchant actions.
- **Running Focused Tests**:
  ```bash
  cd llm-Konnect/backend
  python -m pytest tests/test_ecommerce_chat_modes.py tests/test_domain_isolation.py tests/test_ecommerce_workflow_e2e.py tests/test_ecommerce_shopify_connector.py -q
  ```

---

## 6. Benchmarks & Evaluations

- **Offline Local vs. Cloud R14 Benchmark (91 queries)**: [BENCHMARK_CLOUD_VS_LOCAL.md](BENCHMARK_CLOUD_VS_LOCAL.md)
- **Pharmacy Owner Holdout & Retrieval Eval**: [PHARMACY_EVALUATION.md](PHARMACY_EVALUATION.md)
- **Online Mode 15-Question Live Accuracy Eval (14/15 = 93.3%, ~1.16s)**: [ONLINE_LLM_MODE_ARCHITECTURE.md](ONLINE_LLM_MODE_ARCHITECTURE.md)
