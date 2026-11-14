import copy
from datetime import date
import pytest
from app.analytics.capability_data import Dataset
from app.analytics.capability_engine import execute

def test_all_batches_page_without_duplicates_and_reject_changes():
    ds=Dataset(dict(products=[dict(id='A',name='Alpha')],batches=[dict(id=i,product_id='A',batch=str(i),expiry='2099-01-01',quantity=i) for i in range(248)]))
    plan=dict(metric='expiry_batches',operation='list',time='now',group=[],filters={},scope='own',needs=[])
    ctx={};ids=[];pages=[]
    while True:
        out=execute(plan,ds,date(2026,10,25),ctx);assert out['status']=='answer'
        ids.extend(r[0] for r in out['result']['rows']);pages.append(len(out['result']['rows']))
        metadata=out['result']['pagination']
        if not metadata['has_more']:break
        ctx={'pagination':dict(offset=metadata['next_offset'],fingerprint=metadata['fingerprint'])}
    assert pages==[100,100,48] and len(set(ids))==248
    changed=copy.deepcopy(ds);changed.relations['batches'][0]['quantity']=999
    assert execute(plan,changed,date(2026,10,25),ctx)['status']=='blocked'
    top=execute(dict(plan,filters={'expiry':'earliest','limit':5}),ds,date(2026,10,25))
    assert len(top['result']['rows'])==5 and 'pagination' not in top['result']

def test_chat_next_page_reuses_plan_and_selection(monkeypatch):
    from fastapi.testclient import TestClient
    from unittest.mock import Mock
    from app.main import app
    from app.rag.chat import llm
    from app.analytics import fine_tuned_chat as f
    calls=[]
    plan=dict(metric='expiry_batches',operation='list',time='now',group=[],filters={},scope='own',needs=[])
    ds=Dataset(dict(products=[dict(id='A',name='Alpha')],batches=[dict(id=i,product_id='A',batch=str(i),expiry='2099-01-01',quantity=1) for i in range(248)]))
    monkeypatch.setattr(llm,'model',f.MODEL);monkeypatch.setattr('app.rag.chat.session_manager',Mock(get_history=Mock(return_value=[])))
    def predict(q):calls.append(q);return dict(raw_plan=copy.deepcopy(plan),repaired_plan=copy.deepcopy(plan),repair_rules=[])
    monkeypatch.setattr(f,'predict',predict)
    monkeypatch.setattr('app.analytics.generic_source.resolve_data_sources',lambda *a:('test',None))
    monkeypatch.setattr('app.analytics.capability_service.load_dataset',lambda *a:copy.deepcopy(ds))
    payload=dict(question='batch dates dikhao',session_id='page-route-test',domain='pharmacy',source_files=['db://any'])
    client=TestClient(app)
    def ask(q):
        response=client.post('/api/chat',json=dict(payload,question=q))
        assert response.status_code==200,response.text
        return response.json()['computed_values']
    assert ask(payload['question'])['status']=='clarify'
    first=ask('1');second=ask('next page');third=ask('next page')
    assert [len(r['execution']['result']['rows']) for r in [first,second,third]]==[100,100,48]
    assert len(calls)==1 and third['execution']['result']['pagination']['has_more'] is False
