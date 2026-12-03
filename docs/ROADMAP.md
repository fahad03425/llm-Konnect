# LLM-Konnect — Roadmap & Implementation Status

> Updated November 2026 to reflect actual implemented subsystems across `backend/app/` and `desktop/src/`.

## Completed Milestones

| Phase | Scope | Status | Key Modules |
|---|---|---|---|
| **Module 5.1** | Local Security & AES-256-GCM Encryption at Rest | **Implemented** | `app/security/crypto.py`, `app/api/security.py`, `data/.vault_key` |
| **Module 6.1** | Local LLM Inference (Ollama) + Hardware Detection + Readiness | **Implemented** | `app/core/llm.py`, `app/api/models.py`, `ModelSettings.tsx` |
| **Online Mode** | Seamless Cloud LLM Mode (Gemini, Groq, OpenRouter, OpenAI, Custom) + Single-Pass LLM Router + PII Redaction | **Implemented** | `app/core/online_llm.py`, `app/core/online_router.py`, `InferenceModeBadge.tsx` |
| **Module 6.2** | Universal Data Connectors (CSV, Excel, JSON, SQLite/PG/MySQL/MSSQL, Shopify, Tally) | **Implemented** | `app/connectors/*` |
| **Module 6.3** | Deterministic Schema Mapping, Normalization, Validation & Review Workflows | **Implemented** | `app/schema/*`, `AnalyticsReview.tsx`, `FileAnalyticsReview.tsx` |
| **Module 6.4** | Process-Isolated ChromaDB Knowledge Base, E5 Embeddings, Atomic Rollback, Real-Time SQL Sync | **Implemented** | `app/ingestion/*`, `app/core/embedding_warmup.py` |
| **Module 6.5** | Dual-Mode RAG Chatbot (Offline + Online) + Isolated E-Commerce RAG, Roman Urdu / Urdu Support, Streaming NDJSON, Multi-Turn History | **Implemented** | `app/rag/*`, `app/language/*`, `Chatbot.tsx`, `LiteChat.tsx` |
| **Module 6.6** | Deterministic KPI Engine, Dynamic Read-Only Text-to-SQL, Forecasting, Pharmacy & E-Commerce Domain Packs, Home v2 Materialized Overview | **Implemented** | `app/analytics/*`, `app/home/*` |
| **Module 6.7** | Deterministic Anomaly Detection & Grounded Explanations | **Implemented** | `app/anomaly/*`, `Anomalies.tsx` |
| **Module 6.8** | Dual-Mode Dynamic Verified Report Generator (Offline Dynamic Planner + Online AI Dynamic Report Engine + Numeric Claim Verifier + HTML/PDF) | **Implemented** | `app/reporting/blueprint.py`, `planner.py`, `online_report.py`, `report.py`, `pdf_report.py`, `WeeklyReport.tsx`, `LiteReport.tsx` |
| **Speech & Voice Mode** | Offline CPU `whisper.cpp` STT (English & Urdu) + Dual-Mode Neural TTS (Online `edge-tts` English & Pakistani Urdu with Roman Urdu transliteration; Offline `piper-tts` & Meta MMS-TTS `mms-tts-urd-latin`) + Hands-Free Voice Mode Dock | **Implemented** | `app/speech/*`, `app/api/speech.py`, `SpeechContext.tsx`, `VoiceControls.tsx`, `VoiceModeDock.tsx`, `SpeechSettings.tsx` |
| **Regulatory & POS** | Pharmacy Expiry Analytics, Asaan POS Relational Integration, Local Fine-Tuned Planner Pilot, DRAP Recall & MRP Comparison Audit | **Implemented** | `app/regulatory/*`, `app/api/regulatory.py`, `DrapSafetyCard.tsx`, `app/analytics/asaan_pos.py`, `app/analytics/fine_tuned_chat.py` |
| **Desktop Shell** | Tauri + React Desktop App with Pro & Lite Modes, Auth/Lock Screen, Onboarding | **Implemented** | `desktop/src/*` |

## Active Polish & Future Work
- **Online SQL Q12 Customer Join Rule**: Prevent unnecessary `inventory.tbl_8` joins when `sales.tbl_21.CUSTOMER` already holds customer names (`app/core/online_router.py`).
- **Chat UI Online Labels**: Display active cloud provider/model in the Chat page model dropdown and update the footer badge when Online Mode is active.
- **Commercial Licensing / Multi-Branch Cloud Sync**: Deferred to future work.
