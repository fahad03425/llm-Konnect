"""Fine-tune a compact Asaan POS plan selector on reviewed examples only."""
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
from compact_planner import SYSTEM, make_user_message

MODEL = os.environ.get("PLANNER_BASE_MODEL", "Qwen/Qwen2.5-1.5B-Instruct")
OUT = os.environ.get("PLANNER_OUTPUT", str(ROOT / "artifacts" / "asaan-qwen2.5-1.5b-compact-lora"))


def load_reviewed(path: Path) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    bad = [row.get("id", "<no-id>") for row in rows if row.get("label_status") != "reviewed"]
    if bad:
        raise ValueError(f"Refusing to train on {len(bad)} non-reviewed labels: {bad[:5]}")
    return rows


def format_pair(row: dict, tokenizer) -> tuple[str, str]:
    prompt = tokenizer.apply_chat_template(
        [{"role": "system", "content": SYSTEM}, {"role": "user", "content": make_user_message(row)}],
        tokenize=False,
        add_generation_prompt=True,
    )
    completion = json.dumps(row["target"], ensure_ascii=False, separators=(",", ":")) + tokenizer.eos_token
    return prompt, completion


def main() -> None:
    import torch
    if not torch.cuda.is_available():
        raise SystemExit("CUDA GPU is required for this Colab training script.")
    train_rows = load_reviewed(ROOT / "data" / "compact_gold_train.jsonl")
    valid_rows = load_reviewed(ROOT / "data" / "compact_gold_validation.jsonl")
    if not train_rows or not valid_rows:
        raise ValueError("Reviewed compact train and validation splits must both contain examples")

    tokenizer = AutoTokenizer.from_pretrained(MODEL)
    pairs = [format_pair(row, tokenizer) for row in train_rows + valid_rows]
    longest = max(len(tokenizer(prompt + completion, add_special_tokens=False)["input_ids"]) for prompt, completion in pairs)
    max_length = max(1024, ((longest + 127) // 128) * 128)
    if max_length > 4096:
        raise ValueError(f"Compact prompt is still too long ({longest} tokens); stop before training and reduce the catalog prompt.")
    print(f"Reviewed compact examples: train={len(train_rows)}, validation={len(valid_rows)}; longest={longest}; max_length={max_length}")

    def to_dataset(rows: list[dict]) -> Dataset:
        return Dataset.from_list([
            {"prompt": prompt, "completion": completion}
            for prompt, completion in (format_pair(row, tokenizer) for row in rows)
        ])

    trainer = SFTTrainer(
        model=MODEL,
        train_dataset=to_dataset(train_rows),
        eval_dataset=to_dataset(valid_rows),
        peft_config=LoraConfig(
            r=8,
            lora_alpha=16,
            lora_dropout=0.05,
            target_modules="all-linear",
        ),
        args=SFTConfig(
            output_dir=OUT,
            num_train_epochs=2,
            per_device_train_batch_size=1,
            per_device_eval_batch_size=1,
            gradient_accumulation_steps=8,
            learning_rate=5e-5,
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
    trainer.train()
    trainer.save_model(OUT)
    tokenizer.save_pretrained(OUT)
    print(f"Saved compact Asaan POS LoRA adapter to {OUT}")


if __name__ == "__main__":
    main()
