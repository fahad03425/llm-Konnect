from copy import deepcopy
from datetime import date
import pytest
from sqlalchemy import create_engine, text
from app.analytics.capability_data import relation, load_relational
from app.analytics.capability_engine import execute
from app.analytics.relational_contract import bind_relationships


@pytest.mark.parametrize('tables,columns',[
    (('receipt','detail'),('receipt_key','paid_via','line_key','receipt_ref','net_value')),
    (('documents_79','entries_13'),('business_number','tender_label','entry_number','document_link','extended_total')),
])
def test_renamed_schema_inherits_context_and_calculates(tables,columns):
    h,l=tables; hk,payment,lk,fk,amount=columns
    engine=create_engine('sqlite://')
    with engine.begin() as c:
        c.execute(text(f'CREATE TABLE {h} ({hk} TEXT PRIMARY KEY, {payment} TEXT)'))
        c.execute(text(f'CREATE TABLE {l} ({lk} INTEGER PRIMARY KEY, {fk} TEXT, {amount} REAL)'))
        c.execute(text(f"INSERT INTO {h} VALUES ('001','Card'), ('002','Cash')"))
        c.execute(text(f"INSERT INTO {l} VALUES (1,'001',12), (2,'001',8), (3,'002',5)"))
    profile={'headers':relation(h,hk,{'payment_method':payment}),
             'lines':relation(l,lk,{'invoice_id':fk,'amount':amount},[(fk,'headers',hk)])}
    profile['lines']['inherit']={'payment_method':['headers','payment_method']}
    ds=load_relational(engine,set(tables),profile,'arbitrary',require_fk=False)
    for row in ds.relations['headers']:row['date']='2026-10-22'
    plan=dict(metric='sales_line_amount',operation='sum',time='current_month',group=[],filters={'payment_method':'Card'},scope='own',needs=[])
    assert execute(plan,ds,date(2026,10,23))['result']['value']==20
    assert ds.evidence['relationships'][0]['unmatched_keys']==0
    assert len(ds.relations['lines'])==3
    with engine.begin() as c:
        c.exec_driver_sql('PRAGMA query_only=OFF')
        c.execute(text(f"INSERT INTO {l} VALUES (4,'absent',100)"))
    with pytest.raises(ValueError,match='Unmatched'):load_relational(engine,set(tables),profile,'arbitrary',require_fk=False)


def setup_binding():
    profile={'suppliers':relation('arbitrary','technical',{'business_key':'external'}),
             'purchase_headers':relation('documents','key',{'supplier_id':'vendor'},[('vendor','suppliers','external')])}
    profile['purchase_headers']['inherit']={'vendor_key':['suppliers','business_key']}
    rows={'suppliers':[{'id':1,'business_key':'V01'}], 'purchase_headers':[{'id':9,'supplier_id':'V01'}]}
    return profile,rows


def test_business_key_join_does_not_assume_primary_key_equality():
    profile,rows=setup_binding();before=deepcopy(rows)
    bound,evidence=bind_relationships(rows,profile)
    assert bound['purchase_headers'][0]['vendor_key']=='V01'
    assert rows==before
    assert evidence[0]['target_field']=='business_key'
    assert bound['purchase_headers'][0]['supplier_id']==1
    assert bound['purchase_headers'][0]['source_reference_keys']['supplier_id']=='V01'


def test_inheritance_cannot_replace_record_identity():
    profile,rows=setup_binding()
    profile['purchase_headers']['inherit']={'id':['suppliers','business_key']}
    with pytest.raises(ValueError,match='identity or provenance'):bind_relationships(rows,profile)


@pytest.mark.parametrize('fault',['duplicate','conflict','scope'])
def test_ambiguous_or_conflicting_context_is_blocked(fault):
    profile,rows=setup_binding()
    if fault=='duplicate':rows['suppliers'].append({'id':2,'business_key':'V01'})
    if fault=='conflict':rows['purchase_headers'][0]['vendor_key']='different'
    if fault=='scope':del rows['suppliers']
    with pytest.raises(ValueError):bind_relationships(rows,profile)


def test_missing_approved_column_is_schema_drift_not_silent_capability_loss():
    engine=create_engine('sqlite://')
    with engine.begin() as c:c.execute(text('CREATE TABLE things (key INTEGER PRIMARY KEY)'))
    with pytest.raises(ValueError,match='Mapped columns missing'):
        load_relational(engine,{'things'},{'products':relation('things','key',{'name':'removed'})},'anything')


def test_coverage_distinguishes_missing_values_empty_relation_and_zero():
    from app.analytics.source_readiness import assess_source
    report=assess_source({'headers':[{'id':1,'date':'2026-10-22','amount':0},
                                     {'id':2,'date':'2026-10-22','amount':None}], 'customers':[]})
    assert report['coverage']['headers']['fields']['amount']=={'non_null':1,'missing':1}
    assert report['metrics']['invoice_amount']['status']=='missing_prerequisites'
    assert report['metrics']['customer_balance']['issues'][0]['reason']=='empty_relation_no_value_evidence'
    assert report['metrics']['supplier_balance']['issues'][0]['reason']=='relation_not_selected_or_mapped'


def test_approved_unique_business_key_requires_actual_uniqueness():
    engine=create_engine('sqlite://')
    with engine.begin() as c:
        c.exec_driver_sql('CREATE TABLE docs (technical INTEGER PRIMARY KEY, reference TEXT, amount REAL)')
        c.exec_driver_sql("INSERT INTO docs VALUES (1,'01',5),(2,'02',6)")
    spec=relation('docs','reference',{'amount':'amount'})
    spec['identity_kind']='approved_unique_business_key'
    assert len(load_relational(engine,{'docs'},{'headers':spec},'renamed').relations['headers'])==2
    with engine.begin() as c:
        c.exec_driver_sql('PRAGMA query_only=OFF')
        c.exec_driver_sql("INSERT INTO docs VALUES (3,'01',99)")
    with pytest.raises(ValueError,match='duplicate semantic key'):
        load_relational(engine,{'docs'},{'headers':spec},'renamed')
