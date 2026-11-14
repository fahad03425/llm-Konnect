import json
import sqlite3
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from app.analytics import asaan_semantic as pilot
from app.analytics.asaan_pos import TABLES
from app.rag.chat import RAGChat
from app.rag.models import ChatRequest

@pytest.fixture
def setup(monkeypatch,tmp_path):
 from app.ingestion import registry
 records=[];paths={}
 for alias,names in {'sales':['tbl_21','tbl_22'],'inventory':['tbl_3']}.items():
  path=tmp_path/(alias+'.stardb');paths[alias]=path
  with sqlite3.connect(path) as conn:
   for name in names:
    conn.execute('CREATE TABLE '+name+' ('+','.join('"'+f+'"' for f in TABLES[alias][name])+')')
    records.append(SimpleNamespace(file_id=alias+name,group_name='pilot-db',file_path=f'sql://{alias}/{name}',status='active'))
   if alias=='sales':conn.executemany('INSERT INTO tbl_21(ID,TIME_STAMP,GRAND_TOTAL) VALUES(?,?,?)',[(1,'2026-10-11',100),(2,'2026-10-11',200)])
  
 monkeypatch.setattr(registry,'file_registry',SimpleNamespace(list_files=lambda:records,get_db_connection=lambda a:SimpleNamespace(db_type='sqlite',connection_string=str(paths[a]))))
 monkeypatch.setattr(pilot.settings,'asaan_semantic_pilot_enabled',True)
 monkeypatch.setattr(pilot.settings,'asaan_semantic_pilot_session_ids',['pilot-chat'])
 from app.rag import chat as chat_module
 monkeypatch.setattr(chat_module.llm,'model','qwen2.5:3b')
 monkeypatch.setattr(chat_module,'session_manager',SimpleNamespace(append_turn=Mock()))
 chat=RAGChat.__new__(RAGChat)
 chat._rewrite_follow_up=lambda q,s:q
 chat._detect_query_language=lambda q:'roman_urdu'
 chat._protected_question_answer=lambda q,l:None
 chat._get_records_for_analytics=Mock(side_effect=AssertionError('generic fallback called'))
 return chat,ChatRequest(question='Aaj total billing kitni hai?',session_id='pilot-chat',file_ids=['pilot-db']),paths

@pytest.mark.parametrize('stream',[False,True])
@pytest.mark.parametrize('status',['ready','clarification'])
def test_chat_executes_or_declines_without_generic_fallback(setup,monkeypatch,stream,status):
 chat,request,paths=setup
 from training.roman_urdu_planner.asaan_pos.semantic_v3.planner import abstain
 p=abstain('clarification','missing_metric')
 if status=='ready':p.update(status='ready',reason='',calculation='sales.invoice_total',period='today')
 model=SimpleNamespace(predict=Mock(return_value={'plan':p,'qwen_called':False}))
 monkeypatch.setattr(pilot,'SemanticPlanner',lambda _:model)
 if stream:
  result=json.loads(''.join(chat.ask_stream(request)));values=result['computed_values'];answer=result['chunk']
 else:
  result=chat.ask(request);values=result.computed_values;answer=result.answer
 assert values['planner']=='asaan_semantic_v3' and values['pilot']
 if status=='ready':
  assert values['value']==300 and '300' in answer
  assert values['provenance']['read_only']
  with sqlite3.connect(paths['sales']) as conn:assert conn.execute('SELECT SUM(GRAND_TOTAL) FROM tbl_21').fetchone()[0]==values['value']
 else:assert values['status']=='clarification' and 'Hisaab dastiyab nahi' in answer
 chat._get_records_for_analytics.assert_not_called()


def test_unlisted_sessions_and_disabled_flag_do_not_enter_pilot(setup,monkeypatch):
 _,request,_=setup
 monkeypatch.setattr(pilot,'execute_selected',Mock(side_effect=AssertionError('unexpected inference')))
 request.session_id='ordinary-chat'
 assert pilot.answer_pilot(request.question,request) is None
 request.session_id='pilot-chat';monkeypatch.setattr(pilot.settings,'asaan_semantic_pilot_enabled',False)
 assert pilot.answer_pilot(request.question,request) is None


def test_missing_scope_and_failed_gate_stop_without_inference(setup,monkeypatch):
 _,request,paths=setup
 model=SimpleNamespace(predict=Mock(side_effect=AssertionError('unexpected inference')))
 missing=pilot.execute_selected(request.question,{'sales':paths['sales']},{'sales':{'tbl_21'}},planner=model)
 assert missing['values']['status']=='unavailable'
 monkeypatch.setattr(pilot,'qualification',Mock(side_effect=ValueError('gate mismatch')))
 failed=pilot.execute_selected(request.question,paths,{'sales':None,'inventory':None},planner=model)
 assert failed['values']['status']=='unavailable' and 'gate mismatch' in failed['answer']
 model.predict.assert_not_called()
