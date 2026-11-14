from datetime import date
import pytest
from training.roman_urdu_planner.asaan_pos.semantic_v3.planner import compile_plan
from training.roman_urdu_planner.asaan_pos.semantic_v3.literals import time_mentions,repair
from training.roman_urdu_planner.asaan_pos.semantic_v3.execution import policy_issue,execute,hints

def semantic(calc='sales.invoice_total',**kwargs):
    value=dict(status='ready',calculation=calc,period='unspecified',days=None,comparison_period=None,groups=[],product=None,category=None,direction=None,limit=None,positive_stock=False,constraints=[])
    value.update(kwargs);return value

@pytest.mark.parametrize('question,expected', [('Agley din',''),('aglay 41 din mein expiry',('next_n_days',41)),('pichlay tees din ki billing',('last_n_days',30)),('pehli tareekh se aaj billing',('current_month',None))])
def test_literal_dates(question,expected):
    actual=time_mentions(question)
    assert actual==([expected] if expected else [])

def test_direction_repair_cannot_supply_a_metric():
    s=semantic('inventory.near_expiry_batches',period='last_n_days',days=41)
    fixed=repair('aglay 41 din mein expire batches',s)
    assert fixed['period']=='next_n_days' and fixed['days']==41
    assert fixed['calculation']==s['calculation']
    assert s['period']=='last_n_days'

@pytest.mark.parametrize('q', ['Refund money for the week','Credit sales amount','Please WhatsApp my vendor','Double payment went to supplier','Har Tuesday sales compare'])
def test_requested_qualifiers_prevent_ordinary_totals(q):
    assert policy_issue(q,compile_plan(semantic('sales.invoice_total')))

def test_expiry_future_fact_is_not_a_customer_forecast():
    p=compile_plan(semantic('inventory.near_expiry_batches',period='next_n_days',days=11))
    assert policy_issue('aglay 11 din expire honge',p) is None

def test_list_identifiers_are_not_aggregation():
    p=compile_plan(semantic('inventory.near_expiry_batches',period='next_n_days',days=11,groups=['product']))
    assert p['group_by']==[]

def test_ready_unresolved_qualifier_is_rejected():
    with pytest.raises(ValueError):compile_plan(semantic(constraints=['returns']))

def test_hints_only_offer_categories_actually_requested():
    tables={'sales.tbl_22':[{'CATEGORY':'Antibiotics'},{'CATEGORY':'General'}]}
    assert hints('invoice total',tables)['categories']==[]
    assert hints('Antibiotics sale',tables)['categories']==['Antibiotics']

def test_scope_and_quantity_units_fail_before_arithmetic():
    p=compile_plan(semantic('sales.units_recorded'))
    tables={'sales.tbl_21':[],'sales.tbl_22':[]}
    assert execute('sold quantity',{'plan':p},tables,today=date(2026,10,10))['status']=='clarification'
    p=compile_plan(semantic('balances.customer'))
    assert execute('customer balances',{'plan':p},{},today=date(2026,10,10))['status']=='clarification'

def test_stock_strip_conversion_is_not_guessed():
    p=compile_plan(semantic('inventory.on_hand_quantity',product='Unique 500'))
    tables={'inventory.tbl_2':[],'inventory.tbl_3':[{'ID':1,'NAME':'Unique 500mg Tablets','UNIT_NAME':'Box of 100'}],'inventory.tbl_10':[{'PRODUCT_ID':1,'QUANTITY':4}]}
    result=execute('Unique 500 ki kitni strips',{'plan':p},tables,today=date(2026,10,10))
    assert result['status']=='clarification' and 'conversion' in result['reason']


def test_inventory_entity_resolution_does_not_mix_sales_aliases():
    s=semantic('inventory.on_hand_quantity',product='Concor 5mg')
    tables={'inventory.tbl_2':[], 'inventory.tbl_3':[{'ID':1,'NAME':'Concor 5mg Tablets (Bisoprolol)','UNIT_NAME':'Pack of 30'}], 'inventory.tbl_10':[{'PRODUCT_ID':1,'QUANTITY':7}], 'sales.tbl_22':[{'PRODUCT_NAME':'Concor 5mg Tablets'}]}
    result=execute('Concor 5mg stock kitna',{'plan':compile_plan(s)},tables,today=date(2026,10,10))
    assert result['status']=='ok' and result['value']==7

@pytest.mark.parametrize('q,calc', [('Invoices ki raqam total','sales.invoice_total'),('Bills ki ginti','sales.invoice_count'),('Reorder level barabar ya neeche batches kitne','inventory.at_or_below_reorder_batch_count'),('Agley 11 din expiry batch IDs kitne','inventory.near_expiry_batch_count')])
def test_operator_cues_are_compositional(q,calc):
    from training.roman_urdu_planner.asaan_pos.semantic_v3.cues import extract
    assert extract(q,{})['calculation_candidates']==[calc]

@pytest.mark.parametrize('q', ['Tax ke baghair total sale','Wohi vendor ka balance','Agley hafte exact sales hongi','Pichlay 4 mahine week wise sale'])
def test_unresolved_qualifiers_remain_blocked(q):
    assert policy_issue(q,compile_plan(semantic('sales.invoice_total')))
