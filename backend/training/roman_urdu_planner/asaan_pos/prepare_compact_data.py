"""Export reviewed full-plan labels as compact wording-dependent targets."""
from __future__ import annotations

import json
from pathlib import Path
import sys

ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))
from compact_planner import compact_from_full, expand_compact, valid_compact


def main() -> None:
    checked = 0
    for split in ("train", "validation", "test"):
        source = ROOT / "data" / f"gold_{split}.jsonl"
        rows = [json.loads(line) for line in source.read_text(encoding="utf-8").splitlines() if line.strip()]
        if not rows:
            raise SystemExit(f"Reviewed split is empty: {source}")
        converted = []
        for row in rows:
            if row.get("label_status") != "reviewed":
                raise SystemExit(f"Refusing unreviewed label: {row.get('id')}")
            compact = compact_from_full(row["target"])
            if not valid_compact(compact):
                raise SystemExit(f"Invalid compact target: {row.get('id')}")
            # Expansion must preserve a valid, deterministic full plan. This
            # catches catalog drift before any training compute is used.
            expand_compact(compact)
            converted.append({**row, "target": compact})
        out = ROOT / "data" / f"compact_gold_{split}.jsonl"
        out.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in converted), encoding="utf-8")
        print(f"{out.name}: {len(converted)} compact reviewed targets")
        checked += len(converted)
    print(f"Checked {checked} reviewed targets; compact plans expand to valid full plans.")


if __name__ == "__main__":
    main()
