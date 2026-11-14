"""Session-restricted chat adapter for the qualified semantic planner."""
from datetime import datetime
import json
import hashlib
import sqlite3
from zoneinfo import ZoneInfo
from app.core.config import settings
from app.analytics.asaan_pos import read_snapshot,selected_sources
from training.roman_urdu_planner.asaan_pos.semantic_v3.evaluate import ROOT,COLUMNS,verify
from training.roman_urdu_planner.asaan_pos.semantic_v3.planner import SemanticPlanner
from training.roman_urdu_planner.asaan_pos.semantic_v3.execution import hints,execute

ARTIFACT=ROOT/'artifacts/attempt_006'
MODEL='qwen2.5:3b'

def qualification():
 frozen=verify(ARTIFACT)
 gate=json.loads((ARTIFACT/'gate.json').read_text(encoding='utf-8'))
 if gate['decision']!='GO_CONTROLLED_GPU_INFERENCE' or frozen['model']!=MODEL:
  raise ValueError('Qualified planner gate is unavailable')
 if gate['freeze_sha256']!=hashlib.sha256((ARTIFACT/'freeze.json').read_bytes()).hexdigest():
  raise ValueError('Qualification evidence does not match the frozen candidate')
 return gate['freeze_sha256']

def blocked(reason,status='unavailable',plan=None):
 return {'answer':'Hisaab dastiyab nahi: '+reason.replace('_',' '),
         'values':{'status':status,'reason':reason,'plan':plan,'planner':'asaan_semantic_v3','pilot':True},'source_rows':[]}

def execute_selected(question,paths,scope,*,today=None,planner=None):
 today=today or datetime.now(ZoneInfo('Asia/Karachi')).date()
 try:
  evidence=qualification()
  allowed={alias:{table for table in COLUMNS if table.startswith(alias+'.') and (scope.get(alias) is None or table.split('.')[1] in scope[alias])} for alias in paths}
  selected={alias:{table.split('.')[1] for table in tables} for alias,tables in allowed.items()}
  if 'inventory.tbl_3' not in set().union(*allowed.values()):
   return blocked('Select the Asaan product catalog with the requested tables for medicine resolution')
  with read_snapshot(paths,selected) as (raw,_connection,_schemas):
   from app.analytics.asaan_basic import basic_calculation
   basic=basic_calculation(question,raw,today)
   if basic is not None:return basic
   tables={name:[{column:row.get(column) for column in COLUMNS[name]} for row in rows] for name,rows in raw.items()}
  # The read transaction has closed before local GPU inference begins.
  prediction=(planner or SemanticPlanner(MODEL)).predict(question,hints(question,tables))
  result=execute(question,prediction,tables,today=today)
  provenance={'read_only':True,'as_of':today.isoformat(),'tables_read':{name:len(rows) for name,rows in tables.items()},'qualification_freeze_sha256':evidence,'model':MODEL,'database_scope':'explicit selection'}
  values={**{key:val for key,val in result.items() if key!='answer'},'planner':'asaan_semantic_v3','pilot':True,'qwen_called':prediction.get('qwen_called',False),'provenance':provenance}
  answer=result.get('answer') or 'Hisaab dastiyab nahi: '+result.get('reason','Please clarify the question').replace('_',' ')
  return {'answer':answer,'values':values,'source_rows':[]}
 except (ValueError,KeyError,TypeError,OSError,RuntimeError,ImportError,sqlite3.Error) as exc:
  return blocked(str(exc))

def answer_pilot(question,request):
 if not settings.asaan_semantic_pilot_enabled or request.session_id not in settings.asaan_semantic_pilot_session_ids or request.domain!='pharmacy':return None
 from app.ingestion.registry import file_registry
 try:
  sources=selected_sources(request.file_ids,request.source_files,file_registry)
  if sources is None:return blocked('Select a registered Asaan POS database group for this test session')
  return execute_selected(question,*sources)
 except (ValueError,KeyError,TypeError,OSError,RuntimeError,ImportError) as exc:return blocked(str(exc))
