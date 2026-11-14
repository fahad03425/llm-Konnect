"""Source and request invariants independent of the 100 development questions."""
from datetime import date
from types import SimpleNamespace
import pytest

from app.analytics import pos_source_contract as binding
from app.analytics.fine_tuned_chat import execute_plan
from app.analytics.planner_request_constraints import execution_constraints
from app.rag.customer_purchase import is_customer_purchase_question


def frames():
    return {'tbl_SalesHeader':[dict(BillNo='B1',InvoiceDateTime='2026-10-22 11:00',NetTotalAmount=12,IsCancelled=False)],
        'tbl_Products':[dict(Code='A',Name='Alpha',Unit='Tablet',PackSize=10)],
        'tbl_SalesDetails':[dict(SaleDetailID=1,BillNo='B1',ProductCode='A',ProductName='Alpha',
            Quantity=2,BonusUnits=1,Amount=12,IsLooseUnit=True)]}


def plan(**kw):
    return dict(dict(metric='sales_line_amount',operation='sum',time='today',group=[],filters={},scope='own',needs=[]),**kw)


def test_native_quantity_and_bonus_are_not_pack_or_sub_items():
    data=binding.bind_frames(frames(),'sold_quantity','Source')
    out=execute_plan(plan(metric='sold_quantity'),data,date(2026,10,22))
    assert out['result']['columns']==['unit','sub_unit','value','sub_quantity','recorded_bonus_units']
    assert out['result']['rows']==[['loose; Tablet; recorded pack size 10','',2.,0.,1.]]


@pytest.mark.parametrize('field',['Unit','PackSize'])
def test_unit_metadata_cannot_be_invented(field):
    data=frames();data['tbl_Products'][0][field]=None
    with pytest.raises(ValueError):binding.bind_frames(data,'sold_quantity','Source')


def test_expiry_dates_are_never_invented():
    data={'tbl_Products':[dict(Code='A',Name='Alpha')],
          'tbl_Batches':[dict(BatchID=1,ProductCode='A',StockUnits=5,ExpiryDate=None,BatchNumber=None)]}
    tables=binding.bind_frames(data,'expiry_batches','Source')
    out=execute_plan(plan(metric='expiry_batches',operation='list',time='now',
        filters={'expiry':'near','expiry_within_days':30}),tables,date(2026,10,22))
    assert out['status']=='blocked'
    assert tables['inventory.tbl_10'][0]['EXPIRY_DATE'] is None


def test_distinct_loose_flags_remain_distinct():
    data=frames();row=dict(data['tbl_SalesDetails'][0],SaleDetailID=2,IsLooseUnit=False)
    data['tbl_SalesDetails'].append(row)
    out=execute_plan(plan(metric='sold_quantity'),binding.bind_frames(data,'sold_quantity','Source'),date(2026,10,22))
    assert len(out['result']['rows'])==2


def test_month_to_date_conflict_blocks_today_plan():
    p=plan(time='today')
    _,details,_,error=execution_constraints('Pehli tareekh se aaj tak billing batao.',p)
    assert error=='explicit_time_conflict' and details['requested_period']=='current_month'
    assert p['time']=='today'


@pytest.mark.parametrize('days',[7,23,60,125])
def test_arbitrary_explicit_expiry_windows_lower_to_snapshot(days):
    p=plan(metric='expiry_batches',operation='list',time=f'next_days:{days}',filters={'positive_stock':True},needs=['definition'])
    lowered,_,rules,error=execution_constraints(f'Agley {days} din mein expire hone wali medicines.',p)
    assert error is None and lowered['time']=='now'
    assert lowered['filters']['expiry_within_days']==days and lowered['filters']['expiry']=='near'
    assert lowered['needs']==[] and 'explicit_future_expiry_predicate' in rules


def test_unknown_predicates_are_not_dropped_to_make_expiry_execute():
    p=plan(metric='expiry_batches',operation='list',time='now',filters={'positive_stock':True,'unverified':'x'},needs=[])
    lowered,_,_,error=execution_constraints('Next 23 days expiring medicines',p)
    assert error and lowered['filters']['unverified']=='x'


def test_customer_aggregate_never_routes_to_named_customer_top_k():
    for q in ['Aaj kitne customers ne purchase ki?','How many customers purchased today?']:
        assert not is_customer_purchase_question(q)
    assert is_customer_purchase_question('Zehra ne kya khareeda?')


def test_missing_or_duplicate_business_keys_block_binding():
    data=frames();data['tbl_SalesHeader'].append(data['tbl_SalesHeader'][0])
    with pytest.raises(ValueError):binding.bind_frames(data,'invoice_amount','Source')


def test_multi_slot_followup_preserves_previous_resolution():
    from app.analytics import fine_tuned_chat as f
    req=SimpleNamespace(session_id='multi-slot',file_ids=['source'],source_files=[],domain='pharmacy')
    p=plan(time='unspecified',needs=['time','definition'])
    prediction=dict(raw_plan=p,repaired_plan=p,execution_context={'reporting_period':'current_month'})
    _,scope=f.followup_request('billing',req)
    f.remember_expiry_window('billing',req,scope,dict(status='clarify',reasons=['sales_definition']),prediction)
    _,_,retained=f.followup_request('1',req,with_prediction=True)
    assert retained['execution_context']=={'reporting_period':'current_month','sales_basis':'invoice_total'}


@pytest.mark.parametrize('with_fk',[True,False])
def test_source_contract_requires_declared_keys_and_selected_tables(with_fk):
    from sqlalchemy import create_engine
    engine=create_engine('sqlite://')
    with engine.begin() as conn:
        conn.exec_driver_sql('CREATE TABLE tbl_SalesHeader (BillNo TEXT PRIMARY KEY, InvoiceDateTime TEXT, NetTotalAmount NUMERIC, IsCancelled BOOLEAN)')
        conn.exec_driver_sql('CREATE TABLE tbl_Products (Code TEXT PRIMARY KEY, Name TEXT, Unit TEXT, PackSize INT, CurrentStockUnits NUMERIC, MinStockLevel NUMERIC)')
        fk=',FOREIGN KEY (BillNo) REFERENCES tbl_SalesHeader(BillNo)' if with_fk else ''
        conn.exec_driver_sql('CREATE TABLE tbl_SalesDetails (SaleDetailID INTEGER PRIMARY KEY, BillNo TEXT, ProductCode TEXT, ProductName TEXT, Quantity NUMERIC, BonusUnits NUMERIC, Amount NUMERIC, IsLooseUnit BOOLEAN'+fk+')')
        conn.exec_driver_sql("INSERT INTO tbl_SalesHeader VALUES ('B1','2026-10-22',12,0)")
        conn.exec_driver_sql("INSERT INTO tbl_Products VALUES ('A','Alpha','Tablet',10,30,5)")
        conn.exec_driver_sql("INSERT INTO tbl_SalesDetails VALUES (1,'B1','A','Alpha',2,0,12,1)")
    connector=SimpleNamespace(_get_engine=lambda:engine)
    records=[SimpleNamespace(table_name=name) for name in ['tbl_SalesHeader','tbl_SalesDetails','tbl_Products']]
    if not with_fk:
        with pytest.raises(ValueError,match='foreign key'):binding.load(connector,records,plan(metric='sold_quantity'),'UnseenDatabaseName')
    else:
        tables,manifest=binding.load(connector,records,plan(metric='sold_quantity'),'UnseenDatabaseName')
        assert tables['sales.tbl_22'][0]['TRANSACTION_ID']=='B1'
        assert manifest['snapshot_sha256'] and manifest['database']=='UnseenDatabaseName'
        with pytest.raises(ValueError,match='outside selected scope'):
            binding.load(connector,records[:1],plan(metric='sold_quantity'),'UnseenDatabaseName')
