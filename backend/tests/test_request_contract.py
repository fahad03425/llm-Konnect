import copy,json
from unittest.mock import Mock
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.analytics import fine_tuned_chat as f
from app.analytics.planner_contracts import check
from app.analytics.capability_data import Dataset
from app.rag.chat import llm

def p(**kw):return dict(dict(metric='invoice_count',operation='count',time='unspecified',group=['cashier'],filters={},scope='own',needs=['time']),**kw)

@pytest.mark.parametrize('q',['company wise total batao','aaj ka hisaab','kitni entries bani hain'])
def test_missing_measure_not_inferred(q):assert check(q,p(),{},f.reference()[1])['clarification']['slot']=='request_contract_choice'

@pytest.mark.parametrize('q',['Invoice count by cashier','Billing amount by cashier','Aaj total rupay ki billing kitni hui?'])
def test_explicit_measure_unaffected(q):
    raw=p(metric='invoice_amount',operation='sum',group=[]) if 'rupay' in q else p(metric='invoice_amount',operation='sum') if 'amount' in q else p()
    assert check(q,raw,{},f.reference()[1]) is None

@pytest.mark.parametrize('path',['/api/chat','/api/chat/stream'])
def test_measure_then_period_retains_choices_and_blocks_reads(monkeypatch,path):
    original=p();calls=[];reads=[]
    monkeypatch.setattr(llm,'model',f.MODEL);monkeypatch.setattr('app.rag.chat.session_manager',Mock(scope_signature=Mock(return_value='test-scope'), get_last_scope=Mock(return_value='test-scope')))
    def predict(q, *, model):
        assert model == f.MODEL
        calls.append(q)
        return dict(raw_plan=copy.deepcopy(original),repaired_plan=copy.deepcopy(original),repair_rules=[])
    monkeypatch.setattr(f,'predict',predict)
    monkeypatch.setattr('app.analytics.generic_source.resolve_data_sources',lambda *a:reads.append(a) or ('test',None))
    monkeypatch.setattr('app.analytics.capability_service.load_dataset',lambda *a:Dataset({'headers':[dict(id=1,date='2026-10-01',amount=10,cashier='A'),dict(id=2,date='2026-10-02',amount=90,cashier='A')]}))
    client=TestClient(app);payload=dict(question='Har cashier ne kitni billing ki?',session_id='measure-contract-'+path,domain='pharmacy',source_files=['db://arbitrary'])
    def ask(q):
        response=client.post(path,json=dict(payload,question=q));assert response.status_code==200
        if not path.endswith('stream'):return response.json()['computed_values']
        body={}
        for line in response.text.splitlines():body.update(json.loads(line))
        return body['computed_values']
    first=ask(payload['question']);assert first['status']=='clarify' and not reads
    second=ask('1');assert second['execution']['clarification']['slot']=='reporting_period'
    third=ask('tamam selected records');assert third['status']=='answer'
    assert third['execution']['result']['rows']==[['A',100.]] and third['execution_plan']['metric']=='invoice_amount'
    assert third['raw_plan']==original and len(calls)==1

@pytest.mark.parametrize('q,raw,rule',[
 ('Is haftay kitni strips bechi hain?',p(metric='stock_quantity',operation='sum',time='current_week',group=[]),'activity'),
 ('Is mahine kitne alag products bike?',p(metric='sold_quantity',operation='sum',time='current_month',group=['product'],filters={'sales':'never'}),'distinct'),
 ('Alpha ki last purchase kab hui?',p(metric='purchase_amount',operation='max',time='unspecified',group=[],filters={'product':'Alpha'}),'latest'),
 ('Aaj sab se bara bill kitna tha?',p(metric='invoice_amount',operation='rank',time='today',group=['day']),'record_max'),
 ('Pehli tareekh se aaj tak sale',p(metric='invoice_amount',operation='sum',time='today',group=[]),'period'),
 ('Purchase mahine ke hisaab se',p(metric='purchase_amount',operation='sum',time='all',group=['unit']),'group')])
def test_explicit_conflicts_require_bounded_confirmation(q,raw,rule):
    old=copy.deepcopy(raw);out=check(q,raw,{},f.reference()[1])
    assert out['status']=='clarify' and out['clarification']['options'][0]['value']['rule']==rule
    assert raw==old and f.reference()[1](out['clarification']['options'][0]['value']['plan'])

def test_post_evaluation_safety_guards_do_not_execute_assumptions():
    validate=f.reference()[1]
    assert check('kal wala record',p(),{},validate)['status']=='clarify'
    raw=p(metric='sales_line_amount',operation='sum',time='all',group=[],filters={'product':'Alpha'})
    out=check('Alpha ki sirf cash sale',raw,{},validate)
    assert out['clarification']['options'][0]['value']['plan']['filters']['payment_method']=='cash' and 'payment_method' not in raw['filters']
    qty=p(metric='sold_quantity',operation='sum',time='all',group=[])
    assert check('kitni tablets biki',qty,{},validate)['clarification']['slot']=='requested_unit_basis'
    assert check('kitni tablets biki',qty,{'requested_unit_basis':'conversion_required'},validate)['status']=='unsupported'
    total=p(metric='sold_quantity',operation='sum',time='current_month',group=['product'])
    assert check('total kitni dawaiyan sale hui',total,{},validate)['clarification']['options'][0]['value']['rule']=='overall_total'
    assert check('Stock ka kya haal hai?',p(metric='stock_quantity',operation='sum',time='now',group=[]),{},validate)['clarification']['options'][0]['value']['rule']=='stock_output'
