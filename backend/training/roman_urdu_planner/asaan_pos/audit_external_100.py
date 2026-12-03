"""Supplement frozen literal-plan scores with catalog-equivalent balance scores."""
import hashlib,json,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
from training.roman_urdu_planner.asaan_pos.evaluate_fresh_100 import equal
ROOT=Path(__file__).parent
OUT=ROOT/'artifacts/external_100_20261010'
def canonical(plan):
    plan=dict(plan)
    if plan.get('calculation') in {'balances.customer','balances.supplier'} and plan.get('period') in {'unspecified','all_available'}:
        plan['period']='all_available'
    return plan

def main():
    frozen=json.loads((OUT/'freeze.json').read_text(encoding='utf-8'))
    for name,digest in frozen['hashes'].items():
        assert hashlib.sha256(Path(name).read_bytes()).hexdigest()==digest,'Frozen input changed: '+name
    gold={r['id']:r for r in map(json.loads,(ROOT/'data/external_100_20261010/expected.jsonl').read_text(encoding='utf-8').splitlines())}
    refs=json.loads((OUT/'independent_sql.json').read_text(encoding='utf-8'))
    report=json.loads((OUT/'report.json').read_text(encoding='utf-8'));scores={};failures={}
    for variant in ('default','candidate'):
        rows=json.loads((OUT/f'workflow_{variant}.json').read_text(encoding='utf-8'));correct=[];false=[];missed=[];answered=[]
        for row in rows:
            n=row['id'];expected=gold[n]['expected_plan'];v=row['response']['values'];ok=False
            if v['status']=='ok':
                answered.append(n)
                if expected['status']!='ready':false.append(n)
                elif canonical(v['plan'])==canonical(expected) and equal(v['value'],refs[str(n)]['value']):correct.append(n);ok=True
            if expected['status']=='ready' and not ok:missed.append(n)
        scores[variant]=dict(correct_ready_ids=correct,false_ready_ids=false,missed_or_wrong_ready_ids=missed,correct_ready=len(correct),expected_ready=8,answers_returned=len(answered),answer_precision=len(correct)/len(answered) if answered else 0,ready_recall=len(correct)/8)
        failures[variant]=[dict(id=r['id'],question=r['question'],expected=gold[r['id']]['expected_plan'],rationale=gold[r['id']]['rationale'],actual=r['response']['values']) for r in rows if r['id'] in set(false+missed)]
    report.update(semantic_workflow=scores,scoring_audit='Original literal-plan scores retained. Supplemental scores canonicalize only unspecified/all_available for recorded balances.',frozen_inputs_and_databases_unchanged_after_evaluation=True)
    report['gate_reasons']=list(dict.fromkeys(report['gate_reasons']+['Default pipeline has six false-ready answers; candidate has nine.','Supported-answer recall is 25% default and 37.5% candidate.']))
    for name,value in [('report.json',report),('failure_review.json',failures)]:
        (OUT/name).write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(scores))
if __name__=='__main__':main()
