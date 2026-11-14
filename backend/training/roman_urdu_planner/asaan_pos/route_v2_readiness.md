# Qwen route experiment V2

**Ready for one bounded GPU test.** This is eligibility for an experiment,
not evidence that Qwen now meets semantic accuracy benchmarks. The previous
adapter and its NO-GO record remain unchanged.

The previous protocol trained generative three-field JSON for 80 updates with
accumulation eight: 640 out of 768 examples were seen. V2 trains one short code
from a fixed 44-route codebook. Each code supplies status, calculation ID and
reason. The catalog supplies the remaining fixed calculation fields; the same
saved CPU slot model expands wording-dependent fields in both paired evaluations.

Generation uses a token trie that permits only complete valid route codes and
EOS. It cannot invent a calculation name or omit a namespace. It still can
choose the wrong valid route, which the GPU evaluation must measure. There is
no CPU route fallback in V2. Both raw route accuracy and expanded plan accuracy
are saved to prevent format repairs or slot expansion from hiding route errors.

Offline gates:

- 768 reviewed training examples: 256 ready, 256 clarification, 256 unsupported.
- All 44 training route classes represented, at least eight examples per class.
- Four training-only accounting-policy paraphrases repair thin class support;
  no evaluation utterance is copied into training.
- Zero question overlap with validation, audit, confirmation or original test.
- Actual Qwen tokenizer checked: longest supervised sequence 786 tokens; each
  route code is at most three tokens. No targets are truncated or fully masked.
- Every valid code prefix is checked against the actual constrained-generation
  callback; prompt token-ID type is explicit across Transformers versions.
- Data, tokenizer, codebook, runner and CPU model files are hashed.
- Cap: 96 optimizer updates with accumulation eight, one complete shuffled pass
  over all 768 examples. The adapter is fresh; it does not continue v1 weights.
- Resume checkpoints every 20 updates; completed output refuses retraining.

Open `Asaan_POS_Route_V2.ipynb` in Colab, select a T4 GPU, and upload
`asaan_route_v2_bundle.zip`. Run the CPU check cell before the training cell.
Download `asaan_route_v2_results.zip` when it finishes. Use only this new notebook;
the older protocol stays blocked. No GPU has been used preparing V2.

Acceptance gates remain unchanged: ready precision 95%, ready recall 90%,
calculation and requested slot accuracy 90%, exact ready plans 80%. Base and
adapter use the same V2 prompt and constraints, so compare those paired results;
v1 baseline metrics are not directly comparable. The existing evaluation sets
have already informed development and are not a new blind production test.

If V2 fails, inspect its per-question raw routes before any longer GPU run.
`route_v2/readiness.json` records the offline gate evidence and file hashes.
