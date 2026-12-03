"""Factorized CPU planner trained on reviewed question-plan examples.

No language-model calls or SQL generation. Language decisions are learned;
numeric literals and catalog expansion are deterministic. Research candidate.
"""
from __future__ import annotations
import argparse
import copy
import hashlib
import json
import re
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from collections import Counter
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.pipeline import FeatureUnion
from sklearn.svm import LinearSVC
from compact_planner import CALCS, compact_from_full, expand_compact, valid_compact, _date_column
from offline_quality_gate import status_metrics, slot_report

ROOT = Path(__file__).parent
POLICY=json.loads((ROOT/"planner_policy.json").read_text(encoding="utf-8"))
SLOTS = ("period", "comparison_period", "group_by", "filters", "sort", "limit")

def read(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]

def encoding(value): return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

def normalized_question(question):
    # Normalize numerals for learned heads, preserving raw text for literals.
    return re.sub(r"\d+", " NUMBER ", question.casefold())

def feature_text(question, calculation=None, schema=None):
    # Per-question training scopes reveal the intended topic. Never use those
    # as language features: the actual attached database group has all tables.
    return normalized_question(question) + (" CALC=" + calculation if calculation else "")

def logical_grain(plan):
    dimensions=[]
    for g in plan["group_by"]:
        table,field=g["table"],g["field"]
        dimension="unit" if field=="UNIT_NAME" else "batch" if field=="BATCH_NUMBER" else "date" if field in {"TIME_STAMP","DATED"} else "category" if field=="CATEGORY" or table in {"inventory.tbl_2","inventory.tbl_16"} else "customer" if table=="inventory.tbl_7" else "supplier" if table=="inventory.tbl_4" else "product"
        dimensions.append(dimension)
    return "|".join(dimensions)

def logical_filters(plan):
    flags=[]
    for f in plan["filters"]:
        value=f["value"]
        if isinstance(value,dict) and value.get("from_question"):flags.append(value["from_question"])
        elif f["field"]=="QUANTITY" and f["op"]=="gt" and value==0:flags.append("positive_stock")
    return "|".join(sorted(set(flags)))

def dimension_field(calc,dimension):
    sales=calc.startswith("sales.")
    fields={"product":("sales.tbl_22","PRODUCT_NAME") if sales else ("inventory.tbl_3","NAME"),"unit":("sales.tbl_22","UNIT_NAME") if sales else ("inventory.tbl_3","UNIT_NAME"),"batch":("inventory.tbl_10","BATCH_NUMBER"),"supplier":("inventory.tbl_4","NAME"),"customer":("inventory.tbl_7","NAME"),"category":("sales.tbl_22","CATEGORY") if sales else ("inventory.tbl_16","NAME") if calc=="expenses.total" else ("inventory.tbl_2","NAME")}
    if dimension=="date":return _date_column(CALCS[calc]).rsplit(".",1)
    return fields[dimension]

def expand_properties(calc,grain,filter_flags):
    flags=set(filter_flags.split("|"))-{''}
    if not calc.startswith("inventory."):flags.discard("positive_stock")
    if calc in {"inventory.near_expiry_quantity","inventory.near_expiry_stock_value"}:flags.add("positive_stock")
    # Unit grain is a calculation prerequisite, not a wording-dependent guess.
    if calc=="sales.units_recorded":grain="unit" if "product" in flags else "product|unit"
    if calc=="inventory.near_expiry_quantity":grain="product|unit"
    if calc=="inventory.on_hand_quantity" and "product" in flags:grain=""
    filters=[]
    for flag in sorted(flags):
        if flag=="positive_stock":filters.append({"table":"inventory.tbl_10","field":"QUANTITY","op":"gt","value":0})
        else:
            table,field=dimension_field(calc,flag);filters.append({"table":table,"field":field,"op":"eq","value":{"from_question":flag}})
    groups=[dict(zip(("table","field"),dimension_field(calc,d))) for d in grain.split("|") if d]
    return groups,filters

def grouped_schema():
    meta=json.loads((ROOT/"schema.json").read_text(encoding="utf-8"))
    return {db["alias"]+"."+table["name"]:[c["name"] for c in table.get("columns",[])] for db in meta["databases"] for table in db["tables"] if table.get("kind")=="table"}

class Head:
    def __init__(self, texts, labels, features=None):
        self.vectorizer = features[0] if features else FeatureUnion([
            ("char", TfidfVectorizer(analyzer="char_wb", ngram_range=(2,5), sublinear_tf=True)),
            ("word", TfidfVectorizer(ngram_range=(1,3), sublinear_tf=True)),
        ])
        matrix = features[1] if features else self.vectorizer.fit_transform(texts)
        self.constant = labels[0] if len(set(labels)) == 1 else None
        self.model = None if self.constant is not None else LinearSVC(C=1.0, class_weight="balanced", random_state=17)
        if self.model is not None: self.model.fit(matrix, labels)
    def state(self): return {"vectorizer":self.vectorizer,"constant":self.constant,"model":self.model}
    @classmethod
    def from_state(cls,state):
        instance=cls.__new__(cls);instance.__dict__.update(state);return instance
    def predict(self, text, allowed=None):
        if self.constant is not None: return self.constant
        matrix=self.vectorizer.transform([text])
        if allowed is None: return self.model.predict(matrix)[0]
        indices=[i for i,c in enumerate(self.model.classes_) if c in allowed]
        if not indices: return None
        scores=self.model.decision_function(matrix)[0]
        return self.model.classes_[max(indices,key=lambda i:scores[i])]

class CPUPlanner:
    def __init__(self, rows):
        if any(r.get("label_status") != "reviewed" for r in rows): raise ValueError("Unreviewed training label")
        targets = [compact_from_full(r["target"]) for r in rows]
        self.status = Head([feature_text(r["question"],schema=r["schema"]) for r in rows], [p["status"] for p in targets])
        all_text=[feature_text(r["question"]) for r in rows]
        self.route = Head(all_text, [p["status"]+"|"+(p["calculation"] if p["status"]=="ready" else p["reason"]) for p in targets],features=(self.status.vectorizer,self.status.vectorizer.transform(all_text)))
        not_ready = [(r,p) for r,p in zip(rows,targets) if p["status"] != "ready"]
        self.reason = Head([feature_text(r["question"],schema=r["schema"]) for r,p in not_ready], [p["reason"] for r,p in not_ready])
        ready = [(r,p) for r,p in zip(rows,targets) if p["status"] == "ready"]
        self.calculation = Head([feature_text(r["question"],schema=r["schema"]) for r,p in ready], [p["calculation"] for r,p in ready])
        texts=[feature_text(r["question"],p["calculation"]) for r,p in ready]
        first=Head(texts,[encoding(p[SLOTS[0]]) for r,p in ready])
        self.heads={SLOTS[0]:first}
        features=(first.vectorizer,first.vectorizer.transform(texts))
        self.heads.update({slot:Head(texts,[encoding(p[slot]) for r,p in ready],features=features) for slot in SLOTS[1:]})
        self.grain=Head(texts,[logical_grain(p) for r,p in ready],features=features)
        self.filter_flags=Head(texts,[logical_filters(p) for r,p in ready],features=features)
        entity_rows=ready+[(r,p) for r,p in not_ready if p["reason"]=="clarify_referent:product"]
        self.entity=Head([feature_text(r["question"]) for r,p in entity_rows],["product" if "product" in logical_filters(p).split("|") else "none" for r,p in entity_rows])

    def save(self,path):
        import joblib
        state={"format_version":2,"heads":{k:v.state() for k,v in self.heads.items()},**{k:getattr(self,k).state() for k in ("status","route","reason","calculation","grain","filter_flags","entity")}}
        joblib.dump(state,path,compress=3)
    @classmethod
    def load(cls,path):
        import joblib
        state=joblib.load(path)
        if state["format_version"] not in {1,2}:raise ValueError("Unsupported CPU planner artifact version")
        instance=cls.__new__(cls)
        for name in ("status","route","reason","calculation"):setattr(instance,name,Head.from_state(state[name]))
        for name in ("grain","filter_flags","entity"):
            if name in state:setattr(instance,name,Head.from_state(state[name]))
        instance.heads={k:Head.from_state(v) for k,v in state["heads"].items()}
        return instance

    def predict(self, question, schema, routing="joint", route_decision=None):
        text = feature_text(question,schema=schema)
        # Decide intent before checking availability. Masking a missing metric
        # out of the classifier could substitute a different calculation.
        decision=route_decision if route_decision is not None else self.route.predict(text)
        route_status,route_value=decision.split("|",1)
        status = route_status if routing=="joint" else self.status.predict(text)
        named_product=hasattr(self,"entity") and self.entity.predict(text)=="product"
        if status=="clarification" and named_product and route_value in {"clarify_referent:product","clarify_unit_basis:cross_product_quantity"}:
            proposed=self.calculation.predict(text)
            if proposed in {"sales.units_recorded","sales.line_subtotal","inventory.on_hand_quantity","inventory.near_expiry_quantity","purchases.last_received_unit_price"}:
                route_value=proposed;status="ready"
        result = {"status": status, "reason": "", "calculation": None, "period": "unspecified", "days": None, "comparison_period": None, "group_by": [], "filters": [], "sort": None, "limit": None}
        if status != "ready":
            result["reason"] = route_value if routing=="joint" else self.reason.predict(text)
            return result
        calc = route_value if routing=="joint" else self.calculation.predict(text)
        if calc is None: return self.abstain("unsupported","unsupported_scope:no_available_calculation")
        item=CALCS[calc]
        if not set(item["source_tables"]).issubset(schema): return self.abstain("unsupported","unsupported_scope:required_table_missing")
        fields=[item[k] for k in ("field","left","right","price_field") if item.get(k)] + item.get("fields",[])
        if any(not any(field in schema.get(table,[]) for table in item["source_tables"]) for field in fields): return self.abstain("unsupported","unsupported_scope:required_column_missing")
        result["calculation"] = calc
        for slot, head in self.heads.items(): result[slot] = json.loads(head.predict(feature_text(question,calc)))
        if hasattr(self,"grain"):
            grain=self.grain.predict(feature_text(question,calc))
            flags=self.filter_flags.predict(feature_text(question,calc))
            if named_product and calc in {"sales.units_recorded","sales.line_subtotal","inventory.on_hand_quantity","inventory.near_expiry_quantity","purchases.last_received_unit_price"}:flags="|".join(sorted((set(flags.split("|"))|{"product"})-{''}))
            result["group_by"],result["filters"]=expand_properties(calc,grain,flags)
        if result["sort"] is not None and result["limit"] is not None and not result["group_by"]:
            dimension=POLICY["ranking_default_dimensions"].get(calc)
            if dimension:result["group_by"]=[dict(zip(("table","field"),dimension_field(calc,dimension)))]
        date_field=_date_column(item)
        requires_date=result["period"] not in {"unspecified","all_available"} or result["comparison_period"] is not None or item["op"].startswith("latest_")
        if date_field and requires_date:
            table,field=date_field.rsplit(".",1)
            if field not in schema.get(table,[]): return self.abstain("unsupported","unsupported_scope:required_date_missing")
        if result["period"] in {"next_n_days", "last_n_days"}:
            numbers = re.findall(r"\b(\d+)\s*(?:din|days?|roz|rooz)\b", question, flags=re.I)
            if numbers: result["days"] = int(numbers[-1])
            else:
                # Numeric grammar is independent of pharmacy intent.
                words={"aik":1,"ek":1,"do":2,"teen":3,"chaar":4,"panch":5,"paanch":5,"saat":7,"das":10,"pandrah":15,"bees":20,"tees":30,"tis":30,"chalis":40,"pachas":50,"saath":60,"nabbe":90,"sau":100}
                match=re.search(r"\b("+"|".join(words)+r")\s+(?:din|roz|rooz|days?)\b",question,re.I)
                if match: result["days"]=words[match.group(1).casefold()]
                else: return self.abstain("clarification", "clarify_time_range:day_count_missing")
        if result["limit"] is not None:
            number = re.search(r"\b(?:top|lowest|highest|bottom)\s*(\d+)\b", question, re.I)
            if number: result["limit"] = int(number.group(1))
            if not isinstance(result["limit"],int) or not 1<=result["limit"]<=100: return self.abstain("clarification","clarify_limit:outside_supported_range")
        # Enforce selected scope after learning; no unavailable tables/columns.
        for item in result["group_by"] + result["filters"]:
            if item["field"] not in schema.get(item["table"],[]): return self.abstain("unsupported", "unsupported_scope:required_column_missing")
        if not valid_compact(result): return self.abstain("clarification", "clarify_plan:invalid_prediction")
        return result

    @staticmethod
    def abstain(status, reason):
        return {"status":status,"reason":reason,"calculation":None,"period":"unspecified","days":None,"comparison_period":None,"group_by":[],"filters":[],"sort":None,"limit":None}

def benchmark(results):
    statuses = status_metrics([r["expected"]["status"] for r in results], [r["predicted"]["status"] for r in results])
    slots = slot_report(results)
    failed = []
    valid_rate=sum(valid_compact(r["predicted"]) for r in results)/len(results)
    if valid_rate<.95:failed.append("valid_compact_plan_rate")
    for key, minimum in (("ready_precision",.95),("ready_recall",.90)):
        if (statuses[key] or 0) < minimum: failed.append(key)
    if (slots["slots"]["calculation"]["accuracy_on_all_expected_ready"] or 0) < .90: failed.append("calculation_accuracy")
    for slot, metric in slots["slots"].items():
        if metric["expected_present_support"] and (metric["accuracy_when_expected_present"] or 0) < .90: failed.append("requested_slot:"+slot)
    if (slots["exact_compact_plan_rate_on_ready"] or 0) < .80: failed.append("joint_exact_ready_plan")
    for status in ("ready","clarification","unsupported"):
        if statuses["per_class"][status]["support"] < 20: failed.append("insufficient_support:"+status)
    return {"status":statuses,"plan_slots":slots,"valid_compact_plan_rate":valid_rate,"gpu_gate":{"decision":"GO" if not failed else "NO_GO","failed_checks":failed,"gpu_used":False}, "exact_compact_plan":sum(r["expected"]==r["predicted"] for r in results)/len(results)}

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, default=ROOT/"data/gold_validation.jsonl")
    parser.add_argument("--output", type=Path, default=ROOT/"artifacts/cpu_factorized_validation.json")
    parser.add_argument("--routing",choices=["joint","status"],default="joint")
    parser.add_argument("--save-model",type=Path)
    args = parser.parse_args()
    training = read(ROOT/"data/gold_train.jsonl") + read(ROOT/"data/cpu_synthetic_train.jsonl")
    evaluation = read(args.input)
    if {r["question"].casefold() for r in training} & {r["question"].casefold() for r in evaluation}: raise ValueError("Train/eval question overlap")
    if any(r.get("label_status") != "reviewed" for r in evaluation): raise ValueError("Unreviewed evaluation label")
    planner = CPUPlanner(training)
    if args.save_model:
        args.save_model.parent.mkdir(parents=True,exist_ok=True);planner.save(args.save_model)
    scope=grouped_schema()
    results = [{"id":r["id"],"question":r["question"],"expected":compact_from_full(r["target"]),"predicted":planner.predict(r["question"],scope,args.routing)} for r in evaluation]
    report = {"method":"learned CPU factorized planner","scope_mode":"full attached Asaan group for every question; no label-derived topic scopes","training_n":len(training),"synthetic_training_n":sum(bool(r.get("synthetic")) for r in training),"evaluation_n":len(evaluation),"evaluation_sha256":hashlib.sha256(args.input.read_bytes()).hexdigest(),"metrics":benchmark(results),"results":results}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps(report["metrics"],indent=2))

if __name__ == "__main__": main()
