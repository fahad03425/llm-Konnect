import copy,json,time
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.analytics import fine_tuned_chat as f
from app.analytics.planner_contracts import clarification
from app.analytics.capability_data import Dataset
from app.rag.chat import llm

def invalid(n=5):return dict(metric='expiry_batches',operation='list',time='now',group=[],filters={'positive_stock':True,'expiry:near':n},scope='own',needs=['definition'])

@pytest.mark.parametrize('n',[2,5,17])
def test_choices_are_bounded_valid_and_do_not_modify_invalid_plan(n):
    p=invalid(n);old=copy.deepcopy(p);out=clarification(f'top {n} batches expiry',p,f.reference()[1])
    options=out['clarification']['options'];assert len(options)==2 and p==old
    assert all(f.reference()[1](o['value']) for o in options)
    assert options[0]['value']['filters']['expiry']=='earliest'
    assert options[1]['value']['filters']['expiry_within_days']==n
    assert options[1]['value']['filters']['limit']==n

@pytest.mark.parametrize('mutation',[{'scope':'other'},{'operation':'count'},{'time':'previous_month'}, {'filters':{'expiry:near':5,'unverified':'x'}}, {'filters':{'expiry:near':True}}, {'filters':{'expiry:near':500}}])
def test_ineligible_rejections_need_rephrasing_without_dropping_conditions(mutation):
    p=invalid();p.update(mutation)
    assert clarification('expiry question',p,f.reference()[1])['clarification']['options']==[]

def test_conflicting_explicit_window_does_not_offer_reinterpretation():
    assert clarification('next 30 days top 5 batches',invalid(),f.reference()[1])['clarification']['options']==[]

def test_invalid_json_preserves_raw_response_and_never_becomes_a_plan(monkeypatch):
    import io
    from unittest.mock import MagicMock
    stream=MagicMock();stream.__enter__.return_value=io.BytesIO(json.dumps({'response':'{not-json','done_reason':'stop'}).encode())
    monkeypatch.setattr(f.urllib.request,'urlopen',lambda *a,**k:stream)
    with pytest.raises(f.PlannerValidationError) as exc:f.predict('expiry list')
    assert exc.value.raw_plan is None and exc.value.response_text=='{not-json'

@pytest.mark.parametrize('path',['/api/chat','/api/chat/stream'])
@pytest.mark.parametrize('choice,mode',[('1','earliest'),('2','near')])
def test_chat_executes_only_after_confirmation(monkeypatch,path,choice,mode):
    p=invalid();calls=[];reads=[]
    monkeypatch.setattr(llm,'model',f.MODEL);monkeypatch.setattr('app.rag.chat.session_manager',Mock())
    def predict(q):calls.append(q);raise f.PlannerValidationError('invalid',p,json.dumps(p))
    monkeypatch.setattr(f,'predict',predict)
    monkeypatch.setattr('app.analytics.generic_source.resolve_data_sources',lambda *a:reads.append(a) or ('test',None))
    monkeypatch.setattr('app.analytics.capability_service.load_dataset',lambda *a:Dataset({'products':[dict(id='A',name='Alpha')],
        'batches':[dict(id=1,product_id='A',batch='X',quantity=2,expiry='2099-01-01')]}))
    # Exercise the same semantic batch compiler for both confirmed modes.
    monkeypatch.setattr('app.analytics.capability_service.handles',lambda p:True)
    client=TestClient(app);payload=dict(question='top 5 batches expiry',session_id='rejected-'+path+choice,domain='pharmacy',source_files=['db://arbitrary'])
    def ask(q):
        r=client.post(path,json=dict(payload,question=q));assert r.status_code==200
        if not path.endswith('stream'):return r.json()['computed_values']
        body={}
        for line in r.text.splitlines():body.update(json.loads(line))
        return body['computed_values']
    first=ask(payload['question']);assert first['status']=='clarify' and not reads
    again=ask('9');assert again['status']=='clarify' and not reads and len(calls)==1
    second=ask(choice)
    assert second['status']=='answer' and second['recovery_confirmed']
    assert second['raw_plan']==p and second['raw_plan_valid'] is False
    assert second['execution_plan']['filters']['expiry']==mode and len(calls)==1
    assert second['plan_origin']=='user_confirmed_recovery'

@pytest.mark.parametrize('expired',[False,True])
def test_confirmation_is_bound_to_selection_and_ttl(expired):
    req=SimpleNamespace(session_id='recovery-boundary',file_ids=[],source_files=['db://one'],domain='pharmacy')
    f.PENDING[req.session_id]=dict(kind='rejected_plan',binding=((),('db://one',),'pharmacy'),created=time.monotonic()-(601 if expired else 0),question='expiry',raw=invalid(),text='raw',outcome=clarification('expiry',invalid(),f.reference()[1]))
    if not expired:req.source_files=['db://two']
    assert f.followup_request('1',req,with_prediction=True)[2] is None

def test_valid_expiry_without_predicate_asks_purpose_before_reading(monkeypatch):
    p=invalid();p['filters']={};reads=[]
    monkeypatch.setattr(llm,'model',f.MODEL);monkeypatch.setattr('app.rag.chat.session_manager',Mock())
    monkeypatch.setattr(f,'predict',lambda q:dict(raw_plan=copy.deepcopy(p),repaired_plan=copy.deepcopy(p),repair_rules=[]))
    monkeypatch.setattr('app.analytics.generic_source.resolve_data_sources',lambda *a:reads.append(a) or ('test',None))
    monkeypatch.setattr('app.analytics.capability_service.load_dataset',lambda *a:Dataset({'products':[dict(id='A',name='Alpha')],
        'batches':[dict(id=1,product_id='A',batch='old',quantity=0,sub_quantity=4,expiry='2001-01-01'),dict(id=2,product_id='A',batch='new',quantity=2,expiry='2099-01-01')]}))
    client=TestClient(app);payload=dict(question='Batch expiry aur quantity dikhao',session_id='expiry-purpose',domain='pharmacy',source_files=['db://any'])
    first=client.post('/api/chat',json=payload).json()['computed_values']
    assert first['execution']['clarification']['slot']=='inventory_expiry_mode' and not reads
    second=client.post('/api/chat',json=dict(payload,question='1')).json()['computed_values']
    assert second['status']=='answer' and len(second['execution']['result']['rows'])==2
    assert 'expiry' not in second['execution_plan']['filters']

@pytest.mark.parametrize('path',['/api/chat','/api/chat/stream'])
def test_rejected_unknown_measure_recovers_without_losing_other_slots(monkeypatch,path):
    p=dict(metric='unknown',operation='sum',time='all',group=['company'],filters={},scope='own',needs=['definition'])
    reads=[]
    monkeypatch.setattr(llm,'model',f.MODEL);monkeypatch.setattr('app.rag.chat.session_manager',Mock())
    def predict(q):raise f.PlannerValidationError('invalid unknown measure',p,json.dumps(p))
    monkeypatch.setattr(f,'predict',predict)
    monkeypatch.setattr('app.analytics.generic_source.resolve_data_sources',lambda *a:reads.append(a) or ('test',None))
    monkeypatch.setattr('app.analytics.capability_service.load_dataset',lambda *a:Dataset({'lines':[dict(id=1,date='2026-10-01',amount=30,company='Maker')]}))
    client=TestClient(app);payload=dict(question='Company wise total batao',session_id='invalid-measure-'+path,domain='pharmacy',source_files=['db://any'])
    def ask(q):
        r=client.post(path,json=dict(payload,question=q));assert r.status_code==200
        if not path.endswith('stream'):return r.json()['computed_values']
        body={}
        for line in r.text.splitlines():body.update(json.loads(line))
        return body['computed_values']
    first=ask(payload['question']);assert first['execution']['clarification']['slot']=='request_contract_choice' and not reads
    second=ask('3');assert second['status']=='answer' and second['execution']['result']['rows']==[['Maker',30]]
    assert second['raw_plan']==p and second['raw_plan_valid'] is False and second['recovery_confirmed'] is True
