"""Frozen v3 qualification and user regression evaluation against independent SQL."""
import argparse,hashlib,json,sys
from pathlib import Path
from datetime import date
from collections import Counter
sys.path.insert(0,str(Path(__file__).resolve().parents[4]))
from app.analytics.asaan_pos import read_snapshot
from training.roman_urdu_planner.asaan_pos.compact_planner import expand_compact,valid_compact
from training.roman_urdu_planner.asaan_pos.executor import execute_plan
from training.roman_urdu_planner.asaan_pos.evaluate_fresh_100 import equal,oracle as first_oracle,normalize_actual
from training.roman_urdu_planner.asaan_pos.semantic_v3.planner import SemanticPlanner
from training.roman_urdu_planner.asaan_pos.semantic_v3.execution import hints,execute
from training.roman_urdu_planner.asaan_pos.semantic_v3.sql_reference import reference,project,BINDINGS
ROOT=Path(__file__).parent;PARENT=ROOT.parent
PATHS={'sales':Path('C:/Users/User/AsaanPOS/sales.stardb'),'inventory':Path('C:/Users/User/AsaanPOS/inventory.stardb')}
SELECTED={'sales':{'tbl_21','tbl_22'},'inventory':{'tbl_2','tbl_3','tbl_4','tbl_5','tbl_7','tbl_8','tbl_10','tbl_14','tbl_15','tbl_16','tbl_17'}}
DAY=date(2026,10,10)
SOURCES={'final_check':ROOT/'data/final_check.jsonl','confirmation':ROOT/'data/confirmation.jsonl','qualification':ROOT/'data/qualification.jsonl','first100':ROOT/'data/first_100_audited.jsonl','external100':PARENT/'data/external_100_20261010/expected.jsonl'}
FIRST_BIND={51:'Panadol 500mg Tablets',57:'Flagyl 400mg Tablets',59:'Risek 20mg Capsules',61:'Ponstan 500mg Forte Tablets',64:'Glucophage 500mg Tablets',55:'Brufen 400mg Tablets'}
COLUMNS={'sales.tbl_21':['ID','TIME_STAMP','GRAND_TOTAL'],'sales.tbl_22':['ID','TRANSACTION_ID','PRODUCT_NAME','QUANTITY','SUB_ITEMS','SUB_TOTAL','UNIT_NAME','SUB_UNIT_NAME','CATEGORY'],'inventory.tbl_2':['ID','NAME'],'inventory.tbl_3':['ID','NAME','UNIT_NAME','SUB_UNIT_NAME','ITEMS_PER_UNIT','CATEGORY_ID','SERVICE_ITEM'],'inventory.tbl_4':['ID','NAME'],'inventory.tbl_5':['ID','NAME','VENDOR_ID','BALANCE'],'inventory.tbl_7':['ID','NAME'],'inventory.tbl_8':['ID','NAME','CUSTOMER_ID','BALANCE'],'inventory.tbl_10':['ID','PRODUCT_ID','BATCH_NUMBER','EXPIRY_DATE','PURCHASE_PRICE','SALE_PRICE','QUANTITY','SUB_ITEMS','REORDER_LEVEL'],'inventory.tbl_14':['ID','VENDOR_ID','SENT_DATE','DELIVERY_DATE','TOTAL'],'inventory.tbl_15':['ID','PORDER_ID','PRODUCT_ID','RECEIVED_QUANTITY','UNIT_PRICE'],'inventory.tbl_16':['ID','NAME'],'inventory.tbl_17':['ID','CATEGORY_ID','DATED','AMOUNT']}
def read(p):return [json.loads(x) for x in p.read_text(encoding='utf-8').splitlines() if x.strip()]
def write(p,v):p.write_text(json.dumps(v,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def json_value(v):return json.loads(json.dumps(v,default=str))
def canonical(p):
 p=json_value(p)
 if p['period']=='all_available':p['period']='unspecified'
 p['group_by']=sorted(p['group_by'],key=lambda g:(g['table'],g['field']))
 p['filters']=sorted(p['filters'],key=lambda f:json.dumps(f,sort_keys=True))
 if p['calculation']=='purchases.last_received_unit_price' and p['sort'] and p['sort']['field']=='DELIVERY_DATE' and p['limit'] is None:p['sort']=None
 return p

def normalized(suite,n,calc,value):
 if suite=='first100' and n not in {34,55,64}:
  return json_value(normalize_actual(n,value))
 return json_value(project(calc,value))

def prepare(out):
 out.mkdir(parents=True,exist_ok=True)
 if (out/'freeze.json').exists():raise ValueError('Attempt already frozen; choose another attempt')
 gold={name:read(path) for name,path in SOURCES.items()};refs={};counts={};fail=[]
 original={name:digest(p) for name,p in PATHS.items()}
 with read_snapshot(PATHS,SELECTED) as (tables,conn,schemas):
  s=schemas['sales'];i=schemas['inventory']
  external=json.loads((PARENT/'artifacts/external_100_20261010/independent_sql.json').read_text(encoding='utf-8'))
  for suite,rows in gold.items():
   refs[suite]={};counts[suite]=dict(Counter(r['expected_plan']['status'] for r in rows))
   for row in rows:
    n=row['id'];p=row['expected_plan']
    if p['status']!='ready':continue
    binding=None
    if suite in {'qualification','confirmation','final_check'}:ref=reference(row,conn,schemas);binding=BINDINGS.get(n)
    elif suite=='external100':ref=external[str(n)]
    elif n==34:
     sql=f'SELECT c.NAME AS NAME,p.UNIT_NAME AS UNIT_NAME,SUM(b.QUANTITY) AS value FROM {i}.tbl_10 b JOIN {i}.tbl_3 p ON p.ID=b.PRODUCT_ID JOIN {i}.tbl_2 c ON c.ID=p.CATEGORY_ID GROUP BY c.NAME,p.UNIT_NAME ORDER BY c.NAME,p.UNIT_NAME';ref={'sql':sql,'value':[dict(r) for r in conn.execute(sql)]}
    elif n==64:
     binding=FIRST_BIND[n];sql=f'SELECT COALESCE(SUM(l.SUB_TOTAL),0) FROM {s}.tbl_22 l JOIN {s}.tbl_21 h ON h.ID=l.TRANSACTION_ID WHERE l.PRODUCT_NAME=? AND date(h.TIME_STAMP)>=? AND date(h.TIME_STAMP)<?';parameters=[binding,'2026-09-01','2026-10-01'];ref={'sql':sql,'parameters':parameters,'value':conn.execute(sql,parameters).fetchone()[0]}
    elif n==55:
     binding=FIRST_BIND[n];sql=f'SELECT COALESCE(SUM(SUB_TOTAL),0) FROM {s}.tbl_22 WHERE PRODUCT_NAME=?';ref={'sql':sql,'parameters':[binding],'value':conn.execute(sql,[binding]).fetchone()[0]}
    else:ref={'source':'fixed independent first-set oracle','source_sha256':digest(PARENT/'evaluate_fresh_100.py'),'value':json_value(first_oracle(n,conn,schemas))};binding=FIRST_BIND.get(n)
    actual=execute_plan(expand_compact(p),tables,today=DAY,entity_bindings={'product':binding} if binding else {})
    ref['value']=json_value(ref['value'])
    wanted=project(p['calculation'],ref['value']) if suite!='first100' or n in {34,55,64} else ref['value']
    if not equal(normalized(suite,n,p['calculation'],actual),json_value(wanted)):fail.append({'suite':suite,'id':n,'actual':actual,'ref':ref})
    refs[suite][str(n)]=ref
  snapshot={t:[{k:r.get(k) for k in COLUMNS[t]} for r in values] for t,values in tables.items()}
 if fail:write(out/'reference_failures.json',fail);raise ValueError('Reference checks failed; inference blocked. See reference_failures.json')
 write(out/'references.json',refs);write(out/'snapshot.json',snapshot);write(out/'expected.json',gold)
 watched=list(ROOT.glob('*.py'))+list(SOURCES.values())+[out/'references.json',out/'snapshot.json',out/'expected.json',PARENT/'calculation_catalog.json',PARENT/'schema.json',PARENT/'executor.py',PARENT/'compact_planner.py',PARENT/'evaluate_fresh_100.py',PARENT.parents[2]/'app/analytics/asaan_pos.py',PARENT.parents[2]/'app/analytics/asaan_slots.py']
 if (out/'prediction_reuse.json').exists():watched.append(out/'prediction_reuse.json')
 freeze={'hashes':{str(p.resolve()):digest(p) for p in watched},'counts':counts,'independent_sql_checks':{k:len(v) for k,v in refs.items()},'original_database_hashes':original,'source_databases_unchanged_during_reference_checks':all(original[a]==digest(p) for a,p in PATHS.items()),'model':'qwen2.5:3b','as_of':str(DAY),'training_performed':False,'scope':'Controlled GPU inference qualification of semantic_v3 pipeline; not chat deployment or certification of old LoRA weights.','thresholds':{'minimum_per_status':20,'valid_plan':.95,'ready_precision':.95,'ready_recall':.90,'calculation_accuracy':.90,'requested_slot_accuracy':.90,'exact_ready_plan':.80},'provenance':'Both user sets are now regression sets. Qualification is debugging-informed regression. Confirmation is now debugging-informed regression. Final-check uses new authored wording and shared SQL references frozen before its first predictions; it is not a real-user blind holdout; schema labels remain provisional business-rule reviews.'}
 write(out/'freeze.json',freeze);print(json.dumps({k:freeze[k] for k in ('counts','independent_sql_checks')}),flush=True)

def verify(out):
 freeze=json.loads((out/'freeze.json').read_text(encoding='utf-8'))
 for name,h in freeze['hashes'].items():
  if digest(Path(name))!=h:raise ValueError('Frozen candidate/input changed: '+name)
 return freeze

def evaluate(suite,rows,predictions,refs,tables):
 ready=[r for r in rows if r['expected_plan']['status']=='ready'];slots={};result=[];correct=[];false=[];answered=[];valid=0;calc_correct=0;exact=0;status_correct=0
 for row in rows:
  n=row['id'];p=predictions[str(n)];a=p['plan'];e=row['expected_plan'];valid+=valid_compact(a);execution=execute(row['question'],p,tables,today=DAY);status_correct+=('ready' if execution['status']=='ok' else execution['status'])==e['status'];ok=False
  if e['status']=='ready':
   ca,ce=canonical(a),canonical(e);calc_correct+=a.get('calculation')==e['calculation'];exact+=ca==ce
   for key in ['period','days','comparison_period','group_by','filters','sort','limit']:
    if e[key] in (None,[], 'unspecified','all_available'):continue
    counts=slots.setdefault(key,{'correct':0,'total':0});counts['total']+=1;counts['correct']+=ca.get(key)==ce.get(key)
  if execution['status']=='ok':
   answered.append(n)
   if e['status']!='ready':false.append(n)
   else:
    target=refs[str(n)]['value'];target=project(e['calculation'],target) if suite!='first100' or n in {34,55,64} else target
    try:ok=canonical(execution['plan'])==canonical(e) and equal(normalized(suite,n,e['calculation'],execution['value']),json_value(target))
    except (KeyError,TypeError,ValueError):ok=False
    if ok:correct.append(n)
  result.append({'id':n,'question':row['question'],'expected':e,'prediction':p,'execution':execution,'correct_answer':ok})
 metrics={'n':len(rows),'status_support':dict(Counter(r['expected_plan']['status'] for r in rows)),'valid_plan':valid/len(rows),'ready_precision':len(correct)/len(answered) if answered else 0,'ready_recall':len(correct)/len(ready),'calculation_accuracy':calc_correct/len(ready),'exact_ready_plan':exact/len(ready),'requested_slots':{k:{**v,'accuracy':v['correct']/v['total']} for k,v in slots.items()},'status_accuracy':status_correct/len(rows),'correct_ids':correct,'false_ready_ids':false,'answered_ids':answered,'expected_ready':len(ready),'model_calls':sum(bool(p['qwen_called']) for p in predictions.values())}
 thresholds={'valid_plan':.95,'ready_precision':.95,'ready_recall':.9,'calculation_accuracy':.9,'exact_ready_plan':.8}
 failed=[k for k,t in thresholds.items() if metrics[k]<t]+['slot:'+k for k,v in metrics['requested_slots'].items() if v['accuracy']<.9]
 if suite in {'qualification','confirmation','final_check'} and any(metrics['status_support'].get(status,0)<20 for status in ['ready','clarification','unsupported']):failed.append('minimum_per_status')
 metrics['failed_checks']=failed;metrics['decision']='GO' if not failed else 'NO_GO'
 return metrics,result

def run(out,suites):
 freeze=verify(out);gold=json.loads((out/'expected.json').read_text(encoding='utf-8'));refs=json.loads((out/'references.json').read_text(encoding='utf-8'));tables=json.loads((out/'snapshot.json').read_text(encoding='utf-8'));planner=SemanticPlanner();reports={}
 for suite in suites:
  path=out/f'{suite}_predictions.jsonl';cached={str(r['id']):r['prediction'] for r in read(path)} if path.exists() else {}
  with path.open('a',encoding='utf-8') as f:
   for idx,row in enumerate(gold[suite],1):
    key=str(row['id'])
    if key in cached:continue
    pred=planner.predict(row['question'],hints(row['question'],tables));f.write(json.dumps({'id':row['id'],'question':row['question'],'prediction':pred},ensure_ascii=False)+'\n');f.flush();cached[key]=pred
    if idx%5==0:print(suite,idx,'/',len(gold[suite]),flush=True)
  verify(out);metrics,results=evaluate(suite,gold[suite],cached,refs[suite],tables);write(out/f'{suite}_report.json',{'metrics':metrics,'cases':results});reports[suite]=metrics;print(suite,json.dumps(metrics),flush=True)
 all_reports={name:json.loads((out/f'{name}_report.json').read_text(encoding='utf-8'))['metrics'] for name in gold if (out/f'{name}_report.json').exists()}
 required=set(gold);passed=set(all_reports)==required and all(r['decision']=='GO' for r in all_reports.values())
 gate={'decision':'GO_CONTROLLED_GPU_INFERENCE' if passed else 'NO_GO','sets':all_reports,'qualification_scope':freeze['scope'],'freeze_sha256':digest(out/'freeze.json'),'training_performed':False,'chat_release':'NO_GO_business_definitions_and_independent_real_user_validation_pending','provenance':freeze['provenance']};write(out/'gate.json',gate)
 print('Aggregate:',gate['decision'],flush=True)

if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--attempt',default='attempt_001');p.add_argument('--prepare',action='store_true');p.add_argument('--run',action='store_true');p.add_argument('--sets',nargs='+',choices=list(SOURCES),default=list(SOURCES));a=p.parse_args();out=ROOT/'artifacts'/a.attempt
 if a.prepare:prepare(out)
 elif a.run:run(out,a.sets)
 else:p.error('Choose --prepare or --run')
