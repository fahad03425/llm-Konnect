# Actual adapter experiment

Status: prepared; NOT trained in this session. No Colab GPU connection is available to this coding session.

1. Open Top10_Roman_Urdu_LoRA.ipynb in Colab. Select a T4 GPU.
2. Run install, upload top10_training_bundle.zip, then run training.
3. Download top10_results.zip and provide it for inspection.

The base and adapter are both tested on the same 10 training questions and a separate 10-question wording set. Do not claim general reliability from memorizing 10 questions. No examples from unseen.json enter training.

Labels: 1/10 invoice_total today; 2 clarification (morning start); 3 compare today/yesterday; 4 invoice_total previous Friday; 5 invoice_count month-to-date; 6 payment policy clarification; 7 returns policy clarification; 8 net-sales policy clarification; 9 largest invoice today. All ready invoice metrics use GRAND_TOTAL with all recorded statuses. Cash received is not invoice revenue.

This uses a NEW Qwen2.5-1.5B LoRA because the previous adapter's inadequate behavior should not contaminate this isolated experiment. It does not train Qwen3B, activate an adapter in Ollama, or modify the existing frozen planner. The experiment JSON contract is smaller and must be wired to its matching executor before use in chat.

## Local chat integration

The received top10_results.zip is imported under imported_results. Its actual adapter weights were converted using llama.cpp b6500 and registered in Ollama as asaan-top10-lora:latest on qwen2.5:1.5b. This is quantized-base deployment, so Colab accuracy must not be assumed unchanged.

Select asaan-top10-lora:latest in the chat model dropdown and select the Asaan sales scope. This activates app/analytics/top10_adapter.py: actual model inference → strict four-field JSON validation → bounded read-only invoice SQL → answer. Supported operations: invoice_total, invoice_count, largest_invoice, compare_invoice_totals. Responses show [Experimental top10 LoRA]. Raw JSON and adapter hash are returned in computed_values. No fallback silently replaces a failed adapter plan.

Live verification: original first training question produced invoice_total/today and PKR 0.00, matching SQL for 2026-10-11, in 1.77s. Typo question 'ajj kitni sale huwi' produced invoice_total with period=null; rejected as invalid in 6.48s. The typo has NOT been corrected by a hardcoded handler. Nine targeted integration/calculator tests passed.

Selecting qwen2.5:3b restores the prior scoped semantic pilot. The adapter does not support arbitrary pharmacy questions; it is an experiment trained on 10 examples.
