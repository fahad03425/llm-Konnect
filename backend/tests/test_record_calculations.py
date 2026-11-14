from datetime import date
import copy
import pytest
from app.analytics.capability_data import Dataset
from app.analytics.capability_engine import execute
TODAY=date(2026,10,25)
def p(**kw):return dict(dict(metric='invoice_amount',operation='max',time='all',group=[],filters={},scope='own',needs=[]),**kw)

def test_record_max_and_distinct_have_different_denominators():
    ds=Dataset(dict(headers=[dict(id='I1',date='2026-10-01',amount=10),dict(id='I2',date='2026-10-02',amount=90)],lines=[dict(id=1,invoice_id='I1',product_id='A'),dict(id=2,invoice_id='I1',product_id='A'),dict(id=3,invoice_id='I2',product_id='B')]))
    out=execute(p(),ds,TODAY,{'calculation_kind':'invoice_record_max'})
    assert out['result']['value']==90
    plan=p(metric='sold_quantity',operation='count',filters={'distinct':'product'})
    assert execute(plan,ds,TODAY,{'calculation_kind':'distinct_sold_products'})['result']['value']==2
    ds.relations['lines'][0].pop('product_id')
    assert execute(plan,ds,TODAY,{'calculation_kind':'distinct_sold_products'})['status']=='unsupported'

def test_latest_purchase_keeps_ties_without_requiring_price_columns():
    ds=Dataset(dict(products=[dict(id='A',name='Alpha')],purchase_headers=[dict(id='P1',date='2026-09-01'),dict(id='P2',date='2026-10-01'),dict(id='P3',date='2026-10-01')],purchase_lines=[dict(id=i,invoice_id='P'+str(i),product_id='A') for i in range(1,4)]))
    plan=p(metric='purchase_amount',operation='list',filters={'product':'Alpha'})
    out=execute(plan,ds,TODAY,{'calculation_kind':'latest_purchase_date'})
    assert out['result']['rows']==[['A','P2','2026-10-01'],['A','P3','2026-10-01']]

def test_intraday_preserves_timezone_and_half_open_boundaries():
    ctx=dict(calculation_kind='intraday_invoice_count',intraday_interval=['2026-10-25T12:00:00+05:00','2026-10-25T16:00:00+05:00'])
    ds=Dataset({'headers':[dict(id=i,date='2026-10-25T'+stamp+'+00:00') for i,stamp in enumerate(['06:59:00','07:00:00','10:59:00','11:00:00'])]})
    plan=p(metric='invoice_count',operation='count',time='today')
    assert execute(plan,ds,TODAY,ctx)['result']['value']==2
    naive=copy.deepcopy(ds)
    for row in naive.relations['headers']:row['date']=row['date'][:-6]
    assert execute(plan,naive,TODAY,ctx)['clarification']['slot']=='source_timestamp_timezone'
    naive.policies['timestamp_timezone']='UTC'
    assert execute(plan,naive,TODAY,ctx)['result']['value']==2
    naive.relations['headers'][0]['date']='2026-10-25'
    assert execute(plan,naive,TODAY,ctx)['status']=='unsupported'

def test_account_basis_does_not_discharge_missing_identity():
    ds=Dataset({'suppliers':[dict(id='A',name='First',balance=10),dict(id='B',name='Second',balance=90)]})
    plan=p(metric='supplier_balance',operation='sum',time='now',needs=['entity'])
    ctx={'account_balance_basis':'signed_recorded'}
    assert execute(plan,ds,TODAY,ctx)['clarification']['slot']=='account_identity'
    assert execute(plan,ds,TODAY,dict(ctx,account_identity=['A','First']))['result']['value']==10
    assert execute(plan,ds,TODAY,dict(ctx,account_identity=['A','changed']))['status']=='replan_required'
    grouped=execute(dict(plan,needs=[],group=['supplier']),ds,TODAY,ctx)
    assert grouped['result']['rows']==[['B','Second',90],['A','First',10]]
