"""Recorded-label arithmetic, source isolation and real chat continuation."""
import copy,json
from datetime import date
from unittest.mock import Mock
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.rag.chat import llm
from app.analytics import fine_tuned_chat as f
from app.analytics.capability_data import Dataset
from app.analytics.capability_engine import execute

TODAY=date(2026,10,25)
def plan(**kw):return dict(dict(metric='sales_line_amount',operation='sum',time='all',group=[],filters={'product':'Alpha 10'},scope='own',needs=['entity']),**kw)
def dataset():return Dataset(dict(headers=[dict(id='X',date='2026-10-01')],lines=[
    dict(id=1,invoice_id='X',name='Alpha 10mg Tablets',unit='Pack',pack_size=10,quantity=2,amount=20,payment_method='Cash',source_file='local://one'),
    dict(id=2,invoice_id='X',name='Alpha 10mg Tablets',unit='Pack',pack_size=10,quantity=3,amount=30,payment_method='Card',source_file='local://one'),
    dict(id=3,invoice_id='X',name='Alpha 20mg Tablets',unit='Pack',pack_size=10,quantity=1,amount=100,payment_method='Cash',source_file='local://one')]),evidence={'adapter':'test roles','mapping_signature':'one'})

def selection(p,ds):
    first=execute(p,ds,TODAY)
    assert first['clarification']['slot']=='sales_label_selection'
    return first['clarification']['options'][0]['value']

def test_label_selection_and_measure_are_explicit_and_do_not_create_ids():
    ds=dataset();old=copy.deepcopy(ds);p=plan();selected=selection(p,ds)
    ctx={'sales_label_selection':selected}
    assert execute(p,ds,TODAY,ctx)['clarification']['slot']=='sales_label_measure'
    out=execute(p,ds,TODAY,dict(ctx,sales_label_measure='amount'))
    assert out['result']['value']==50 and ds==old
    assert out['provenance']['sales_label_resolution']['mode']=='selected_source_recorded_sales_label'
    assert all('product_id' not in r for r in ds.relations['lines'])

def test_known_catalog_cannot_link_unidentified_sales_by_name():
    ds=dataset();ds.relations['products']=[dict(id='inventory-77',name='Alpha 10mg Tablets',unit='Bottle',pack_size=200)]
    selected=selection(plan(),ds)
    out=execute(plan(),ds,TODAY,{'sales_label_selection':selected,'sales_label_measure':'amount'})
    assert out['result']['value']==50 and ds.relations['products'][0]['unit']=='Bottle'
    assert 'inventory-77' not in json.dumps(selected)

def test_equal_labels_keep_source_code_and_packaging_variants_separate():
    ds=dataset();ds.relations['lines'][1].update(unit='Tablet',pack_size=1)
    ds.relations['lines'].append(dict(ds.relations['lines'][0],id=4,product_id='0007'))
    out=execute(plan(filters={'product':'Alpha 10mg Tablets'}),ds,TODAY)
    assert len(out['clarification']['options'])==3
    assert len({o['value']['key'] for o in out['clarification']['options']})==3

@pytest.mark.parametrize('mutation',['name','unit','source','mapping'])
def test_changed_selected_label_or_mapping_requires_new_confirmation(mutation):
    ds=dataset();selected=selection(plan(),ds)
    if mutation=='mapping':ds.evidence['mapping_signature']='other'
    else:
        for row in ds.relations['lines'][:2]:row[{'name':'name','unit':'unit','source':'source_file'}[mutation]]='changed'
    out=execute(plan(),ds,TODAY,{'sales_label_selection':selected,'sales_label_measure':'amount'})
    assert out['status']=='replan_required'

def test_missing_names_block_partial_named_totals_and_typos_do_not_alias():
    ds=dataset();ds.relations['lines'][2]['name']=None
    assert execute(plan(),ds,TODAY)['status']=='unsupported'
    ds=dataset();out=execute(plan(filters={'product':'Alfa 10'}),ds,TODAY)
    assert out['status']=='clarify' and not out['clarification']['options']
    assert len(execute(plan(filters={'product':'Alpha'}),ds,TODAY)['clarification']['options'])==2

def test_payment_period_and_native_quantity_constraints_survive_selection():
    ds=dataset();p=plan(filters={'product':'Alpha 10','payment_method':'cash'})
    selected=selection(p,ds);ctx={'sales_label_selection':selected,'sales_label_measure':'amount'}
    assert execute(p,ds,TODAY,ctx)['result']['value']==20
    qty=execute(plan(metric='sold_quantity'),ds,TODAY,dict(ctx,sales_label_measure='quantity'))
    assert qty['result']['rows']==[['Pack',5.]]
    no_match=execute(plan(time='today'),ds,TODAY,ctx)
    assert no_match['result']['value'] is None and no_match['provenance']['match_status']=='no_matching_records'
    avg=execute(plan(operation='average'),ds,TODAY,ctx)
    assert avg['result']['value']==25 and 'sales_label_resolution' in avg['provenance']

@pytest.mark.parametrize('path',['/api/chat','/api/chat/stream'])
def test_chat_retains_label_measure_period_and_source(monkeypatch,path):
    original=plan();calls=[]
    monkeypatch.setattr(llm,'model',f.MODEL);monkeypatch.setattr('app.rag.chat.session_manager',Mock(get_history=Mock(return_value=[])))
    def predict(q):calls.append(q);return dict(raw_plan=copy.deepcopy(original),repaired_plan=copy.deepcopy(original),repair_rules=[])
    monkeypatch.setattr(f,'predict',predict)
    monkeypatch.setattr('app.analytics.generic_source.resolve_data_sources',lambda *a:('test',None))
    monkeypatch.setattr('app.analytics.capability_service.load_dataset',lambda *a:dataset())
    client=TestClient(app);payload=dict(question='Alpha 10 ki recorded sales batao',session_id='labels-'+path,source_files=['db://one'],domain='pharmacy')
    def ask(q):
        r=client.post(path,json=dict(payload,question=q));assert r.status_code==200
        if not path.endswith('stream'):return r.json()['computed_values']
        body={}
        for line in r.text.splitlines():body.update(json.loads(line))
        return body['computed_values']
    first=ask(payload['question']);assert first['execution']['clarification']['slot']=='sales_label_selection'
    second=ask('1');assert second['execution']['clarification']['slot']=='sales_label_measure'
    third=ask('2');assert third['status']=='answer' and third['execution']['result']['rows']==[['Pack',5.]]
    assert third['raw_plan']==original and third['execution_plan']['metric']=='sold_quantity' and len(calls)==1

def test_label_context_cannot_follow_a_different_selected_source():
    from types import SimpleNamespace
    req=SimpleNamespace(session_id='label-source-boundary',file_ids=[],source_files=['db://one'],domain='pharmacy')
    binding=((),('db://one',),'pharmacy');p=plan()
    f.remember_expiry_window('Alpha sales',req,binding,execute(p,dataset(),TODAY),dict(repaired_plan=p))
    req.source_files=['db://two']
    assert f.followup_request('1',req,with_prediction=True)[2] is None

def test_missing_label_outside_period_does_not_contaminate_selected_period():
    ds=dataset();ds.relations['lines'].append(dict(id=4,date='2025-01-01',name=None,amount=77))
    p=plan(time='current_month');selected=selection(p,ds)
    assert execute(p,ds,TODAY,{'sales_label_selection':selected,'sales_label_measure':'amount'})['result']['value']==50
