"""Require all frozen benchmark sets and raw Qwen calculation quality."""
import argparse, hashlib, json, sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent))
from cpu_planner import ROOT,benchmark

def main():
    parser=argparse.ArgumentParser();parser.add_argument('reports',nargs='+',type=Path);args=parser.parse_args()
    required={name:hashlib.sha256((ROOT/f'data/{name}.jsonl').read_bytes()).hexdigest() for name in ['gold_validation','cpu_audit_test','cpu_confirmation_test']}
    decisions=[];seen=set();models=set();protocols=set();failures=[];gpu_observed=[]
    for path in args.reports:
        report=json.loads(path.read_text(encoding='utf-8'))
        matches=[name for name,digest in required.items() if digest==report['evaluation_sha256']]
        if len(matches)!=1:raise ValueError('Unrecognized frozen evaluation: '+str(path))
        split=matches[0]
        if split in seen:raise ValueError('Duplicate benchmark: '+split)
        gpu_observed.append(bool(report.get('gpu_used')));seen.add(split);models.add(report['model']);protocols.add(report['protocol'])
        expected_n=sum(bool(line.strip()) for line in (ROOT/f'data/{split}.jsonl').read_text(encoding='utf-8').splitlines())
        if report['evaluation_n']!=expected_n or len(report['results'])!=expected_n:raise ValueError('Partial benchmark: '+split)
        if not report.get('answerability_gate'):raise ValueError('Requires explicitly disclosed learned answerability gate')
        metrics=benchmark(report['results']);metrics['gpu_gate']['gpu_used']=bool(report.get('gpu_used'));ready=[r for r in report['results'] if r['expected']['status']=='ready']
        raw=sum(r['qwen_route']=='ready|'+r['expected']['calculation'] for r in ready)/len(ready)
        passed=metrics['gpu_gate']['decision']=='GO' and raw>=.90
        if not passed:failures.append(split)
        decisions.append({'split':split,'n':expected_n,'raw_qwen_calculation_accuracy':raw,'metrics':metrics,'report':str(path.resolve())})
    if seen!=set(required):failures.append('missing_required_benchmarks')
    if len(models)!=1 or len(protocols)!=1:failures.append('mixed_models_or_protocols')
    result={'decision':'GO' if not failures else 'NO_GO','failed_checks':failures,'method':'Learned CPU answerability + retrieval-assisted Qwen calculation selection + learned slot expansion','scope':'Eligibility for GPU inference verification of this assisted pipeline; not a claim that the old LoRA adapter passed or that another training run is justified','local_gpu_inference_observed_on_all_sets':all(gpu_observed) if gpu_observed else False,'training_performed':False,'colab_gpu_quota_used':False,'models':sorted(models),'protocols':sorted(protocols),'benchmarks':decisions,'runtime_files':{name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest() for name in ['predict_qwen_assisted.py','cpu_planner.py','compact_planner.py','deterministic_slot_repair.py','planner_policy.json','calculation_catalog.json','schema.json','artifacts/cpu_planner.joblib','data/gold_train.jsonl','data/cpu_synthetic_train.jsonl']},'limitations':'Authored development benchmarks, not independent real-user or database-answer certification.'}
    out=ROOT/'artifacts/qwen_candidate_eval/aggregate_decision.json';out.write_text(json.dumps(result,indent=2),encoding='utf-8');print(result['decision'],failures,out)
if __name__=='__main__':main()
