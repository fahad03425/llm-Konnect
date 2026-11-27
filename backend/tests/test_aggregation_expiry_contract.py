"""Contrasting meanings and end-to-end retained-plan safety, independent of layout."""
import copy,json
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.analytics import fine_tuned_chat as f
from app.analytics.planner_contracts import requested_average,average_clarification,apply_confirmed_grain
from app.analytics.planner_request_constraints import expiry_constraints
from app.analytics.capability_data import Dataset
from app.rag.chat import llm

def plan(**kw):
    return dict(dict(metric='invoice_amount',operation='average',time='all',group=['day'],filters={},scope='own',needs=[]),**kw)

@pytest.mark.parametrize('question',[
    'Average invoice amount chahiye, per-day average nahi.',
    'Show the average bill amount, not a daily average.',
    'Receipts ka ausat amount batao.',
    'Overall invoice average, not by day.',
])
def test_record_mean_cannot_silently_be_grouped(question):
    p=plan();old=copy.deepcopy(p)
    out=average_clarification(question,p,{})
    assert out['status']=='clarify' and out['clarification']['slot']=='aggregation_grain'
    assert out['clarification']['options'][0]['value']==dict(basis='recorded_rows',group=[])
    assert p==old

@pytest.mark.parametrize('question,groups',[
    ('Invoice amounts ka average har din alag dikhao.',['day']),
    ('Average sales line amount by category.',['category']),
    ('Average purchase invoice amount by supplier.',['supplier']),
    ('Average invoice amount by month.',['month']),
])
def test_explicit_valid_groups_are_preserved(question,groups):
    metric='sales_line_amount' if 'line' in question else 'purchase_amount' if 'purchase' in question else 'invoice_amount'
    assert average_clarification(question,plan(metric=metric,group=groups),{}) is None

@pytest.mark.parametrize('q',['daily average sales','monthly average sales, not invoice amounts','sales ka average batao'])
def test_period_total_and_record_mean_require_a_basis(q):
    out=average_clarification(q,plan(),{})
    assert out['clarification']['slot']=='average_basis'
    assert average_clarification(q,plan(),{'average_basis':'period_totals'})['status']=='unsupported'

def test_confirmed_grain_is_bounded_and_preserves_other_slots():
    p=plan(filters={'product':'Alpha'},needs=['entity']);old=copy.deepcopy(p)
    assert apply_confirmed_grain(p,{'aggregation_grain':dict(basis='recorded_rows',group=[])})
    assert p==dict(old,group=[])
    for choice in [dict(basis='sql',group=[]),dict(basis='recorded_rows',group=['arbitrary']),dict(basis='recorded_rows',group=['day','day'])]:
        with pytest.raises(ValueError):apply_confirmed_grain(plan(),{'aggregation_grain':choice})

@pytest.mark.parametrize('mode',['expired','earliest'])
def test_defined_expiry_clears_only_covered_requirements(mode):
    p=plan(metric='expiry_batches',operation='list',time='now',group=[],filters={'expiry':mode},needs=['definition','entity','unit','time_boundary'])
    old=copy.deepcopy(p);fixed,details,rules,error=expiry_constraints('top 7 batches expiry list',p)
    assert error is None and fixed['needs']==['entity','unit']
    assert fixed['filters']['limit']==7 and details['display_grain']=='stock_records'
    assert details['expiry_contract']['mode']==mode and p==old

@pytest.mark.parametrize('override',[dict(time='previous_month'),dict(group=['company']),dict(operation='count'),dict(filters={'expiry':'expired','unknown':'x'})])
def test_expiry_does_not_clear_unknown_contracts(override):
    p=plan(metric='expiry_batches',operation='list',time='now',group=[],filters={'expiry':'expired'},needs=['definition']);p.update(override)
    assert 'definition' in expiry_constraints('expired batches',p)[0]['needs']

def test_expired_limits_and_contradictory_horizon_are_checked():
    p=plan(metric='expiry_batches',operation='list',time='now',group=[],filters={'expiry':'expired','limit':3},needs=['definition'])
    assert expiry_constraints('top 7 expired batches',p)[3]=='request_limit_conflict'
    assert expiry_constraints('expired next 30 days',p)[3]=='request_horizon_conflict'

@pytest.mark.parametrize('path',['/api/chat','/api/chat/stream'])
def test_grain_confirmation_precedes_source_access_and_retains_plan(monkeypatch,path):
    original=plan(time='unspecified',needs=['time','definition']);calls=[];loads=[]
    monkeypatch.setattr(llm,'model',f.MODEL)
    monkeypatch.setattr('app.rag.chat.session_manager',Mock(scope_signature=Mock(return_value='test-scope'), get_last_scope=Mock(return_value='test-scope')))
    def predict(q, *, model):
        assert model == f.MODEL
        calls.append(q)
        return dict(raw_plan=copy.deepcopy(original),repaired_plan=copy.deepcopy(original),repair_rules=[])
    monkeypatch.setattr(f,'predict',predict)
    monkeypatch.setattr('app.analytics.generic_source.resolve_data_sources',lambda *a:loads.append(a) or ('test',None))
    monkeypatch.setattr('app.analytics.capability_service.load_dataset',lambda *a:Dataset({'headers':[
        dict(id='X',date='2026-10-01',amount=10),dict(id='Y',date='2026-10-01',amount=30),dict(id='Z',date='2026-10-02',amount=80)]}))
    monkeypatch.setattr('app.schema.relational_review.reviewed_profile_available',lambda *a:True)
    payload=dict(question='Average receipt amount, not a daily average.',session_id='grain-contract-'+path,domain='pharmacy',source_files=['db://arbitrary'])
    client=TestClient(app)
    def ask(q):
        r=client.post(path,json=dict(payload,question=q));assert r.status_code==200
        if not path.endswith('stream'):return r.json()['computed_values']
        body={}
        for line in r.text.splitlines():body.update(json.loads(line))
        return body['computed_values']
    first=ask(payload['question'])
    assert first['execution']['clarification']['slot']=='aggregation_grain' and not loads
    second=ask('1')
    assert second['execution']['clarification']['slot']=='reporting_period'
    third=ask('tamam selected records')
    assert third['status']=='answer' and third['execution']['result']['value']==40
    assert third['raw_plan']['group']==['day'] and third['execution_plan']['group']==[]
    assert len(calls)==1

def test_grain_confirmation_does_not_transfer_across_sources():
    req=SimpleNamespace(session_id='grain-scope',file_ids=[],source_files=['db://one'],domain='pharmacy')
    binding=((),('db://one',),'pharmacy');prediction=dict(repaired_plan=plan())
    outcome=average_clarification('average invoice amount',plan(),{})
    f.remember_expiry_window('average invoice amount',req,binding,outcome,prediction)
    req.source_files=['db://two']
    _,_,retained=f.followup_request('1',req,with_prediction=True)
    assert retained is None

@pytest.mark.parametrize('count',[3,5,9])
def test_requested_group_limit_is_preserved_for_digits_and_words(count):
    from app.analytics.planner_request_constraints import execution_constraints
    word={3:'three',5:'five',9:'nine'}[count]
    for label in [str(count),word]:
        raw=plan(metric='sold_quantity',operation='rank',time='current_month',group=['product'])
        compiled,details,_,error=execution_constraints(f'top {label} medicines',raw)
        assert error is None and compiled['filters']['limit']==count and raw['filters']=={}
        assert details['requested_limit']==count

def test_requested_order_sorts_all_groups_without_inventing_top_k():
    from app.analytics.planner_request_constraints import execution_constraints
    from app.analytics.capability_engine import execute
    raw=plan(metric='purchase_amount',operation='sum',group=['supplier'])
    compiled,context,_,error=execution_constraints('purchase supplier wise, largest first',raw)
    ds=Dataset(dict(purchase_headers=[dict(id='1',date='2026-10-01',amount=10,supplier_id='A'),dict(id='2',date='2026-10-01',amount=50,supplier_id='B')],suppliers=[dict(id='A',name='First'),dict(id='B',name='Second')]))
    out=execute(compiled,ds,date(2026,10,24),context)
    assert error is None and out['result']['rows']==[['Second',50.],['First',10.]]
    assert compiled['operation']=='sum' and 'limit' not in compiled['filters']
