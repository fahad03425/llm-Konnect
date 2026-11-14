"""Exercise the real streaming/non-streaming chat routes without model inference."""
import json
from contextlib import contextmanager
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.rag.chat import llm
from app.analytics import fine_tuned_chat as f


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(llm,'model',f.MODEL)
    monkeypatch.setattr('app.rag.chat.session_manager',Mock())
    return TestClient(app)


@pytest.mark.parametrize('path',['/api/chat','/api/chat/stream'])
def test_greeting_bypasses_adapter(client,monkeypatch,path):
    inference=Mock(side_effect=AssertionError('Greeting must not call model'))
    monkeypatch.setattr(f,'predict',inference)
    result=client.post(path,json=dict(question='hi',session_id='correction-test',domain='pharmacy'))
    assert result.status_code==200
    frames=[json.loads(x) for x in result.text.splitlines()] if path.endswith('stream') else [result.json()]
    assert frames[0]['route']=='chit-chat'
    assert frames[0].get('chunk',frames[0].get('answer'))
    inference.assert_not_called()


def test_forecast_response_is_specific(client,monkeypatch):
    plan=dict(metric='sales_line_amount',operation='sum',time='next_month',group=['product'],filters={},scope='forecast',needs=['definition'])
    monkeypatch.setattr(f,'predict',lambda question:dict(raw_plan=plan,repaired_plan=plan,repair_rules=[]))
    result=client.post('/api/chat',json=dict(question='meri agly maheene kitni sales ho skti hai?',session_id='correction-forecast',domain='pharmacy'))
    assert result.status_code==200
    body=result.json()
    assert 'forecast_not_available_in_adapter' in body['computed_values']['execution']['reasons']
    assert 'uncertainty' in body['answer']


def test_expiry_limit_survives_clarification_route(client,monkeypatch):
    plan=dict(metric='expiry_batches',operation='list',time='now',group=[],filters={'expiry':'near'},scope='own',needs=['definition'])
    monkeypatch.setattr(f,'predict',lambda question:dict(raw_plan=plan,repaired_plan=plan,repair_rules=[]))
    monkeypatch.setattr('app.analytics.asaan_pos.selected_sources',lambda *args:({'inventory':'fixture'},{'inventory':None}))
    @contextmanager
    def snapshot(*args):yield {'inventory.tbl_3':[],'inventory.tbl_10':[]},None,None
    monkeypatch.setattr('app.analytics.asaan_pos.read_snapshot',snapshot)
    payload=dict(question='konsi 10 dawaiyan expire hone wali hen?',session_id='correction-expiry',domain='pharmacy',file_ids=['inventory'])
    first=client.post('/api/chat',json=payload).json()
    assert first['computed_values']['execution']['reasons']==['time_boundary']
    assert first['computed_values']['request_details']['requested_limit']==10
    assert '10 items' in first['answer']
    payload['question']='30 din'
    second=client.post('/api/chat',json=payload).json()
    assert second['computed_values']['execution_plan']['filters']['limit']==10
    assert second['computed_values']['execution_plan']['filters']['expiry_within_days']==30
    assert second['computed_values']['status']=='answer'
