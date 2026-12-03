"""Replay the fresh, schema-reviewed question set and compare with fixed SQL oracles."""
import argparse,json,math,sys
from datetime import date,timedelta
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
from app.analytics.asaan_pos import read_snapshot,execute_question,get_planner
from training.roman_urdu_planner.asaan_pos.executor import execute_plan
from training.roman_urdu_planner.asaan_pos.compact_planner import expand_compact
ROOT=Path(__file__).parent
AS_OF=date(2026,10,10)
PATHS={'sales':r'C:\Users\User\AsaanPOS\sales.stardb','inventory':r'C:\Users\User\AsaanPOS\inventory.stardb'}

def equal(a,b):
    if isinstance(a,(int,float)) and isinstance(b,(int,float)):return math.isclose(a,b,rel_tol=1e-10,abs_tol=.005)
    if isinstance(a,dict) and isinstance(b,dict):return set(a)==set(b) and all(equal(a[k],b[k]) for k in a)
    if isinstance(a,list) and isinstance(b,list):return len(a)==len(b) and all(equal(x,y) for x,y in zip(a,b))
    return a==b

def oracle(question_id,conn,schemas):
    s=schemas['sales'];i=schemas['inventory'];today=AS_OF.isoformat()
    monday=AS_OF-timedelta(days=AS_OF.weekday());prev_end=monday-timedelta(days=1);prev_start=prev_end-timedelta(days=6)
    one={
      1:(f'SELECT COALESCE(SUM(GRAND_TOTAL),0) FROM {s}.tbl_21 WHERE date(TIME_STAMP)=?',(today,)),
      6:(f'SELECT COALESCE(SUM(GRAND_TOTAL),0) FROM {s}.tbl_21 WHERE date(TIME_STAMP)=?',(today,)),
      10:(f'SELECT COALESCE(SUM(BALANCE),0) FROM {i}.tbl_8',()),
      16:(f"SELECT COALESCE(SUM(GRAND_TOTAL),0) FROM {s}.tbl_21 WHERE date(TIME_STAMP) BETWEEN date(?,'start of month') AND date(?)",(today,today)),
      21:(f"SELECT COALESCE(SUM(GRAND_TOTAL),0) FROM {s}.tbl_21 WHERE date(TIME_STAMP) BETWEEN date(?,'start of month') AND date(?)",(today,today)),
      29:(f'SELECT COALESCE(SUM(GRAND_TOTAL),0) FROM {s}.tbl_21 WHERE date(TIME_STAMP) BETWEEN ? AND ?', (monday.isoformat(),today)),
      31:(f'SELECT date(TIME_STAMP),COALESCE(SUM(GRAND_TOTAL),0) FROM {s}.tbl_21 GROUP BY date(TIME_STAMP) ORDER BY date(TIME_STAMP)',()),
      33:(f'SELECT v.NAME,COALESCE(SUM(b.BALANCE),0) FROM {i}.tbl_5 b JOIN {i}.tbl_4 v ON v.ID=b.VENDOR_ID GROUP BY v.NAME ORDER BY v.NAME',()),
      37:(f'SELECT l.PRODUCT_NAME,COALESCE(SUM(l.SUB_TOTAL),0) FROM {s}.tbl_22 l JOIN {s}.tbl_21 h ON h.ID=l.TRANSACTION_ID WHERE date(h.TIME_STAMP) BETWEEN ? AND ? GROUP BY l.PRODUCT_NAME ORDER BY l.PRODUCT_NAME',(prev_start.isoformat(),prev_end.isoformat())),
      42:(f'SELECT c.NAME,COALESCE(SUM(b.BALANCE),0) FROM {i}.tbl_8 b JOIN {i}.tbl_7 c ON c.ID=b.CUSTOMER_ID GROUP BY c.NAME ORDER BY c.NAME',()),
      51:(f"SELECT COALESCE(SUM(b.QUANTITY),0) FROM {i}.tbl_10 b JOIN {i}.tbl_3 p ON p.ID=b.PRODUCT_ID WHERE p.NAME='Panadol 500mg Tablets'",()),
      57:(f"SELECT UNIT_NAME,COALESCE(SUM(QUANTITY),0) FROM {s}.tbl_22 WHERE PRODUCT_NAME='Flagyl 400mg Tablets' GROUP BY UNIT_NAME ORDER BY UNIT_NAME",()),
      59:(f"SELECT COALESCE(SUM(b.QUANTITY),0) FROM {i}.tbl_10 b JOIN {i}.tbl_3 p ON p.ID=b.PRODUCT_ID WHERE p.NAME='Risek 20mg Capsules'",()),
      61:(f"SELECT COALESCE(SUM(b.QUANTITY),0) FROM {i}.tbl_10 b JOIN {i}.tbl_3 p ON p.ID=b.PRODUCT_ID WHERE p.NAME='Ponstan 500mg Forte Tablets'",()),
      97:(f"SELECT date(h.TIME_STAMP),COALESCE(SUM(l.SUB_TOTAL),0) FROM {s}.tbl_22 l JOIN {s}.tbl_21 h ON h.ID=l.TRANSACTION_ID WHERE l.CATEGORY='Antibiotics' AND date(h.TIME_STAMP) BETWEEN date(?,'start of month') AND date(?) GROUP BY date(h.TIME_STAMP) ORDER BY date(h.TIME_STAMP)",(today,today)),
    }
    if question_id==53:
      return [tuple(r) for r in conn.execute(f"SELECT p.ID,p.NAME,l.UNIT_PRICE,date(h.DELIVERY_DATE),h.ID FROM {i}.tbl_15 l JOIN {i}.tbl_14 h ON h.ID=l.PORDER_ID JOIN {i}.tbl_3 p ON p.ID=l.PRODUCT_ID WHERE p.NAME LIKE 'Augmentin 625%' AND COALESCE(l.RECEIVED_QUANTITY,0)>0 AND date(h.DELIVERY_DATE)=(SELECT MAX(date(h2.DELIVERY_DATE)) FROM {i}.tbl_15 l2 JOIN {i}.tbl_14 h2 ON h2.ID=l2.PORDER_ID JOIN {i}.tbl_3 p2 ON p2.ID=l2.PRODUCT_ID WHERE p2.NAME LIKE 'Augmentin 625%' AND COALESCE(l2.RECEIVED_QUANTITY,0)>0) ORDER BY p.ID,h.ID").fetchall()]
    sql,params=one[question_id];rows=[tuple(r) for r in conn.execute(sql,params).fetchall()]
    return rows[0][0] if len(rows)==1 and len(rows[0])==1 else rows

def normalize_actual(question_id,value):
    if question_id in {31,33,37,42,57,97}:
      key={31:'TIME_STAMP',33:'NAME',37:'PRODUCT_NAME',42:'NAME',57:'UNIT_NAME',97:'TIME_STAMP'}[question_id]
      return sorted((str(x[key]),x['value']) for x in value)
    if question_id==53:return sorted((x['product_id'],x['product_name'],x['unit_price'],x['date'],x['purchase_order_id']) for x in value)
    return value

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--without-status-veto',action='store_true');args=parser.parse_args()
    suffix='candidate' if args.without_status_veto else 'v2'
    expected={r['id']:r for r in (json.loads(x) for x in (ROOT/'data/fresh_100_expected_v2.jsonl').read_text(encoding='utf-8').splitlines())}
    predictions={r['id']:r for r in (json.loads(x) for x in (ROOT/'artifacts/fresh_100_planner_predictions.jsonl').read_text(encoding='utf-8').splitlines())}
    plans=[];counts={'status_correct':0,'false_ready':0,'missed_ready':0,'exact_ready_plan':0};slots={k:0 for k in ('calculation','period','group_by','filters','sort','limit')};nready=sum(r['expected_plan']['status']=='ready' for r in expected.values())
    for n,g in expected.items():
      e=g['expected_plan'];a=predictions[n]['prediction'];counts['status_correct']+=e['status']==a['status'];counts['false_ready']+=a['status']=='ready' and e['status']!='ready';counts['missed_ready']+=e['status']=='ready' and a['status']!='ready'
      if e['status']=='ready':
       counts['exact_ready_plan']+=a==e
       for slot in slots:slots[slot]+=a.get(slot)==e.get(slot)
      plans.append({'id':n,'question':g['question'],'expected':e,'predicted':a})
    result_exec={}
    class Replay:
      def __init__(self,base,row):self.cpu=base.cpu;self.scope=base.scope;self.row=row
      def predict(self,q):return {'plan':self.row['prediction'],'qwen_called':self.row['qwen_called']}
    base=get_planner()
    workflow=[]
    for n,g in expected.items():
      ev=execute_question(g['question'],PATHS,today=AS_OF,planner=Replay(base,predictions[n]),answerability_veto=not args.without_status_veto,repair_product_filter=args.without_status_veto)
      workflow.append({'id':n,'question':g['question'],'expected_status':g['expected_plan']['status'],'result':ev})
    workflow_by_id={r['id']:r['result'] for r in workflow}
    with read_snapshot(PATHS) as (tables,conn,schemas):
      for n,g in expected.items():
       if g['expected_plan']['status']!='ready':continue
       e=g['expected_plan']; predicted=predictions[n]
       actual=execute_plan(expand_compact(e),tables,today=AS_OF,entity_bindings={'product':{'51':'Panadol 500mg Tablets','53':'Augmentin 625mg Tablets','57':'Flagyl 400mg Tablets','59':'Risek 20mg Capsules','61':'Ponstan 500mg Forte Tablets'}[str(n)]} if n in {51,53,57,59,61} else {})
       reference=oracle(n,conn,schemas)
       ev=workflow_by_id[n]
       expected_vs_sql=equal(normalize_actual(n,actual),reference)
       user_answer_correct=ev['values']['status']=='ok' and ev['values'].get('metric')==e['calculation'] and equal(normalize_actual(n,ev['values'].get('value')),reference)
       result_exec[n]={'expected_calculator':actual,'independent_sql':reference,'calculator_matches_sql':expected_vs_sql,'model_workflow_status':ev['values']['status'],'model_workflow_metric':ev['values'].get('metric'),'model_answer_matches_sql':user_answer_correct,'execution_reason':ev['values'].get('reason')}
    report={'as_of':AS_OF.isoformat(),'questions':100,'expected_ready':nready,'planner_metrics':{**counts,'ready_recall':(nready-counts['missed_ready'])/nready,'exact_plan_slots':{k:v/nready for k,v in slots.items()}},'calculator_independent_sql_checks':sum(x['calculator_matches_sql'] for x in result_exec.values()),'calculator_independent_sql_total':len(result_exec),'full_workflow_correct_ready':sum(x['model_answer_matches_sql'] for x in result_exec.values()),'full_workflow_expected_ready':nready,'ready_results':result_exec,'plan_review':plans,'scope_note':'Evaluation-only fresh questions; never added to training data.','reference_note':'Reference SQL is fixed in this script, independent of model output.'}
    answered=[r for r in workflow if r['result']['values']['status']=='ok']
    false_answers=[r['id'] for r in answered if r['expected_status']!='ready']
    correct=report['full_workflow_correct_ready']
    report.update(workflow_answered=len(answered), workflow_false_ready_ids=false_answers,
                  workflow_ready_precision=correct/len(answered) if answered else 0,
                  workflow_ready_recall=correct/nready if nready else 0,
                  answerability_veto=not args.without_status_veto, reference_label_status='provisional; needs independent review before release',
                  evaluation_note='These questions have informed debugging; they are regression cases, no longer a blind holdout.',
                  release_gate='NO_GO',
                  release_gate_reason='Provisional labels and insufficient correctly answered ready questions; keep normal chat disabled.')
    (ROOT/f'artifacts/fresh_100_workflow_{suffix}.json').write_text(json.dumps(workflow,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
    (ROOT/f'artifacts/fresh_100_final_report_{suffix}.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
    print(json.dumps({k:report[k] for k in ('planner_metrics','calculator_independent_sql_checks','calculator_independent_sql_total','full_workflow_correct_ready','full_workflow_expected_ready')}))
if __name__=='__main__':main()
