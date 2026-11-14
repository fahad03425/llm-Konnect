"""Validate CPU experiment labels, provenance, and frozen evaluation isolation."""
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent))
from compact_planner import CALCS,compact_from_full,valid_compact
from cpu_planner import read,grouped_schema
ROOT=Path(__file__).parent

def validate():
    train=read(ROOT/"data/gold_train.jsonl")+read(ROOT/"data/cpu_synthetic_train.jsonl")
    scope=grouped_schema(); questions={}; ids=set()
    for r in train:
        assert r["id"] not in ids,r["id"];ids.add(r["id"])
        assert r["label_status"]=="reviewed",r["id"]
        c=compact_from_full(r["target"]); assert valid_compact(c),r["id"]
        q=r["question"].casefold().strip()
        if q in questions: assert questions[q]==c, f"Conflicting labels: {q}"
        questions[q]=c
        for slot in ("group_by","filters"):
            for value in c[slot]: assert value["field"] in scope[value["table"]],r["id"]
        if r.get("synthetic"): assert r.get("scenario_family") and "Synthetic training" in r["review_note"]
    hashes=json.loads((ROOT/"artifacts/frozen_evaluation_hashes.json").read_text())
    for split,expected in hashes.items():
        path=ROOT/f"data/gold_{split}.jsonl"
        assert hashlib.sha256(path.read_bytes()).hexdigest()==expected,f"Frozen {split} changed"
        assert not set(questions)&{r["question"].casefold().strip() for r in read(path)},f"Leakage into {split}"
    audit=ROOT/"data/cpu_audit_test.jsonl"
    if audit.exists():
        meta=json.loads((ROOT/"artifacts/cpu_audit_frozen.json").read_text())
        assert hashlib.sha256(audit.read_bytes()).hexdigest()==meta["sha256"],"Audit changed"
        assert not set(questions)&{r["question"].casefold().strip() for r in read(audit)},"Audit leakage"
    confirmation=ROOT/"data/cpu_confirmation_test.jsonl"
    if confirmation.exists():
        meta=json.loads((ROOT/"artifacts/cpu_confirmation_frozen.json").read_text())
        assert hashlib.sha256(confirmation.read_bytes()).hexdigest()==meta["sha256"],"Confirmation changed"
        assert not set(questions)&{r["question"].casefold().strip() for r in read(confirmation)},"Confirmation leakage"
    covered={r["target"]["calculation"] for r in train if r["target"]["status"]=="ready"}
    assert {c for c,item in CALCS.items() if item["state"].startswith("ready")}<=covered
    result={"training_n":len(train),"status_counts":dict(Counter(r["target"]["status"] for r in train)),"ready_calculations":len(covered),"frozen_splits_unchanged":True,"audit_unchanged":True,"question_overlap":0,"synthetic_examples_are_training_only":True}
    (ROOT/"artifacts/cpu_training_validation.json").write_text(json.dumps(result,indent=2),encoding="utf-8")
    print(json.dumps(result,indent=2));return result
if __name__=="__main__":validate()
