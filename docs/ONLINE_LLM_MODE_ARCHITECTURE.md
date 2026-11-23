# Online Cloud LLM Mode — Architecture, Implementation & Iteration Log

> **Audience**: Developers and AI coding assistants working on LLM-Konnect.  
> **Purpose**: Complete technical reference for how **Online Cloud LLM Mode** works, how it is strictly isolated from **Offline Local Ollama Mode**, every file involved (with exact responsibilities and edit entry points), and the full chronological log of live-tested iterations that brought Online Mode to 93.3% (14/15) verified SQL/factual accuracy at ~1.1s latency.

---

## 1. Executive Summary & Core Design Principles

LLM-Konnect supports two strictly separated inference modes:

1. **Offline Mode (`mode = "offline"`, default)**:
   - 100% on-device inference via local Ollama (`127.0.0.1:11434`).
   - **Zero cloud HTTP egress**, even when cloud API keys exist in `backend/.env` or the encrypted vault.
   - Uses deterministic regex/heuristic routing + local fine-tuned planner (`pharmacy-planner-*`) + local `qwen2.5` / `llama3.2` models.
2. **Online Cloud Mode (`mode = "online"`, seamless toggle in Settings → AI Assistant)**:
   - Uses any OpenAI-compatible cloud provider (**Google Gemini AI Studio**, **Groq**, **OpenRouter**, **OpenAI**, or **Custom OpenAI-Compatible**).
   - **Instant Mode Switching**: `ModelSettings.tsx` switches between Offline and Online AI Mode immediately on click (passing `privacy_acknowledged: true` to `POST /api/models/mode` without a blocking browser `window.confirm` popup) and broadcasts `models:updated` so chat, reporting, and speech capabilities refresh automatically.
   - **Hybrid Privacy-First Execution**: Raw database files, CSV/Excel uploads, ChromaDB vectors, local HuggingFace embeddings (`HF_HUB_OFFLINE=1`), microphone STT (`whisper.cpp`), and SQLite query execution **stay 100% local on the user's machine**. Only prompts, pruned schema metadata, and compact verified result tables/facts are sent to the cloud API — with **PII redaction** (CNIC, email, phone numbers) enabled by default.
   - **Unified Online Capabilities**:
     - **Single-Pass Unified Online LLM Router** (`backend/app/core/online_router.py` & `backend/app/rag/ecommerce_online_router.py`): performs intent routing, multi-turn context resolution, SQL generation, tabular clarification, and direct schema-grounded answers in **one** structured JSON cloud call.
     - **Online Dynamic Report Engine** (`backend/app/reporting/online_report.py`): synthesizes tailored, verified `ReportBlueprint` executive reports from PII-redacted ground-truth fact bundles (see [REPORTING.md](REPORTING.md)).
     - **Online Neural Read-Aloud** (`backend/app/speech/tts.py`): automatically upgrades English (`en-US-AvaMultilingualNeural`, `en-US-AndrewMultilingualNeural`, `en-GB-SoniaNeural`) and Pakistani Urdu / Roman Urdu (`ur-PK-UzmaNeural`, `ur-PK-AsadNeural`) read-aloud via `edge-tts`, falling back to local offline neural TTS (`piper-tts` / `mms-tts-urd-latin`) if unreachable (see [SPEECH_AND_VOICE_MODULE.md](SPEECH_AND_VOICE_MODULE.md)).

---

## 2. Complete File Map (Where to Make Changes)

Use this lookup table to find the exact file for any future change:

| If you want to change... | File Path | Key Symbols / Sections |
|---|---|---|
| Cloud provider presets, default model IDs, API key resolution (`.env` vs AES vault), PII redaction, HTTP error formatting, `/chat/completions` & SSE streaming | `backend/app/core/online_llm.py` | `ONLINE_PROVIDERS`, `redact_pii_text()`, `OnlineLLMManager`, `_resolve_endpoint()`, `chat()`, `chat_stream()`, `test_connection()` |
| Online intent routing, SQL prompt rules, multi-turn context handling, SQL self-repair, dynamic trend/strategy insight synthesis | `backend/app/core/online_router.py` | `route_and_answer_online()`, `_synthesize_sql_insight()`, `_build_history_block()`, `_parse_json_decision()` |
| Top-level `LLMService` dispatch between Offline Ollama and Online Cloud API + optional `fallback_to_local` | `backend/app/core/llm.py` | `LLMService.is_online_mode()`, `resolve_chat_model()`, `get_readiness()`, `generate()`, `chat()`, `chat_stream()` |
| Chat pipeline entry points (`ask`, `ask_stream`), safety rails before online routing, follow-up option resolver | `backend/app/rag/chat.py` | `RAGChat._try_online_router()`, `RAGChat.ask()`, `RAGChat.ask_stream()`, `RAGChat._rewrite_follow_up()`, `RAGChat._llm_rewrite_with_context()` |
| SQLite read-only execution, schema inspection, table pruning, Asaan POS role hints, offline/online `_call_ollama` bridge | `backend/app/analytics/dynamic_sql_analyst.py` | `_resolve_db_tables()`, `_role_hints_for_db()`, `_build_schema_context()`, `_prune_schema_for_question()`, `_call_ollama()`, `_execute_readonly_sql()` |
| Environment settings (`KONNECT_*` env vars, `.env` loading, timeouts) | `backend/app/core/config.py` | `Settings` (`llm_mode`, `gemini_api_key`, `groq_api_key`, `openrouter_api_key`, `openai_api_key`, `online_api_key`, `online_timeout_sec`) |
| REST API endpoints for online config, mode switching, connection testing, readiness | `backend/app/api/models.py` | `GET /api/models/online`, `POST /api/models/mode`, `POST /api/models/online/config`, `POST /api/models/online/test`, `GET /api/models/readiness` |
| Security & privacy status reporting (`never_leaves_machine`, summary banner) | `backend/app/api/security.py` | `GET /api/security/status` (`get_security_status()`) |
| Desktop Settings UI for Offline/Online toggle, provider/model picker, encrypted API key input, connection tester | `desktop/src/components/settings/ModelSettings.tsx` | `switchInferenceMode()`, `saveOnlineConfig()`, `testOnlineConnection()`, `handleOnlineProviderChange()` |
| Online/Offline mode badge in top bar | `desktop/src/components/common/InferenceModeBadge.tsx` | Displays `Online · <Provider>` vs `Offline · Local` |
| Unit & isolation test suite (10 tests) | `backend/tests/test_online_llm_mode.py` | Consent gate, vault encryption, PII redaction, SSE streaming, fallback, offline isolation, cross-provider isolation, dynamic SQL routing, single-pass router |

---

## 3. End-to-End Request Architecture (Online Mode)

```mermaid
flowchart TD
    U["User Message (POST /api/chat or /api/chat/stream)"] --> M{"llm.is_online_mode()?"}
    M -- "False (Offline Mode)" --> OFF["Unchanged Offline Pipeline (Regex Router / Local Planner / Ollama)"]
    M -- "True (Online Mode)" --> G1["Hard Safety Rails: DRAP Lookup & Protected High-Risk Refusals"]
    G1 -- "Matched" --> RET0["Return Deterministic Safety / DRAP Response"]
    G1 -- "Not Matched" --> OR["online_router.route_and_answer_online()"]

    OR --> PREP["Build Pruned Schema (max_tables=12 + Core/Dated Tables) + Last 4 Turns"]
    PREP --> LLM1["Single-Pass Cloud JSON Call (format='json', num_predict=380)"]
    LLM1 --> ACT{"JSON action"}

    ACT -- "sql" --> EXEC["Local Read-Only SQLite Execution (_execute_readonly_sql)"]
    EXEC -- "SQLite Error (attempt 0)" --> FIX["1x Full-Schema Self-Repair Call (llm.generate)"]
    FIX --> EXEC
    EXEC -- "Success" --> FMT["format_verified_sql_answer() + Source Citations"]
    FMT --> INS{"needs_insight == true & rows?"}
    INS -- "False (Simple Lookup)" --> RET1["Return Verified Table / Scalar (~1s)"]
    INS -- "True (Trend / Strategy)" --> NAR["_synthesize_sql_insight() (Grounded 3-Bullet Analysis)"]
    NAR --> RET2["Return Verified Table + Key Insights & Recommendations (~2s)"]

    ACT -- "clarify" --> RET3["Return Plain-English Markdown Option Table (needs_clarification)"]
    ACT -- "chat" --> RET4["Return Schema-Grounded Direct Answer (Capabilities / Advice / Greetings)"]
    ACT -- "unsupported" --> RET5["Return Fail-Closed Refusal (External / Missing Fields)"]
    ACT -- "rag" --> RAG["Fallback to Local ChromaDB Vector Search + Online LLM RAG"]
```

### Why Single-Pass JSON Routing Is Optimal
1. **1 cloud round-trip instead of 3**: Earlier architectures ran a separate follow-up rewriter call + separate classifier + separate SQL call. `online_router.py` folds history carryover, routing, and SQL/answer generation into **one** JSON call (`{"action", "sql", "answer", "needs_insight"}`).
2. **Native multi-turn context**: Passing the last 4 turns (`_build_history_block`, up to 500 chars per turn) and including recent user tokens during schema pruning (`prune_q`) lets replies like `"1"`, `"option 2"`, or `"what about August?"` resolve natively with zero extra rewriter calls.
3. **Zero extra cost on simple lookups**: `needs_insight` is `false` for factual KPIs/rankings (1 call, ~0.9–1.2s), and only triggers `_synthesize_sql_insight()` when the user explicitly asks for trends, seasonal patterns, diagnosis, or strategy recommendations.
4. **100% local deterministic math**: The cloud LLM **never** sees raw database rows and **never** computes arithmetic in text. It writes a read-only SQLite query that runs locally under `sqlite3.SQLITE_READ` authorization and `_FORBIDDEN_SQL_RE` guards.

---

## 4. Offline vs. Online Isolation Contract

| Concern | Offline Mode (`mode="offline"`) | Online Mode (`mode="online"`) |
|---|---|---|
| **Persisted config file** | `backend/data/storage/model_settings.json` | `backend/data/storage/online_llm_settings.json` |
| **API key storage** | Never read or used for inference | AES-256-GCM encrypted in `online_llm_settings.json` (`"enc:..."` via `app.security.crypto`) OR read from `backend/.env` / env vars |
| **Cloud HTTP calls** | **0 calls** (verified by `test_offline_mode_never_calls_online_client`) | OpenAI-compatible `POST {base_url}/chat/completions` via `httpx.Client` |
| **Local Ollama calls** | All inference (`llm.chat`, `llm.generate`, `llm.chat_stream`, `_call_ollama`, local planner) | **0 calls** unless `fallback_to_local=True` is explicitly enabled |
| **Privacy consent gate** | Not required | `POST /api/models/mode` rejects `mode="online"` with HTTP `400` unless `privacy_acknowledged=True` |
| **PII Redaction** | N/A (data stays on device) | Enabled by default (`pii_redaction=True`): masks CNIC (`\d{5}-\d{7}-\d`), emails, PK mobile (`+92/03xx`), and international phones while preserving PKR amounts, ISO dates, and invoice IDs |
| **Security API** (`/api/security/status`) | `never_leaves_machine: true` | `never_leaves_machine: false` with explicit cloud provider & PII redaction summary |
| **Embeddings & Vector DB** | Local HuggingFace (`HF_HUB_OFFLINE=1`) + local ChromaDB | Same — local embeddings & local ChromaDB (never sent to cloud embedding APIs) |

---

## 5. Provider Configuration & REST Endpoints

### Supported Providers (`backend/app/core/online_llm.py`)

| Provider ID | Label | Base URL | Verified Default Model | Env Var Fallbacks |
|---|---|---|---|---|
| `gemini` | Google Gemini (AI Studio) | `https://generativelanguage.googleapis.com/v1beta/openai` | `gemini-3.1-flash-lite` | `KONNECT_GEMINI_API_KEY`, `GEMINI_API_KEY`, `GOOGLE_API_KEY` |
| `groq` | Groq (Ultra-Fast) | `https://api.groq.com/openai/v1` | `qwen/qwen3.8-27b` | `KONNECT_GROQ_API_KEY`, `GROQ_API_KEY` |
| `openrouter` | OpenRouter | `https://openrouter.ai/api/v1` | `meta-llama/llama-3.3-70b-instruct:free` | `KONNECT_OPENROUTER_API_KEY`, `OPENROUTER_API_KEY` |
| `openai` | OpenAI | `https://api.openai.com/v1` | `gpt-4o-mini` | `KONNECT_OPENAI_API_KEY`, `OPENAI_API_KEY` |
| `custom` | Custom OpenAI-Compatible | User-supplied | User-supplied | `KONNECT_ONLINE_API_KEY`, `OPENAI_API_KEY` |

**API Key Resolution Order** (`OnlineLLMManager._resolve_api_key_for_provider`):
1. Encrypted vault key saved via UI (`online_llm_settings.json` → `source: "vault"`).
2. Pydantic `settings.<provider>_api_key` loaded from `backend/.env` / `backend/asaan-pilot.env` (`source: "env"`).
3. `os.environ` or direct `.env` parse (`source: "env"`).
4. Otherwise `(None, "none")`.

**REST Endpoints**:
- `GET /api/models/online` — Returns current mode, active provider/model, masked key hints (`••••Crsg`), and all provider presets (never exposes raw secrets).
- `POST /api/models/mode` — Body `{"mode": "offline"|"online", "privacy_acknowledged": true}` switches inference mode.
- `POST /api/models/online/config` — Saves provider, model, base URL, encrypted API key (or `clear_api_key: true`), `fallback_to_local`, and `pii_redaction`.
- `POST /api/models/online/test` — Sends a live test prompt (`max_tokens: 64`) and returns `{ok, provider, model, latency_ms, reply, error}`.
- `GET /api/security/status` — Reflects live `never_leaves_machine` boolean and summary.
- `POST /api/chat` and `POST /api/chat/stream` — Automatically dispatch through `RAGChat._try_online_router()` when Online Mode is active.

---

## 6. Chronological Iteration Log (Bugs Found & Fixes Applied)

Every iteration below was driven by **live end-to-end testing** against the running FastAPI backend (`http://127.0.0.1:8760`), real cloud APIs, and the Asaan POS SQLite database (`sales.sqlite3`, `inventory.sqlite3`).

### Iteration 1 — Live Provider Endpoint Verification (`online_llm.py`, `ModelSettings.tsx`)
- **Symptoms observed**:
  1. Calling `POST /api/models/online/test` with `{"provider": "groq"}` sent `model="gemini-2.5-flash"` to Groq and failed with `404`.
  2. Live Gemini AI Studio returned `404` for `gemini-2.5-flash` (deprecated for new users); live Groq returned `404` for `llama-3.3-70b-versatile`.
  3. Reasoning models (`gemini-3-flash-preview`, `openai/gpt-oss-120b`) returned empty `reply=""` because `test_connection()` capped `max_tokens: 8`.
  4. `KONNECT_OPENROUTER_API_KEY` returned `401 Missing Authentication header` (key in `.env` lacked the required `sk-or-v1-` prefix).
- **Fixes**:
  - Fixed `OnlineLLMManager._resolve_endpoint()` (`backend/app/core/online_llm.py`) so saved `self._state["model"]` and `self._state["base_url"]` are ONLY used when `eff_provider == saved_provider`; otherwise it uses the target provider's `default_model` and `base_url`.
  - Queried live `/models` endpoints on Gemini & Groq and updated presets in `ONLINE_PROVIDERS` and `ModelSettings.tsx` to verified live models (`gemini-3.1-flash-lite`, `qwen/qwen3.8-27b`, `openai/gpt-oss-120b`, `openai/gpt-oss-20b`).
  - Increased `test_connection()` `max_tokens` from `8` → `64`.

### Iteration 2 — Full Offline/Online Separation Audit (`dynamic_sql_analyst.py`, `chat.py`)
- **Symptoms observed**:
  - Codebase-wide audit for `ollama_host` / `/api/generate` found two paths bypassing `llm.is_online_mode()`:
    1. `dynamic_sql_analyst._call_ollama()` posted directly to `settings.ollama_host/api/generate` even though `_select_rewriter_model()` returned the cloud model name.
    2. `RAGChat._llm_rewrite_with_context()` posted directly to `settings.ollama_host/api/generate` for multi-turn rewrites.
- **Fixes**:
  - Updated `_call_ollama()` (`backend/app/analytics/dynamic_sql_analyst.py`) and `_llm_rewrite_with_context()` (`backend/app/rag/chat.py`) to delegate to `llm.generate(...)` whenever `llm.is_online_mode()` is `True`.
  - Added regression tests confirming Offline Mode never instantiates cloud `httpx.Client`.

### Iteration 3 — Analytical Queries Returning Wrong Unfiltered Totals (`chat.py`, `dynamic_sql_analyst.py`)
- **Symptoms observed**:
  - Asking `"what is the revenue of the 9th month?"` and `"compare the revenue of 8th and 9th month"` in Online Mode both returned `Total sales amount: 448,106.75` (the unfiltered grand total!) without calling Groq.
  - Even after routing to Groq, the legacy local-3B SQL prompt was **3,343 input tokens**, immediately tripping Groq's free-tier **7,000 ITPM** limit (`429`) on back-to-back queries and silently falling back to the wrong offline total.
- **Fixes**:
  - Routed analytical queries in Online Mode to cloud Text-to-SQL with a compact ~800-token cloud SQL prompt (~4× token reduction).
  - Stopped silent fallthrough on cloud API errors so `429`/`401` errors surface clearly instead of returning wrong unfiltered totals.
- **Live result**: `"9th month"` → `118,805` (`1.99s`); `"compare 8th and 9th month"` → `2026-08: 198,585`, `2026-09: 118,805` (`3.51s`).

### Iteration 4 — Casual Phrasing & Typos Falling into 5-Chunk Vector RAG (`chat.py`)
- **Symptoms observed**:
  - Asking `"which product is the hotest seller?"` was classified as `rag` by the offline keyword router because `"hotest seller"` didn't match strict keywords. Vector RAG retrieved 5 random chunks without sales volume and falsely answered *"The connected data sources do not contain sales volume or revenue records by product."*
- **Fix**:
  - Routed structured-scope data questions to SQL in Online Mode instead of 5-chunk vector RAG.
- **Live result**: `"which product is the hotest seller?"` → `Glucophage 500mg Tablets` (22 units, `1.17s`), `"which product is sold the least?"` → `CaC 1000 Plus Effervescent Tablets (Mango)` (1 unit, `1.01s`) — both verified 100% against `sales.sqlite3`.

### Iteration 5 — Ambiguous Subjective Queries Returning `UNSUPPORTED` Instead of Tabular `CLARIFY`
- **Symptoms observed**:
  - Asking `"Which are my best suppliers?"` returned `The selected data cannot answer this request: supplier performance metric` (and after first prompt tweak, leaked raw SQL like `(SUM of TOTAL in inventory.tbl_14)`).
- **Fix**:
  - Instructed online clarification replies to output a 1-line plain-English question + clean Markdown table (`| # | Metric | Description |`) with **zero** raw SQL, `tbl_*` names, or raw column names.

### Iteration 6 — Multi-Turn Clarification Follow-Up (`"1"`) Looping & Inventory Role Hints Bug (`chat.py`, `dynamic_sql_analyst.py`)
- **Symptoms observed**:
  1. Replying `"1"` to the 4-option supplier table re-asked the same clarification question because assistant history was truncated at 240 chars and the re-clarify rule fired again.
  2. Once `"1"` did execute SQL, Groq queried `sales.tbl_21.CUSTOMER` as `SUPPLIER_NAME` because `_role_hints_for_db("inventory")` returned `{}` (an exception inside `saved` profile lookup jumped to `except Exception: return {}`, skipping the `ASAAN["inventory"]` fallback!).
- **Fixes**:
  - Added a 0ms deterministic clarification-table option resolver in `_rewrite_follow_up()` and bumped assistant history truncation from 240 → 800 chars.
  - Wrapped the saved-profile lookup in `_role_hints_for_db()` (`backend/app/analytics/dynamic_sql_analyst.py`) in its own `try/except` so `ASAAN["inventory"]` role hints (`tbl_14` purchase headers, `tbl_5` suppliers) always load.
  - Increased online schema pruning budget (`max_tables=12`).
- **Live result**: Turn 1 `"Which are my best suppliers?"` → Markdown table; Turn 2 `"1"` → `SELECT VENDOR_ID, SUM(TOTAL) FROM inventory.tbl_14 ...` returning all 23 suppliers (Top: Vendor 19, `316,457.81`).

### Iteration 7 — Replacing Hardcoded Online Routing with Single-Pass Unified LLM Router (`online_router.py`, `chat.py`)
- **Symptoms observed**:
  - Asking `"what other complex analytical questions can you answer?"` slipped past regex exclusions and forced Groq to execute a random SQL query on `tbl_10`.
- **Architectural Fix**:
  - Created [`backend/app/core/online_router.py`](../backend/app/core/online_router.py) and wired `RAGChat._try_online_router()` into the top of `ask()` and `ask_stream()` (right after DRAP and protected-question safety guards, before any offline regex router).
  - Reverted `_try_pharmacy_priority_sql()` back to clean offline-only.
  - Tuned `num_predict: 380` on the router call to respect Groq's 1,000 OTPM free-tier limit.
- **Live result**: `"what other complex analytical questions can you answer?"` → tailored schema-grounded pharmacy analytical suggestions (`1.95s`, `action: chat`, zero random SQL).

### Iteration 8 — Dynamic Trend & Strategy Insight Synthesis (`online_router.py`)
- **Symptoms observed**:
  - Asking `"Monitor Monthly Sales Trends to spot seasonal patterns and adjust purchasing strategies accordingly."` returned only the raw 4-month table with no written trend analysis or purchasing recommendations.
- **Fix**:
  - Added dynamic `"needs_insight": true | false` to the single-pass JSON schema.
  - Added `_synthesize_sql_insight()` (`num_predict: 340`, `temperature: 0.2`) which runs **only** when `needs_insight` is `true` and SQL returned rows, appending a grounded **Key Insights & Recommendations** section (3 concise bullets referencing exact numbers and flagging partial periods like `2026-10` ending Oct 2).
- **Live result**: Returned exact 4-month table + 3 grounded bullets (August +56% surge, September -40% dip, October partial-month caveat) in `2.15s`.

### Iteration 9 — General Database Questions Losing Core Tables During Schema Pruning (`dynamic_sql_analyst.py`, `online_router.py`)
- **Symptoms observed**:
  - Asking `"how many months of data do I have in this database?"` failed with `no such column: TRANSACTION_DATE`.
  - Root cause: `_prune_schema_for_question()` scored 0 keyword hits and fell back alphabetically to the first 3 tables (`tbl_1`, `tbl_10`, `tbl_11`), dropping `sales.tbl_21` (`TIME_STAMP`).
- **Fixes**:
  - Updated `_prune_schema_for_question()` (`backend/app/analytics/dynamic_sql_analyst.py`) to always retain core fact/dated tables (`sales_headers`, `sales_lines`, `purchase_headers`, `inventory`, `suppliers`, `products`, and tables with date columns) up to `max_tables`.
  - Updated `online_router.py` SQL self-repair retry to pass `full_schema` (up to 6,000 chars) instead of `pruned_schema`.
- **Live result**: `"how many months of data do I have in this database?"` → `months count: 4` (`1.32s`, `Period: 2026-07-04 to 2026-10-02 | Source: tbl_21`).

---

## 7. 15-Question Live Benchmark & Known Remaining Items

Tested live against Asaan POS (`sales.sqlite3` + `inventory.sqlite3`) via `POST /api/chat` on **Groq (`qwen/qwen3.8-27b`)**:

- **Overall Factual Accuracy**: **14 / 15 (93.3%)**
- **Average Response Latency**: **1.16s** (1.0s on scalar/ranking queries, 2.76s on cross-DB trend + insight synthesis)

| # | Type | Ground Truth | Online Result | Verdict |
|---|---|---|---|---|
| 1 | Scalar Total KPI | `448,106.75` | `448,106.75` (`1.00s`) | EXACT |
| 2 | Invoice Count | `130` | `130` (`0.86s`) | EXACT |
| 3 | Average Metric | `3,446.97` | `3,446.97` (`0.91s`) | EXACT |
| 4 | Ordinal Month Filter (`8th month`) | `198,585` | `198,585` (`1.13s`) | EXACT |
| 5 | Two-Month Comparison (`Aug vs Sep`) | `198,585` vs `118,805` | `198,585` vs `118,805` (`1.10s`) | EXACT |
| 6 | Top-3 Products by Revenue | Jardiance `36,400`, Lantus `27,000`, Janumet `20,650` | Exact match (`1.10s`) | EXACT |
| 7 | Top-1 Product by Units | Glucophage 500mg (`22`) | Glucophage 500mg (`22`, `0.97s`) | EXACT |
| 8 | Bottom-1 Product by Revenue | Panadol Extra (`6`) | Panadol Extra (`6`, `1.21s`) | EXACT |
| 9 | Payment Method Breakdown | Cash `223,956.75`, JazzCash `99,420`, CC `67,970`, EasyPaisa `56,760` | Exact 4 rows + counts (`1.00s`) | EXACT |
| 10 | Top Product Category | Antidiabetic (`142,565`) | Antidiabetic (`142,565`, `1.02s`) | EXACT |
| 11 | Cross-DB Purchase Spend | `3,147,306.53` | `3,147,306.53` (`0.94s`) | EXACT |
| 12 | Top Customer by Spend | Walk-in Cash Customer (`28,454`) | Walk-in Cash Customer (`448,106.75`, `1.11s`) | **MISS** (bad `tbl_8` join) |
| 13 | Trend + Purchasing Strategy | 4 sales months + purchases + insights | Exact `FULL OUTER JOIN` + 3 grounded bullets (`2.76s`) | EXACT |
| 14 | Ambiguous Subjective (`best suppliers`) | Tabular clarification | 4-option Markdown table (`1.24s`) | EXACT |
| 15 | Out-of-Scope (`weather in Lahore`) | Fail-closed refusal | Clean `unsupported` refusal (`1.19s`) | EXACT |

### Known Remaining Items (Backlog for Next Iteration)
1. **Q12 Customer Join Rule (`backend/app/core/online_router.py`)**: Add a 1-line SQL rule: *"Never JOIN `inventory.tbl_8` when `sales.tbl_21.CUSTOMER` already contains the customer name."* (Brings benchmark to **15/15 = 100%**).
2. **Cosmetic Chat UI Labels (`desktop/src/pages/Chat.tsx` / `LiteChat.tsx`)**: When Online Mode is active, the top-left model dropdown still displays the local Ollama model (`qwen2.5:1.5b`) and the input footer still displays `Local AI · 100% offline & private` (the backend ignores the local model and correctly routes to the online provider).
3. **OpenRouter `.env` Key**: `KONNECT_OPENROUTER_API_KEY` in `backend/.env` must start with `sk-or-v1-` for OpenRouter authentication to succeed.
4. **Groq Free-Tier Rate Limits**: `qwen/qwen3.8-27b` on Groq's free tier has 7,000 ITPM / 1,000 OTPM limits. For heavy rapid-fire automated benchmarking, switch to Gemini (`gemini-3.1-flash-lite`) or pace calls by ~4–10s.

---

## 8. Testing & Verification Playbook

### Run Unit & Isolation Tests (10 tests)
```powershell
cd llm-Konnect\backend
.\venv\Scripts\python.exe -m pytest tests/test_online_llm_mode.py -v
```

### Start Backend & Frontend Locally
```powershell
# Terminal 1 — FastAPI Backend (http://127.0.0.1:8760)
cd llm-Konnect\backend
.\venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8760

# Terminal 2 — Vite Frontend (http://127.0.0.1:5173)
cd llm-Konnect\desktop
npm run dev
```

### Quick Live Endpoint Sanity Checks
```powershell
# Check detected .env keys & active online config (no secrets exposed)
Invoke-RestMethod http://127.0.0.1:8760/api/models/online

# Test connectivity to Groq or Gemini
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8760/api/models/online/test -ContentType "application/json" -Body '{"provider":"groq"}'

# Check privacy / egress status
Invoke-RestMethod http://127.0.0.1:8760/api/security/status
```
