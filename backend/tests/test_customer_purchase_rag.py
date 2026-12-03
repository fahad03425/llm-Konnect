import json
from unittest.mock import Mock
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.rag.chat import rag_chat,llm
from app.ingestion.models import RetrievedChunk
from app.rag.customer_purchase import is_customer_purchase_question
from app.core.config import settings


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(llm,'model','pharmacy-planner-v11:latest')
    monkeypatch.setattr('app.rag.chat.session_manager',Mock())
    monkeypatch.setattr(rag_chat,'_asaan_semantic_pilot',Mock(side_effect=AssertionError('Must bypass planner')))
    return TestClient(app)


@pytest.mark.parametrize('path',['/api/chat','/api/chat/stream'])
def test_customer_purchase_uses_selected_top_k_and_base_model(client,monkeypatch,path):
    chunks=[RetrievedChunk(text='Customer: Asad Ali; product: Medicine A; quantity: 2; unit: packs; invoice: I1',
        metadata={'source_file':'sql://selected/sales','source_row':7},source_row=7,score=.9)]
    search=Mock(return_value=chunks);generation=Mock(return_value='Retrieved records mein Medicine A ke 2 packs darj hain.')
    monkeypatch.setattr(rag_chat.kb,'search',search);monkeypatch.setattr(llm,'chat',generation)
    payload=dict(question='asad Ali ne kitni dawaiyan khareedi thin?',session_id='purchase-test',domain='pharmacy',file_ids=['chosen-sales'],source_files=['sql://selected/sales'])
    r=client.post(path,json=payload);assert r.status_code==200
    body=json.loads(r.text.splitlines()[0]) if path.endswith('stream') else r.json()
    assert body['route']=='rag'
    assert 'verified total nahin' in body.get('answer',body.get('chunk',''))
    assert body['computed_values']['retrieval_evidence']['exhaustive'] is False
    kwargs=search.call_args.kwargs
    assert kwargs['file_ids']==['chosen-sales'];assert kwargs['source_files']==['sql://selected/sales']
    assert kwargs['top_k']==settings.retrieval_top_k
    assert generation.call_args.kwargs['model']=='qwen2.5:3b'
    assert body['sources'][0]['source_row']==7


def test_no_evidence_never_calls_model(client,monkeypatch):
    monkeypatch.setattr(rag_chat.kb,'search',Mock(return_value=[]));generation=Mock()
    monkeypatch.setattr(llm,'chat',generation)
    r=client.post('/api/chat',json=dict(question='Asad ne kya khareeda?',session_id='empty',domain='pharmacy',file_ids=['chosen']))
    assert r.json()['computed_values']['retrieval_evidence']['status']=='no_retrieved_evidence'
    generation.assert_not_called()


def test_missing_scope_does_not_search_entire_kb(client,monkeypatch):
    search=Mock();monkeypatch.setattr(rag_chat.kb,'search',search)
    r=client.post('/api/chat',json=dict(question='What did Mary buy?',session_id='no-scope',domain='pharmacy'))
    assert r.json()['computed_values']['retrieval_evidence']['status']=='scope_required'
    search.assert_not_called()


def test_general_routing_does_not_hardcode_name():
    for q in ['Zohra ne konsi medicines khareedi?','Adeel ne kitni tablets kharidi thin?','What did Mary purchase?','How many medicines did Robert buy?']:
        assert is_customer_purchase_question(q)
    for q in ['hi','Aaj total sale kitni hui?','hum ne kitna maal khareeda?','stock kitna hai?']:
        assert not is_customer_purchase_question(q)


@pytest.mark.parametrize('path',['/api/chat','/api/chat/stream'])
@pytest.mark.parametrize('correction_ok',[True,False])
def test_urdu_script_is_checked_before_response_and_history(client,monkeypatch,path,correction_ok):
    chunks=[RetrievedChunk(text='Customer: Asad Ali; quantity: 2; unit: packs',
        metadata={'source_file':'selected','source_row':7},source_row=7,score=.9)]
    search=Mock(return_value=chunks)
    monkeypatch.setattr(rag_chat.kb,'search',search)
    urdu='ریکارڈ میں دو پیک درج ہیں'
    corrected='Retrieved records mein 2 packs darj hain.'
    generation=Mock(side_effect=[urdu,corrected if correction_ok else urdu])
    monkeypatch.setattr(llm,'chat',generation)
    response=client.post(path,json=dict(question='Asad Ali ne kitni dawaiyan khareedi thin?',
        session_id='script-check',domain='pharmacy',file_ids=['selected']))
    assert response.status_code==200
    body=json.loads(response.text.splitlines()[0]) if path.endswith('stream') else response.json()
    answer=body.get('answer',body.get('chunk',''))
    assert urdu not in answer
    assert ('2 packs' in answer) is correction_ok
    assert 'verified total nahin' in answer
    assert generation.call_count==2
    search.assert_called_once()
    assert generation.call_args.kwargs['model']==settings.customer_purchase_rag_model
    assert generation.call_args.kwargs['messages'][1]['content']==urdu
    assert body['computed_values']['retrieval_evidence']['language_status']==('rewritten' if correction_ok else 'language_failed')
    from app.rag.chat import session_manager
    assert session_manager.append_turn.call_args.args[2]==answer


def test_latin_response_needs_no_rewrite():
    from app.rag.customer_purchase import ensure_roman_urdu
    generate=Mock()
    assert ensure_roman_urdu('2 packs mile hain.',generate,'model')==('2 packs mile hain.','original')
    generate.assert_not_called()
