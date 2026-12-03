# Controlled chat pilot — 2026-10-11

## Implemented

The normal streaming and non-streaming chat methods now have a separate semantic_v3 pilot entry point. It runs after protected-question handling and before general routing, so supported Roman Urdu analytics and refusals share the qualified planner path. It passes the original question rather than a history-generated rewrite.

Activation requires both the server flag and an exact allowed session ID. Defaults are off with no allowed sessions. Other conversations continue through their existing routes. The older Asaan planner flag is separate.

The adapter verifies attempt_006 runtime hashes and the GO gate, uses Qwen 2.5 3B, resolves registered selected sources, respects table selection, reads only the calculation-column whitelist, and closes database connections before inference. A missing product catalog, failed gate, missing table, planner error or refused question produces a blocked answer and cannot fall back to general answer generation. Results expose plan, numeric value, date, table counts and read-only provenance through computed_values.

## Live smoke results

The actual workspace registry has separate sales (4 tables) and inventory (27 tables) groups. Use both groups together; their registered connections resolved successfully. Three tests exercised real RAGChat methods and local Qwen: non-streaming month invoice count, streaming month invoice count, and a refund-policy request. Both counts were 11, matching an independently executed read-only SQL query. The refund request was clarification. See smoke.json.

This was a chat-method integration check, not a browser/UI or running HTTP-server acceptance test. No global pilot setting was persisted or normal chat enabled.

## Enable one test conversation

In the PowerShell window used to start the backend, before launching it:

```powershell
$env:KONNECT_ASAAN_SEMANTIC_PILOT_ENABLED = 'true'
$env:KONNECT_ASAAN_SEMANTIC_PILOT_SESSION_IDS = '["YOUR_TEST_CHAT_SESSION_ID"]'
```

Use the session ID of the one conversation you want to test (the app sends it as session_id; it is also available in the existing chat session API). Start/restart the backend with its usual command from that same PowerShell window. Select both registered sales and inventory groups, or the consolidated Asaan group if one exists. Do not leave Data Scope empty.

The existing /api/chat and /api/chat/stream endpoints accept the same ChatRequest. For a direct API test, choose a known session ID such as asaan-pilot and put that exact ID in the environment list. Example body:

```json
{"question":"Is mahine ab tak kitne bill katay?","session_id":"asaan-pilot","domain":"pharmacy","source_files":["db://sales,inventory"]}
```

Check computed_values.planner == asaan_semantic_v3 and pilot == true to confirm the tested path. The selected conversation uses the pilot for its scoped pharmacy questions; other conversations are unaffected. Numeric totals continue to use the qualified renderer, currently English metric labels with explicit calculation basis.

## Next acceptance check

Provide 30–50 genuinely new Roman Urdu questions. Freeze expected plans and independent SQL answers before predictions, then exercise both chat modes. Include dates, grouping, medicine strengths, unit ambiguity, returns/tax/credit questions and unsupported requests. Do not train on these acceptance questions. Confirm business accounting policies before enabling normal chat.

To disable, set KONNECT_ASAAN_SEMANTIC_PILOT_ENABLED=false and restart the backend. No training run is required for this test.

## Regression evidence

The combined test run had 267 passes and six failures in the broader existing RAG suite. All six reproduce with the new pilot hook disabled: invoice paid-amount lookup, prefixed-batch lookup, three legacy routing expectations and the generic KPI response-shape expectation. The focused planner/calculator/chat integration suite passes 112 tests. This pilot does not qualify the whole legacy RAG application for release.
