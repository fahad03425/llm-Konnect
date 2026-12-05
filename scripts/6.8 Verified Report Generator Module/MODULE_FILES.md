# Module 6.8 — Verified Report Generator Module Files

## Core Backend Implementation
- `backend/app/reporting/verifier.py` — Metric-bound & period-bound numeric claim verifier
- `backend/app/reporting/grounding.py` — Grounded fact catalog & prose parser
- `backend/app/reporting/planner.py` — Offline dynamic report planner & urgency scorer
- `backend/app/reporting/online_report.py` — Online AI report engine with PII redaction
- `backend/app/reporting/charts.py` — Publication-quality Matplotlib chart renderer
- `backend/app/reporting/pdf_report.py` — Multi-page ReportLab PDF builder
- `backend/app/reporting/report.py` — End-to-end report orchestrator & Jinja2 HTML builder
- `backend/app/api/report.py` — FastAPI report generation, metadata & download endpoints

## Desktop Frontend Implementation
- `desktop/src/pages/WeeklyReport.tsx` — Pro Mode report configuration, preview & download console
- `desktop/src/components/lite/LiteReport.tsx` — Lite Mode simplified report console
- `desktop/src/context/ReportContext.tsx` — Progress streaming & report state management
