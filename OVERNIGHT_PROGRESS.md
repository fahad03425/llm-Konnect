# Overnight development progress

The active clone is llm-Konnect-latest. No checkpoint was created because source, frozen-reference and SQLite changes already shared the working tree. Nothing was staged.

| Phase | Status | Evidence and limitations |
| --- | --- | --- |
| 2 Website ingestion | VERIFIED END-TO-END through the API | Indexed https://example.com/ and used its URL and paragraph citation in offline Ask with cached embeddings and local Ollama. Duplicate and refresh retained the source ID. Strict offline returned HTTP 403 for a remote refresh. Browser form interaction and a physically disconnected machine were not tested. |
| 3 Python SDK | VERIFIED END-TO-END on loopback | Built and installed the local wheel without external dependencies. A separate consumer indexed and queried a TXT file with a paragraph citation. The updated wheel also verified a mapped CSV, January revenue of 200, and deterministic local HTML/PDF with Ollama unavailable. |
| 4 Shopify | PARTIALLY VERIFIED | Connector and workflow regressions passed 16/16. A mocked GraphQL import produced an encrypted local snapshot. After token deletion and with remote HTTP blocked, KPIs and HTML/PDF verification passed. The retention planner now recommends review actions only when ratings exist. Live Shopify credentials and live synchronization were unavailable. |
| 5 WordPress | PARTIALLY VERIFIED; plugin acceptance BLOCKED | Indexed WordPress-shaped HTML and answered "Return unopened orders within 30 days." in strict offline mode with the fixture URL and paragraph 1. No plugin or local PHP/WordPress runtime was found. Plugin installation and authenticated synchronization were not verified. |
| 6 Cross-feature acceptance | PARTIALLY VERIFIED | General Commerce actual HTTP 25/25, E-commerce 19/19, Pharmacy 17/17 supported and 2/2 correct unsupported outcomes. Website, strict offline, local documents, reviews and reporting 68/68. Reporting after the Shopify fix 26/26. Desktop TypeScript and offline desktop tests 4/4. Combined Chroma and ingestion run 49 passed and 3 startup-related failures. Chroma containment alone passed 9/9, including all three failures and real worker restart. Timing under concurrent load remains a risk. |

## 50-question acceptance

Website and SDK shared one 50-question acceptance suite with 49 correct answers, 98% accuracy. Ollama candidate generation timed out after 120 seconds, so an assistant-authored set was keyed against ten fixture pages before execution. The suite used the installed SDK, an isolated Uvicorn listener, actual local Chroma and Ollama, and mocked website transport. A separate test fetched the real public Example Domain page.

Case 44 failed. The selected billing page lacked a credit card number. Ask quoted an unrelated paragraph about cash on delivery instead of reporting insufficient evidence. No credit card number was generated.

Artifacts are in .test-tmp/phase1-source-verification-be7b4c024d6c46a9a8127fe4fd4faf93, including answer-key.json, actual-responses.jsonl, score.json, and the harness and fixture source. No Shopify-specific or WordPress-specific 50-case score was recorded.

## Files changed

- backend/app/ingestion/website.py, backend/app/api/kb.py, backend/app/rag/chat.py, backend/app/rag/models.py
- backend/tests/test_website_ingestion.py, desktop/src/pages/ConnectSource.tsx
- pyproject.toml, sdk/llm_konnect/__init__.py, sdk/README.md
- backend/app/reporting/planner.py
- OVERNIGHT_PROGRESS.md

Phase 4 frontend and backend remained on PIDs 9496 and 19060. Tests used disposable registry and Chroma storage. No changes were made to the original project, Phase 4 reference, browser credentials or running services.

Remaining work: verify Shopify against an authorized shop, obtain the intended WordPress plugin and local runtime, exercise the website form interactively, and improve abstention when retrieved text is unrelated to the question.

## Follow-up: selected-source Ask grounding

- Reproduced in the saved actual HTTP response for case 44. The selected billing fixture never contained a card number, but Ask cited a cash-on-delivery policy.
- Root cause: the selected-document route checked whether the quote occurred in a retrieved chunk, without checking its relevance to the question. The model-unavailable branch also attached citations to raw search excerpts.
- Changed the prompt to require direct evidence, added a lightweight relevance guard before citation creation, and removed unverified citations from the model-unavailable path. Added a focused Chat API regression.
- In progress: full regression reruns and a separate local llama3 question-generation attempt in short batches.
- Regression update: website/strict-offline/documents/reviews/reporting passed 68/68; focused website assertions including the unavailable-model fallback passed 8/8; desktop offline 4/4 and TypeScript passed; actual HTTP General Commerce 25/25, E-commerce 19/19, and Pharmacy 17/17 supported plus 2/2 unsupported passed.
- First exact replay attempt timed out during cold indexing before Ask. The retry indexes only the billing fixture and uses a longer disposable client timeout.
- The independent local llama3 model returned usable wording but inconsistent JSON shapes. Raw batches were retained. A numbered-output follow-up is generating the remaining candidates, which will be checked against the fixture before any scoring run.
- Exact case 44 passed over loopback Uvicorn and the installed SDK. HTTP 200 with "No supported answer was found in the selected documents" and an empty sources array. Artifact: .test-tmp/phase1-source-verification-db988c8f2f8140af8ff4bb911167a807/actual-responses.jsonl.
- Reviewed and saved 50 questions drafted by local llama3:latest from existing scenario prompts. Rejected rewrites that changed the requested fact. Locked the answer key from the fixture before the Phi-4 Mini API run. Artifacts: .test-tmp/grounding-final-bdf6584441dc46aab9e5f8719901a89e.
- Independent run 1 completed at 47/50 (94%). Case 44 passed. Case 31 declined a supported answer with inflected wording, while cases 48 and 50 cited general policy instead of the requested phone number and specific order. The responses and score remain in grounding-final-bdf6584441dc46aab9e5f8719901a89e.
- Added regular inflection matching, explicit record-ID checks, and evidence-type validation for phone-number requests. Added API regression assertions for all three cases. Full 50-case rerun: grounding-final-7e0a8d5cf25e4cc8b298bb5a8fdfc608.
- Native WordPress environment check found no PHP, WP-CLI, Docker, or PHP plugin files in the active source. Live Shopify remains limited by unavailable authorized shop credentials; prior isolated workflow passed 16/16 with mocked upstream.
- Final independent run passed 50/50 (100%), above the required 40/50. Local llama3:latest drafted all question wording from prior scenario prompts. The answer key was checked before execution. Phi-4 Mini answered over loopback Uvicorn via the installed SDK, with strict offline policy, cached embeddings, real Chroma and a mocked remote fetch. Every expected answer and supporting URL/paragraph passed. All unsupported cases, including 44, 48 and 50, returned no answer and no citations.
- Final evidence: .test-tmp/grounding-final-7e0a8d5cf25e4cc8b298bb5a8fdfc608/question-set.json, answer-key.json, actual-responses.jsonl (includes per-question verdict), and score.json.
- After the last fixes, backend regressions passed 68/68 and Shopify mock integration passed 16/16. Earlier in this fix cycle, General Commerce 25/25, E-commerce 19/19, Pharmacy 17/17 supported plus 2/2 unsupported, and desktop offline 4/4 passed. No live Shopify or native WordPress pass is claimed.
- Modified backend/app/rag/chat.py, backend/tests/test_website_ingestion.py, and this file. All runs used disposable storage. No original project, Phase 4 reference, protected database or credentials were modified.
## Follow-up: verify the requested fact before citing

- Reproduced a new false positive via POST /api/chat with controlled retrieval and model outputs. A return-cost question accepted "Returns expire after 30 days." The before-fix failing API regression is at .test-tmp/citation-verifier-4ebc0bf0b3914441927062d741fe7ae4/before.txt.
- Root cause: a verbatim quote and overlapping topic words did not establish that the requested attribute was present. Selected-document Ask now performs a separate local model check on the exact question and quote, and emits citations only after an affirmative boolean verdict. A malformed or unavailable verification cannot emit a citation. The focused regression checks answerable and unsupported cases.
- Final new run: 48/50 (96%), above 40/50. All ten unsupported questions correctly abstained without citations. Two answerable questions were missed, about PO-box delivery and pickup verification codes. The separate live return-policy replay passed 2/2, including paragraph 1 for the return window and no sources for missing return cost.
- Llama 3 independently rephrased scenarios. Four prior Llama 3 wordings were retained where new drafts changed meaning or were malformed. Fixture answer keys were checked and written before running Phi-4 Mini through the real Chat API, installed SDK, and isolated Uvicorn. Runtime used strict offline, real Chroma, cached embeddings, and mocked website fetching.
- New run artifacts: .test-tmp/citation-verifier-a6b137192ce24699a7b43443c40174ad/question-set.json, answer-key.json, actual-responses.jsonl, returns-replay.json, score.json. Raw model drafts and review record are in .test-tmp/citation-verifier-24c2ae484df3430dac0b705b52b75f17.
- New regressions: 68 passed, zero failed. Two normal/streaming fixture tests initially assumed one inference call. Updated them to assert the new second verification call for candidates with matching evidence, and no verification call for invented quotes. Changed backend/app/rag/chat.py, backend/tests/test_website_ingestion.py, backend/tests/test_local_documents.py, and this log. All runs used disposable storage.

## Follow-up: answerable delivery questions

- Reproduced both declines through the real isolated Chat API. Chroma ranked the PO-box policy first (paragraph 2, score 0.8070) and the collection-code instruction first (paragraph 4, score 0.8358). Phi-4 Mini selected both quotes verbatim, then the boolean-only verifier rejected both. Before-fix trace and responses: .test-tmp/delivery-ask-e0e3c8b67111485d96ae2b8cd75682c6.
- Local prompt probes showed that stating the answer first let the verifier recognize the abbreviation, the explicit denial, and the requested code type. One probe returned answer "missing" with a contradictory positive flag for unrelated return cost. The implementation rejects that combination and requires the second-pass answer to be present in the quote, except for yes/no answers to yes/no questions. The original selected-source, verbatim quote, topic, identifier and phone checks remain.
- Added focused checks for both answerable questions and for a request for actual pickup-code digits, which are absent from the fixture. API rerun and trace: .test-tmp/delivery-ask-b23fd6c275a84985a7c01088036ae37d.
- Verified both exact questions on the updated real Chat API. PO-box delivery answered "Drivers cannot deliver to PO boxes." with paragraph 2. Pickup answered "Provide the collection code from your receipt at pickup." with paragraph 4. A separate question asking for the actual digits abstained with no citations. The return-cost negative and return-window positive controls also passed.
- Complete rerun of the same independently generated 50-question suite: 50/50 (100%), including 10/10 unsupported questions with zero citations. Real loopback Uvicorn, installed SDK, local Phi-4 Mini, real Chroma and synthetic website content with mocked fetch. Final score, responses, source trace and targeted replays are in .test-tmp/delivery-ask-b23fd6c275a84985a7c01088036ae37d.
- Relevant regressions: 68 passed, zero failed. Modified backend/app/rag/chat.py, backend/tests/test_local_documents.py, backend/tests/test_website_ingestion.py and this log. Tests used disposable storage.

## Final proposal acceptance follow-up

- Ask citation verification remains VERIFIED. Preserved the implementation and .test-tmp/delivery-ask-b23fd6c275a84985a7c01088036ae37d artifacts from the 50/50 HTTP run and 68/68 regression run.
- Native WordPress acceptance is BLOCKED in this environment. The active source contains no PHP plugin or installation package. PHP, WP-CLI and Docker are absent from PATH, and wsl -l -q reports WSL is not installed. The previously verified WordPress-shaped website ingestion is separate from plugin acceptance.
- Live Shopify acceptance is BLOCKED pending an authorized shop and credentials. No Shopify credential variable names are exposed in the process environment. Existing credential stores were left untouched.
- Started disposable Chroma containment, publication and ingestion checks and a broader cross-feature regression run.
- Chroma original combined run: 36 passed. The previously observed worker initialization timeouts did not recur. Prior failures used a 3-second cold spawn budget for the stalled-write check and 30 seconds for real-worker checks, versus 180 seconds in production. Chroma containment fixtures now use the production startup default while preserving explicit stall deadlines and operation timeouts. Added a three-caller cold-start check for worker reuse and record preservation. The expanded Chroma, ingestion safety and document suite passed 37/37, and the new test passed three consecutive times with default production queue and startup budgets. No production Chroma code changed. Intermittent failures under the earlier resource contention remain unverified.
- Cross-feature first run: 134 passed and 13 Pharmacy setup errors. The Pharmacy test referenced a nonexistent data/samples path. All 13 passed against the tracked fixture; corrected the test path and the full rerun passed 147/147. Coverage includes website, local documents, strict offline, reviews, reporting, E-commerce chat, General Commerce, and Pharmacy.
- Shopify fixture-backed connector and integration rerun passed 16/16. Desktop application type-check and offline tests passed 4/4.
- Only two test files and this log changed. No major feature or runtime change required a fresh 50-question suite. Prior Ask API and SDK evidence was preserved. Native WordPress and live Shopify remain open.

## Follow-up: WordPress plugin completion

- Completed `integrations/wordpress/llm-konnect/llm-konnect.php` (v0.2.0): added activation/deactivation lifecycle hooks, `uninstall.php` cleanup, WooCommerce orders and products CSV export (`export_woo_orders`, `export_woo_products`), canonical field mappings (`woo_orders_mapping`, `woo_products_mapping`), and `sync_csv_to_backend` sending `mapping` to `POST /api/kb/ingest`. Fixed error notice detection to use an explicit `$is_error` flag.
- Updated `integrations/wordpress/llm-konnect/readme.txt` and expanded `integrations/wordpress/test-plugin.php` (17 checks).
- Verified PHP syntax with `C:\xampp\php\php.exe -l` (PHP 8.2.12) across `llm-konnect.php`, `uninstall.php`, and `test-plugin.php` (0 syntax errors), and ran `php -n integrations\wordpress\test-plugin.php` (17/17 checks passed).
- Added `backend/tests/test_wordpress_api.py` (8 tests) using a disposable `FileRegistry` and mocked `_kb.add_dataframe`, verifying `/api/health`, `/api/kb/sources`, `/api/kb/websites` validation, `/api/chat` validation, and WooCommerce orders/products CSV ingestion with canonical mappings via `POST /api/kb/ingest`.
- Ran `test_wordpress_api.py`, `test_website_ingestion.py`, `test_strict_offline.py`, and `test_local_documents.py` with `.venv-task3\Scripts\python.exe`: 51 passed, 0 failed.
- Live WordPress/WooCommerce runtime installation and live WooCommerce store synchronization remain unverified (no running WordPress/WooCommerce instance in this environment).

