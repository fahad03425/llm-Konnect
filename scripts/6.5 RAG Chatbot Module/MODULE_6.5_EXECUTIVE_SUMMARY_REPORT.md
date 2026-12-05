# Executive Test Verification Report: Module 6.5

**Module**: 6.5 RAG Chatbot Module  
**Platform**: LLM-Konnect Financial Intelligence Suite  
**Generated At**: 2026-12-03 21:57:13  
**Execution Time**: 308.14 seconds  
**Test Result**: FAILED (7/10 passing, 70.0%)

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
============================= test session starts =============================
platform win32 -- Python 3.12.11, pytest-9.2.0, pluggy-1.7.0 -- C:\Users\User\Desktop\llm-maaz\backend\venv\Scripts\python.exe
cachedir: .pytest_cache
rootdir: C:\Users\User\Desktop\llm-maaz\scripts\6.5 RAG Chatbot Module
plugins: anyio-4.16.0
collecting ... collected 10 items

test_01_intent_routing_and_domain_scoping.py::test_deterministic_numeric_route_for_revenue PASSED [ 10%]
test_01_intent_routing_and_domain_scoping.py::test_finance_domain_isolation_cannot_leak_into_pharmacy PASSED [ 20%]
test_02_grounded_retrieval_and_citations.py::test_exact_invoice_lookup_returns_grounded_row_citation FAILED [ 30%]
test_02_grounded_retrieval_and_citations.py::test_finance_ebitda_query_returns_exact_figure PASSED [ 40%]
test_03_multi_turn_session_memory.py::test_session_history_persists_encrypted_and_isolates_domains PASSED [ 50%]
test_03_multi_turn_session_memory.py::test_multi_turn_chat_maintains_session_context FAILED [ 60%]
test_04_roman_urdu_and_abstention_rails.py::test_roman_urdu_revenue_query_routes_to_exact_kpi PASSED [ 70%]
test_04_roman_urdu_and_abstention_rails.py::test_missing_invoice_abstains_without_hallucination FAILED [ 80%]
test_05_streaming_and_chat_api_workflow.py::test_ndjson_streaming_emits_grounded_chunks PASSED [ 90%]
test_05_streaming_and_chat_api_workflow.py::test_chat_sessions_api_endpoint PASSED [100%]

================================== FAILURES ===================================
___________ test_exact_invoice_lookup_returns_grounded_row_citation ___________
test_02_grounded_retrieval_and_citations.py:15: in test_exact_invoice_lookup_returns_grounded_row_citation
    assert any(s.source_row in (2, 3) for s in resp.sources)
E   assert False
E    +  where False = any(<generator object test_exact_invoice_lookup_returns_grounded_row_citation.<locals>.<genexpr> at 0x000001FE44321FF0>)
_______________ test_multi_turn_chat_maintains_session_context ________________
test_03_multi_turn_session_memory.py:40: in test_multi_turn_chat_maintains_session_context
    assert "850" in r1.answer or "850" in str(r1.computed_values)
E   assert ('850' in "I couldn't build a query from the selected data because the local query model didn't respond successfully." or '850' in "{'status': 'unavailable', 'reason': 'query_model_unavailable', 'engine': 'dynamic_sql'}")
E    +  where "I couldn't build a query from the selected data because the local query model didn't respond successfully." = ChatResponse(answer="I couldn't build a query from the selected data because the local query model didn't respond successfully.", route='analytics', sources=[SourceReference(source_file='pharmacy_pos.csv', source_row=None, label='pharmacy_pos.csv', file_id=None, revision=None, store_id=None)], computed_values={'status': 'unavailable', 'reason': 'query_model_unavailable', 'engine': 'dynamic_sql'}, session_id='sess-mt-1', timing=32.052).answer
E    +  and   "{'status': 'unavailable', 'reason': 'query_model_unavailable', 'engine': 'dynamic_sql'}" = str({'status': 'unavailable', 'reason': 'query_model_unavailable', 'engine': 'dynamic_sql'})
E    +    where {'status': 'unavailable', 'reason': 'query_model_unavailable', 'engine': 'dynamic_sql'} = ChatResponse(answer="I couldn't build a query from the selected data because the local query model didn't respond successfully.", route='analytics', sources=[SourceReference(source_file='pharmacy_pos.csv', source_row=None, label='pharmacy_pos.csv', file_id=None, revision=None, store_id=None)], computed_values={'status': 'unavailable', 'reason': 'query_model_unavailable', 'engine': 'dynamic_sql'}, session_id='sess-mt-1', timing=32.052).computed_values
---------------------------- Captured stdout call -----------------------------
[dynamic_sql] base _call_ollama failed: timed out
_____________ test_missing_invoice_abstains_without_hallucination _____________
test_04_roman_urdu_and_abstention_rails.py:25: in test_missing_invoice_abstains_without_hallucination
    assert any(tok in low for tok in ("not found", "no ", "could not", "unavailable"))
E   assert False
E    +  where False = any(<generator object test_missing_invoice_abstains_without_hallucination.<locals>.<genexpr> at 0x000001FE49D871D0>)
---------------------------- Captured stdout call -----------------------------
[dynamic_sql] base _call_ollama failed: timed out
=========================== short test summary info ===========================
FAILED test_02_grounded_retrieval_and_citations.py::test_exact_invoice_lookup_returns_grounded_row_citation
FAILED test_03_multi_turn_session_memory.py::test_multi_turn_chat_maintains_session_context
FAILED test_04_roman_urdu_and_abstention_rails.py::test_missing_invoice_abstains_without_hallucination
=================== 3 failed, 7 passed in 299.21s (0:04:59) ===================
```
