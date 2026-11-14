"""Freeze independent references before local inference; never trains on this set."""
import argparse,hashlib,json,re,sys
from pathlib import Path
from datetime import date
sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
from app.analytics.asaan_pos import read_snapshot,execute_question,get_planner
from training.roman_urdu_planner.asaan_pos.compact_planner import expand_compact
from training.roman_urdu_planner.asaan_pos.executor import execute_plan
from training.roman_urdu_planner.asaan_pos.evaluate_fresh_100 import equal
ROOT=Path(__file__).parent
INPUT=ROOT/'data/external_100_20261010'
OUTPUT=ROOT/'artifacts/external_100_20261010'
PATHS={'sales':Path('C:/Users/User/AsaanPOS/sales.stardb'),'inventory':Path('C:/Users/User/AsaanPOS/inventory.stardb')}
AS_OF=date(2026,10,10)
SELECTED={'sales':{'tbl_21','tbl_22'},'inventory':{'tbl_3','tbl_10','tbl_4','tbl_5','tbl_7','tbl_8'}}
def read(p):return [json.loads(x) for x in p.read_text(encoding='utf-8').splitlines() if x.strip()]
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def write(p,v):p.write_text(json.dumps(v,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
def references(conn,schemas):
 s=schemas['sales'];i=schemas['inventory'];d=AS_OF.isoformat()
 queries={
 1:(f'SELECT COALESCE(SUM(GRAND_TOTAL),0) AS value FROM {s}.tbl_21 WHERE date(TIME_STAMP)=?',(d,)),
 5:(f"SELECT COUNT(*) AS value FROM {s}.tbl_21 WHERE date(TIME_STAMP) BETWEEN date(?,'start of month') AND date(?)",(d,d)),
 10:(f'SELECT COALESCE(SUM(GRAND_TOTAL),0) AS value FROM {s}.tbl_21 WHERE date(TIME_STAMP)=?',(d,)),
 35:(f'SELECT COALESCE(SUM(BALANCE),0) AS value FROM {i}.tbl_8',()),
 38:(f'SELECT COALESCE(SUM(BALANCE),0) AS value FROM {i}.tbl_5',()),
 42:(f'SELECT c.NAME AS NAME,SUM(b.BALANCE) AS value FROM {i}.tbl_8 b JOIN {i}.tbl_7 c ON c.ID=b.CUSTOMER_ID GROUP BY c.NAME ORDER BY SUM(b.BALANCE) DESC LIMIT 1',()),
 50:(f"SELECT date(TIME_STAMP) AS TIME_STAMP,SUM(GRAND_TOTAL) AS value FROM {s}.tbl_21 WHERE date(TIME_STAMP) BETWEEN date(?,'-9 days') AND date(?) GROUP BY date(TIME_STAMP) ORDER BY date(TIME_STAMP)",(d,d)),
 66:(f"SELECT b.ID AS batch_id,b.PRODUCT_ID AS product_id,p.NAME AS product_name,b.BATCH_NUMBER AS batch_number,b.QUANTITY AS quantity,p.UNIT_NAME AS unit,date(b.EXPIRY_DATE) AS expiry_date FROM {i}.tbl_10 b LEFT JOIN {i}.tbl_3 p ON p.ID=b.PRODUCT_ID WHERE b.QUANTITY>0 AND date(b.EXPIRY_DATE) BETWEEN date(?) AND date(?,'+45 days') ORDER BY b.ID",(d,d))}
 result={}
 for n,(sql,args) in queries.items():
  rows=[dict(r) for r in conn.execute(sql,args)]
  result[n]={'sql':sql,'parameters':args,'value':rows[0]['value'] if n in {1,5,10,35,38} else rows}
 return result
def normalized(n,value):
 if n==66 and isinstance(value,list):return sorted(value,key=lambda r:r['batch_id'])
 return value

def prepare():
 OUTPUT.mkdir(exist_ok=True)
 if (OUTPUT/'freeze.json').exists():raise RuntimeError('Inputs already frozen; use --run')
 gold=read(INPUT/'expected.jsonl')
 with read_snapshot(PATHS,SELECTED) as (tables,conn,schemas):
  refs=references(conn,schemas)
  for r in gold:
   if r['expected_plan']['status']!='ready':continue
   actual=execute_plan(expand_compact(r['expected_plan']),tables,today=AS_OF)
   if not equal(normalized(r['id'],actual),normalized(r['id'],refs[r['id']]['value'])):raise ValueError('Independent calculator check failed: '+str(r['id']))
 write(OUTPUT/'independent_sql.json',refs)
 def norm(q):return ' '.join(re.findall(r'[a-z0-9]+',q.casefold()))
 previous={}
 for p in (ROOT/'data').glob('*.jsonl'):
  for row in read(p):
   if 'question' in row:previous.setdefault(norm(row['question']),[]).append(p.name)
 overlaps=[{'id':r['id'],'question':r['question'],'previous_files':previous[norm(r['question'])]} for r in gold if norm(r['question']) in previous]
 write(OUTPUT/'overlap_review.json',{'normalization':'case and punctuation insensitive exact match','exact_overlaps':overlaps,'note':'Different wording does not prove independence from previously authored semantic templates.'})
 watched=[INPUT/'questions.jsonl',INPUT/'expected.jsonl',INPUT/'source.json',OUTPUT/'independent_sql.json',Path(__file__).resolve()]
 watched+=list(PATHS.values())
 watched+=list(ROOT.glob('*.py'))+[ROOT/'calculation_catalog.json',ROOT/'schema.json',ROOT/'artifacts/cpu_planner.joblib']
 watched+=[ROOT.parents[2]/'app/analytics/asaan_pos.py',ROOT.parents[2]/'app/analytics/asaan_slots.py']
 watched+=list((ROOT/'data').glob('*.jsonl'))
 freeze={'as_of':str(AS_OF),'hashes':{str(p.resolve()):digest(p) for p in set(watched)},'questions':100,'expected_ready':len(refs),'calculator_sql_checks':len(refs),'exact_overlaps':len(overlaps),'labels':'independent schema review; provisional business definitions','training_allowed':False}
 write(OUTPUT/'freeze.json',freeze)
 print(json.dumps({k:freeze[k] for k in ('questions','expected_ready','calculator_sql_checks','exact_overlaps')}),flush=True)
def verify():
 frozen=json.loads((OUTPUT/'freeze.json').read_text(encoding='utf-8'))
 for name,expected in frozen['hashes'].items():
  if digest(Path(name))!=expected:raise RuntimeError('Frozen input/runtime/database changed: '+name)
 return frozen
def run():
 frozen=verify();gold=read(INPUT/'expected.jsonl');base=get_planner();path=OUTPUT/'predictions.jsonl'
 cached={r['id']:r for r in read(path)} if path.exists() else {}
 with path.open('a',encoding='utf-8') as f:
  for row in gold:
   if row['id'] in cached:
    if cached[row['id']]['question']!=row['question']:raise ValueError('Cached question mismatch')
    continue
   result=base.predict(row['question'])
   saved={'id':row['id'],'question':row['question'],**result};f.write(json.dumps(saved,ensure_ascii=False)+'\n');f.flush();cached[row['id']]=saved
   if row['id']%5==0:print('Predicted '+str(row['id'])+'/100',flush=True)
 verify()
 refs=json.loads((OUTPUT/'independent_sql.json').read_text(encoding='utf-8'))
 class Replay:
  def __init__(self,row):self.cpu=base.cpu;self.scope=base.scope;self.row=row
  def predict(self,q):return self.row
 raw={'status_correct':0,'false_ready_ids':[],'exact_ready_plan':0,'slots_correct':{k:0 for k in ('calculation','period','group_by','filters','sort','limit')}}
 workflows={};metrics={}
 for r in gold:
  e=r['expected_plan'];a=cached[r['id']]['plan'];raw['status_correct']+=a['status']==e['status']
  if a['status']=='ready' and e['status']!='ready':raw['false_ready_ids'].append(r['id'])
  if e['status']=='ready':
   raw['exact_ready_plan']+=a==e
   for k in raw['slots_correct']:raw['slots_correct'][k]+=a.get(k)==e.get(k)
 for variant in ('default','candidate'):
  rows=[];correct=[];wrong=[];answered=[];false=[]
  for r in gold:
   n=r['id'];e=r['expected_plan'];response=execute_question(r['question'],PATHS,selected=SELECTED,today=AS_OF,planner=Replay(cached[n]),answerability_veto=variant=='default',repair_product_filter=variant=='candidate');v=response['values'];ok=False
   if v['status']=='ok':
    answered.append(n)
    if e['status']!='ready':false.append(n)
    else:
     ok=v.get('plan')==e and equal(normalized(n,v['value']),normalized(n,refs[str(n)]['value']))
     (correct if ok else wrong).append(n)
   rows.append({'id':n,'question':r['question'],'expected_status':e['status'],'correct_answer':ok,'response':response})
  workflows[variant]=rows;metrics[variant]={'answered_ids':answered,'correct_ready_ids':correct,'wrong_ready_ids':wrong,'false_ready_ids':false,'correct_ready':len(correct),'expected_ready':frozen['expected_ready'],'answer_precision':len(correct)/len(answered) if answered else 0,'ready_recall':len(correct)/frozen['expected_ready']}
  write(OUTPUT/f'workflow_{variant}.json',rows)
 report={'as_of':str(AS_OF),'questions':100,'expected_ready':frozen['expected_ready'],'independent_sql_checks':frozen['calculator_sql_checks'],'raw_planner':raw,'workflow':metrics,'gate':'NO_GO','gate_reasons':['Only eight supported-ready cases; insufficient coverage to qualify release.','Independent schema labels remain provisional business-rule reviews.'],'inference':'Local Ollama qwen2.5:3b; no Colab GPU or training','exact_overlaps':frozen['exact_overlaps'],'freeze_sha256':digest(OUTPUT/'freeze.json')}
 write(OUTPUT/'report.json',report);print(json.dumps(report,ensure_ascii=False),flush=True)
if __name__=='__main__':
 parser=argparse.ArgumentParser();parser.add_argument('--prepare',action='store_true');parser.add_argument('--run',action='store_true');a=parser.parse_args()
 if a.prepare:prepare()
 elif a.run:run()
 else:parser.error('Choose --prepare or --run')
