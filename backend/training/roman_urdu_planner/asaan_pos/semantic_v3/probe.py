import json,sys
from pathlib import Path
from datetime import date
sys.path.insert(0,str(Path(__file__).resolve().parents[4]))
from app.analytics.asaan_pos import read_snapshot
from training.roman_urdu_planner.asaan_pos.semantic_v3.planner import SemanticPlanner
from training.roman_urdu_planner.asaan_pos.semantic_v3.execution import hints,execute
ROOT=Path(__file__).parent
QUESTIONS=['Aaj medicine shop ki recorded billing raqam jor dein.','Sab vendors ka jama balance chahiye.','Sab se zyada outstanding balance wala customer batayein.','Pichlay 12 din har roz kitni billing record hui?','Aglay 19 din tak expire hone wala positive stock list dein.','Is haftay refunds ki raqam kya hai?','Vendor ko email par purchase order send hua tha?','Panadol 500 ka mojooda recorded quantity kya hai?','Cost rate par inventory ki kul value batayein.','Dawa wise is month ka sale subtotal chahiye.']
paths={'sales':'C:/Users/User/AsaanPOS/sales.stardb','inventory':'C:/Users/User/AsaanPOS/inventory.stardb'}
selected={'sales':{'tbl_21','tbl_22'},'inventory':{'tbl_2','tbl_3','tbl_4','tbl_5','tbl_7','tbl_8','tbl_10','tbl_14','tbl_15','tbl_16','tbl_17'}}
planner=SemanticPlanner();out=ROOT/'probe_predictions.jsonl'
with read_snapshot(paths,selected) as (tables,_,__):
 with out.open('w',encoding='utf-8') as f:
  for n,q in enumerate(QUESTIONS,1):
   prediction=planner.predict(q,hints(q,tables));result=execute(q,prediction,tables,today=date(2026,10,10));row={'id':n,'question':q,'prediction':prediction,'result':result};f.write(json.dumps(row,ensure_ascii=False,default=str)+'\n');f.flush()
   print(n,json.dumps({'plan':prediction['plan'],'status':result['status'],'reason':result.get('reason'),'tokens':prediction.get('prompt_eval_count')},ensure_ascii=False),flush=True)
