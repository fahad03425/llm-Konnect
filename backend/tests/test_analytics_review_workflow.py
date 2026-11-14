from copy import deepcopy
from datetime import date
import json
from types import SimpleNamespace
import pytest
from sqlalchemy import create_engine
from fastapi.testclient import TestClient
from app.schema.relational_review import review,approve,profile_path,schema_signature
from app.analytics.capability_data import relation,load_dataset


@pytest.fixture
def fixture(tmp_path,monkeypatch):
    monkeypatch.setattr('app.schema.profile._get_store_dir',lambda:tmp_path/'profiles')
    path=tmp_path/'source.db'
    engine=create_engine('sqlite:///'+str(path))
    with engine.begin() as c:
        c.exec_driver_sql('CREATE TABLE documents (rowkey INTEGER PRIMARY KEY, reference TEXT, recorded TEXT, total REAL, tender TEXT)')
        c.exec_driver_sql('CREATE TABLE entries (entrykey INTEGER PRIMARY KEY, document TEXT, value REAL)')
        c.exec_driver_sql("INSERT INTO documents VALUES (1,'0001','2026-10-22',30,'Card'),(2,'0002','2026-10-22',5,'Cash')")
        c.exec_driver_sql("INSERT INTO entries VALUES (1,'0001',10),(2,'0001',20),(3,'0002',5)")
    profile={'headers':dict(relation('documents','reference',{'date':'recorded','amount':'total','payment_method':'tender'}),identity_kind='approved_unique_business_key'),
             'lines':relation('entries','entrykey',{'invoice_id':'document','amount':'value'},[('document','headers','reference')])}
    profile['lines']['inherit']={'payment_method':['headers','payment_method']}
    yield engine,path,profile,{'headers':'sales_invoice','lines':'sales_line'}
    engine.dispose()


def test_preview_is_read_only_and_stale_approval_preserves_previous_profile(fixture):
    engine,path,profile,grains=fixture;tables=['documents','entries']
    before=path.read_bytes();checked=review(engine,'OtherPOS',tables,profile,grains)
    assert before==path.read_bytes()
    assert not profile_path(checked['signature']).exists()
    assert checked['readiness']['metrics']['invoice_amount']['status']=='prerequisites_present'
    assert checked['relationships'][0]['unmatched_keys']==0
    approve(engine,'OtherPOS',tables,profile,grains,{},checked['preview_token'])
    saved=profile_path(checked['signature']).read_bytes()
    with engine.begin() as c:
        c.exec_driver_sql('PRAGMA query_only=OFF')
        c.exec_driver_sql('UPDATE entries SET value=11 WHERE entrykey=1')
    with pytest.raises(ValueError,match='changed'):approve(engine,'OtherPOS',tables,profile,grains,{},checked['preview_token'])
    assert profile_path(checked['signature']).read_bytes()==saved


@pytest.mark.parametrize('fault',['grain','scope','orphan','duplicate','missing_column','policy'])
def test_failed_reviews_do_not_create_approval(fixture,fault):
    engine,path,profile,grains=fixture;tables=['documents','entries'];policies={}
    signature=schema_signature(engine,'OtherPOS',tables)
    if fault=='grain':grains['headers']='sales_line'
    if fault=='scope':tables=['entries']
    if fault=='missing_column':profile['lines']['fields']['amount']='absent'
    if fault=='policy':policies={'stock_price_basis':'assumed'}
    if fault in {'orphan','duplicate'}:
        with engine.begin() as c:
            c.exec_driver_sql("INSERT INTO entries VALUES (4,'missing',50)" if fault=='orphan' else "INSERT INTO documents VALUES (3,'0001','2026-10-22',9,'Card')")
    with pytest.raises(ValueError):review(engine,'OtherPOS',tables,profile,grains,policies)
    assert not profile_path(signature).exists()


def test_approved_profile_reloads_in_real_calculator_path(fixture):
    engine,path,profile,grains=fixture;tables=['documents','entries']
    checked=review(engine,'OtherPOS',tables,profile,grains)
    approve(engine,'OtherPOS',tables,profile,grains,{},checked['preview_token'])
    registry=SimpleNamespace(get_db_connection=lambda name:SimpleNamespace(connection_string=str(path),db_type='sqlite'))
    source=('connected_db',('OtherPOS',[SimpleNamespace(table_name=t) for t in tables],registry))
    loaded=load_dataset(source)
    assert loaded.evidence['analytics_review']['grains']==grains
    from app.analytics.capability_service import try_execute
    plan=dict(metric='sales_line_amount',operation='sum',time='current_month',group=[],filters={},scope='own',needs=[])
    # This formerly bypassed role profiles and reached only legacy physical layouts.
    assert try_execute(plan,source,date(2026,10,23))['result']['value']==35
    plan['filters']={'payment_method':'Card'}
    assert try_execute(plan,source,date(2026,10,23))['result']['value']==30
    legacy_expiry=dict(plan,metric='expiry_batches',operation='list',time='now',filters={'expiry':'near'})
    # Expiry lists now use the semantic compiler; missing horizon and missing
    # inventory roles remain explicit rather than falling through to SQL names.
    assert try_execute(legacy_expiry,source,date(2026,10,23))['clarification']['slot']=='expiry_horizon_days'
    assert try_execute(dict(legacy_expiry,filters={'expiry':'near','expiry_within_days':30}),source,date(2026,10,23))['status']=='unsupported'
    assert try_execute(dict(plan,metric='stock_quantity',operation='count',time='now',filters={}),source,date(2026,10,23)) is None


def test_api_preview_then_explicit_approval_and_reload(fixture,monkeypatch):
    engine,path,profile,grains=fixture
    from app.main import app
    from app.api import routes
    monkeypatch.setattr(routes,'_review_engine',lambda name, domain:create_engine('sqlite:///'+str(path)))
    client=TestClient(app);body=dict(database_name='OtherPOS',tables=['documents','entries'],relations=profile,grains=grains)
    schema=client.post('/api/sources/analytics-review/schema',json=body)
    assert schema.status_code==200 and schema.json()['saved_profile'] is None
    preview=client.post('/api/sources/analytics-review/preview',json=body)
    assert preview.status_code==200,preview.text
    token=preview.json()['preview_token']
    assert client.post('/api/sources/analytics-review/confirm',json=dict(body,preview_token=token)).status_code==400
    confirmed=client.post('/api/sources/analytics-review/confirm',json=dict(body,preview_token=token,meanings_confirmed=True))
    assert confirmed.status_code==200,confirmed.text
    reloaded=client.post('/api/sources/analytics-review/schema',json=body).json()
    assert reloaded['saved_profile']['grains']==grains
    assert reloaded['saved_profile']['relations']['lines']['inherit']=={'payment_method':['headers','payment_method']}


def test_flat_file_grain_check_does_not_stop_independent_ingestion(tmp_path):
    import pandas as pd
    from app.schema.file_analytics_review import review_frame
    from app.schema.source_contract import validate_options
    frame=pd.DataFrame({'Doc':['1','1'],'Value':[2,3]});path=tmp_path/'file.csv';frame.to_csv(path,index=False)
    frame.attrs['source_options']={'record_kind':'sales','record_grain':'sales_invoice'}
    result=review_frame(frame,{'Doc':'invoice_id','Value':'amount'},str(path))
    assert result['status']=='analytics_mapping_incomplete' and 'Invoice grain' in result['issues'][0]
    with pytest.raises(ValueError,match='conflicts'):validate_options({'record_kind':'inventory','record_grain':'sales_line'})


def test_changing_review_configuration_invalidates_token(fixture):
    engine,path,profile,grains=fixture;tables=['documents','entries']
    checked=review(engine,'OtherPOS',tables,profile,grains)
    changed=deepcopy(profile);changed['lines']['inherit']={}
    with pytest.raises(ValueError,match='changed'):approve(engine,'OtherPOS',tables,changed,grains,{},checked['preview_token'])


def test_snapshot_replay_restores_money_without_converting_identifiers():
    from decimal import Decimal
    from reports.general_source_contract_v3.replay_cached import restore_snapshot_numbers
    source={'relations':{'lines':[{'id':'0001','invoice_id':'0002','unit_price':'629.00','name':'00123'}]}}
    restored=restore_snapshot_numbers(source)['relations']['lines'][0]
    assert restored['unit_price']==Decimal('629.00')
    assert restored['id']=='0001' and restored['invoice_id']=='0002' and restored['name']=='00123'
    assert source['relations']['lines'][0]['unit_price']=='629.00'


def test_alternate_supplier_key_is_translated_for_actual_execution(fixture):
    engine,path,_,_=fixture
    with engine.begin() as c:
        c.exec_driver_sql('CREATE TABLE vendors (technical INTEGER PRIMARY KEY, external TEXT, title TEXT)')
        c.exec_driver_sql('CREATE TABLE orders (id INTEGER PRIMARY KEY, vendor TEXT, amount REAL, occurred TEXT)')
        c.exec_driver_sql("INSERT INTO vendors VALUES (7,'V001','Supplier Alpha')")
        c.exec_driver_sql("INSERT INTO orders VALUES (1,'V001',60,'2026-10-22')")
    profile={'suppliers':relation('vendors','technical',{'business_key':'external','name':'title'}),
             'purchase_headers':relation('orders','id',{'supplier_id':'vendor','amount':'amount','date':'occurred'},[('vendor','suppliers','external')])}
    grains={'suppliers':'supplier_balance_snapshot','purchase_headers':'purchase_invoice'}
    checked=review(engine,'OtherPOS',['vendors','orders'],profile,grains)
    from app.analytics.capability_data import load_relational
    from app.analytics.capability_engine import execute
    ds=load_relational(engine,['vendors','orders'],profile,'OtherPOS',require_fk=False)
    plan=dict(metric='purchase_amount',operation='sum',time='current_month',group=['supplier'],filters={},scope='own',needs=[])
    assert execute(plan,ds,date(2026,10,23))['result']['rows']==[['Supplier Alpha',60.]]
    assert checked['relationships'][0]['canonical_identity_translation'] is True


def test_invoice_totals_cannot_be_inherited_as_line_amounts(fixture):
    engine,path,profile,grains=fixture
    profile['lines']['inherit']['amount']=['headers','amount']
    with pytest.raises(ValueError,match='measures cannot cross record grains'):
        review(engine,'OtherPOS',['documents','entries'],profile,grains)


def test_same_name_and_schema_at_different_paths_do_not_share_approval(fixture,tmp_path):
    import shutil
    engine,path,profile,grains=fixture
    other=tmp_path/'different-source.db';shutil.copyfile(path,other)
    second=create_engine('sqlite:///'+str(other))
    try:
        assert schema_signature(engine,'SameName',['documents','entries'])!=schema_signature(second,'SameName',['documents','entries'])
    finally:second.dispose()


def test_registered_sqlite_alias_uses_reviewed_profile_without_defaulting_units(fixture):
    engine,path,profile,grains=fixture;tables=['documents','entries']
    checked=review(engine,'sales',tables,profile,grains)
    approve(engine,'sales',tables,profile,grains,{},checked['preview_token'])
    source=('asaan_sqlite',({'sales':str(path)},{'sales':tables}))
    loaded=load_dataset(source)
    assert 'stock_price_basis' not in loaded.policies
    from app.analytics.capability_service import try_execute
    plan=dict(metric='invoice_amount',operation='sum',time='current_month',group=[],filters={},scope='own',needs=[])
    assert try_execute(plan,source,date(2026,10,23))['result']['value']==35
    whole_source=('asaan_sqlite',({'sales':str(path)},{'sales':None}))
    assert try_execute(plan,whole_source,date(2026,10,23))['result']['value']==35


def test_overlapping_database_roles_require_explicit_federation(fixture):
    engine,path,profile,grains=fixture;tables=['documents','entries']
    for name in ['sales','inventory']:
        checked=review(engine,name,tables,profile,grains)
        approve(engine,name,tables,profile,grains,{},checked['preview_token'])
    with pytest.raises(ValueError,match='federation'):
        load_dataset(('asaan_sqlite',({'sales':str(path),'inventory':str(path)},{'sales':tables,'inventory':tables})))


@pytest.mark.parametrize('grain',['product','batch'])
def test_inventory_coverage_supports_both_grains_without_assuming_price_units(grain):
    from app.analytics.source_readiness import assess_source
    relations={'products':[{'id':'P01','name':'Alpha','unit':'Tablet'}]}
    if grain=='product':relations['products'][0]['stock']=5
    else:relations['batches']=[{'id':'B01','product_id':'P01','quantity':5,'expiry':'2026-11-01','purchase_price':2}]
    metrics=assess_source(relations)['metrics']
    assert metrics['stock_quantity']['status']=='prerequisites_present'
    assert metrics['stock_value']['status']=='missing_prerequisites'
    if grain=='batch':
        assert metrics['expiry_batches']['status']=='prerequisites_present'
        assert assess_source(relations,{'stock_price_basis':'same_native_unit'})['metrics']['stock_value']['status']=='prerequisites_present'
