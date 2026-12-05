# Module 6.5 — RAG Chatbot Module Files

## Core Backend Implementation
- `backend/app/rag/chat.py` — Primary RAG & deterministic analytics orchestrator
- `backend/app/rag/ecommerce_chat.py` — Isolated e-commerce RAG & KPI chat orchestrator
- `backend/app/rag/dynamic_sql_analyst.py` — Read-only SQLite analyst over encrypted stores
- `backend/app/rag/router.py` & `intent.py` — Intent & route classification
- `backend/app/rag/history.py` — Encrypted-at-rest multi-turn session manager
- `backend/app/language/roman_urdu.py` — Roman-Urdu business query normalizer
- `backend/app/api/chat.py` — FastAPI REST & NDJSON streaming endpoints

## Desktop Frontend Implementation
- `desktop/src/pages/Chatbot.tsx` — Pro Mode RAG Chatbot UI
- `desktop/src/components/lite/LiteChat.tsx` — Lite Mode owner chat UI
- `desktop/src/components/chat/Composer.tsx` — Source scoping, voice input & mode badge
- `desktop/src/context/ChatContext.tsx` — Multi-session state & streaming client
