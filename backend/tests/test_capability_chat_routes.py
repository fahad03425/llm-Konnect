import copy
from unittest.mock import Mock
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.rag.chat import llm
from app.analytics import fine_tuned_chat as f
from app.analytics.capability_data import Dataset

@pytest.mark.parametrize('path',['/api/chat','/api/chat/stream'])
def test_capability_clarification_retains_plan_and_source(monkeypatch,path):
    import json
    p=dict(metric='invoice_amount',operation='rank',time='unspecified',group=['day'],filters={'ranking':'highest'},scope='own',needs=['time','definition'])
    calls=[]
    def predict(q):
        calls.append(q)
        return dict(raw_plan=copy.deepcopy(p),repaired_plan=copy.deepcopy(p),repair_rules=[])
    monkeypatch.setattr(llm,'model',f.MODEL)
    monkeypatch.setattr(f,'predict',predict)
    monkeypatch.setattr('app.rag.chat.session_manager',Mock())
    monkeypatch.setattr('app.analytics.generic_source.resolve_data_sources',lambda *a:('test',None))
    monkeypatch.setattr('app.analytics.capability_service.load_dataset',lambda *a:Dataset({'headers':[dict(id=1,date='2026-10-21',amount=32)]}))
    client=TestClient(app)
    payload=dict(question='sab se zyada sales kis din hui?',session_id='roles-'+path,domain='pharmacy',source_files=['db://test'])
    def ask(q):
        response=client.post(path,json=dict(payload,question=q))
        assert response.status_code==200
        if path.endswith('stream'):
            body={}
            for line in response.text.splitlines():body.update(json.loads(line))
            return body
        return response.json()
    first=ask(payload['question'])
    assert first['computed_values']['status']=='clarify'
    second=ask('tamam selected records')
    assert second['computed_values']['status']=='answer'
    assert second['computed_values']['execution']['result']['rows']==[['2026-10-21',32.]]
    assert len(calls)==1


def test_purchase_output_mismatch_requires_confirmation_without_new_inference(monkeypatch):
    plan=dict(metric='purchase_amount',operation='sum',time='all',group=['unit'],filters={},scope='own',needs=[])
    calls=[]
    def predict(q):
        calls.append(q)
        return dict(raw_plan=copy.deepcopy(plan),repaired_plan=copy.deepcopy(plan),repair_rules=[])
    monkeypatch.setattr(llm,'model',f.MODEL)
    monkeypatch.setattr(f,'predict',predict)
    monkeypatch.setattr('app.rag.chat.session_manager',Mock())
    monkeypatch.setattr('app.analytics.generic_source.resolve_data_sources',lambda *a:('test',None))
    monkeypatch.setattr('app.analytics.capability_service.load_dataset',lambda *a:Dataset({'purchase_headers':[dict(id='P1',date='2026-10-21',amount=32)]}))
    payload=dict(question='purchases ki list dikhao',session_id='purchase-output-test',domain='pharmacy',source_files=['db://test'])
    client=TestClient(app)
    first=client.post('/api/chat',json=payload).json()['computed_values']
    assert first['execution']['clarification']['slot']=='purchase_output'
    second=client.post('/api/chat',json=dict(payload,question='1')).json()['computed_values']
    assert second['status']=='answer' and second['execution']['result']['rows'][0][0]=='P1'
    assert second['raw_plan']['operation']=='sum' and second['execution_plan']['operation']=='list'
    assert len(calls)==1


def test_historical_expiry_requires_explicit_snapshot_and_mode_confirmation(monkeypatch):
    plan=dict(metric='expiry_batches',operation='list',time='previous_month',group=[],filters={'expiry':'near','limit':10},scope='own',needs=['definition'])
    monkeypatch.setattr(llm,'model',f.MODEL)
    monkeypatch.setattr(f,'predict',lambda q:dict(raw_plan=copy.deepcopy(plan),repaired_plan=copy.deepcopy(plan),repair_rules=[]))
    monkeypatch.setattr('app.rag.chat.session_manager',Mock())
    monkeypatch.setattr('app.analytics.generic_source.resolve_data_sources',lambda *a:('test',None))
    monkeypatch.setattr('app.analytics.capability_service.load_dataset',lambda *a:Dataset({'products':[{'id':'A','name':'Alpha'}],
        'batches':[{'id':1,'product_id':'A','batch':'B','expiry':'2099-01-01','quantity':3}]}))
    client=TestClient(app);payload=dict(question='top 10 earliest expiry medicines',session_id='expiry-mode-confirm',domain='pharmacy',source_files=['db://test'])
    first=client.post('/api/chat',json=payload).json()['computed_values']
    assert first['execution']['clarification']['slot']=='inventory_expiry_mode'
    second=client.post('/api/chat',json=dict(payload,question='1')).json()['computed_values']
    assert second['status']=='answer' and second['execution_plan']['time']=='now'
    assert second['execution_plan']['filters']['expiry']=='earliest'
    assert second['raw_plan']['time']=='previous_month'
