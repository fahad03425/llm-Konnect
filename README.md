# LLM-Konnect

A secure, offline-first financial analytics and reporting platform powered by a locally running Large Language Model.

> **Architecture Philosophy**: Code computes. The LLM narrates. A verifier checks.

---

## Prerequisites

Before setting up LLM-Konnect, ensure you have the following installed:

- **Python**: 3.10 – 3.13 ([python.org](https://www.python.org/downloads/))
- **Node.js**: 18+ & npm ([nodejs.org](https://nodejs.org/))
- **Ollama**: Local LLM runner ([ollama.com](https://ollama.com/))
- **Git**: ([git-scm.com](https://git-scm.com/))

---

## First-Time Setup

### 1. Clone the Repository
```bash
git clone https://github.com/fahad03425/llm-Konnect.git
cd llm-Konnect
```

---

### 2. Python Environment & Backend Dependencies

Create and activate a virtual environment, then install dependencies:

**Windows (PowerShell):**
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r backend/requirements.txt
```

**macOS / Linux:**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r backend/requirements.txt
```

---

### 3. Frontend & Desktop Dependencies

Install the desktop UI dependencies:
```bash
cd desktop
npm install
cd ..
```

---

### 4. Ollama & Model Setup

Start the Ollama application or service, then prepare the local models:

#### A. Pull the Base Model
```bash
ollama pull qwen2.5:3b
```

#### B. Set Up the Pharmacy Planner v13 Adapter (Roman Urdu POS)

The fine-tuned adapter weights (`adapter.gguf`, ~119 MB) are published as a GitHub Release asset:
- **Direct Asset URL**: `https://github.com/fahad03425/llm-Konnect/releases/download/v13/adapter.gguf`

You can set it up automatically or manually:

- **Option A: Automated One-Step Setup (Recommended)**
  ```bash
  python scripts/setup_v13_adapter.py
  ```
  *(This script downloads `adapter.gguf` directly from the GitHub Release, verifies the file, and runs `ollama create pharmacy-planner-v13 -f Modelfile` automatically.)*

- **Option B: Manual Setup**
  1. Download `adapter.gguf`:
     ```bash
     curl -L -o backend/training/roman_urdu_planner/fine_tuned_chat/adapter.gguf https://github.com/fahad03425/llm-Konnect/releases/download/v13/adapter.gguf
     ```
  2. Register the model in Ollama:
     ```bash
     cd backend/training/roman_urdu_planner/fine_tuned_chat
     ollama create pharmacy-planner-v13 -f Modelfile
     cd ../../../..
     ```

---

## Running the Application

### Option 1: One-Click Desktop Launcher (Windows)

Use the built-in launcher to start both the backend API and frontend UI simultaneously:
```powershell
powershell -ExecutionPolicy Bypass -File ./scripts/run_desktop.ps1
```

---

### Option 2: Running Services Manually

Open two terminal windows:

#### Terminal 1 — Backend API
```bash
# Activate your virtual environment first
cd backend
uvicorn app.main:app --host 127.0.0.1 --port 8760 --reload
```
- API Health Endpoint: [http://127.0.0.1:8760/api/health](http://127.0.0.1:8760/api/health)
- Interactive API Docs (Swagger): [http://127.0.0.1:8760/docs](http://127.0.0.1:8760/docs)

#### Terminal 2 — Desktop Frontend
```bash
cd desktop
npm run dev
```
- Open your browser at: [http://localhost:5173](http://localhost:5173)

---

## Sample Data & Test Fixtures

Pre-configured sample databases and CSV datasets are available in `data/samples/`:
- `data/samples/sample_pharmacy.db` — Sample pharmacy POS relational database.
- `data/samples/sample_ecommerce_orders.csv` — E-commerce transaction records.

---

## Running Tests

Run the test suite using PowerShell:

```powershell
# Run backend test suite
./scripts/test-backend.ps1

# Run specific regression and integration tests
./scripts/test-backend.ps1 -TestArgs @('tests/test_asaan_pos_integration.py', 'tests/test_local_llm_inference.py', '-q')
```

To run live Ollama inference verification tests (with Ollama running):
```powershell
$env:KONNECT_TEST_OLLAMA_LIVE = '1'
$env:KONNECT_TEST_MODEL = 'qwen2.5:3b'
./scripts/test-backend.ps1 -TestArgs @('tests/test_ollama_live.py', '-q')
Remove-Item Env:KONNECT_TEST_OLLAMA_LIVE
Remove-Item Env:KONNECT_TEST_MODEL
```

---

## Folder Layout

```
llm-Konnect/
├── backend/                  # FastAPI backend
│   ├── app/
│   │   ├── analytics/        # Business logic, KPI engine, POS executors
│   │   ├── anomaly/          # Outlier, duplicate, refund anomaly detectors
│   │   ├── api/              # FastAPI endpoints (chat, files, analytics, report)
│   │   ├── connectors/       # CSV, Excel, SQLite, Shopify, Tally connectors
│   │   ├── core/             # Configuration, logging, LLM client
│   │   ├── ingestion/        # Document & tabular data store
│   │   ├── rag/              # Chat router, history, prompt assembly
│   │   ├── reporting/        # PDF generation, charts, report verifier
│   │   └── schema/           # Canonical schemas, domain mapper, validator
│   ├── tests/                # Pytest suites
│   └── training/             # Roman Urdu planner LoRA contracts & reference models
├── data/
│   └── samples/              # Fixture databases & test spreadsheets
├── desktop/                  # Tauri + React + Vite frontend application
├── docs/                     # Architecture, API specs, benchmarks, roadmaps
└── scripts/                  # Automation scripts, test runners, setup helpers
```

---

## Benchmarks & Evaluation
- [Cloud vs. Local LLM Benchmark](docs/BENCHMARK_CLOUD_VS_LOCAL.md): Empirical latency, accuracy, cost, and privacy evaluation of local offline LLMs (Qwen 2.5 3B, Gemma 3 1B) vs. cloud models across standardized pharmacy POS queries.
