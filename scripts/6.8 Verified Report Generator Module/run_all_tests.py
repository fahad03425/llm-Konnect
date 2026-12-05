"""Master Test Runner and Executive Report Generator for Module 6.8 (Verified Report Generator Module)."""
from __future__ import annotations

import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

CURRENT_DIR = Path(__file__).resolve().parent
PYTHON_EXE = Path(sys.executable)

TEST_FILES = [
    "test_01_numeric_claim_verifier.py",
    "test_02_chart_rendering_pipeline.py",
    "test_03_offline_dynamic_planner.py",
    "test_04_html_and_pdf_export.py",
    "test_05_regeneration_and_report_api.py",
]


def run_tests() -> int:
    start_time = time.time()
    result = subprocess.run(
        [str(PYTHON_EXE), "-m", "pytest", "-v", "--tb=short", *TEST_FILES],
        cwd=str(CURRENT_DIR),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    elapsed = time.time() - start_time
    output = result.stdout + "\n" + result.stderr
    print(output)

    passed = output.count(" PASSED")
    failed = output.count(" FAILED")
    skipped = output.count(" SKIPPED")
    total = passed + failed + skipped
    rate = (100.0 * passed / total) if total else 0.0

    summary = f"""# Executive Test Verification Report: Module 6.8

**Module**: 6.8 Verified Report Generator Module  
**Platform**: LLM-Konnect Financial Intelligence Suite  
**Generated At**: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}  
**Execution Time**: {elapsed:.2f} seconds  
**Test Result**: {"PASSED" if failed == 0 and total > 0 else "FAILED"} ({passed}/{total} passing, {rate:.1f}%)

---

## 1. High-Level Executive Summary
Module 6.8 converts deterministic KPIs, statistical anomalies, and publication charts into downloadable PDF (ReportLab) and HTML (Jinja2) reports with strict numeric claim verification:
- **Metric-Bound & Period-Bound Verifier**: Cross-checks every numeric claim in LLM narratives against computed ground truth (`STATUS_VERIFIED` / `STATUS_MISMATCH` / `STATUS_UNMATCHED`).
- **Publication Charts**: Renders crisp static Matplotlib charts embedded in HTML and ReportLab PDFs.
- **Dual-Mode Dynamic Planning**: Ranks report sections by urgency (`P1/P2/P3`) across `pharmacy`, `ecommerce`, and `finance` domains.
- **Fail-Closed Regeneration & Deterministic Fallback**: Rejects hallucinated numbers automatically and guarantees verified report export.

---

## 2. Raw Pytest Execution Output

```text
{output.strip()}
```
"""
    (CURRENT_DIR / "MODULE_6.8_EXECUTIVE_SUMMARY_REPORT.md").write_text(summary, encoding="utf-8")
    docs_dir = CURRENT_DIR / "docs"
    docs_dir.mkdir(exist_ok=True)
    (docs_dir / "MODULE_6.8_EXECUTIVE_SUMMARY_REPORT.md").write_text(summary, encoding="utf-8")
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(run_tests())
