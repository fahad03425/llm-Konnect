from datetime import date
import copy
import pytest
from app.analytics.capability_data import Dataset
from app.analytics.capability_engine import execute

TODAY=date(2026,10,22)


def plan(**kw):
    return dict(dict(metric='invoice_amount',operation='sum',time='current_month',group=[],filters={},scope='own',needs=[]),**kw)


@pytest.fixture
def ds():
    return Dataset(dict(
        headers=[dict(id='B1',date='2026-10-21',amount=30,discount=3,tax=2,customer_id=7,payment_method='Cash'),
                 dict(id='B2',date='2026-10-22',amount=50,discount=5,tax=4,customer_id=8,payment_method='Card')],
        lines=[dict(id=1,invoice_id='B1',product_id='A',name='Alpha 10mg',amount=20,quantity=2,cost_amount=8),
               dict(id=2,invoice_id='B1',product_id='B',name='Beta',amount=10,quantity=1,cost_amount=4),
               dict(id=3,invoice_id='B2',product_id='A',name='Alpha 10mg',amount=50,quantity=5,cost_amount=20)],
        products=[dict(id='A',name='Alpha 10mg',unit='Tablet',stock=12,reorder_level=15,category='One',company='Maker'),
                  dict(id='B',name='Beta',unit='Capsule',stock=9,reorder_level=5,category='Two',company='Maker'),
                  dict(id='C',name='Alpha 20mg',unit='Tablet',stock=0,reorder_level=5)],
        batches=[dict(id='X',product_id='A',quantity=12,expiry='2026-10-25',purchase_price=2,sale_price=4),
                 dict(id='Y',product_id='B',quantity=9,expiry='2026-10-20',purchase_price=3,sale_price=6)],
        suppliers=[dict(id=5,name='Supply A')],
        purchase_headers=[dict(id='P1',date='2026-10-21',amount=200,supplier_id=5)],
        purchase_lines=[dict(id=1,invoice_id='P1',product_id='A',unit_price=2)]),
        policies={'stock_price_basis':'same_native_unit'},evidence={'adapter':'test approved roles'})


def test_date_ranking_resolves_redundant_definition(ds):
    p=plan(operation='rank',group=['day'],filters={'ranking':'highest'},needs=['definition']);old=copy.deepcopy(p)
    out=execute(p,ds,TODAY)
    assert out['status']=='answer' and out['result']['rows']==[['2026-10-22',50.],['2026-10-21',30.]]
    assert p==old


def test_company_and_supplier_groups_are_role_based(ds):
    out=execute(plan(metric='sales_line_amount',group=['company']),ds,TODAY)
    assert out['result']['rows']==[['Maker',80.]]
    out=execute(plan(metric='purchase_amount',group=['supplier']),ds,TODAY)
    assert out['result']['rows']==[['Supply A',200.]]


def test_unknown_filter_is_not_discarded(ds):
    out=execute(plan(filters={'unverified':'x'}),ds,TODAY)
    assert out['status']=='unsupported'


def test_average_groups_are_averages_not_sums(ds):
    out=execute(plan(metric='sales_line_amount',operation='average',group=['day']),ds,TODAY)
    assert out['result']['rows']==[['2026-10-21',15.],['2026-10-22',50.]]


def test_customer_identity_count_and_missing_identity(ds):
    p=plan(metric='customer_count',operation='count',filters={'distinct':'customer'})
    assert execute(p,ds,TODAY)['result']['value']==2
    del ds.relations['headers'][0]['customer_id']
    assert execute(p,ds,TODAY)['status']=='unsupported'


def test_no_customer_records_for_period_is_not_a_missing_identity_claim(ds):
    p=plan(metric='customer_count',operation='count',time='today',filters={'distinct':'customer'})
    result=execute(p,ds,date(2026,11,1))
    assert result['status']=='answer' and result['result']['value'] is None
    assert result['provenance']['match_status']=='no_matching_records'


def test_payment_method_uses_explicit_roles_not_customer_type(ds):
    assert execute(plan(filters={'payment_method':'cash'}),ds,TODAY)['result']['value']==30.
    for row in ds.relations['headers']:row.pop('payment_method')
    assert execute(plan(filters={'payment_method':'cash'}),ds,TODAY)['status']=='unsupported'


def test_multiple_products_offer_actual_choices_and_validate_identity(ds):
    p=plan(metric='sales_line_amount',filters={'product':'Alpha'},needs=['entity'])
    first=execute(p,ds,TODAY)
    assert first['status']=='clarify' and len(first['clarification']['options'])==2
    context={'product_selection':first['clarification']['options'][0]['value']}
    assert execute(p,ds,TODAY,context)['result']['value']==70.
    ds.relations['products'][0]['name']='Changed'
    assert execute(p,ds,TODAY,context)['status']=='replan_required'


def test_native_stock_units_remain_separate(ds):
    out=execute(plan(metric='stock_quantity',time='now'),ds,TODAY)
    assert out['result']['rows']==[['Capsule',9.],['Tablet',12.]]


def test_quantity_ranking_never_compares_incompatible_units(ds):
    p=plan(metric='sold_quantity',operation='rank',group=['product'],filters={'ranking':'highest'})
    assert execute(p,ds,TODAY)['status']=='clarify'
    out=execute(p,ds,TODAY,{'quantity_basis':'separate'})
    assert out['provenance']['ranking_policy']=='within native units only'
    assert len(out['result']['rows'])==2


def test_valuation_requires_basis_and_price_unit_approval(ds):
    p=plan(metric='stock_value',time='now',filters={'expiry':'expired'})
    assert execute(p,ds,TODAY)['clarification']['slot']=='valuation_basis'
    assert execute(p,ds,TODAY,{'valuation_basis':'purchase_price'})['result']['value']==27.
    ds.policies={}
    assert execute(p,ds,TODAY,{'valuation_basis':'purchase_price'})['clarification']['slot']=='stock_price_basis'


def test_gross_profit_and_weighted_margin_not_average_of_percentages(ds):
    p=plan(metric='profit',filters={'profit_type':'gross'},group=['product'])
    out=execute(p,ds,TODAY)
    assert out['result']['rows']==[['Alpha 10mg',42.],['Beta',6.]]
    p['metric']='margin'
    assert execute(p,ds,TODAY)['result']['rows']==[['Alpha 10mg',60.],['Beta',60.]]
    for row in ds.relations['lines']:row.pop('cost_amount')
    assert execute(p,ds,TODAY)['status']=='unsupported'


def test_pairs_count_distinct_products_once_per_invoice(ds):
    ds.relations['lines'].append(dict(ds.relations['lines'][0],id=4))
    p=plan(metric='product_pairs',operation='list',filters={'relation':'co_purchased'})
    assert execute(p,ds,TODAY)['result']['rows']==[['Alpha 10mg','Beta',1]]


def test_observed_movement_requires_explicit_method(ds):
    p=plan(metric='stock_movement',operation='list',filters={'movement':'fast'})
    assert execute(p,ds,TODAY)['clarification']['slot']=='movement_basis'
    assert execute(p,ds,TODAY,{'movement_basis':'active_days'})['result']['rows'][0]==['A','Alpha 10mg',2]


def test_zero_revenue_never_divides_by_zero(ds):
    for row in ds.relations['lines']:row['amount']=0
    p=plan(metric='margin',filters={'profit_type':'gross'},group=['product'])
    assert execute(p,ds,TODAY)['status']=='clarify'


def test_unit_filter_is_enforced(ds):
    out=execute(plan(metric='sold_quantity',filters={'unit':'Tablet'}),ds,TODAY)
    assert out['status']=='answer' and out['result']['rows']==[['Tablet',7.]]


def test_subunits_never_disappear_from_quantity(ds):
    ds.relations['lines'][0]['sub_quantity']=2
    out=execute(plan(metric='sold_quantity'),ds,TODAY)
    assert out['status']=='answer'
    assert out['result']['columns']==['component','unit','value']
    assert ['sub_items','recorded sub_items for product A (unit unverified)',2.] in out['result']['rows']


def test_slow_movement_includes_zero_sale_catalog_products(ds):
    out=execute(plan(metric='stock_movement',operation='list',filters={'movement':'slow'}),ds,TODAY,{'movement_basis':'active_days'})
    assert out['result']['rows'][0]==['C','Alpha 20mg',0]


def test_historical_valuation_never_uses_current_prices(ds):
    out=execute(plan(metric='stock_value'),ds,TODAY,{'valuation_basis':'purchase_price'})
    assert out['status']=='unsupported'


def test_renamed_sql_schema_uses_explicit_roles(tmp_path):
    from sqlalchemy import create_engine,text
    from app.analytics.capability_data import load_relational,relation
    engine=create_engine('sqlite:///'+str(tmp_path/'other.db'))
    with engine.begin() as conn:
        conn.execute(text('CREATE TABLE receipts (receipt_key INTEGER PRIMARY KEY, occurred TEXT, value NUMERIC)'))
        conn.execute(text("INSERT INTO receipts VALUES (1,'2026-10-22',12.5),(2,'2026-10-21',30)"))
    profile={'headers':relation('receipts','receipt_key',{'date':'occurred','amount':'value'})}
    loaded=load_relational(engine,{'receipts'},profile,'renamed')
    out=execute(plan(operation='rank',group=['day']),loaded,TODAY)
    assert out['result']['rows']==[['2026-10-21',30.],['2026-10-22',12.5]]
    empty=load_relational(engine,set(),profile,'renamed')
    assert empty.relations=={}
    profile['headers']['key']='value'
    with pytest.raises(ValueError,match='primary key|Semantic identity'):load_relational(engine,{'receipts'},profile,'renamed')
    engine.dispose()


def test_stock_entity_valuation_keeps_verified_identity(ds):
    out=execute(plan(metric='stock_value',time='now',filters={'product':'Alpha 10mg'}),ds,TODAY,{'valuation_basis':'purchase_price'})
    assert out['status']=='answer' and out['result']['value']==24.


def test_missing_discount_source_is_not_empty_success(ds):
    out=execute(plan(metric='product_recommendation',operation='check',time='now',filters={'recommendation':'discount'}),Dataset({}),TODAY,{'decision_method':'positive_near_expiry','expiry_horizon_days':30})
    assert out['status']=='unsupported'


def test_missing_product_link_is_not_zero_profit(ds):
    del ds.relations['lines'][0]['product_id']
    out=execute(plan(metric='profit',filters={'product':'Alpha 10mg','profit_type':'gross'}),ds,TODAY)
    assert out['status']=='unsupported'


def test_unknown_time_gets_specific_clarification(ds):
    out=execute(plan(time='before_eid'),ds,TODAY)
    assert out['status']=='clarify' and out['clarification']['slot']=='reporting_period'


def test_capability_invalid_choice_retains_original_context():
    import time
    from types import SimpleNamespace
    from app.analytics import fine_tuned_chat as f
    req=SimpleNamespace(session_id='capability-invalid-choice',file_ids=['one'],source_files=[],domain='pharmacy')
    binding=(('one',),(),'pharmacy')
    prediction={'raw_plan':plan(),'repaired_plan':plan(),'execution_context':{'reporting_period':'all'}}
    f.PENDING[req.session_id]=dict(kind='capability',binding=binding,created=time.monotonic(),question='original',prediction=prediction,clarification={'slot':'valuation_basis','options':[{'label':'Purchase cost','value':'purchase_price'}]})
    question,_,retained=f.followup_request('99',req,with_prediction=True)
    assert question=='original' and retained['execution_context']=={'reporting_period':'all'}


def test_capability_choice_cannot_cross_source_binding():
    import time
    from types import SimpleNamespace
    from app.analytics import fine_tuned_chat as f
    req=SimpleNamespace(session_id='capability-source-change',file_ids=['two'],source_files=[],domain='pharmacy')
    f.PENDING[req.session_id]=dict(kind='capability',binding=(('one',),(),'pharmacy'),created=time.monotonic(),question='original',prediction={},clarification={'slot':'valuation_basis','options':[]})
    question,_,retained=f.followup_request('1',req,with_prediction=True)
    assert question=='1' and retained is None
