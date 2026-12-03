# Module 6.8 — Dual-Mode Dynamic Verified Report Generator

## Overview
Module 6.8 transforms selected Pharmacy POS or E-Commerce datasets into **dynamic, decision-ready, publication-grade HTML and PDF executive reports** — adapting both structure and recommendations to what is actually present in the data, while strictly preserving:

> **"Code computes. The LLM narrates. A verifier checks."**

1. **Code Computes**: Every KPI, period comparison, expiry bucket, margin/cost figure, dead-stock metric, refund/fulfillment breakdown, anomaly, and chart series is computed deterministically via Python/Pandas in `app/analytics/` and `app/anomaly/`.
2. **Dynamic Blueprint Planning (Dual-Mode)**:
   - **Offline Dynamic Planner (`generation_mode = "offline_dynamic"`)**: 100% local, zero cloud calls. Profiles the dataset (`DataCapabilityProfile`), scores analytical dimensions by business urgency (`critical`, `high`, `watch`, `healthy`, `info`), omits empty/unsupported sections, orders sections by urgency and selected `report_focus`, generates a prioritized P1/P2/P3 **Action Plan** with quantified impact and evidence, and optionally enriches prose via local Ollama (`narrative.py`).
   - **Online Dynamic Report Engine (`generation_mode = "online_dynamic"`)**: When Online AI Mode is active (`llm.is_online_mode() == True`), builds a compact PII-redacted `ReportFactBundle` (with stable `fact_id` references), calls the configured cloud LLM (`online_report.py`) in structured JSON mode (`format="json"`) to author a tailored `ReportBlueprint` (custom executive headline, narrative, section prioritization, domain-specific insights, and owner-executable action items optionally steered by `custom_instructions`), and **automatically falls back to `offline_fallback`** (Offline Dynamic Planner) if the cloud call fails or returns invalid JSON.
3. **A Verifier Checks**: `app/reporting/verifier.py` extracts every numeric claim across the executive summary, dynamic sections, and action items, and cross-checks them against computed ground truth (`grounding.py`) within strict tolerances.

---

## Architecture Flow

```mermaid
flowchart TD
    REQ["POST /api/report/generate (source, domain, report_focus, range_preset, custom_instructions)"] --> LOAD["Load Canonical + Raw DataFrames"]
    LOAD --> COMP["Deterministic Analytics, KPIs, Domain Breakdowns & Anomaly Scan"]
    COMP --> PROF["Build DataCapabilityProfile & Ground-Truth Fact Bundle"]
    PROF --> MODE{"llm.is_online_mode()?"}
    MODE -- "No (Offline Mode)" --> OFF["Offline Dynamic Planner (planner.py) -> ReportBlueprint"]
    MODE -- "Yes (Online Mode)" --> ON["Online Dynamic Report Engine (online_report.py) -> JSON ReportBlueprint"]
    ON -- "Error / Invalid JSON" --> FB["Graceful Fallback -> Offline Dynamic Planner (generation_mode='offline_fallback')"]
    OFF --> VER["Numeric Claim Verifier (verifier.py) + Grounding Check (grounding.py)"]
    ON --> VER
    FB --> VER
    VER --> CHARTS["Render Required Charts Only (charts.py)"]
    CHARTS --> REND["Unified HTML (report.py) & ReportLab PDF (pdf_report.py) Renderer"]
    REND --> OUT["Save .html, .pdf, .meta.json + Return Download URLs & Blueprint Metadata"]
```

---

## File Map (`backend/app/reporting/`, `backend/app/api/report.py`, `desktop/src/`)

| File | Responsibility |
|---|---|
| `reporting/blueprint.py` | Typed blueprint schema shared by Offline & Online modes: `ReportBlueprint`, `DataCapabilityProfile`, `KPICard`, `TableBlock`, `BlueprintSection`, `ActionItem`, `VALID_REPORT_FOCUSES`, `VALID_RANGE_PRESETS` |
| `reporting/planner.py` | **Phase 1 — Offline Dynamic Planner**: Data capability profiling, urgency-scored dynamic section selection (Pharmacy: expiry risk, margin/profitability, dead stock, reorder alerts, supplier concentration, cashier/debtor/hourly traffic; E-Commerce: revenue/GMV, refunds & returns, discounts, fulfillment, repeat customers, product/channel mix, reviews), and P1/P2/P3 `ActionItem` generation |
| `reporting/online_report.py` | **Phase 2 — Online Dynamic Report Engine**: Grounded `ReportFactBundle` builder with PII redaction, single-pass structured JSON LLM blueprint synthesis, custom owner instruction handling (`custom_instructions`), and automatic fallback to `planner.py` |
| `reporting/report.py` | **Phase 3 — Unified Orchestrator & HTML Renderer**: `gather_report_data()`, `generate_report()`, dynamic HTML publication layout (KPI cards, prioritized sections, callout tones, action plan table, charts, drill-down tables, verification badge) |
| `reporting/pdf_report.py` | **Phase 3 — Unified ReportLab PDF Renderer**: Renders any `ReportBlueprint` into a styled executive PDF with KPI grids, priority badges, embedded charts, tables, and verification footer |
| `reporting/charts.py` | Matplotlib PNG chart generator — renders only the `blueprint.required_chart_keys()` needed by dynamically selected sections |
| `reporting/narrative.py` | Local Ollama executive prose helper + corrective retry prompt when the verifier flags mismatches |
| `reporting/grounding.py` | Ground-truth numeric registry built from computed KPIs, breakdowns, anomalies, and domain facts |
| `reporting/verifier.py` | Deterministic regex + tolerance claim extractor & verifier (excludes dates, ordinals, and small non-currency/non-percent integers `<= 9` to prevent false positives) |
| `reporting/models.py` | `ReportData`, `ReportResult`, `VerificationResult`, `ClaimCheck` |
| `api/report.py` | FastAPI endpoints: `POST /api/report/generate`, `GET /api/report/progress/{generation_id}`, `GET /api/report/download/{filename}`, saved report history listing & deletion, foreground contention tracking (`foreground_tracker.track_report()`) |
| `desktop/src/pages/WeeklyReport.tsx` & `components/lite/LiteReport.tsx` | Pro & Lite report builders with **Report Focus** selector, **Time Range** preset (`7d`, `30d`, `90d`, `all`, `custom`), Online **Custom Focus / Instructions** input, live progress polling, mode badge (`Offline Dynamic` vs `Online AI Dynamic`), and HTML/PDF export |
| `desktop/src/context/ReportContext.tsx` | Report generation state, history persistence, and download helpers |

---

## Dynamic Focus Lenses & Range Presets

- **`report_focus`** (`VALID_REPORT_FOCUSES`):
  - `auto` (default — ranks sections purely by detected data urgency)
  - `executive_overview`
  - `inventory_working_capital`
  - `profitability_margins`
  - `risk_audit`
- **`range_preset`** (`VALID_RANGE_PRESETS`): `7d`, `30d`, `90d`, `all`, `custom`
- **`custom_instructions`** (optional, Online AI Dynamic Mode): Owner-supplied steering prompt (e.g., *"Focus on slow-moving antibiotics and branch margin leakage"*).

---

## The Verification Contract

| Verification Status | Meaning | Action Taken |
| :--- | :--- | :--- |
| `verified` | Claim matches computed ground-truth within tolerance | Green **VERIFIED** badge |
| `mismatch` | Claim differs beyond tolerance | Triggers automatic corrective retry (`max_regeneration_attempts`) with explicit mismatch feedback |
| `unmatched` | Claim refers to a figure absent from computed analytics | Flagged as ungrounded claim |

### Failure Handling & Tolerances
- Reports are **never** silently approved when verification fails — they render with an unmistakable **UNVERIFIED WARNING** banner listing the exact failed claims.
- Small integers `<= 9` (e.g. `"top 3 products"`, `"P1"`, `"section 2"`) that are neither currency nor percentages, plus calendar years/dates, are excluded to avoid false positives.
- **Tolerances**: Currency (`PKR`) `±1%` relative; Percentages `±0.5` percentage points; Counts `±1` unit or `±1%`.

---

## API Endpoints (`/api/report`)

- **`POST /api/report/generate`**: Accepts `{file_path, domain, business_name, report_type: "dynamic", report_focus, range_preset, custom_instructions, max_regeneration_attempts, formats: ["html", "pdf"], generation_id}`. Returns KPI snapshot, verification summary, `report.generation_mode` (`offline_dynamic` / `online_dynamic` / `offline_fallback`), `report.blueprint`, and `download_url_html` / `download_url_pdf`.
- **`GET /api/report/download/{filename}`**: Serves generated `.html` or `.pdf` from `settings.reports_dir` with path-traversal protection.

---

## Verification & Tests

Run the reporting test suites:
```powershell
cd llm-Konnect/backend
.\venv\Scripts\python.exe -m pytest tests/test_dynamic_offline_planner.py tests/test_online_dynamic_reporting.py tests/test_reporting.py -q
```
Covers offline capability profiling, urgency-based dynamic section selection (Pharmacy & E-Commerce), verifier accuracy, online JSON blueprint generation, PII redaction, fallback behavior, and HTML/PDF rendering (`33/33` tests).
