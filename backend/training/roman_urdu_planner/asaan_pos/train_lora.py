"""LoRA fine-tuning for the reviewed Asaan POS Roman Urdu plan dataset.

Run on a CUDA GPU (Colab/Kaggle recommended). First run validate_dataset.py
--export-reviewed so draft labels cannot enter supervised training.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys

from datasets import Dataset
from peft import LoraConfig
from transformers import AutoTokenizer
from trl import SFTConfig, SFTTrainer

ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))
from planner_prompt import SYSTEM, make_user_message

MODEL = os.environ.get("PLANNER_BASE_MODEL", "Qwen/Qwen2.5-1.5B-Instruct")
OUT = os.environ.get("PLANNER_OUTPUT", str(ROOT / "artifacts" / "asaan-qwen2.5-1.5b-roman-urdu-lora"))


def load_reviewed(path: Path) -> list[dict]:
    rows = [json.loads(s) for s in path.read_text(encoding="utf-8").splitlines() if s.strip()]
    unreviewed = [r.get("id", "<no-id>") for r in rows if r.get("label_status") != "reviewed"]
    if unreviewed:
        raise ValueError(f"Refusing to train on {len(unreviewed)} non-reviewed labels: {unreviewed[:5]}")
    return rows


def format_pair(row: dict, tokenizer) -> tuple[str, str]:
    prompt = tokenizer.apply_chat_template(
        [{"role": "system", "content": SYSTEM}, {"role": "user", "content": make_user_message(row)}],
        tokenize=False, add_generation_prompt=True,
    )
    completion = json.dumps(row["target"], ensure_ascii=False, separators=(",", ":")) + tokenizer.eos_token
    return prompt, completion


def main() -> None:
    import torch
    if not torch.cuda.is_available():
        raise SystemExit("CUDA GPU is required for this fine-tuning script. Use a Colab/Kaggle GPU runtime.")
    train_rows = load_reviewed(ROOT / "data" / "gold_train.jsonl")
    valid_rows = load_reviewed(ROOT / "data" / "gold_validation.jsonl")
    if not train_rows or not valid_rows:
        raise ValueError("Reviewed train and validation splits must both contain examples")
    tokenizer = AutoTokenizer.from_pretrained(MODEL)
    pairs = [format_pair(r, tokenizer) for r in train_rows + valid_rows]
    longest = max(len(tokenizer(p + c, add_special_tokens=False)["input_ids"]) for p, c in pairs)
    max_length = max(1024, ((longest + 255) // 256) * 256)
    if max_length > 8192:
        raise ValueError(f"Longest full planner example is {longest} tokens; shorten the schema/catalog prompt before training.")
    print(f"Reviewed examples: train={len(train_rows)}, validation={len(valid_rows)}; longest={longest}; max_length={max_length}")

    def dataset(rows: list[dict]) -> Dataset:
        return Dataset.from_list([
            {"prompt": prompt, "completion": completion}
            for prompt, completion in (format_pair(r, tokenizer) for r in rows)
        ])

    trainer = SFTTrainer(
        model=MODEL,
        train_dataset=dataset(train_rows),
        eval_dataset=dataset(valid_rows),
        peft_config=LoraConfig(r=16, lora_alpha=32, lora_dropout=0.05, target_modules="all-linear"),
        args=SFTConfig(
            output_dir=OUT,
            num_train_epochs=3,
            per_device_train_batch_size=1,
            per_device_eval_batch_size=1,
            gradient_accumulation_steps=8,
            learning_rate=1e-4,
            logging_steps=5,
            eval_strategy="epoch",
            save_strategy="epoch",
            save_total_limit=2,
            completion_only_loss=True,
            max_length=max_length,
            fp16=True,
            gradient_checkpointing=True,
            report_to="none",
        ),
    )
    if len(trainer.train_dataset) == 0 or len(trainer.eval_dataset) == 0:
        raise ValueError("Trainer removed all rows; inspect max_length and prompt formatting")
    trainer.train()
    trainer.save_model(OUT)
    tokenizer.save_pretrained(OUT)
    print(f"Saved Asaan POS LoRA adapter to {OUT}")


if __name__ == "__main__":
    main()
