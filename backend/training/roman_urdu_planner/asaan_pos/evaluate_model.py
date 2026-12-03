"""Evaluate exact Asaan POS JSON plans on reviewed examples only."""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))
from planner_prompt import CATALOG, PLAN_JSON_SCHEMA, SYSTEM, make_user_message

KEYS = set(PLAN_JSON_SCHEMA["required"])
CALCS = {c["id"]: c for c in CATALOG["calculations"]}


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


def valid_plan(plan: object) -> bool:
    if not isinstance(plan, dict) or set(plan) != KEYS:
        return False
    if not isinstance(plan.get("status"), str) or not isinstance(plan.get("reason"), str):
        return False
    if not isinstance(plan.get("source_tables"), list) or not isinstance(plan.get("group_by"), list) or not isinstance(plan.get("filters"), list):
        return False
    if not isinstance(plan.get("time"), dict):
        return False
    if plan.get("status") not in {"ready", "clarification", "unsupported"}:
        return False
    if plan["status"] != "ready":
        return (plan["intent"] is None and plan["calculation"] is None and plan["measure"] is None
                and not plan["source_tables"] and not plan["filters"] and not plan["group_by"]
                and plan["time"].get("period") == "unspecified" and plan["time"].get("field") is None
                and plan["time"].get("days") is None and plan["comparison"] is None
                and plan["sort"] is None and plan["limit"] is None and bool(plan["reason"]))
    if not isinstance(plan.get("calculation"), str):
        return False
    calc = CALCS.get(plan["calculation"])
    if not calc or plan["intent"] != calc["intent"]:
        return False
    if not isinstance(plan["calculation"], str) or not all(isinstance(t, str) for t in plan["source_tables"]):
        return False
    if not isinstance(plan["measure"], dict) or plan["reason"] != "":
        return False
    if plan["time"].get("period") not in {"today", "yesterday", "current_calendar_week", "previous_calendar_week", "current_month", "previous_calendar_month", "next_calendar_month", "last_n_days", "next_n_days", "all_available", "unspecified"}:
        return False
    if plan["time"]["period"] in {"last_n_days", "next_n_days"} and (not isinstance(plan["time"].get("days"), int) or plan["time"]["days"] < 1):
        return False
    if plan["measure"].get("op") != calc.get("op") and not (calc.get("op") == "compare_sum_across_periods" and plan["measure"].get("op") == "sum"):
        return False
    if not set(plan["source_tables"]).issubset(set(calc.get("source_tables", []))):
        return False
    if any(not isinstance(g, dict) or not isinstance(g.get("table"), str) or not isinstance(g.get("field"), str) for g in plan["group_by"]):
        return False
    if any(not isinstance(f, dict) or not isinstance(f.get("table"), str) or not isinstance(f.get("field"), str) or f.get("op") not in {"eq", "ne", "lt", "lte", "gt", "gte", "contains"} for f in plan["filters"]):
        return False
    if plan["comparison"] is not None and not isinstance(plan["comparison"], dict):
        return False
    if plan["sort"] is not None and not isinstance(plan["sort"], dict):
        return False
    if plan["limit"] is not None and (not isinstance(plan["limit"], int) or not 1 <= plan["limit"] <= 100):
        return False
    return all(isinstance(plan[k], list) for k in ("source_tables", "group_by", "filters"))


def predict_transformers(rows, model_name: str, adapter: str | None, max_new_tokens: int):
    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(model_name)
    model = AutoModelForCausalLM.from_pretrained(model_name, torch_dtype="auto", device_map="auto")
    if adapter:
        model = PeftModel.from_pretrained(model, adapter)
    model.eval()
    outputs = []
    for index, row in enumerate(rows, 1):
        print(f"Transformers evaluation {index}/{len(rows)}", flush=True)
        prompt = tokenizer.apply_chat_template(
            [{"role": "system", "content": SYSTEM}, {"role": "user", "content": make_user_message(row)}],
            tokenize=False, add_generation_prompt=True,
        )
        inputs = tokenizer(prompt, return_tensors="pt").to(model.device)
        with torch.inference_mode():
            generated = model.generate(**inputs, max_new_tokens=max_new_tokens, do_sample=False)
        outputs.append(tokenizer.decode(generated[0][inputs.input_ids.shape[1]:], skip_special_tokens=True))
    return outputs


def predict_ollama(rows, model: str, url: str, max_new_tokens: int):
    outputs = []
    for index, row in enumerate(rows, 1):
        print(f"Ollama evaluation {index}/{len(rows)}", flush=True)
        body = json.dumps({
            "model": model,
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": make_user_message(row)}],
            "stream": False,
            "options": {"temperature": 0, "num_predict": max_new_tokens, "num_ctx": 8192},
        }).encode("utf-8")
        request = Request(url, data=body, headers={"Content-Type": "application/json"})
        with urlopen(request, timeout=600) as response:
            outputs.append(json.loads(response.read().decode("utf-8"))["message"]["content"])
    return outputs


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", default=str(ROOT / "data" / "gold_test.jsonl"))
    parser.add_argument("--output", default=str(ROOT / "artifacts" / "asaan_eval.json"))
    parser.add_argument("--backend", choices=("transformers", "ollama"), default="transformers")
    parser.add_argument("--model", default="Qwen/Qwen2.5-1.5B-Instruct")
    parser.add_argument("--adapter")
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434/api/chat")
    parser.add_argument("--max-new-tokens", type=int, default=600)
    args = parser.parse_args()
    rows = [json.loads(line) for line in Path(args.input).read_text(encoding="utf-8").splitlines() if line.strip()]
    if not rows:
        raise SystemExit("Evaluation file is empty")
    unreviewed = [r.get("id") for r in rows if r.get("label_status") != "reviewed"]
    if unreviewed:
        raise SystemExit(f"Refusing to score {len(unreviewed)} non-reviewed labels; examples: {unreviewed[:5]}")
    outputs = predict_transformers(rows, args.model, args.adapter, args.max_new_tokens) if args.backend == "transformers" else predict_ollama(rows, args.model, args.ollama_url, args.max_new_tokens)
    results = []
    for row, raw in zip(rows, outputs):
        pred = extract_json(raw)
        results.append({"id": row["id"], "question": row["question"], "expected": row["target"], "predicted": pred, "raw": raw, "valid_json": pred is not None, "valid_plan": valid_plan(pred), "exact_plan": pred == row["target"]})
    n = len(results)
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    status_correct = sum(isinstance(r["predicted"], dict) and r["predicted"].get("status") == r["expected"]["status"] for r in results)
    calc_correct = sum(isinstance(r["predicted"], dict) and r["predicted"].get("calculation") == r["expected"]["calculation"] for r in results)
    intent_correct = sum(isinstance(r["predicted"], dict) and r["predicted"].get("intent") == r["expected"]["intent"] for r in results)
    expected_ready = sum(r["expected"].get("status") == "ready" for r in results)
    correctly_ready = sum(
        r["expected"].get("status") == "ready"
        and isinstance(r["predicted"], dict)
        and r["predicted"].get("status") == "ready"
        for r in results
    )
    false_clarifications = sum(
        r["expected"].get("status") == "ready"
        and isinstance(r["predicted"], dict)
        and r["predicted"].get("status") == "clarification"
        for r in results
    )
    valid_plan_count = sum(r["valid_plan"] for r in results)
    valid_executable_count = sum(
        r["valid_plan"] and isinstance(r["predicted"], dict) and r["predicted"].get("status") == "ready"
        for r in results
    )
    report = {
        "model": args.model,
        "adapter": args.adapter,
        "n": n,
        "valid_json": sum(r["valid_json"] for r in results) / n,
        # Structural validity alone includes well-formed refusals. Keep the
        # legacy key, but expose the distinction so it cannot be mistaken for
        # successful question understanding.
        "valid_plan": valid_plan_count / n,
        "valid_plan_shape": valid_plan_count / n,
        "valid_executable_plan": valid_executable_count / n,
        "exact_plan": sum(r["exact_plan"] for r in results) / n,
        "status_accuracy": status_correct / n,
        "intent_accuracy": intent_correct / n,
        "calculation_accuracy": calc_correct / n,
        "expected_ready_count": expected_ready,
        "ready_recall": correctly_ready / expected_ready if expected_ready else None,
        "false_clarification_count": false_clarifications,
        "false_clarification_rate": false_clarifications / expected_ready if expected_ready else None,
        "results": results,
    }
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"Reviewed examples: {n}; valid JSON: {sum(r['valid_json'] for r in results)}/{n}; "
        f"valid plan shape: {valid_plan_count}/{n}; executable plans: {valid_executable_count}/{n}; "
        f"exact plans: {sum(r['exact_plan'] for r in results)}/{n}; status: {status_correct}/{n}; "
        f"intent: {intent_correct}/{n}; calculation: {calc_correct}/{n}; "
        f"ready recall: {correctly_ready}/{expected_ready}; false clarifications: {false_clarifications}; saved {out}"
    )


if __name__ == "__main__":
    main()
