# LLM-Konnect — Master Architecture Index (AI Agent & Developer Guide)

> **Start here** if you are an AI coding assistant or developer onboarding onto LLM-Konnect.  
> This document maps every subsystem, API router, frontend page, storage location, and documentation file in the repository so you can locate the exact file to inspect or modify without guesswork.

---

## 1. System Overview

LLM-Konnect is a **privacy-first, hybrid-AI Business Intelligence desktop application** (FastAPI + Python backend, React/TypeScript + Tauri desktop frontend) built for **Pharmacy POS** and **E-Commerce** domains.

### Core Invariants (Never Break These)
1. **"Code computes. The LLM narrates. A verifier checks."** — Every financial total, count, average, forecast, and KPI is computed deterministically via Python/Pandas or read-only SQLite SQL (`_execute_readonly_sql`), never by LLM mental math.
2. **Strict Offline / Online Separation**:
   - **Offline Mode (default)**: 100% on-device Ollama (`127.0.0.1:11434`), **0% cloud egress**, local HuggingFace embeddings (`HF_HUB_OFFLINE=1`), local offline neural TTS (`piper-tts` / `mms-tts-urd-latin`), local CPU `whisper.cpp` STT, local AES-256-GCM encryption at rest.
   - **Online Mode (seamless switch in Settings)**: Uses OpenAI-compatible cloud APIs (`gemini`, `groq`, `openrouter`, `openai`, `custom`) via a single-pass LLM router (`online_router.py` / `ecommerce_online_router.py`), Online Dynamic Report Engine (`online_report.py`), and natural conversational neural TTS (`edge-tts` English + Pakistani Urdu), with PII redaction on by default, while keeping all files, databases, embeddings, STT audio, and SQLite execution 100% local.
3. **Domain Isolation**: `pharmacy` and `ecommerce` sources, sessions, Chroma partitions, and schema packs are strictly isolated via `app/ingestion/domain_scope.py` (`require_source_domain`).
4. **Encryption at Rest**: Uploaded files, chat sessions, saved connector credentials, and cloud API keys are encrypted with AES-256-GCM using the local vault key (`data/.vault_key`) via `app/security/crypto.py`.

---

## 2. Backend Module Map (`backend/app/`)

| Subsystem | Directory / Key Files | Responsibility | Detailed Doc |
|---|---|---|---|
| **App Entry & Middleware** | `app/main.py`, `app/core/config.py`, `app/core/workload.py` | FastAPI lifespan (embedding warmup, Ollama auto-start, `sync_worker`, `home_worker`, speech shutdown), CORS, admission control, `KONNECT_*` settings from `backend/.env` | [LOCAL_LLM_INFERENCE_MODULE.md](LOCAL_LLM_INFERENCE_MODULE.md) |
| **Offline Local LLM** | `app/core/llm.py`, `app/core/embedding_warmup.py` | Shared `llm = LLMService()` singleton, Ollama management (pull/load/unload/switch/hardware detection), readiness report | [LOCAL_LLM_INFERENCE_MODULE.md](LOCAL_LLM_INFERENCE_MODULE.md) |
| **Online Cloud LLM & Router** | `app/core/online_llm.py`, `app/core/online_router.py` | Universal OpenAI-compatible client, AES-encrypted API keys, PII redaction, Single-Pass Unified JSON Router (`sql` / `clarify` / `chat` / `rag` / `unsupported`) + grounded insight synthesis | [ONLINE_LLM_MODE_ARCHITECTURE.md](ONLINE_LLM_MODE_ARCHITECTURE.md) |
| **RAG Chatbot & Sessions** | `app/rag/chat.py`, `router.py`, `intent.py`, `history.py`, `customer_purchase.py`, `semantic_router.py`, `ecommerce_chat.py`, `ecommerce_online_router.py`, `ecommerce_planner.py`, `models.py` | End-to-end `ask()` & `ask_stream()`, safety rails, isolated E-Commerce chat pipeline, multi-turn scope-aware history, Roman Urdu normalization | [RAG_CHATBOT.md](RAG_CHATBOT.md) |
| **Speech & Voice Mode** | `app/speech/stt.py`, `tts.py`, `models.py`, `audio.py`, `text_clean.py`, `transliterate.py` | CPU-only local `whisper.cpp` STT (English/Urdu) + Dual-Mode Neural TTS (Online `edge-tts` English & Pakistani Urdu with Roman Urdu transliteration; Offline `piper-tts`, `kokoro-onnx`, `mms-tts-urd-latin`, Windows SAPI5, `eSpeak NG`) | [SPEECH_AND_VOICE_MODULE.md](SPEECH_AND_VOICE_MODULE.md), [OFFLINE_SPEECH_SETUP.md](OFFLINE_SPEECH_SETUP.md) |
| **Analytics & Dynamic SQL** | `app/analytics/kpi.py`, `engine.py`, `dynamic_sql_analyst.py`, `sql_reasoning.py`, `tabular_formatter.py`, `capability_service.py`, `asaan_pos.py`, `fine_tuned_chat.py`, `forecast.py`, `planner_contracts.py`, `domains/pharmacy*.py`, `domains/ecommerce.py` | Deterministic KPI engine, read-only Text-to-SQL over SQLite/CSV/Excel, period comparisons, forecasting, Markdown table formatting | [ANALYTICS.md](ANALYTICS.md) |
| **Home / Executive Overview v2** | `app/home/builder.py`, `worker.py`, `store.py`, `revisions.py`, `service.py`, `routes.py`, `contention.py` | Background materialized SQLite facts (`data/storage/home_facts/*.sqlite3`), dashboard overview caching, foreground chat/report contention tracker | [ANALYTICS.md](ANALYTICS.md) |
| **Data Connectors** | `app/connectors/base.py`, `csv_excel.py`, `json.py`, `sql.py`, `shopify.py`, `tally.py`, `credentials.py`, `watcher.py` | Read CSV/Excel/JSON/SQLite/PostgreSQL/MySQL/MSSQL/Shopify/Tally; encrypted credential store | [CONNECTORS.md](CONNECTORS.md) |
| **Schema Mapping & Validation** | `app/schema/canonical.py`, `mapper.py`, `normalize.py`, `validate.py`, `domain.py`, `pharmacy.py`, `ecommerce.py`, `profile.py`, `relational_review.py`, `file_analytics_review.py` | Rule-based header mapping, type normalization, vectorized validation, persisted mapping profiles, relational/file analytics review | [SCHEMA.md](SCHEMA.md), [VALIDATION.md](VALIDATION.md), [SCHEMA_MAPPING_AND_VALIDATION_MODULE.md](SCHEMA_MAPPING_AND_VALIDATION_MODULE.md) |
| **Knowledge Base & Ingestion** | `app/ingestion/store.py`, `chroma_process.py`, `chroma_metadata.py`, `registry.py`, `safety.py`, `sync_worker.py`, `domain_scope.py` | Isolated ChromaDB worker, `intfloat/multilingual-e5-small` embeddings, row/text chunking, atomic replacement rollback, live SQL sync | [KNOWLEDGE_BASE.md](KNOWLEDGE_BASE.md) |
| **Anomaly Detection** | `app/anomaly/detectors.py`, `explainer.py`, `service.py`, `models.py` | Deterministic outlier/variance/expiry/margin detectors + LLM explanation via `llm.chat()` | [ANALYTICS.md](ANALYTICS.md) |
| **Dual-Mode Dynamic Reports** | `app/reporting/blueprint.py`, `planner.py`, `online_report.py`, `report.py`, `narrative.py`, `verifier.py`, `grounding.py`, `charts.py`, `pdf_report.py`, `models.py` | Offline Dynamic Planner + Online LLM Dynamic Report Engine, Matplotlib charts, HTML & ReportLab PDF publication renderer, deterministic numeric claim verifier | [REPORTING.md](REPORTING.md) |
| **DRAP Regulatory** | `app/regulatory/drap_service.py`, `drap_store.py`, `drap_sync.py`, `mrp_comparison.py`, `normalization.py`, `pdf_ocr.py`, `seed/drap_seed.sqlite3` | Deterministic Pharmacy DRAP recall batch cross-check, MRP overpricing audit, local SQLite/FTS5 cache, PDF/OCR sync | [DRAP_REGULATORY_MODULE.md](DRAP_REGULATORY_MODULE.md) |
| **Language & Vocabulary** | `app/language/roman_urdu.py`, `pharmacy_vocabulary.py` | Roman Urdu intent normalization & pharmacy domain synonym mapping | [RAG_CHATBOT.md](RAG_CHATBOT.md) |
| **Security & Crypto** | `app/security/crypto.py`, `app/api/security.py` | AES-256-GCM encryption/decryption for files, strings, sessions, credentials, and API keys | [ONLINE_LLM_MODE_ARCHITECTURE.md](ONLINE_LLM_MODE_ARCHITECTURE.md) |

---

## 3. FastAPI Router Inventory (`backend/app/api/`)

| Router File | URL Prefix | Main Endpoints |
|---|---|---|
| `main.py` | `/` | `GET /api/health`, `GET /api/ollama/status`, `GET /api/domains` |
| `api/models.py` | `/api/models` | `GET /`, `GET /online`, `POST /mode`, `POST /online/config`, `POST /online/test`, `GET /readiness`, `POST /embeddings/warmup`, `GET /hardware`, `POST /select`, `POST /load`, `POST /unload`, `POST /pull` |
| `api/chat.py` | `/api/chat` | `POST /`, `POST /stream`, `GET /models`, `GET /suggestions`, `GET /sessions`, `GET /sessions/{id}`, `POST /sessions/{id}/save`, `DELETE /sessions/{id}` |
| `api/speech.py` | `/api/speech` | `GET /capabilities`, `POST /config`, `POST /transcribe`, `POST /synthesize`, `POST /warmup` |
| `api/kb.py` | `/api/kb` | `GET /stats`, `GET /sources`, `POST /ingest-database`, `POST /search`, `DELETE /sources/{id}` |
| `api/files.py` | `/api/files` | File upload, preview, mapping suggestion/confirmation, validation, cleaning, import |
| `api/analytics.py` | `/api/analytics` | KPI computation, trends, forecasting, expiry risk, pharmacy/e-commerce breakdowns |
| `api/anomaly.py` | `/api/anomaly` | Run anomaly scan, list anomalies, explain anomaly |
| `api/report.py` | `/api/report` | `POST /generate` (dynamic offline/online), `GET /progress/{generation_id}`, `GET /download/{filename}`, saved report history |
| `api/security.py` | `/api/security` | `GET /status`, `POST /encrypt-all` |
| `api/regulatory.py` | `/api/regulatory` | `GET /drap/status`, `POST /drap/sync` |
| `home/routes.py` | `/api/home` | `GET /catalog`, `GET /overview`, materialization status |

---

## 4. Frontend Map (`desktop/src/`)

- **Shell & Modes**: `Shell.tsx` switches between **Pro Mode** (`pages/Dashboard.tsx`, `Chatbot.tsx`, `ConnectSource.tsx`, `UploadedFiles.tsx`, `Anomalies.tsx`, `WeeklyReport.tsx`) and **Lite Mode** (`components/lite/LiteDashboard.tsx`, `LiteChat.tsx`, `LiteConnect.tsx`, `LiteFiles.tsx`, `LiteReport.tsx`).
- **Context State**: `AuthContext.tsx`, `UserContext.tsx` (active domain + lite/pro mode), `ChatContext.tsx`, `FileContext.tsx`, `ReportContext.tsx`, `SpeechContext.tsx`.
- **Voice & Read-Aloud UI**: `components/chat/VoiceControls.tsx`, `components/chat/VoiceModeDock.tsx`, `components/settings/SpeechSettings.tsx` (English + Urdu/Roman Urdu voice selectors & Whisper STT settings), `utils/audioCapture.ts`, `utils/speechText.ts`.
- **Regulatory UI**: `components/regulatory/DrapSafetyCard.tsx` (DRAP sync status & one-click update).
- **Settings & Inference Mode UI**: `components/settings/ModelSettings.tsx` (seamless Offline Ollama ↔ Online Cloud API toggle, provider/model config, connection test), `components/settings/AdvancedSection.tsx`, `components/common/InferenceModeBadge.tsx` (`Online · <Provider>` vs `Offline · Local`), `components/auth/SecuritySettingsTab.tsx`.
- **API Helper**: `utils/api.ts` (`apiFetch` pointing to `http://127.0.0.1:8760`).

---

## 5. Runtime Storage & Configuration Paths

| Path | Contents |
|---|---|
| `backend/.env` | `KONNECT_GEMINI_API_KEY`, `KONNECT_GROQ_API_KEY`, `KONNECT_OPENROUTER_API_KEY`, `KONNECT_OPENAI_API_KEY`, optional `KONNECT_*` overrides |
| `backend/data/storage/model_settings.json` | Active local Ollama model |
| `backend/data/storage/online_llm_settings.json` | Online mode state, provider, model, `pii_redaction`, `fallback_to_local`, AES-encrypted API keys |
| `backend/data/storage/speech_settings.json` | Selected STT model/language/threads, `tts_voice` (English), and `tts_voice_ur` (Urdu/Roman Urdu) |
| `backend/data/storage/home_facts/*.sqlite3` | Materialized read-only SQLite databases (`sales.sqlite3`, `inventory.sqlite3`, `_tabular_cache/*.sqlite3`) |
| `backend/app/regulatory/seed/drap_seed.sqlite3` | Bundled DRAP recall/MRP regulatory seed database |
| `data/speech/` | Optional local speech assets: `bin/` (`whisper.cpp`), `models/` (`ggml-*-q5_1.bin`), `tts-piper-en/`, `tts-kokoro-en/`, `tts-mms-urd-latin/`, `espeak-ng/` |
| `backend/chroma/` | Local ChromaDB vector persistence |
| `data/uploads/` | AES-256-GCM encrypted user uploads |
| `data/.vault_key` | Local 32-byte AES-256-GCM master vault key |
| `backend/reports/` | Generated HTML & PDF reports + `.meta.json` history sidecars |

---

## 6. Documentation Directory Index (`docs/`)

| Document | Topic |
|---|---|
| [ARCHITECTURE_INDEX.md](ARCHITECTURE_INDEX.md) | This master index |
| [ONLINE_LLM_MODE_ARCHITECTURE.md](ONLINE_LLM_MODE_ARCHITECTURE.md) | Online Cloud Mode, Single-Pass Router, PII redaction, 9-iteration log, 15-question live benchmark |
| [LOCAL_LLM_INFERENCE_MODULE.md](LOCAL_LLM_INFERENCE_MODULE.md) | Module 6.1 — Local Ollama inference, hardware detection, readiness, dual-mode dispatch |
| [CONNECTORS.md](CONNECTORS.md) | Module 6.2 — Data connectors (CSV/Excel/JSON/SQL/Shopify/Tally) & credential encryption |
| [DATA_CONNECTOR_TESTING.md](DATA_CONNECTOR_TESTING.md) | Repeatable connector HTTP/ODBC regression tests |
| [SCHEMA.md](SCHEMA.md) | Module 6.3A — Canonical schema, header mapping, normalization, domain packs |
| [VALIDATION.md](VALIDATION.md) | Module 6.3B — Deterministic validation rules, verdicts, cleaning |
| [SCHEMA_MAPPING_AND_VALIDATION_MODULE.md](SCHEMA_MAPPING_AND_VALIDATION_MODULE.md) | End-to-end 6.3 verification & relational/file review workflow |
| [KNOWLEDGE_BASE.md](KNOWLEDGE_BASE.md) | Module 6.4 — ChromaDB process isolation, e5 embeddings, chunking, rollback, live sync |
| [RAG_CHATBOT.md](RAG_CHATBOT.md) | Module 6.5 — Dual-mode chat pipeline, isolated E-Commerce RAG, streaming NDJSON, safety rails, multi-turn memory |
| [ANALYTICS.md](ANALYTICS.md) | Module 6.6 & 6.7 — KPI Engine, Dynamic Text-to-SQL, Forecasting, Home v2, Anomalies |
| [REPORTING.md](REPORTING.md) | Module 6.8 — Dual-Mode Dynamic Verified Report Generator (Offline Planner + Online AI Engine + Verifier) |
| [SPEECH_AND_VOICE_MODULE.md](SPEECH_AND_VOICE_MODULE.md) | Speech Input (Whisper.cpp STT), Dual-Mode Neural Read-Aloud (English + Urdu/Roman Urdu), Hands-Free Voice Mode |
| [OFFLINE_SPEECH_SETUP.md](OFFLINE_SPEECH_SETUP.md) | Pinned checksums, standard & air-gapped setup for Whisper, Piper, MMS-TTS, and eSpeak NG |
| [DRAP_REGULATORY_MODULE.md](DRAP_REGULATORY_MODULE.md) | Pharmacy DRAP recall cross-check, MRP overpricing audit, local SQLite/FTS5 cache & sync |
| [BENCHMARK_CLOUD_VS_LOCAL.md](BENCHMARK_CLOUD_VS_LOCAL.md) | Requirement R14 empirical Cloud vs. Local benchmark |
| [PHARMACY_EVALUATION.md](PHARMACY_EVALUATION.md) | Pharmacy owner holdout, retrieval ranking, and report benchmark evaluations |
| [ROADMAP.md](ROADMAP.md) | Project milestones & current implementation status |
