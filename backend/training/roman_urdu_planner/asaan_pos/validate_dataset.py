"""Validate Asaan POS plan labels and export reviewed train/eval JSONL."""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).parent


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--export-reviewed", action="store_true", help="Write gold_train/validation/test.jsonl from rows labelled reviewed only.")
    args = parser.parse_args()
    catalog = read_json(ROOT / "calculation_catalog.json")
    schema = read_json(ROOT / "schema.json")
    calc_by_id = {c["id"]: c for c in catalog["calculations"]}
    columns = {
        f"{db['alias']}.{table['name']}": {c["name"] for c in table.get("columns", [])}
        for db in schema["databases"] for table in db["tables"] if table.get("kind") == "table"
    }
    rows = read_jsonl(ROOT / "data" / "all.jsonl")
    errors: list[str] = []
    expected_keys = {"status", "reason", "intent", "calculation", "source_tables", "measure", "time", "comparison", "group_by", "filters", "sort", "limit"}
    seen: set[str] = set()
    for row in rows:
        rid, plan = row.get("id", "<missing-id>"), row.get("target")
        if rid in seen:
            errors.append(f"{rid}: duplicate ID")
        seen.add(rid)
        if row.get("schema_id") != catalog["schema_id"]:
            errors.append(f"{rid}: schema_id mismatch")
        if row.get("split") not in {"train", "validation", "test"}:
            errors.append(f"{rid}: invalid split")
        if row.get("label_status") not in {"reviewed", "draft_unreviewed", "draft_needs_policy_review", "draft_needs_unit_review", "draft_needs_date_policy_review"}:
            errors.append(f"{rid}: invalid label_status {row.get('label_status')!r}")
        if not isinstance(plan, dict) or set(plan) != expected_keys:
            errors.append(f"{rid}: target keys differ from plan contract")
            continue
        if plan["status"] not in {"ready", "clarification", "unsupported"}:
            errors.append(f"{rid}: invalid status")
        if plan["status"] != "ready":
            if plan["calculation"] is not None or plan["intent"] is not None or plan["source_tables"] or plan["filters"] or plan["group_by"] or plan["time"].get("period") != "unspecified":
                errors.append(f"{rid}: non-ready plan contains executable fields")
            continue
        calc = calc_by_id.get(plan["calculation"])
        if calc is None:
            errors.append(f"{rid}: unknown calculation {plan['calculation']!r}")
            continue
        if row.get("label_status") == "reviewed" and not calc.get("state", "").startswith("ready"):
            errors.append(f"{rid}: reviewed label uses conditional/unsupported calculation {calc['id']}")
        if plan["intent"] != calc["intent"]:
            errors.append(f"{rid}: intent does not match calculation catalog")
        expected_op = calc.get("op")
        actual_op = (plan.get("measure") or {}).get("op")
        if expected_op != actual_op and not (expected_op == "compare_sum_across_periods" and actual_op == "sum"):
            errors.append(f"{rid}: measure operation {actual_op!r} differs from catalog operation {expected_op!r}")
        if not set(plan["source_tables"]).issubset(set(calc.get("source_tables", []))):
            errors.append(f"{rid}: source_tables exceed the calculation catalog's approved inputs")
        if not set(plan["source_tables"]).issubset(set(columns)):
            errors.append(f"{rid}: unknown source table")
        for slot_name in ("group_by", "filters"):
            slot_items = plan.get(slot_name, [])
            signatures = [json.dumps(item, sort_keys=True, ensure_ascii=False) for item in slot_items]
            if len(signatures) != len(set(signatures)):
                errors.append(f"{rid}: duplicate entries in {slot_name}")
        for group in plan["group_by"]:
            table, field = group.get("table"), group.get("field")
            if field not in columns.get(table, set()):
                errors.append(f"{rid}: unknown group field {table}.{field}")
        for filt in plan["filters"]:
            table, field = filt.get("table"), filt.get("field")
            if field not in columns.get(table, set()):
                errors.append(f"{rid}: unknown filter field {table}.{field}")
        dt = plan["time"]
        if dt["period"] in {"last_n_days", "next_n_days"} and (not isinstance(dt["days"], int) or dt["days"] < 1):
            errors.append(f"{rid}: rolling period requires positive days")
        if dt["period"] == "next_calendar_month" and dt["days"] is not None:
            errors.append(f"{rid}: next calendar month must not carry days")
    print(f"Rows: {len(rows)}; split counts: {dict(Counter(r['split'] for r in rows))}")
    print(f"Statuses: {dict(Counter(r['target']['status'] for r in rows))}")
    print(f"Review labels: {dict(Counter(r['label_status'] for r in rows))}")
    if errors:
        print("Validation errors:")
        for error in errors[:50]:
            print(f"- {error}")
        if len(errors) > 50:
            print(f"... and {len(errors) - 50} more")
        return 1
    if args.export_reviewed:
        for split in ("train", "validation", "test"):
            gold = [r for r in rows if r["split"] == split and r["label_status"] == "reviewed"]
            if split in {"train", "validation", "test"} and not gold:
                raise SystemExit(f"No reviewed rows for {split}; refusing to export an empty gold split")
            path = ROOT / "data" / f"gold_{split}.jsonl"
            path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in gold), encoding="utf-8")
            print(f"{path.name}: {len(gold)} reviewed examples")
    print("Dataset structure and calculation references are valid.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
