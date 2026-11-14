"""Evaluate one saved model against all frozen benchmarks without fitting."""
import hashlib
import json
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent))
from cpu_planner import CPUPlanner,read,grouped_schema,benchmark
from compact_planner import compact_from_full
from validate_cpu_training import validate
ROOT=Path(__file__).parent

def main():
    validate()
    model_path=ROOT/'artifacts/cpu_planner.joblib';model=CPUPlanner.load(model_path);scope=grouped_schema()
    reports={}
    for name,split,role in [('validation','gold_validation','development validation'),('audit','cpu_audit_test','development audit after initial failures'),('confirmation','cpu_confirmation_test','held out from training; aggregate metrics were used to diagnose general prerequisites')]:
        path=ROOT/f'data/{split}.jsonl';rows=read(path)
        results=[{'id':r['id'],'question':r['question'],'expected':compact_from_full(r['target']),'predicted':model.predict(r['question'],scope)} for r in rows]
        report={'method':'saved learned CPU planner with catalog property expansion','scope_mode':'all 31 attached Asaan tables for every question','evaluation_role':role,'evaluation_n':len(rows),'evaluation_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'model_sha256':hashlib.sha256(model_path.read_bytes()).hexdigest(),'gpu_used':False,'metrics':benchmark(results),'results':results}
        (ROOT/f'artifacts/cpu_factorized_{name}.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        reports[name]={'n':len(rows),'role':role,'evaluation_sha256':report['evaluation_sha256'],'metrics':report['metrics']}
        m=report['metrics'];print(name,m['gpu_gate']['decision'],'precision',m['status']['ready_precision'],'recall',m['status']['ready_recall'],'exact-ready',m['plan_slots']['exact_compact_plan_on_ready'],'failed',m['gpu_gate']['failed_checks'],flush=True)
    gate={'decision':'GO' if all(r['metrics']['gpu_gate']['decision']=='GO' for r in reports.values()) else 'NO_GO','purpose':'eligibility for a bounded GPU experiment, not a production reliability certificate','gpu_used':False,'model_sha256':hashlib.sha256(model_path.read_bytes()).hexdigest(),'behavior_file_sha256':{name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in ['cpu_planner.py','planner_policy.json','compact_planner.py','calculation_catalog.json','schema.json','executor.py','gpu_route_probe.py']},'training_file_sha256':{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in [ROOT/'data/gold_train.jsonl',ROOT/'data/cpu_synthetic_train.jsonl']},'benchmarks':reports,'caveat':'Authored policy examples and development feedback establish a learnable mapping. External real-user questions and database execution still require independent validation.'}
    (ROOT/'artifacts/gpu_probe_preflight.json').write_text(json.dumps(gate,ensure_ascii=False,indent=2),encoding='utf-8')
    print('FINAL GPU EXPERIMENT GATE:',gate['decision'],flush=True)
if __name__=='__main__':main()
