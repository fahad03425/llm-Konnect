"""Evaluate compact plans and their deterministic full-plan expansion."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))
from compact_planner import COMPACT_JSON_SCHEMA, SYSTEM, expand_compact, make_user_message, valid_compact
from evaluate_model import valid_plan
from retrieval_candidates import CandidateRetriever, read_rows


def extract_json(text: str):
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.S)
        if not match:
            return None
        try:
            return json.loads(match.group(0))
        except json.JSONDecodeError:
            return None


def predict_transformers(contexts, model_name: str, adapter: str | None, max_new_tokens: int):
    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(model_name)
    model = AutoModelForCausalLM.from_pretrained(model_name, torch_dtype="auto", device_map="auto")
    if adapter:
        model = PeftModel.from_pretrained(model, adapter)
    model.eval()
    outputs = []
    for index, context in enumerate(contexts, 1):
        print(f"Transformers evaluation {index}/{len(contexts)}", flush=True)
        prompt = tokenizer.apply_chat_template(
            [{"role": "system", "content": context["system"]}, {"role": "user", "content": context["user"]}],
            tokenize=False,
            add_generation_prompt=True,
        )
        inputs = tokenizer(prompt, return_tensors="pt").to(model.device)
        with torch.inference_mode():
            generated = model.generate(**inputs, max_new_tokens=max_new_tokens, do_sample=False)
        outputs.append(tokenizer.decode(generated[0][inputs.input_ids.shape[1]:], skip_special_tokens=True))
    return outputs


def predict_ollama(contexts, row_ids, model: str, url: str, max_new_tokens: int,
                   num_gpu: int, progress_path: Path):
    """Predict through local Ollama; checkpoint each row for safe CPU-only resume."""
    progress_path.parent.mkdir(parents=True, exist_ok=True)
    cached: dict[str, tuple[str, str]] = {}
    if progress_path.exists():
        for line in progress_path.read_text(encoding="utf-8").splitlines():
            try:
                item = json.loads(line)
                cached[item["id"]] = (item["signature"], item["raw"])
            except (json.JSONDecodeError, KeyError, TypeError):
                continue
    outputs = []
    for index, (row_id, context) in enumerate(zip(row_ids, contexts), 1):
        signature_payload = json.dumps({
            "model": model, "context": context, "max_new_tokens": max_new_tokens,
            "num_gpu": num_gpu,
        }, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        signature = hashlib.sha256(signature_payload.encode("utf-8")).hexdigest()
        cached_item = cached.get(row_id)
        if cached_item and cached_item[0] == signature:
            outputs.append(cached_item[1])
            print(f"Ollama evaluation {index}/{len(contexts)} (reused checkpoint)", flush=True)
            continue
        print(f"Ollama evaluation {index}/{len(contexts)}", flush=True)
        body = json.dumps({
            "model": model,
            "messages": [{"role": "system", "content": context["system"]}, {"role": "user", "content": context["user"]}],
            "stream": False,
            "format": context["schema"],
            "options": {
                "temperature": 0, "num_predict": max_new_tokens,
                "num_ctx": 8192, "num_gpu": num_gpu,
            },
        }).encode("utf-8")
        request = Request(url, data=body, headers={"Content-Type": "application/json"})
        with urlopen(request, timeout=600) as response:
            raw = json.loads(response.read().decode("utf-8"))["message"]["content"]
        outputs.append(raw)
        with progress_path.open("a", encoding="utf-8") as checkpoint:
            checkpoint.write(json.dumps({"id": row_id, "signature": signature, "raw": raw}, ensure_ascii=False) + "\n")
            checkpoint.flush()
    return outputs


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", default=str(ROOT / "data" / "compact_gold_validation.jsonl"))
    parser.add_argument("--output", default=str(ROOT / "artifacts" / "compact_eval.json"))
    parser.add_argument("--backend", choices=("transformers", "ollama"), default="ollama")
    parser.add_argument("--model", default="qwen2.5:1.5b-instruct")
    parser.add_argument("--adapter")
    parser.add_argument("--retrieval-data", help="Optional reviewed JSONL example pool; enables candidate narrowing and few-shot retrieval")
    parser.add_argument("--candidate-count", type=int, default=10)
    parser.add_argument("--example-count", type=int, default=3)
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434/api/chat")
    parser.add_argument("--max-new-tokens", type=int, default=320)
    parser.add_argument("--num-gpu", type=int, default=0,
                        help="Ollama GPU layers; default 0 forces local CPU inference")
    parser.add_argument("--progress", type=Path,
                        help="Resumable JSONL checkpoint; defaults beside --output")
    args = parser.parse_args()

    rows = [json.loads(line) for line in Path(args.input).read_text(encoding="utf-8").splitlines() if line.strip()]
    if not rows:
        raise SystemExit("Evaluation file is empty")
    unreviewed = [row.get("id") for row in rows if row.get("label_status") != "reviewed"]
    if unreviewed:
        raise SystemExit(f"Refusing to score {len(unreviewed)} non-reviewed labels; examples: {unreviewed[:5]}")
    retriever = CandidateRetriever(read_rows(Path(args.retrieval_data))) if args.retrieval_data else None
    contexts = []
    for row in rows:
        if retriever:
            system, user, schema, candidates = retriever.prompt(
                row, candidate_count=args.candidate_count, example_count=args.example_count,
            )
        else:
            system, user, schema, candidates = SYSTEM, make_user_message(row), COMPACT_JSON_SCHEMA, None
        contexts.append({"system": system, "user": user, "schema": schema, "candidates": candidates})

    progress_path = args.progress or Path(args.output).with_suffix(".progress.jsonl")
    raw_outputs = (
        predict_transformers(contexts, args.model, args.adapter, args.max_new_tokens)
        if args.backend == "transformers"
        else predict_ollama(
            contexts, [row["id"] for row in rows], args.model,
            args.ollama_url, args.max_new_tokens, args.num_gpu, progress_path,
        )
    )

    results = []
    for row, raw in zip(rows, raw_outputs):
        predicted = extract_json(raw)
        compact_valid = valid_compact(predicted)
        expanded = None
        if compact_valid:
            try:
                expanded = expand_compact(predicted)
            except (TypeError, ValueError, KeyError):
                compact_valid = False
        full_valid = compact_valid and valid_plan(expanded)
        expected_full = expand_compact(row["target"])
        results.append({
            "id": row["id"],
            "question": row["question"],
            "expected": row["target"],
            "expected_full": expected_full,
            "predicted": predicted,
            "predicted_full": expanded,
            "raw": raw,
            "valid_json": predicted is not None,
            "valid_compact_plan": compact_valid,
            "valid_plan_shape": full_valid,
            "valid_executable_plan": bool(full_valid and expanded["status"] == "ready"),
            "exact_compact_plan": predicted == row["target"],
            "candidate_calculations": contexts[len(results)]["candidates"],
        })

    count = len(results)
    expected_ready = [result for result in results if result["expected"].get("status") == "ready"]
    expected_nonready = [result for result in results if result["expected"].get("status") != "ready"]
    correctly_ready = sum(
        isinstance(result["predicted"], dict) and result["predicted"].get("status") == "ready"
        for result in expected_ready
    )
    false_clarifications = sum(
        isinstance(result["predicted"], dict) and result["predicted"].get("status") == "clarification"
        for result in expected_ready
    )
    calculation_correct = sum(
        isinstance(result["predicted"], dict)
        and result["predicted"].get("status") == "ready"
        and result["predicted"].get("calculation") == result["expected"].get("calculation")
        for result in expected_ready
    )
    status_correct = sum(
        isinstance(result["predicted"], dict)
        and result["predicted"].get("status") == result["expected"].get("status")
        for result in results
    )
    metrics = {
        "model": args.model,
        "adapter": args.adapter,
        "retrieval_data": args.retrieval_data,
        "candidate_count": args.candidate_count if retriever else None,
        "example_count": args.example_count if retriever else None,
        "backend": args.backend,
        "ollama_num_gpu": args.num_gpu if args.backend == "ollama" else None,
        "progress_path": str(progress_path) if args.backend == "ollama" else None,
        "n": count,
        "valid_json": sum(result["valid_json"] for result in results) / count,
        "valid_compact_plan": sum(result["valid_compact_plan"] for result in results) / count,
        "valid_plan_shape": sum(result["valid_plan_shape"] for result in results) / count,
        "valid_executable_plan": sum(result["valid_executable_plan"] for result in results) / count,
        "exact_compact_plan": sum(result["exact_compact_plan"] for result in results) / count,
        "status_accuracy": status_correct / count,
        "expected_ready_count": len(expected_ready),
        "ready_recall": correctly_ready / len(expected_ready) if expected_ready else None,
        "false_clarification_count": false_clarifications,
        "false_clarification_rate": false_clarifications / len(expected_ready) if expected_ready else None,
        "ready_calculation_accuracy": calculation_correct / len(expected_ready) if expected_ready else None,
        "nonready_status_accuracy": sum(
            isinstance(result["predicted"], dict)
            and result["predicted"].get("status") == result["expected"].get("status")
            for result in expected_nonready
        ) / len(expected_nonready) if expected_nonready else None,
        "results": results,
    }
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"Reviewed examples: {count}; valid compact: {sum(r['valid_compact_plan'] for r in results)}/{count}; "
        f"valid executable: {sum(r['valid_executable_plan'] for r in results)}/{count}; "
        f"exact compact: {sum(r['exact_compact_plan'] for r in results)}/{count}; "
        f"status: {status_correct}/{count}; ready recall: {correctly_ready}/{len(expected_ready)}; "
        f"false clarifications: {false_clarifications}/{len(expected_ready)}; saved {out}"
    )


if __name__ == "__main__":
    main()
