import copy
import json
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.rag.chat import llm
from app.analytics import fine_tuned_chat as f
from app.analytics.capability_data import Dataset
from app.core.config import settings
from app.rag.history import SessionManager
from app.rag.models import ChatRequest

@pytest.fixture(autouse=True)
def isolated_chat_history(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, 'storage_dir', str(tmp_path))
    monkeypatch.setattr(settings, 'vault_key_path', str(tmp_path / 'vault.key'))
    monkeypatch.setattr('app.rag.chat.session_manager', SessionManager())


def post_chat(client, path, payload):
    response = client.post(path, json=payload)
    assert response.status_code == 200
    if not path.endswith('/stream'):
        return response.json()
    body = {}
    for line in response.text.splitlines():
        event = json.loads(line)
        assert 'error' not in event, event
        body.update(event)
    return body


@pytest.mark.parametrize('path',['/api/chat','/api/chat/stream'])
def test_capability_clarification_retains_plan_and_source(monkeypatch,path):
    p=dict(metric='invoice_amount',operation='rank',time='unspecified',group=['day'],filters={'ranking':'highest'},scope='own',needs=['time','definition'])
    calls=[]
    def predict(q, *, model):
        assert model == f.MODEL
        calls.append(q)
        return dict(raw_plan=copy.deepcopy(p),repaired_plan=copy.deepcopy(p),repair_rules=[])
    monkeypatch.setattr(llm,'model',f.MODEL)
    monkeypatch.setattr(f,'predict',predict)
    monkeypatch.setattr('app.analytics.generic_source.resolve_data_sources',lambda *a:('test',None))
    monkeypatch.setattr('app.analytics.capability_service.load_dataset',lambda *a:Dataset({'headers':[dict(id=1,date='2026-10-21',amount=32)]}))
    client=TestClient(app)
    payload=dict(question='sab se zyada sales kis din hui?',session_id='roles-'+path,domain='pharmacy',source_files=['db://test'])
    first=post_chat(client,path,payload)
    assert first['computed_values']['status']=='clarify'
    second=post_chat(client,path,dict(payload,question='tamam selected records'))
    assert second['computed_values']['status']=='answer'
    assert second['computed_values']['execution']['result']['rows']==[['2026-10-21',32.]]
    assert len(calls)==1


@pytest.mark.parametrize('path',['/api/chat','/api/chat/stream'])
def test_purchase_output_mismatch_requires_confirmation_without_new_inference(monkeypatch,path):
    plan=dict(metric='purchase_amount',operation='sum',time='all',group=['unit'],filters={},scope='own',needs=[])
    calls=[]
    def predict(q, *, model):
        assert model == f.MODEL
        calls.append(q)
        return dict(raw_plan=copy.deepcopy(plan),repaired_plan=copy.deepcopy(plan),repair_rules=[])
    monkeypatch.setattr(llm,'model',f.MODEL)
    monkeypatch.setattr(f,'predict',predict)
    monkeypatch.setattr('app.analytics.generic_source.resolve_data_sources',lambda *a:('test',None))
    monkeypatch.setattr('app.analytics.capability_service.load_dataset',lambda *a:Dataset({'purchase_headers':[dict(id='P1',date='2026-10-21',amount=32)]}))
    payload=dict(question='purchases ki list dikhao',session_id='purchase-output-test',domain='pharmacy',source_files=['db://test'])
    client=TestClient(app)
    first=post_chat(client,path,payload)['computed_values']
    assert first['execution']['clarification']['slot']=='purchase_output'
    second=post_chat(client,path,dict(payload,question='1'))['computed_values']
    assert second['status']=='answer' and second['execution']['result']['rows'][0][0]=='P1'
    assert second['raw_plan']['operation']=='sum' and second['execution_plan']['operation']=='list'
    assert len(calls)==1


@pytest.mark.parametrize('path',['/api/chat','/api/chat/stream'])
def test_historical_expiry_requires_explicit_snapshot_and_mode_confirmation(monkeypatch,path):
    plan=dict(metric='expiry_batches',operation='list',time='previous_month',group=[],filters={'expiry':'near','limit':10},scope='own',needs=['definition'])
    monkeypatch.setattr(llm,'model',f.MODEL)
    calls=[]
    def predict(q, *, model):
        assert model == f.MODEL
        calls.append(q)
        return dict(raw_plan=copy.deepcopy(plan),repaired_plan=copy.deepcopy(plan),repair_rules=[])
    monkeypatch.setattr(f,'predict',predict)
    monkeypatch.setattr('app.analytics.generic_source.resolve_data_sources',lambda *a:('test',None))
    monkeypatch.setattr('app.analytics.capability_service.load_dataset',lambda *a:Dataset({'products':[{'id':'A','name':'Alpha'}],
        'batches':[{'id':1,'product_id':'A','batch':'B','expiry':'2099-01-01','quantity':3}]}))
    client=TestClient(app);payload=dict(question='top 10 earliest expiry medicines',session_id='expiry-mode-confirm',domain='pharmacy',source_files=['db://test'])
    first=post_chat(client,path,payload)['computed_values']
    assert first['execution']['clarification']['slot']=='inventory_expiry_mode'
    second=post_chat(client,path,dict(payload,question='1'))['computed_values']
    assert second['status']=='answer' and second['execution_plan']['time']=='now', json.dumps(second)
    assert second['execution_plan']['filters']['expiry']=='earliest'
    assert second['raw_plan']['time']=='previous_month'
    assert len(calls)==1


@pytest.mark.parametrize('changed_scope', [{'source_files': ['db://other']}, {'session_id': 'other'}])
def test_clarification_plan_cannot_cross_sources_or_sessions(changed_scope):
    request = ChatRequest(question='Sales total?', session_id='scope-check', source_files=['db://test'])
    binding = ((), ('db://test',), request.domain)
    prediction = {'repaired_plan': {'time': 'unspecified'}}
    outcome = {'status': 'clarify', 'clarification': {'slot': 'reporting_period', 'options': []}}
    f.remember_expiry_window(request.question, request, binding, outcome, prediction)
    try:
        followup = request.model_copy(update=changed_scope)
        question, _, retained = f.followup_request('all selected records', followup, with_prediction=True)
        assert question == 'all selected records'
        assert retained is None
    finally:
        f.clear_pending_clarification(request.session_id)
