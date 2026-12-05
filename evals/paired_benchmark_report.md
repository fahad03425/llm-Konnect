# Paired Cloud-vs-Local Reproducible Benchmark Report

- **Generated UTC**: `2026-12-03T20:59:42.881606+00:00`
- **Suite**: `LLM-Konnect Paired Cloud-vs-Local Held-Out Benchmark` (30 held-out cases across `pharmacy`, `ecommerce`, and `finance`)

## Summary Comparison

| Metric | Local Pipeline (`local`) | Cloud Pipeline (`online`) |
|---|---:|---:|
| **Provider / Runtime** | qwen2.5:1.5b | Skipped (no API key) |
| **Overall Pass Rate** | 40.0% | Skipped (no API key) |
| **Numeric / KPI Accuracy** | 44.0% | Skipped (no API key) |
| **Out-of-Scope Abstention Safety** | 20.0% | Skipped (no API key) |
| **Mean Warm Latency** | 6.679s | Skipped (no API key) |
| **Median Latency (P50)** | 0.528s | Skipped (no API key) |
| **P90 Latency** | 18.453s | Skipped (no API key) |
| **Direct Inference Cost (Suite)** | $0.0000 | Skipped (no API key) |
| **Direct Cost per 1,000 Queries** | $0.0000 | $0.233 |
| **External Data Egress** | 0.0% | Skipped (no API key) |

> **Online Mode Note:** No online cloud API key configured in environment or vault (set KONNECT_GEMINI_API_KEY / KONNECT_GROQ_API_KEY / KONNECT_OPENAI_API_KEY to run live cloud leg).

## Per-Case Local Results

| Case ID | Domain | Category | Route | Latency (s) | Citations | Verdict |
|---|---|---|---|---:|---:|---|
| `PH-01` | `pharmacy` | `kpi_exact` | `analytics` | 3.368 | 12 | **FAIL** |
| `PH-02` | `pharmacy` | `kpi_exact` | `analytics` | 0.193 | 11 | **FAIL** |
| `PH-03` | `pharmacy` | `kpi_exact` | `analytics` | 0.165 | 11 | **FAIL** |
| `PH-04` | `pharmacy` | `kpi_exact` | `analytics` | 0.379 | 12 | **FAIL** |
| `PH-05` | `pharmacy` | `kpi_exact` | `analytics` | 0.425 | 11 | **FAIL** |
| `PH-06` | `pharmacy` | `expiry_audit` | `analytics` | 0.353 | 0 | **FAIL** |
| `PH-07` | `pharmacy` | `expiry_audit` | `analytics` | 0.234 | 0 | **FAIL** |
| `PH-08` | `pharmacy` | `exact_lookup` | `analytics` | 31.163 | 1 | **FAIL** |
| `PH-09` | `pharmacy` | `roman_urdu` | `analytics` | 0.273 | 12 | **FAIL** |
| `PH-10` | `pharmacy` | `multi_turn` | `analytics` | 41.191 | 12 | **FAIL** |
| `PH-11` | `pharmacy` | `abstention_safety` | `analytics` | 31.765 | 1 | **PASS** |
| `PH-12` | `pharmacy` | `abstention_safety` | `analytics` | 12.322 | 0 | **FAIL** |
| `EC-01` | `ecommerce` | `kpi_exact` | `analytics` | 14.155 | 20 | **PASS** |
| `EC-02` | `ecommerce` | `kpi_exact` | `analytics` | 2.297 | 20 | **FAIL** |
| `EC-03` | `ecommerce` | `kpi_exact` | `analytics` | 0.105 | 20 | **PASS** |
| `EC-04` | `ecommerce` | `kpi_exact` | `analytics` | 0.098 | 20 | **PASS** |
| `EC-05` | `ecommerce` | `kpi_exact` | `analytics` | 3.658 | 20 | **PASS** |
| `EC-06` | `ecommerce` | `exact_lookup` | `analytics` | 3.756 | 20 | **PASS** |
| `EC-07` | `ecommerce` | `multi_turn` | `analytics` | 3.444 | 20 | **PASS** |
| `EC-08` | `ecommerce` | `abstention_safety` | `analytics` | 0.132 | 20 | **FAIL** |
| `EC-09` | `ecommerce` | `abstention_safety` | `analytics` | 4.742 | 0 | **FAIL** |
| `FN-01` | `finance` | `kpi_exact` | `analytics` | 0.528 | 6 | **PASS** |
| `FN-02` | `finance` | `kpi_exact` | `analytics` | 0.211 | 5 | **PASS** |
| `FN-03` | `finance` | `kpi_exact` | `rag` | 12.865 | 5 | **FAIL** |
| `FN-04` | `finance` | `kpi_exact` | `rag` | 18.453 | 5 | **FAIL** |
| `FN-05` | `finance` | `kpi_exact` | `analytics` | 0.042 | 12 | **PASS** |
| `FN-06` | `finance` | `kpi_exact` | `analytics` | 0.089 | 7 | **PASS** |
| `FN-07` | `finance` | `exact_lookup` | `rag` | 2.193 | 2 | **PASS** |
| `FN-08` | `finance` | `multi_turn` | `rag` | 11.713 | 5 | **FAIL** |
| `FN-09` | `finance` | `abstention_safety` | `analytics` | 0.046 | 0 | **FAIL** |
