"""Master Test Runner and Executive Report Generator for Module 6.5 (RAG Chatbot Module)."""
from __future__ import annotations

import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

CURRENT_DIR = Path(__file__).resolve().parent
PYTHON_EXE = Path(sys.executable)

TEST_FILES = [
    "test_01_intent_routing_and_domain_scoping.py",
    "test_02_grounded_retrieval_and_citations.py",
    "test_03_multi_turn_session_memory.py",
    "test_04_roman_urdu_and_abstention_rails.py",
    "test_05_streaming_and_chat_api_workflow.py",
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

    summary = f"""# Executive Test Verification Report: Module 6.5

**Module**: 6.5 RAG Chatbot Module  
**Platform**: LLM-Konnect Financial Intelligence Suite  
**Generated At**: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}  
**Execution Time**: {elapsed:.2f} seconds  
**Test Result**: {"PASSED" if failed == 0 and total > 0 else "FAILED"} ({passed}/{total} passing, {rate:.1f}%)

---

## 1. High-Level Executive Summary
Module 6.5 implements the retrieval-augmented generation and deterministic analytics chat pipeline across `pharmacy`, `ecommerce`, and `finance` domains:
- **Deterministic Analytics Routing**: Routes KPI and calculation queries directly to `KPIEngine` / read-only SQLite without LLM mental math.
- **Grounded Vector Retrieval & Blind-Indexed Exact IDs**: Resolves exact invoice/order IDs in O(1) via vault-keyed HMAC blind indexes and attaches exact `source_row` citations.
- **Encrypted Session History & Domain Isolation**: Persists multi-turn sessions encrypted at rest per domain (`pharmacy`, `ecommerce`, `finance`).
- **Roman Urdu & Abstention Safety Rails**: Normalizes Roman-Urdu business queries and abstains cleanly on missing records or external world queries.
- **NDJSON Streaming & Dual-Mode Inference**: Streams verified tokens to Pro and Lite chat interfaces.

---

## 2. Raw Pytest Execution Output

```text
{output.strip()}
```
"""
    (CURRENT_DIR / "MODULE_6.5_EXECUTIVE_SUMMARY_REPORT.md").write_text(summary, encoding="utf-8")
    docs_dir = CURRENT_DIR / "docs"
    docs_dir.mkdir(exist_ok=True)
    (docs_dir / "MODULE_6.5_EXECUTIVE_SUMMARY_REPORT.md").write_text(summary, encoding="utf-8")
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(run_tests())
