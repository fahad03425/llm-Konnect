# LLM-Konnect

A **privacy-first, hybrid-AI Business Intelligence desktop application** (FastAPI + Python backend, React/TypeScript + Tauri desktop frontend) built for **Pharmacy POS** and **E-Commerce** domains.

> **Core Architecture Invariant**: **Code computes. The LLM narrates. A verifier checks.**  
> Every financial total, count, margin, forecast, expiry bucket, and KPI is computed deterministically via Python/Pandas or local read-only SQLite — never by LLM mental math.

---

## Key Features

- **Strict Dual-Mode AI (Offline Local + Online Cloud)**:
  - **Offline Mode (default, 0% cloud egress)**: Runs 100% locally via Ollama (`qwen2.5:3b` / `qwen2.5:1.5b` / fine-tuned `pharmacy-planner-v13`), local `intfloat/multilingual-e5-small` embeddings, local ChromaDB, and local AES-256-GCM encryption at rest.
  - **Online Cloud Mode (seamless toggle in Settings)**: Supports **Google Gemini**, **Groq**, **OpenRouter**, **OpenAI**, and **Custom OpenAI-Compatible** endpoints via a single-pass JSON router (`online_router.py` / `ecommerce_online_router.py`) with automatic PII redaction (CNIC, email, phone numbers) while keeping all raw databases, files, embeddings, and SQLite execution 100% local (and STT audio local by default, with optional opt-in Cloud STT in Online Mode).
- **Dual-Mode Dynamic Verified Reporting (HTML & PDF)**:
  - **Offline Dynamic Planner**: Profiles available dataset dimensions, ranks sections by business urgency (expiry risk, margin/profitability, dead stock, reorder alerts, supplier concentration, refunds, fulfillment, repeat customers), generates prioritized P1/P2/P3 action plans, and omits empty sections.
  - **Online AI Dynamic Report Engine**: Generates tailored, owner-steerable (`custom_instructions`) executive report blueprints from PII-redacted ground-truth fact bundles with automatic fallback to the Offline Dynamic Planner.
  - **Numeric Claim Verifier**: Cross-checks every numeric claim against computed ground truth and embeds verifiable status badges.
- **Bilingual Voice Input, Neural Read-Aloud & Hands-Free Voice Mode (English + Urdu / Roman Urdu)**:
  - **Speech-to-Text (100% offline CPU by default; optional opt-in Cloud STT in Online Mode)**: `whisper.cpp` (`v1.9.2`) with multilingual Q5 models (`small-q5_1`, `base-q5_1`, `large-v3-turbo-q5_0`, `tiny-q5_1`).
  - **Dual-Mode Neural Text-to-Speech**:
    - *Online Mode*: Conversational neural voices via `edge-tts` — English (`en-US-AvaMultilingualNeural`, `en-US-AndrewMultilingualNeural`, `en-GB-SoniaNeural`) and Pakistani Urdu (`ur-PK-UzmaNeural`, `ur-PK-AsadNeural`) with Roman Urdu → Urdu script transliteration that preserves English medicine/brand names and numbers.
    - *Offline Mode*: Local neural English via `piper-tts` (`en_US-lessac-medium.onnx`, fallback Windows SAPI5) and local neural Roman Urdu via Meta MMS-TTS (`mms-tts-urd-latin`, fallback `eSpeak NG`).
- **Domain-Isolated Pharmacy & E-Commerce Analytics**:
  - Strict domain isolation (`pharmacy` vs. `ecommerce`) across files, chat sessions, ChromaDB partitions, and reports.
  - Universal connectors: CSV, Excel (`.xlsx`/`.xls`), JSON, SQLite, PostgreSQL, MySQL, MSSQL, Shopify, and Tally.
  - Deterministic schema mapping, validation, anomaly detection, forecasting, Home v2 materialized overview, and **DRAP (`dra.gov.pk`)** regulatory recall cross-checking & MRP overpricing audits.
- **Pro & Lite Desktop Modes**: Full analytical workspace (Pro Mode) and simplified owner interface (Lite Mode) with local auth/lock screen and AES-256-GCM encrypted storage.

---

## AI Agent / Automated Setup Checklist

> **For AI coding agents (Antigravity, Claude Code, Cursor, Codex, etc.):** Execute Steps 1–7 below in order from the repository root (`llm-Konnect/`). Use `;` instead of `&&` on Windows PowerShell 5.1. Do **not** skip creating the virtual environment at `backend/venv` — launcher scripts (`scripts/run_desktop.ps1`, `scripts/test-backend.ps1`) look specifically for `backend/venv/Scripts/python.exe`.

1. Verify prerequisites (`python --version`, `node --version`, `npm --version`, `ollama --version`).
2. Create Python venv at **`backend/venv`** and install `backend/requirements.txt`.
3. Install desktop frontend npm packages in **`desktop/`**.
4. Pre-cache the offline HuggingFace embedding model (`intfloat/multilingual-e5-small`) with `HF_HUB_OFFLINE=0`.
5. Pull local Ollama model(s) (`qwen2.5:3b`, optionally `qwen2.5:1.5b`) and optionally set up `pharmacy-planner-v13`.
6. Provision Speech & Voice Mode assets (`scripts/setup_speech.ps1` + Piper English ONNX + Meta MMS-TTS Roman Urdu).
7. Run the verification commands in [Verification & Running Tests](#verification--running-tests) to confirm backend pytest suites (including speech/TTS) and the `desktop` production build all pass.

---

## Prerequisites

Install these tools before running setup:

| Tool | Required Version | Notes | Download |
|---|---|---|---|
| **Python** | `3.10` – `3.13` (recommended `3.12` / `3.13`) | Used to create `backend/venv` | [python.org](https://www.python.org/downloads/) |
| **Node.js & npm** | Node `20.19+` or `22.12+` | Required by Vite 8 (`^8.2.0`) to build and run the React/Vite/Tauri UI | [nodejs.org](https://nodejs.org/) |
| **Ollama** | Latest | Required for Offline Local LLM Mode | [ollama.com](https://ollama.com/) |
| **Git** | Latest | Cloning the repository | [git-scm.com](https://git-scm.com/) |
| **Rust / Cargo** *(optional)* | Latest stable | Only needed if compiling native Tauri installers (`npm run tauri build`); not needed for `npm run dev` or `scripts/run_desktop.ps1` | [rustup.rs](https://rustup.rs/) |

---

## Step-by-Step First-Time Setup

### Step 1: Clone the Repository

```bash
git clone https://github.com/fahad03425/llm-Konnect.git
cd llm-Konnect
```

---

### Step 2: Python Virtual Environment & Backend Dependencies

> **Important:** Create the virtual environment at **`backend/venv`** (not root `.venv`) so `scripts/run_desktop.ps1` and `scripts/test-backend.ps1` auto-detect it immediately.

Copy the environment template if you want custom settings (optional — defaults work out of the box):
```powershell
Copy-Item .env.example backend\.env
```

**Windows (PowerShell):**
```powershell
python -m venv backend\venv
.\backend\venv\Scripts\python.exe -m pip install --upgrade pip
.\backend\venv\Scripts\python.exe -m pip install -r backend\requirements.txt
```

**macOS / Linux:**
```bash
python3 -m venv backend/venv
./backend/venv/bin/python -m pip install --upgrade pip
./backend/venv/bin/python -m pip install -r backend/requirements.txt
```

This installs all core backend packages: FastAPI, Uvicorn, Pydantic Settings, Pandas, OpenPyXL/xlrd, SQLAlchemy + PostgreSQL/MySQL/ODBC drivers, scikit-learn, statsmodels, Ollama client, `sentence-transformers`, `chromadb`, Matplotlib, Plotly, Jinja2, ReportLab, `cryptography` (AES-256-GCM), `httpx`, PyMuPDF, RapidOCR (DRAP PDF OCR), `edge-tts`, `piper-tts`, `scipy`, `pytest`, and `ruff`.

---

### Step 3: Desktop Frontend Dependencies

```powershell
cd desktop
npm install
cd ..
```

---

### Step 4: Pre-Cache Offline Embedding Model (`intfloat/multilingual-e5-small`)

Because `backend/app/core/config.py` forces `HF_HUB_OFFLINE=1` at runtime so offline startups never hang on network checks, pre-download the multilingual embedding model once while online:

**Windows (PowerShell):**
```powershell
$env:HF_HUB_OFFLINE = "0"; $env:TRANSFORMERS_OFFLINE = "0"
.\backend\venv\Scripts\python.exe -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('intfloat/multilingual-e5-small'); print('Embedding model cached OK')"
Remove-Item Env:HF_HUB_OFFLINE, Env:TRANSFORMERS_OFFLINE -ErrorAction SilentlyContinue
```

**macOS / Linux:**
```bash
HF_HUB_OFFLINE=0 TRANSFORMERS_OFFLINE=0 ./backend/venv/bin/python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('intfloat/multilingual-e5-small'); print('Embedding model cached OK')"
```

---

### Step 5: Local Ollama Models (Offline AI Mode)

Start the Ollama app/service, then pull the base local model(s):

```bash
# Recommended balanced offline model (chat, RAG, analytics narration)
ollama pull qwen2.5:3b

# Optional lightweight fallback for 4GB RAM / low-VRAM machines (config.py default)
ollama pull qwen2.5:1.5b
```

#### Optional: Pharmacy Planner v13 LoRA Adapter (Roman Urdu POS Offline Pilot)

The fine-tuned adapter weights (`adapter.gguf`, ~119 MB) are published as a GitHub Release asset (`https://github.com/fahad03425/llm-Konnect/releases/download/v13/adapter.gguf`):

- **Option A — Automated Setup (Recommended):**
  ```powershell
  .\backend\venv\Scripts\python.exe scripts\setup_v13_adapter.py
  ```
- **Option B — Manual Setup:**
  ```bash
  curl -L -o backend/training/roman_urdu_planner/fine_tuned_chat/adapter.gguf https://github.com/fahad03425/llm-Konnect/releases/download/v13/adapter.gguf
  cd backend/training/roman_urdu_planner/fine_tuned_chat
  ollama create pharmacy-planner-v13 -f Modelfile
  cd ../../../..
  ```

---

### Step 6: Speech Input & Neural Read-Aloud Assets (Recommended)

All speech assets are optional (typed chat & analytics work without them), but installing them enables **Offline Voice Input (English + Urdu)**, **Hands-Free Voice Mode**, and **Offline + Online Natural Neural Read-Aloud**.

#### 6A. Provision `whisper.cpp` (CPU STT) & Whisper Models (Windows)

```powershell
# Recommended: whisper.cpp v1.9.2 + small-q5_1 (~181 MB, best offline English + Urdu accuracy; matches config.py default)
powershell -ExecutionPolicy Bypass -File .\scripts\setup_speech.ps1 -Model small

# Faster / lighter alternative: base-q5_1 (~57 MB)
# powershell -ExecutionPolicy Bypass -File .\scripts\setup_speech.ps1 -Model base

# Optional: also install eSpeak NG 1.52.0 as lightweight offline Urdu fallback
# powershell -ExecutionPolicy Bypass -File .\scripts\setup_speech.ps1 -Model small -IncludeEspeak
```

*(Supported `-Model` values: `small`, `base`, `tiny`, `large-v3-turbo`, `both`. For air-gapped setup using `-OfflineDir`, see [docs/OFFLINE_SPEECH_SETUP.md](docs/OFFLINE_SPEECH_SETUP.md).)*

#### 6B. Download Offline Neural English Voice (`piper-tts` — `en_US-lessac-medium`, ~60 MB)

**Windows (PowerShell):**
```powershell
New-Item -ItemType Directory -Force -Path data\speech\tts-piper-en | Out-Null
curl.exe -fL -o data\speech\tts-piper-en\en_US-lessac-medium.onnx "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/en/en_US/lessac/medium/en_US-lessac-medium.onnx"
curl.exe -fL -o data\speech\tts-piper-en\en_US-lessac-medium.onnx.json "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/en/en_US/lessac/medium/en_US-lessac-medium.onnx.json"
```

**macOS / Linux:**
```bash
mkdir -p data/speech/tts-piper-en
curl -fL -o data/speech/tts-piper-en/en_US-lessac-medium.onnx "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/en/en_US/lessac/medium/en_US-lessac-medium.onnx"
curl -fL -o data/speech/tts-piper-en/en_US-lessac-medium.onnx.json "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/en/en_US/lessac/medium/en_US-lessac-medium.onnx.json"
```

#### 6C. Download Offline Neural Roman Urdu Voice (Meta MMS-TTS — `facebook/mms-tts-urd-latin`)

**Windows (PowerShell):**
```powershell
$env:HF_HUB_OFFLINE = "0"; $env:TRANSFORMERS_OFFLINE = "0"
.\backend\venv\Scripts\python.exe -c "from huggingface_hub import snapshot_download; snapshot_download('facebook/mms-tts-urd-latin', local_dir='data/speech/tts-mms-urd-latin'); print('MMS-TTS Urdu downloaded OK')"
Remove-Item Env:HF_HUB_OFFLINE, Env:TRANSFORMERS_OFFLINE -ErrorAction SilentlyContinue
```

**macOS / Linux:**
```bash
HF_HUB_OFFLINE=0 TRANSFORMERS_OFFLINE=0 ./backend/venv/bin/python -c "from huggingface_hub import snapshot_download; snapshot_download('facebook/mms-tts-urd-latin', local_dir='data/speech/tts-mms-urd-latin'); print('MMS-TTS Urdu downloaded OK')"
```

> **Online Mode Neural Voices (`edge-tts`)** require **zero** local model downloads — `edge-tts` is already installed via `backend/requirements.txt` and automatically activates (`en-US-AvaMultilingualNeural`, `ur-PK-UzmaNeural`, `ur-PK-AsadNeural`) whenever you switch to **Online AI Mode** in Settings.

---

### Step 7: Optional Environment Configuration (`backend/.env`)

LLM-Konnect runs out of the box in **Offline Mode** with zero `.env` configuration.

To pre-configure **Online Cloud LLM Mode** (or override paths/settings), create `backend/.env` with any of the supported `KONNECT_*` variables (you can also enter and encrypt API keys directly in **Settings → AI Assistant** in the desktop UI):

```env
# Online Cloud LLM API Keys (all optional — configure whichever provider you use)
KONNECT_GROQ_API_KEY=
KONNECT_GEMINI_API_KEY=
KONNECT_OPENROUTER_API_KEY=
KONNECT_OPENAI_API_KEY=

# Optional Inference & Speech Overrides
# KONNECT_LLM_MODE=offline
# KONNECT_LLM_MODEL=qwen2.5:3b
# KONNECT_SPEECH_DEFAULT_MODEL=small-q5_1
# KONNECT_SPEECH_STT_THREADS=4
```

> Never commit `backend/.env`, `data/.vault_key`, or `backend/data/storage/online_llm_settings.json` to Git.

---

## Running the Application

### Option 1: One-Click Desktop Launcher (Windows — Recommended)

Starts the FastAPI backend (`127.0.0.1:8760`), Vite frontend (`127.0.0.1:5173`), and opens the app window automatically (or launches the native Tauri binary automatically if `desktop/src-tauri/target/release/app.exe` has been built):

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\run_desktop.ps1

# Optional: launch directly in the native Tauri dev shell (requires Rust/Cargo)
powershell -ExecutionPolicy Bypass -File .\scripts\run_desktop.ps1 -UseTauri
```

Logs are written to `data/logs/backend.log` and `data/logs/backend-error.log`.

---

### Option 2: Running Services Manually (Windows / macOS / Linux)

Open two terminal windows:

#### Terminal 1 — Backend API (`http://127.0.0.1:8760`)

**Windows (PowerShell):**
```powershell
cd backend
.\venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8760 --reload
```

**macOS / Linux:**
```bash
cd backend
./venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8760 --reload
```
- Health Check: [http://127.0.0.1:8760/api/health](http://127.0.0.1:8760/api/health)
- Interactive Swagger API Docs: [http://127.0.0.1:8760/docs](http://127.0.0.1:8760/docs)

#### Terminal 2 — Desktop Frontend (`http://localhost:5173`)
```powershell
cd desktop
npm run dev
```

*(To launch the native Tauri shell instead of browser dev mode: `cd desktop` → `npm run tauri dev`.)*

---

## Verification & Running Tests

Run these checks after installation to confirm every subsystem works cleanly:

### 1. Backend Test Suites

```powershell
cd backend

# Core Speech & Dual-Mode TTS/STT tests
.\venv\Scripts\python.exe -m pytest tests/test_speech.py -q

# Dual-Mode Dynamic Reporting (Offline Planner + Online Engine + Verifier)
.\venv\Scripts\python.exe -m pytest tests/test_dynamic_offline_planner.py tests/test_online_dynamic_reporting.py tests/test_reporting.py -q

# Online Cloud LLM Mode & Isolation tests
.\venv\Scripts\python.exe -m pytest tests/test_online_llm_mode.py -q

# DRAP Regulatory & MRP Comparison tests
.\venv\Scripts\python.exe -m pytest tests/test_drap_mrp_comparison.py -q

# E-Commerce Isolation & Workflow tests
.\venv\Scripts\python.exe -m pytest tests/test_ecommerce_chat_modes.py tests/test_domain_isolation.py tests/test_ecommerce_workflow_e2e.py -q

# Website Ingestion, Local Documents, Strict Offline & WordPress API tests
.\venv\Scripts\python.exe -m pytest tests/test_wordpress_api.py tests/test_website_ingestion.py tests/test_strict_offline.py tests/test_local_documents.py -q

cd ..
```

Or use the test runner wrapper from the repo root:
```powershell
.\scripts\test-backend.ps1
```

### 2. Frontend TypeScript, Production Build & Offline Tests

```powershell
cd desktop
npm run build
node scripts/test_offline_desktop.mjs
cd ..
```

### 3. WordPress & WooCommerce Plugin (`integrations/wordpress/`)

1. Zip `integrations/wordpress/llm-konnect/` and upload via **WordPress Admin → Plugins → Add New → Upload Plugin**, then activate.
2. Open **Tools → LLM-Konnect**, verify the local backend port (`8760`) and domain, index public posts/pages, or sync WooCommerce orders/products.
3. Run the PHP syntax and stubbed plugin checks (requires PHP 8.0+):
   ```powershell
   php -l integrations/wordpress/llm-konnect/llm-konnect.php
   php -l integrations/wordpress/llm-konnect/uninstall.php
   php -n integrations/wordpress/test-plugin.php
   ```

### 4. Python SDK (`sdk/`)

```powershell
pip install -e .
```

### 3. Live Ollama Verification (Optional — Requires Ollama Running)

```powershell
$env:KONNECT_TEST_OLLAMA_LIVE = '1'
$env:KONNECT_TEST_MODEL = 'qwen2.5:3b'
.\scripts\test-backend.ps1 -TestArgs @('tests/test_ollama_live.py', '-q')
Remove-Item Env:KONNECT_TEST_OLLAMA_LIVE, Env:KONNECT_TEST_MODEL
```

---

## Sample Data & Bundled Fixtures

- `data/samples/sample_pharmacy.db` — Sample Pharmacy POS relational SQLite database.
- `data/samples/sample_ecommerce_orders.csv` — Sample E-Commerce orders dataset.
- `backend/app/regulatory/seed/drap_seed.sqlite3` — Pre-packaged DRAP recall & MRP seed database for out-of-the-box offline pharmacy regulatory checks.

---

## Folder Layout

```text
llm-Konnect/
├── backend/                  # FastAPI backend
│   ├── app/
│   │   ├── analytics/        # Business logic, KPI engine, SQL reasoning, POS executors, forecasting
│   │   ├── anomaly/          # Outlier, duplicate, expiry, margin & refund anomaly detectors
│   │   ├── api/              # FastAPI routers (chat, files, kb, analytics, anomaly, report, speech, regulatory, models, security)
│   │   ├── connectors/       # CSV, Excel, JSON, SQLite/PG/MySQL/MSSQL, Shopify, Tally connectors + encrypted creds
│   │   ├── core/             # Config (KONNECT_*), Offline Ollama client & router, Online Cloud LLM manager & single-pass router
│   │   ├── home/             # Materialized Home v2 executive overview store, builder & background worker
│   │   ├── ingestion/        # Process-isolated ChromaDB vector store, registry, domain isolation, live sync
│   │   ├── language/         # Roman Urdu normalization & pharmacy vocabulary expansion
│   │   ├── rag/              # Dual-mode chat orchestrator, Dynamic Text-to-SQL analyst, isolated e-commerce chat, history, safety rails
│   │   ├── regulatory/       # DRAP recall batch cross-check, MRP overpricing audit, SQLite/FTS5 cache & PDF OCR sync
│   │   ├── reporting/        # Dual-mode dynamic planner & online report engine, HTML/PDF renderer, charts, verifier
│   │   ├── schema/           # Canonical schemas, domain packs (pharmacy/ecommerce), mapper, normalizer, validator
│   │   ├── security/         # AES-256-GCM encryption at rest (files, sessions, credentials, API keys)
│   │   └── speech/           # Local whisper.cpp STT & dual-mode neural TTS (Edge Neural, Piper, MMS-TTS, SAPI5, eSpeak)
│   ├── tests/                # Pytest suites
│   ├── training/             # Roman Urdu planner LoRA contracts, training notebooks & Modelfiles
│   ├── requirements.txt      # Complete Python dependency manifest
│   └── venv/                 # Python virtual environment (created during setup)
├── data/
│   ├── samples/              # Sample Pharmacy POS SQLite DB & E-Commerce CSV fixtures
│   └── speech/               # Local speech assets (whisper.cpp bin/models, tts-piper-en, tts-mms-urd-latin, espeak-ng)
├── desktop/                  # Tauri + React + TypeScript + Vite frontend (Pro Mode & Lite Mode)
├── docs/                     # Complete technical documentation & architecture guides
└── scripts/                  # Desktop launcher, speech provisioning, v13 adapter setup & test runners
```

---

## Documentation Index

Start with **[docs/ARCHITECTURE_INDEX.md](docs/ARCHITECTURE_INDEX.md)** for a complete map of all subsystems, endpoints, and runtime paths:

- [Master Architecture Index](docs/ARCHITECTURE_INDEX.md)
- [Online Cloud LLM Mode & Single-Pass Router](docs/ONLINE_LLM_MODE_ARCHITECTURE.md)
- [Local LLM Inference Module (Ollama)](docs/LOCAL_LLM_INFERENCE_MODULE.md)
- [RAG Chatbot & Isolated E-Commerce Chat](docs/RAG_CHATBOT.md)
- [Dual-Mode Dynamic Verified Reporting](docs/REPORTING.md)
- [Speech Input, Neural Read-Aloud & Voice Mode](docs/SPEECH_AND_VOICE_MODULE.md)
- [Offline & Online Speech Asset Setup](docs/OFFLINE_SPEECH_SETUP.md)
- [DRAP Regulatory Recall & MRP Module](docs/DRAP_REGULATORY_MODULE.md)
- [Analytics, Dynamic SQL, Forecasting & Anomalies](docs/ANALYTICS.md)
- [Data Connectors](docs/CONNECTORS.md) & [Connector Testing](docs/DATA_CONNECTOR_TESTING.md)
- [Schema Mapping & Validation](docs/SCHEMA_MAPPING_AND_VALIDATION_MODULE.md) ([SCHEMA.md](docs/SCHEMA.md), [VALIDATION.md](docs/VALIDATION.md))
- [Knowledge Base & ChromaDB Isolation](docs/KNOWLEDGE_BASE.md)
- [Cloud vs. Local LLM Benchmark](docs/BENCHMARK_CLOUD_VS_LOCAL.md) & [Pharmacy Evaluation](docs/PHARMACY_EVALUATION.md)
- [Roadmap & Implementation Status](docs/ROADMAP.md)
