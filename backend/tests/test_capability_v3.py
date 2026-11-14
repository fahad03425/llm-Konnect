"""General capabilities verified on varied approved CSV/XLSX layouts."""
import json
from datetime import date,datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock
import pandas as pd
import pytest
from fastapi.testclient import TestClient
from app.analytics.capability_data import Dataset,load_dataset
from app.analytics.capability_files import apply_file_kind
from app.analytics.capability_engine import execute
from app.analytics.capability_service import try_execute
from app.analytics import fine_tuned_chat as f
from app.rag.chat import llm
from app.main import app

TODAY=date(2026,10,22)
def p(**kw):return dict(dict(metric='invoice_amount',operation='sum',time='all',group=[],filters={},scope='own',needs=[]),**kw)

@pytest.mark.parametrize('path',['/api/chat','/api/chat/stream'])
def test_nested_decimal_and_timestamp_are_delivered(monkeypatch,path):
    monkeypatch.setattr(llm,'model',f.MODEL);monkeypatch.setattr('app.rag.chat.session_manager',Mock())
    monkeypatch.setattr(f,'answer',lambda *a:dict(answer='Recorded price',values={'price':Decimal('12.50'),'records':[{'asof':datetime(2026,10,22,9)}]},sources=[]))
    response=TestClient(app).post(path,json={'question':'recorded price lookup','domain':'pharmacy','session_id':'decimal-'+path})
    assert response.status_code==200
    body=json.loads(response.text.splitlines()[0]) if path.endswith('stream') else response.json()
    assert body['computed_values']['price']==12.5 and body['computed_values']['records'][0]['asof']=='2026-10-22T09:00:00'


def test_purchase_list_never_returns_scalar():
    ds=Dataset({'purchase_headers':[{'id':'PO-1','date':'2026-10-20','amount':Decimal('20.30')},{'id':'PO-2','date':'2026-10-22','amount':40}]})
    out=execute(p(metric='purchase_amount',operation='list'),ds,TODAY)
    assert out['status']=='answer' and 'value' not in out['result']
    assert [r[0] for r in out['result']['rows']]==['PO-2','PO-1']


def test_zero_stock_uses_product_total_not_zero_batch():
    ds=Dataset({'products':[{'id':'A','name':'Alpha','unit':'box'},{'id':'B','name':'Beta','unit':'box'}],
                'batches':[{'id':1,'product_id':'A','quantity':0},{'id':2,'product_id':'A','quantity':5},{'id':3,'product_id':'B','quantity':0}]})
    out=execute(p(metric='stock_quantity',operation='list',time='now',group=['product'],filters={'stock':'zero'}),ds,TODAY)
    assert out['status']=='answer' and out['result']['rows']==[['Beta','box',0.]]


def test_multiple_batches_counts_distinct_business_batches():
    ds=Dataset({'products':[{'id':'A','name':'Alpha'}], 'batches':[
        {'id':1,'product_id':'A','batch':'same','quantity':2,'expiry':'2026-12-01'},
        {'id':2,'product_id':'A','batch':'same','quantity':4,'expiry':'2026-12-01'}]})
    out=execute(p(metric='expiry_batches',operation='list',time='now',filters={'batches':'multiple'}),ds,TODAY)
    assert out['status']=='answer' and out['result']['rows']==[]
    ds.relations['batches'].append({'id':3,'product_id':'A','batch':'other','quantity':1,'expiry':'2026-11-01'})
    out=execute(p(metric='expiry_batches',operation='list',time='now',filters={'batches':'multiple'}),ds,TODAY)
    assert len(out['result']['rows'])==3 and out['result']['rows'][0][3]=='other'


def test_accounts_do_not_sum_transactions_and_balances():
    ds=Dataset({'customers':[{'id':'C1','balance':20},{'id':'C2','balance':-4}], 'headers':[{'id':'I1','amount':200,'balance':20}]})
    out=execute(p(metric='customer_balance',time='now'),ds,TODAY)
    assert out['status']=='clarify'
    assert execute(p(metric='customer_balance',time='now'),ds,TODAY,{'account_balance_basis':'signed_recorded'})['result']['value']==16
    assert execute(p(metric='customer_balance',time='now'),ds,TODAY,{'account_balance_basis':'positive_only'})['result']['value']==20


def file_fixture(tmp_path,monkeypatch,extension,frame,mapping):
    from app.schema import profile
    from app.connectors.base import detect_connector
    store=tmp_path/'profiles';store.mkdir(exist_ok=True);monkeypatch.setattr(profile,'_get_store_dir',lambda:store)
    target=tmp_path/('export'+extension)
    if extension=='.csv':frame.to_csv(target,index=False)
    else:frame.to_excel(target,index=False)
    connector=detect_connector(str(target));loaded=connector.fetch()
    sig=profile.source_signature(list(loaded.columns),connector.__class__.__name__,'pharmacy',profile.source_identity(str(target)))
    profile.save_profile(sig,mapping,'Explicit test owner confirmation')
    return ('generic_files',[SimpleNamespace(file_path=str(target),filename=target.name)])

@pytest.mark.parametrize('extension',['.csv','.xlsx'])
@pytest.mark.parametrize('layout',[0,1])
def test_sales_label_resolution_without_product_codes_on_renamed_exports(tmp_path,monkeypatch,extension,layout):
    names=[['Voucher','Occurred','MedicineText','LineValue','Qty','NativeUnit'],['ReceiptRef','BookedAt','Caption77','ChargedAtRow','Movement','MeasureBasis']][layout]
    frame=pd.DataFrame([['X','2026-10-20','Alpha 10mg Capsule',10,2,'box'],['X','2026-10-20','Alpha 10mg Capsule',20,3,'box'],['Y','2026-10-21','Alpha 20mg Capsule',100,9,'box']],columns=names)
    mapping=dict(zip(names,['invoice_id','date','description','amount','quantity','unit_name']))
    sources=file_fixture(tmp_path,monkeypatch,extension,frame,mapping)
    raw=p(metric='sales_line_amount',filters={'product':'Alpha 10'},needs=['entity']);context={'file_record_kind':'sales'}
    first=try_execute(raw,sources,TODAY,context)
    assert first['clarification']['slot']=='sales_label_selection'
    context['sales_label_selection']=first['clarification']['options'][0]['value']
    assert try_execute(raw,sources,TODAY,context)['clarification']['slot']=='sales_label_measure'
    context['sales_label_measure']='amount'
    out=try_execute(raw,sources,TODAY,context)
    assert out['result']['value']==30 and out['provenance']['sales_label_resolution']['labels']==['Alpha 10mg Capsule']
    context['sales_label_measure']='quantity'
    qty=try_execute(dict(raw,metric='sold_quantity'),sources,TODAY,context)
    assert qty['result']['rows']==[['box',5]]

@pytest.mark.parametrize('extension',['.csv','.xlsx'])
def test_new_record_calculations_on_approved_file_roles(tmp_path,monkeypatch,extension):
    frame=pd.DataFrame({'Ref':['X','X','Y'],'Day':['2026-10-20','2026-10-20','2026-10-22'],
        'Document':[30,30,90],'Value':[10,20,90],'Code':['A','B','A'],'Label':['Alpha','Beta','Alpha']})
    sources=file_fixture(tmp_path,monkeypatch,extension,frame,{'Ref':'invoice_id','Day':'date','Document':'invoice_total','Value':'amount','Code':'product_code','Label':'description'})
    out=try_execute(p(operation='max'),sources,TODAY,{'file_record_kind':'sales','calculation_kind':'invoice_record_max'})
    assert out['result']['value']==90
    out=try_execute(p(metric='sold_quantity',operation='count',filters={'distinct':'product'}),sources,TODAY,{'file_record_kind':'sales','calculation_kind':'distinct_sold_products'})
    assert out['result']['value']==2
    out=try_execute(p(metric='purchase_amount',operation='list',filters={'product':'Alpha'}),sources,TODAY,{'file_record_kind':'purchases','calculation_kind':'latest_purchase_date'})
    assert out['result']['rows']==[['A','Y','2026-10-22']]

@pytest.mark.parametrize('extension',['.csv','.xlsx'])
@pytest.mark.parametrize('layout',[0,1])
def test_chat_file_replay_preserves_grain_and_subitem_stock(tmp_path,monkeypatch,extension,layout):
    # Physical columns differ; only approved semantic mappings connect them.
    sales_names=[['Voucher','When','DocValue','DetailValue','SKU','Caption'],
                 ['Ref77','RecordedAt','GrossAtHeader','NetAtRow','ForeignKey','DisplayText']][layout]
    frame=pd.DataFrame([['X','2026-10-20',30,10,'A','Alpha'],['X','2026-10-20',30,20,'B','Beta'],['Y','2026-10-22',90,90,'A','Alpha']],columns=sales_names)
    sales=file_fixture(tmp_path,monkeypatch,extension,frame,dict(zip(sales_names,['invoice_id','date','invoice_total','amount','product_code','description'])))
    monkeypatch.setattr(llm,'model',f.MODEL);monkeypatch.setattr('app.rag.chat.session_manager',Mock())
    source=[sales]
    monkeypatch.setattr('app.analytics.generic_source.resolve_data_sources',lambda *a:source[0])
    model_plan=p(operation='average',group=['day']);calls=[]
    def predict(q):
        calls.append(q)
        if 'expiry:near' in model_plan['filters']:raise f.PlannerValidationError('invalid',copy.deepcopy(model_plan),json.dumps(model_plan))
        return dict(raw_plan=copy.deepcopy(model_plan),repaired_plan=copy.deepcopy(model_plan),repair_rules=[],actual_model_inference=False)
    import copy
    monkeypatch.setattr(f,'predict',predict)
    client=TestClient(app)
    payload=dict(domain='pharmacy',source_files=['file://fixture'],session_id=f'file-contract-{layout}-{extension}')
    def ask(q):return client.post('/api/chat',json=dict(payload,question=q)).json()['computed_values']
    first=ask('Overall average invoice amount, not daily average.')
    assert first['execution']['clarification']['slot']=='aggregation_grain'
    second=ask('1');assert second['execution']['clarification']['slot']=='file_record_kind'
    result=ask('1')
    assert result['status']=='answer' and result['execution']['result']['value']==60
    assert result['execution']['provenance']['matched_record_denominator']==2 and len(calls)==1
    # Repeat an expired-stock request on a differently named batch export.
    names=[['SKU','Caption','Lot','Ends','Remaining','Loose','Basis'],
           ['Link','Text','Serial','Cutoff','MainBalance','SmallBalance','NativeKind']][layout]
    frame=pd.DataFrame([['A','Alpha','sub-only','2001-01-01',0,4,'pack'],['A','Alpha','none','2001-01-01',0,0,'pack'],
        ['B','Beta','future','2099-01-01',2,0,'bottle']],columns=names)
    source[0]=file_fixture(tmp_path,monkeypatch,extension,frame,dict(zip(names,['product_code','description','batch_no','expiry_date','stock_qty','sub_items','unit_name'])))
    payload['session_id']+='-expiry'
    model_plan=p(metric='expiry_batches',operation='list',time='now',filters={'expiry':'expired','positive_stock':True},needs=['definition'])
    first=ask('Expired batches still in stock')
    assert first['execution']['clarification']['slot']=='file_record_kind'
    out=ask('3');assert out['status']=='answer'
    rows=out['execution']['result']['rows'];cols=out['execution']['result']['columns']
    assert len(rows)==1 and rows[0][3]=='sub-only'
    assert rows[0][cols.index('recorded_quantity')]==0 and rows[0][cols.index('recorded_sub_quantity')]==4
    # The rejected variant still needs meaning confirmation before file kind.
    payload['session_id']+='-rejected'
    model_plan=p(metric='expiry_batches',operation='list',time='now',filters={'expiry:near':5},needs=['definition'])
    first=ask('Top 5 batches expiry');assert first['execution']['clarification']['slot']=='rejected_expiry_meaning'
    second=ask('1');assert second['execution']['clarification']['slot']=='file_record_kind'
    out=ask('3');assert out['status']=='answer' and out['raw_plan_valid'] is False
    assert out['execution']['result']['rows'][0][3]=='future'

@pytest.mark.parametrize('extension',['.csv','.xlsx'])
def test_average_uses_unique_invoice_grain_on_renamed_exports(tmp_path,monkeypatch,extension):
    frame=pd.DataFrame({'Voucher':['X','X','Y'],'When':['2026-10-20']*2+['2026-10-22'],
        'DocumentAmount':[30,30,90],'DetailAmount':[10,20,90],'SKU':['A','B','A'],'Caption':['Alpha','Beta','Alpha']})
    sources=file_fixture(tmp_path,monkeypatch,extension,frame,{'Voucher':'invoice_id','When':'date',
        'DocumentAmount':'invoice_total','DetailAmount':'amount','SKU':'product_code','Caption':'description'})
    out=try_execute(p(operation='average'),sources,TODAY,{'file_record_kind':'sales'})
    assert out['status']=='answer' and out['result']['value']==60  # Two invoices, not three file rows.
    assert out['provenance']['matched_record_denominator']==2
    assert out['provenance']['averaging_basis']=='recorded_rows'
    lines=try_execute(p(metric='sales_line_amount',operation='average'),sources,TODAY,{'file_record_kind':'sales'})
    assert lines['result']['value']==40 and lines['provenance']['matched_record_denominator']==3

@pytest.mark.parametrize('extension',['.csv','.xlsx'])
def test_expired_contract_respects_boundary_and_remaining_stock_on_exports(tmp_path,monkeypatch,extension):
    from app.analytics.planner_request_constraints import expiry_constraints
    frame=pd.DataFrame({'SKU':['A','A','B'],'Caption':['Alpha','Alpha','Beta'],'Lot':['old','today','empty'],
        'Ends':['2026-10-21','2026-10-22','2026-10-20'],'Remaining':[3,4,0],'Basis':['vial']*3})
    sources=file_fixture(tmp_path,monkeypatch,extension,frame,{'SKU':'product_code','Caption':'description',
        'Lot':'batch_no','Ends':'expiry_date','Remaining':'stock_qty','Basis':'unit_name'})
    original=p(metric='expiry_batches',operation='list',time='now',filters={'expiry':'expired','positive_stock':True},needs=['definition'])
    compiled,context,_,error=expiry_constraints('already expired batches still in stock',original)
    assert error is None
    out=try_execute(compiled,sources,TODAY,dict(context,file_record_kind='inventory'))
    assert out['status']=='answer' and len(out['result']['rows'])==1
    assert out['result']['rows'][0][3]=='old'

@pytest.mark.parametrize('extension',['.csv','.xlsx'])
def test_renamed_purchase_exports_preserve_invoice_grain(tmp_path,monkeypatch,extension):
    frame=pd.DataFrame({'Document':['X','X','Y'],'Occurred':['2026-10-20','2026-10-20','2026-10-22'],
                        'InvoiceValue':[30,30,40],'LineValue':[10,20,40],'MedicineKey':['A','B','A'],'Description':['Alpha','Beta','Alpha']})
    mapping={'Document':'invoice_id','Occurred':'date','InvoiceValue':'invoice_total','LineValue':'amount','MedicineKey':'product_code','Description':'description'}
    sources=file_fixture(tmp_path,monkeypatch,extension,frame,mapping)
    out=try_execute(p(metric='purchase_amount',operation='list'),sources,TODAY,{'file_record_kind':'purchases'})
    assert out['status']=='answer' and len(out['result']['rows'])==2
    assert [r[-1] for r in out['result']['rows']]==[40,30]

@pytest.mark.parametrize('extension',['.csv','.xlsx'])
def test_renamed_inventory_export_uses_explicit_snapshot_kind(tmp_path,monkeypatch,extension):
    frame=pd.DataFrame({'Key':['A','B'],'Medicine':['Alpha','Beta'],'OnHand':[0,9],'NativeBasis':['vial','bottle'],'Minimum':[2,3]})
    mapping={'Key':'product_code','Medicine':'description','OnHand':'stock_qty','NativeBasis':'unit_name','Minimum':'reorder_level'}
    sources=file_fixture(tmp_path,monkeypatch,extension,frame,mapping)
    initial=try_execute(p(metric='stock_quantity',operation='list',time='now',group=['product'],filters={'stock':'zero'}),sources,TODAY)
    assert initial['status']=='clarify' and initial['clarification']['slot']=='file_record_kind'
    out=try_execute(p(metric='stock_quantity',operation='list',time='now',group=['product'],filters={'stock':'zero'}),sources,TODAY,{'file_record_kind':'inventory'})
    assert out['status']=='answer' and out['result']['rows']==[['Alpha','vial',0.]]

@pytest.mark.parametrize('extension',['.csv','.xlsx'])
def test_renamed_account_export_has_signed_balance_policy(tmp_path,monkeypatch,extension):
    frame=pd.DataFrame({'Account':['V1','V2'],'Due':[25,-5]})
    sources=file_fixture(tmp_path,monkeypatch,extension,frame,{'Account':'supplier_id','Due':'supplier_payable_amount'})
    out=try_execute(p(metric='supplier_balance',time='now'),sources,TODAY,{'file_record_kind':'suppliers','account_balance_basis':'signed_recorded'})
    assert out['status']=='answer' and out['result']['value']==20


def test_lossless_aliases_never_invent_missing_meaning():
    from app.analytics.planner_conformance import conform_wire
    original=p(time='year_to_date:current_year')
    out,rules=conform_wire(original)
    assert out['time']=='year_to_date' and original['time']=='year_to_date:current_year'
    assert f.reference()[1](out) and rules
    ambiguous=p(metric='sales_line_amount',operation='max',group=[])
    assert conform_wire(ambiguous)==(ambiguous,[])
    conflict=p(filters={'sales_status':'never','sales':'occasional'})
    assert conform_wire(conflict)==(conflict,[])


def test_calendar_month_window_requires_policy_and_handles_leap_year():
    from app.analytics.capability_engine import _period
    plan=p(time='last_months:1')
    assert _period(plan,{},date(2024,3,31))['status']=='clarify'
    assert _period(plan,{'months_policy':'complete_calendar'},date(2024,3,31))==(date(2024,2,1),date(2024,3,1))
    assert _period(plan,{'months_policy':'rolling_to_date'},date(2024,3,31))==(date(2024,2,29),date(2024,4,1))


def test_month_comparison_never_divides_by_zero():
    ds=Dataset({'headers':[{'id':1,'date':'2026-09-01','amount':0},{'id':2,'date':'2026-10-01','amount':20}]})
    plan=p(operation='compare',time='current_month_vs_previous_month')
    assert execute(plan,ds,TODAY)['status']=='clarify'
    out=execute(plan,ds,TODAY,{'month_comparison_basis':'full_previous'})
    assert out['result']['rows']==[[0,20,20,None]]


def test_declining_comparison_preserves_product_dimension():
    ds=Dataset({'headers':[{'id':1,'date':'2026-10-21'},{'id':2,'date':'2026-10-22'}],
                'lines':[{'id':1,'invoice_id':1,'name':'Alpha','amount':20},{'id':2,'invoice_id':2,'name':'Alpha','amount':15}]})
    out=execute(p(metric='sales_line_amount',operation='compare',time='today_vs_yesterday',group=['product']),ds,TODAY)
    assert out['result']['rows']==[['Alpha',20,15,-5,-25]]


def test_bonus_units_are_details_not_cross_product_rankings():
    ds=Dataset({'headers':[{'id':1,'date':'2026-10-22'}],
      'products':[{'id':'A','name':'Alpha','unit':'vial'},{'id':'B','name':'Beta','unit':'bottle'}],
      'lines':[{'id':1,'invoice_id':1,'product_id':'A','name':'Alpha','quantity':2,'bonus':50},
               {'id':2,'invoice_id':1,'product_id':'B','name':'Beta','quantity':3,'bonus':100}]})
    out=execute(p(metric='sold_quantity',operation='rank',group=['product']),ds,TODAY,{'quantity_basis':'separate'})
    assert out['status']=='answer'
    assert all(r[1]=='billed' for r in out['result']['rows'])
    assert out['result']['unranked_components']['rows']==[['A','Alpha',50],['B','Beta',100]]


def test_never_sold_and_occasional_are_different_predicates():
    ds=Dataset({'products':[{'id':'A','name':'Alpha','stock':4},{'id':'B','name':'Beta','stock':8}],
                'lines':[{'id':1,'product_id':'A','date':'2026-10-21'}]})
    out=execute(p(metric='sold_quantity',operation='list',filters={'sales':'never'}),ds,TODAY)
    assert out['result']['rows'][0][0]=='B'
    out=execute(p(metric='sold_quantity',operation='list',time='current_month',filters={'sales':'occasional'}),ds,TODAY,{'occasional_active_days':2})
    assert out['result']['rows'][0][0]=='A'


def test_multi_request_never_hides_missing_cost():
    ds=Dataset({'headers':[{'id':1,'date':'2026-10-22','amount':30}],
                'lines':[{'id':1,'date':'2026-10-22','name':'Alpha','amount':30}]})
    plan=p(metric='multi_request',operation='list',filters={'outputs':[p(metric='cost_amount'),p(metric='sales_line_amount')]})
    assert execute(plan,ds,TODAY)['status']=='unsupported'
    ds.relations['lines'][0]['cost_amount']=12
    out=execute(plan,ds,TODAY)
    assert out['status']=='answer' and out['result']['rows']==[['cost_amount',12],['sales_line_amount',30]]


def test_extensions_do_not_bypass_unresolved_requirements():
    ds=Dataset({'customers':[{'id':'C','balance':10}]})
    out=execute(p(metric='customer_balance',time='now',needs=['time_boundary']),ds,TODAY,{'account_balance_basis':'signed_recorded'})
    assert out['status']=='clarify' and out['clarification']['slot']=='time_boundary'


def test_expiry_does_not_ignore_incompatible_window_or_ranking():
    ds=Dataset({'products':[{'id':'A','name':'Alpha'}],'batches':[{'id':1,'product_id':'A','quantity':1,'expiry':'2026-12-01'}]})
    for filters in [{'expiry':'expired','expiry_within_days':30},{'expiry':'earliest','ranking':'highest'}]:
        out=execute(p(metric='expiry_batches',operation='list',time='now',filters=filters),ds,TODAY)
        assert out['status']=='unsupported'


def test_same_name_stock_products_keep_separate_identity():
    ds=Dataset({'products':[{'id':'A','name':'Same','unit':'vial','stock':3},{'id':'B','name':'Same','unit':'vial','stock':7}]})
    out=execute(p(metric='stock_quantity',time='now',group=['product']),ds,TODAY)
    assert out['result']['rows']==[['Same [ID: A]','vial',3],['Same [ID: B]','vial',7]]


def test_earliest_expiry_preserves_explicit_top_count():
    from app.analytics.planner_request_constraints import expiry_constraints
    plan=p(metric='expiry_batches',operation='list',time='now',filters={'expiry':'earliest'})
    result,details,rules,error=expiry_constraints('top 10 medicines earliest expiry',plan)
    assert error is None and result['filters']['limit']==10 and 'explicit_request_limit' in rules


def test_supplier_rank_counts_product_ids_not_lines_or_names():
    ds=Dataset({'suppliers':[{'id':'S1','name':'Same'},{'id':'S2','name':'Same'}],
        'purchase_headers':[{'id':'P1','supplier_id':'S1','date':'2026-10-20'},{'id':'P2','supplier_id':'S2','date':'2026-10-20'}],
        'purchase_lines':[{'id':1,'invoice_id':'P1','product_id':'A'},{'id':2,'invoice_id':'P1','product_id':'A'},
                          {'id':3,'invoice_id':'P1','product_id':'B'},{'id':4,'invoice_id':'P2','product_id':'A'}]})
    out=execute(p(metric='supplier_products',operation='rank',group=['supplier'],filters={'distinct':'product'}),ds,TODAY)
    assert out['result']['rows']==[['S1','Same',2],['S2','Same',1]]
