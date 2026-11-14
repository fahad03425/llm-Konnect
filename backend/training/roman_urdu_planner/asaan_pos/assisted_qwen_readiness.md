# Verified assisted Qwen planner: fixed benchmarks passed

Date: 2026-10-10. Decision: **GO for the tested assisted planner**.

## What actually passed

This uses the cached **Qwen2.5 3B Q4_K_M base model** through local Ollama. It does not use or repair the previous 1.5B LoRA adapter. V1 and V2 remain NO_GO.

1. A learned CPU classifier determines answerability from the Roman Urdu question.
2. For ready requests, its learned route scores propose three calculation candidates.
3. Qwen receives exact operation metadata and training-only question-to-route demonstrations, then selects a meaningful calculation ID.
4. Learned CPU slot heads and the trusted catalog expand that selection into the JSON plan.
5. Database arithmetic belongs to the deterministic allowlisted calculator; Qwen does not compute totals.

These are learned wording mappings, rather than a manually maintained list of every Roman Urdu phrase. The assisted model depends on the CPU classifier and retrieval context. Its scores are not standalone Qwen or LoRA scores.

## Complete frozen benchmark results

| Set | Questions | Ready precision | Ready recall | Raw Qwen calculation selection | Exact plan on expected-ready | Decision |
|---|---:|---:|---:|---:|---:|---|
| gold_validation | 75 | 100.0% | 97.1% | 97.1% | 32/35 (91.4%) | GO |
| cpu_audit_test | 90 | 100.0% | 100.0% | 100.0% | 30/30 (100.0%) | GO |
| cpu_confirmation_test | 67 | 96.4% | 100.0% | 100.0% | 27/27 (100.0%) | GO |

The thresholds were unchanged: at least 20 examples in each status class, 95% valid plans and ready precision, 90% ready recall and calculation accuracy, 90% accuracy for each requested slot, and 80% exact ready plans. Raw Qwen calculation selection additionally must reach 90% on **all expected-ready questions**; a ready question deferred by the CPU gate counts as incorrect. No wrong Qwen route is replaced with a CPU route afterward.

All 232 questions received the same 31-table group. Frozen labels and evaluation files were preserved. Training/evaluation question overlap is zero. Candidate recall was 97.1%, 100%, and 100% respectively. These are authored development benchmarks; confirmation questions were excluded from training, but previous aggregate feedback informed general design changes. They are not independent production certification.

## Changes and measured evidence

- Numeric choices and the old arbitrary route codes caused unnecessary route mapping work. The tested model selects meaningful route IDs.
- Calculation candidates expose exact sum/count/list/quantity/price operations and training demonstrations.
- Temporal intent is preserved: expiring-soon stock value differs from all-stock value; period comparison differs from a single total. Exact date values are extracted afterward.
- Qwen does not decide answerability in the passing design. Earlier CPU-only 1.5B tests still failed; one complete assisted test reached only 26/35 correct calculation selections. Those failures remain saved.
- The aggregate gate recomputes scores from actual predictions. A tampered passing summary was rejected in a gate integrity check.
- The usable prediction CLI matched candidate prompts and replayed plans for all 232 evaluated questions. There were 92 Qwen calls across the full benchmark; other requests were handled by the learned answerability gate.
- An actual local CLI query produced `sales.invoice_total`, `period=today`, for a recorded invoice GRAND_TOTAL request.

## Hardware and GPU usage

The three passing runs used the user's **local GPU**, with Ollama reporting 2,923,020,288 bytes of VRAM allocated for Qwen3B and context 4096. The complete validation run took about 118 seconds. Audit and confirmation completed in about 169 and 160 seconds while sharing the same local model. No Colab quota was spent and no new LoRA training was performed.

## Use locally

With Ollama running and the cached `qwen2.5:3b` model available, run from the backend folder:

```powershell
& '..\.test-python313\python.exe' '.\training\roman_urdu_planner\asaan_pos\predict_qwen_assisted.py' --question 'Aaj ke recorded invoices ka GRAND_TOTAL jama kar ke batao.'
```

Add `--device cpu` for CPU inference. The command returns the JSON plan and records whether Qwen was called. It verifies the passing model and runtime file hashes before inference. An invalid model output becomes a clarification, rather than silently substituting another route.

## Remaining limits and next step

One expected-ready validation request was deferred; two additional validation plans had slot differences. One confirmation request was incorrectly considered ready, giving 96.4% ready precision. These remain visible; passing the threshold does not mean zero errors.

The tested CLI creates plans. It is not integrated into the application's query endpoint, and these tests do not verify numerical results against the live Asaan database. The next step is integration with the allowlisted executor and paired database-answer checks. Another Colab training run is not needed to establish this benchmark result. The old LoRA adapter must not be promoted using these assisted-pipeline scores.

## Remaining benchmark discrepancies

- gold_validation: **Inventory ki retail value ka total nikal do.**
  - Differences: `{"status":{"expected":"ready","predicted":"clarification"},"reason":{"expected":"","predicted":"clarify_inventory_value_basis:purchase_cost_or_sale_price"},"calculation":{"expected":"inventory.estimated_sale_value","predicted":null}}`

- gold_validation: **Sab customer balances jor kar total batao.**
  - Differences: `{"group_by":{"expected":[],"predicted":[{"table":"inventory.tbl_7","field":"NAME"}]}}`

- gold_validation: **Tamam statuses ke purchase-order header totals ka kul jama dikhao.**
  - Differences: `{"period":{"expected":"all_available","predicted":"unspecified"}}`

- cpu_confirmation_test: **Sirf sent purchase-order status ke amounts nikaal dein.**
  - Differences: `{"status":{"expected":"clarification","predicted":"ready"},"reason":{"expected":"clarify_purchase_status:sent_status_code_unmapped","predicted":""},"calculation":{"expected":null,"predicted":"purchases.order_total"}}`
