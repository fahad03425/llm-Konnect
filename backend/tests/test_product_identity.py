from copy import deepcopy
from datetime import date
import pytest
from sqlalchemy import create_engine
from app.analytics.capability_data import Dataset,relation,load_relational,validate_dataset
from app.analytics.product_identity import apply_approved_rules,audit_product_references
from app.analytics.capability_engine import execute

def rule(**changes):
    return dict(dict(source_role='lines',source_fields=['barcode'],target_fields=['barcode'],method='identifier'),**changes)

def dataset():
    return Dataset(dict(products=[dict(id=10,barcode='00123',name='Alpha 5mg',unit='Tablet',pack_size=10),dict(id=20,barcode='00456',name='Beta',unit='Pack',pack_size=20)],
                        headers=[dict(id='I1',date='2026-10-23')],
                        lines=[dict(id=1,invoice_id='I1',barcode='00123',amount=12),dict(id=2,invoice_id='I1',barcode='00456',amount=8)]))

def test_exact_resolution_preserves_input_and_leading_zeroes():
    source=dataset();before=deepcopy(source)
    result=apply_approved_rules(source,[rule()])
    assert [r['product_id'] for r in result.relations['lines']]==[10,20]
    assert source==before
    assert result.relations['lines'][0]['barcode']=='00123'
    assert result.evidence['product_identity']['roles']['lines']['complete_catalog_reference_coverage']

@pytest.mark.parametrize('bad',['123',123,None,'',True])
def test_identifiers_are_not_guessed_or_numerically_coerced(bad):
    source=dataset();source.relations['lines'][0]['barcode']=bad
    assert 'product_id' not in apply_approved_rules(source,[rule()]).relations['lines'][0]

def test_ambiguous_barcode_is_not_first_match():
    source=dataset();source.relations['products'][1]['barcode']='00123'
    result=apply_approved_rules(source,[rule()])
    assert 'product_id' not in result.relations['lines'][0]
    assert result.evidence['product_identity_resolution']['roles']['lines']['counts']['ambiguous']==1

def test_independent_identifiers_must_agree():
    source=dataset()
    for p in source.relations['products']:p['product_code']=str(p['id'])
    source.relations['lines'][0]['product_code']='20'
    result=apply_approved_rules(source,[rule(),rule(source_fields=['product_code'],target_fields=['product_code'])])
    assert 'product_id' not in result.relations['lines'][0]
    assert result.evidence['product_identity_resolution']['roles']['lines']['counts']['conflicting_identifiers']==1

def test_known_reference_cannot_be_overwritten():
    source=dataset();source.relations['lines'][0]['product_id']=20
    before=deepcopy(source)
    with pytest.raises(ValueError,match='conflicts'):apply_approved_rules(source,[rule()])
    assert source==before

def test_unknown_external_reference_is_translated_only_by_explicit_identifier_rule():
    source=dataset();source.relations['lines'][0]['product_id']='00123'
    result=apply_approved_rules(source,[rule(source_fields=['product_id'])])
    assert result.relations['lines'][0]['product_id']==10
    assert result.relations['lines'][0]['source_reference_keys']['product_id']=='00123'

@pytest.mark.parametrize('field,value',[('unit','Box'),('pack_size',200)])
def test_label_matching_rejects_packaging_conflicts(field,value):
    source=dataset();source.relations['lines'][0].update(name='Alpha 5mg',unit='Tablet',pack_size=10)
    source.relations['lines'][0][field]=value
    policy=rule(source_fields=['name'],target_fields=['name'],method='label',constraints=[['unit','unit'],['pack_size','pack_size']])
    result=apply_approved_rules(source,[policy])
    assert 'product_id' not in result.relations['lines'][0]
    assert result.relations['lines'][0][field]==value

def test_labels_require_explicit_compatibility_and_do_not_match_strength_variants():
    source=dataset()
    with pytest.raises(ValueError,match='compatibility'):apply_approved_rules(source,[rule(source_fields=['name'],target_fields=['name'],method='label')])
    source.relations['lines'][0].update(name='Alpha 50mg',unit='Tablet',pack_size=10)
    result=apply_approved_rules(source,[rule(source_fields=['name'],target_fields=['name'],method='label',constraints=[['unit','unit'],['pack_size','pack_size']])])
    assert 'product_id' not in result.relations['lines'][0]

def test_partial_identity_coverage_does_not_drop_sales_or_clear_product_totals():
    source=dataset();source.relations['lines'].append(dict(id=3,invoice_id='I1',barcode='unknown',amount=100))
    result=apply_approved_rules(source,[rule()])
    base=dict(metric='sales_line_amount',operation='sum',time='current_month',group=[],filters={},scope='own',needs=[])
    assert execute(base,result,date(2026,10,24))['result']['value']==120
    specific=dict(base,filters={'product':'Alpha 5mg'})
    assert execute(specific,result,date(2026,10,24))['status']=='unsupported'
    assert len(result.relations['lines'])==3

@pytest.mark.parametrize('names',[
    ('catalog','events','pk','gtin','product_label','row_key','scan_code'),
    ('medicine_master_7','sold_items_2','entity_ref','external_code','caption','entry_ref','observed_code')])
def test_same_rules_work_on_unseen_physical_layouts(names):
    product,line,pid,barcode,label,lid,scan=names
    engine=create_engine('sqlite://')
    with engine.begin() as c:
        c.exec_driver_sql(f'CREATE TABLE {product} ({pid} INTEGER PRIMARY KEY,{barcode} TEXT,{label} TEXT)')
        c.exec_driver_sql(f'CREATE TABLE {line} ({lid} INTEGER PRIMARY KEY,{scan} TEXT)')
        c.exec_driver_sql(f"INSERT INTO {product} VALUES (7,'0007','Alpha'),(9,'0009','Beta')")
        c.exec_driver_sql(f"INSERT INTO {line} VALUES (1,'0009'),(2,'0007')")
    profile={'products':relation(product,pid,dict(barcode=barcode,name=label)), 'lines':relation(line,lid,dict(barcode=scan))}
    source=load_relational(engine,[product,line],profile,'unseen',require_fk=False)
    assert [r['product_id'] for r in apply_approved_rules(source,[rule()]).relations['lines']]==[9,7]
    engine.dispose()

def test_auditing_never_creates_links_from_names():
    source=dataset();source.relations['lines'][0]['name']='Alpha 5mg'
    before=deepcopy(source.relations)
    report=audit_product_references(source)
    assert report['roles']['lines']['counts']['missing_reference']==2
    validate_dataset(source)
    assert source.relations==before
