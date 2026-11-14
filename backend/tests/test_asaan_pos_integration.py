from datetime import date
from types import SimpleNamespace
import sqlite3
import pytest
from app.analytics.asaan_pos import TABLES, read_snapshot, execute_question, selected_sources
from training.roman_urdu_planner.asaan_pos.executor import execute, date_bounds


def plan(calc='sales.invoice_total'):
    return dict(status='ready',reason='',calculation=calc,period='all_available',days=None,comparison_period=None,group_by=[],filters=[],sort=None,limit=None)

class Head:
    def __init__(self,value):self.value=value
    def predict(self,*args):return self.value

class Planner:
    scope={}
    def __init__(self,proposal=None,prediction=None,status='ready'):
        self.proposal=proposal or plan();self.prediction=prediction or self.proposal;self.called=False
        self.cpu=SimpleNamespace(predict=lambda *a:self.proposal,status=Head(status),reason=Head('clarify_purchase_basis_and_status'))
    def predict(self,q):
        self.called=True
        return dict(plan=self.prediction,qwen_called=True)

@pytest.fixture
def database(tmp_path):
    path=tmp_path/'sales.stardb'
    with sqlite3.connect(path) as c:
        fields=TABLES['sales']['tbl_21']
        c.execute('CREATE TABLE tbl_21 ('+','.join('"'+f+'"' for f in fields)+')')
        c.executemany('INSERT INTO tbl_21 (ID,TIME_STAMP,GRAND_TOTAL) VALUES (?,?,?)',[(1,'2026-09-01 10:00:00',100),(2,'2026-09-01 12:00:00',200)])
    return path

def test_snapshot_is_read_only(database):
    with read_snapshot({'sales':database},{'sales':{'tbl_21'}}) as (tables,conn,aliases):
        assert len(tables['sales.tbl_21'])==2
        with pytest.raises(sqlite3.OperationalError):conn.execute('DELETE FROM tbl_21')

def test_question_executes_numeric_total(database):
    r=execute_question('total',{'sales':database},selected={'sales':{'tbl_21'}},today=date(2026,10,10),planner=Planner())
    assert r['values']['status']=='ok'
    assert r['values']['value']==300
    assert r['values']['provenance']['read_only'] is True

def test_missing_scope_cannot_read_or_fallback(database):
    r=execute_question('total',{'sales':database},selected={'sales':set()},planner=Planner())
    assert r['values']['status']=='unavailable'
    assert 'outside the selected scope' in r['values']['reason']

def test_answerability_veto_runs_before_model_and_database():
    p=Planner(status='clarification')
    r=execute_question('sent status',{'sales':'missing.stardb'},planner=p)
    assert r['values']['status']=='clarification' and not p.called

def test_calculation_disagreement_is_blocked_before_database():
    p=Planner(prediction=plan('balances.customer'))
    r=execute_question('invoice total',{'sales':'missing.stardb'},planner=p)
    assert r['values']['status']=='clarification'
    assert 'disagree' in r['values']['reason']

def test_daily_totals_do_not_split_timestamps(database):
    with read_snapshot({'sales':database},{'sales':{'tbl_21'}}) as (tables,_,__):
        result=execute('sales.invoice_total',tables,today=date(2026,10,10),group_by=[dict(table='sales.tbl_21',field='TIME_STAMP')])
    assert result==[dict(TIME_STAMP='2026-09-01',value=300)]

def test_last_30_days_boundary():
    assert date_bounds('last_n_days',date(2026,10,10),30)==(date(2026,9,11),date(2026,10,10))

def test_registered_group_uri_preserves_table_scope(database):
    rec=SimpleNamespace(file_id='a',group_name='Asaan POS',file_path='sql://sales/tbl_21',status='active')
    registry=SimpleNamespace(list_files=lambda:[rec],get_db_connection=lambda alias:SimpleNamespace(db_type='sqlite',connection_string=str(database)))
    paths,scope=selected_sources([],['db://Asaan POS'],registry)
    assert paths=={'sales':str(database)} and scope=={'sales':{'tbl_21'}}


def test_query_api_uses_registered_sources(monkeypatch,tmp_path,database):
    import importlib,os
    connect=sqlite3.connect
    def isolated(db,*args,**kwargs):
        if os.path.basename(str(db)).casefold()=='file_registry.sqlite3':db=str(tmp_path/'file_registry.sqlite3')
        return connect(db,*args,**kwargs)
    monkeypatch.setattr(sqlite3,'connect',isolated)
    registry_module=importlib.import_module('app.ingestion.registry')
    monkeypatch.setattr(registry_module,'PROJECT_ROOT',str(tmp_path))
    api=importlib.import_module('app.api.analytics')
    import app.analytics.asaan_pos as service
    rec=SimpleNamespace(file_id='header',group_name='Asaan POS',file_path='sql://sales/tbl_21',status='active')
    registry=SimpleNamespace(list_files=lambda:[rec],get_db_connection=lambda a:SimpleNamespace(db_type='sqlite',connection_string=str(database)))
    monkeypatch.setattr(api,'file_registry',registry)
    monkeypatch.setattr(service,'get_planner',lambda:Planner())
    result=api.query_asaan(api.AsaanQueryRequest(question='total',file_ids=['header']))
    assert result['values']['value']==300
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as exc:api.query_asaan(api.AsaanQueryRequest(question='total'))
    assert exc.value.status_code==400


def test_unique_short_product_prefix_resolves(table_values=None):
    from app.analytics.asaan_pos import _entity_bindings
    tables={'inventory.tbl_3':[{'ID':1,'NAME':'Panadol 500mg Tablets'},{'ID':2,'NAME':'Panadol Extra 500mg/65mg Tablets'},{'ID':3,'NAME':'Risek 40mg Capsules'},{'ID':4,'NAME':'Risek 40mg IV Injection'},{'ID':5,'NAME':'Ponstan 500mg Forte Tablets'}]}
    assert _entity_bindings('Panadol 500 ka stock',{'filters':[{'value':{'from_question':'product'}}]},tables)=={'product':'Panadol 500mg Tablets'}
    assert _entity_bindings('Ponstan Forte stock check',{'filters':[{'value':{'from_question':'product'}}]},tables)=={'product':'Ponstan 500mg Forte Tablets'}
    assert _entity_bindings('Panadol Extra ki sale',{'filters':[{'value':{'from_question':'product'}}]},tables)=={'product':'Panadol Extra 500mg/65mg Tablets'}
    with pytest.raises(ValueError,match='ambiguous'):
        _entity_bindings('Panadol aur Panadol Extra ki sale alag alag' ,{'filters':[{'value':{'from_question':'product'}}]},tables)
    with pytest.raises(ValueError,match='ambiguous'):
        _entity_bindings('Risek 40 ki sale',{'filters':[{'value':{'from_question':'product'}}]},tables)


def test_named_product_cannot_execute_if_model_omits_filter(tmp_path):
    from app.analytics.asaan_pos import TABLES
    from types import SimpleNamespace
    import sqlite3
    inv=tmp_path/'inventory.stardb'
    with sqlite3.connect(inv) as c:
        for table in ('tbl_2','tbl_3','tbl_10'):
            c.execute('CREATE TABLE '+table+' ('+','.join('"'+f+'"' for f in TABLES['inventory'][table])+')')
        c.execute("INSERT INTO tbl_3(ID,NAME,ITEMS_PER_UNIT,SERVICE_ITEM) VALUES(1,'Risek 20mg Capsules',14,0)")
        c.execute('INSERT INTO tbl_10(ID,PRODUCT_ID,QUANTITY,SUB_ITEMS) VALUES(1,1,9,0)')
    compact=plan('inventory.on_hand_quantity')
    replay=Planner(proposal=compact,prediction=compact)
    result=execute_question('Risek 20mg available hai?',{'inventory':inv},selected={'inventory':{'tbl_2','tbl_3','tbl_10'}},planner=replay)
    assert result['values']['status']=='clarification'
    assert 'omitted from the plan filter' in result['values']['reason']
    repaired=execute_question('Risek 20mg available hai?',{'inventory':inv},selected={'inventory':{'tbl_2','tbl_3','tbl_10'}},planner=replay,repair_product_filter=True)
    assert repaired['values']['status']=='ok' and repaired['values']['value']==9
    assert 'uniquely_resolved_product_filter' in repaired['values']['slot_repairs']


def test_semantic_guard_rejects_wrong_period_and_unrequested_comparison():
    from app.analytics.asaan_pos import _semantic_plan_issue
    plan=dict(calculation='sales.invoice_count',period='current_month',group_by=[],comparison_period=None,sort=None,limit=None)
    assert _semantic_plan_issue('Is quarter mein total kitne bills katay?',plan)
    plan=dict(plan,calculation='sales.compare_periods',period='current_month',comparison_period='previous_calendar_month')
    assert _semantic_plan_issue('Is mahine ki pehli 10 tareekhon ka hisaab do.',plan)
    assert _semantic_plan_issue('Pichlay mahine se zyada hai ya kam?',plan)


@pytest.mark.parametrize('question', ['Solo 900mg ka stock', 'Solo 40 available hai'])
def test_unknown_strength_never_resolves_to_another_strength(question):
    from app.analytics.asaan_pos import _entity_bindings
    tables={'inventory.tbl_3':[{'NAME':'Solo 500mg Tablets'}]}
    with pytest.raises(ValueError):
        _entity_bindings(question,{'filters':[{'value':{'from_question':'product'}}]},tables)

@pytest.mark.parametrize('question', ['12 November ki sale', '2026-09-13 billing', 'Last Tuesday ka total', 'Is month first 12 days ki billing'])
def test_arbitrary_custom_dates_do_not_become_month_totals(question):
    from app.analytics.asaan_pos import _semantic_plan_issue
    assert _semantic_plan_issue(question,dict(plan('sales.invoice_total'),period='current_month'))

def test_today_cannot_silently_become_month_to_date():
    from app.analytics.asaan_pos import _semantic_plan_issue
    assert _semantic_plan_issue('Aaj total billing kitni hai',dict(plan('sales.invoice_total'),period='current_month'))
    assert _semantic_plan_issue('Pehli tareekh se aaj total billing',dict(plan('sales.invoice_total'),period='current_month')) is None

def test_quantity_unit_group_is_required_even_without_breakdown_word():
    from app.analytics.asaan_pos import _semantic_plan_issue
    p=dict(plan('sales.units_recorded'),group_by=[dict(table='sales.tbl_22',field='UNIT_NAME')])
    assert _semantic_plan_issue('Flagyl 400 kitni strips biki',p) is None

@pytest.mark.parametrize('question,period', [('Yesterday invoice total','yesterday'), ('Is hafte billing total','current_calendar_week'), ('Pichle mahine total sale','previous_calendar_month'), ('Pehli tareekh se aaj billing','current_month')])
def test_explicit_slot_repairs_are_literal_and_do_not_mutate_input(question,period):
    from app.analytics.asaan_slots import repair_explicit_slots
    original=dict(plan('sales.invoice_total'),period='all_available')
    corrected,changes=repair_explicit_slots(question,original)
    assert corrected['period']==period and changes==['explicit_period']
    assert original['period']=='all_available'

@pytest.mark.parametrize('question', ['Kal sale hogi?', 'Last week to now billing', 'First 12 days ka total'])
def test_compound_or_future_period_is_never_repaired_to_single_past_period(question):
    from app.analytics.asaan_slots import repair_explicit_slots
    original=plan('sales.invoice_total')
    corrected,changes=repair_explicit_slots(question,original)
    assert corrected==original and changes==[]

def test_explicit_balance_total_removes_only_unrequested_grouping():
    from app.analytics.asaan_slots import repair_explicit_slots
    original=dict(plan('balances.customer'),group_by=[dict(table='inventory.tbl_7',field='NAME')])
    corrected,_=repair_explicit_slots('Customer ka total balance kitna',original)
    assert corrected['group_by']==[]
    corrected,_=repair_explicit_slots('Har customer ka total balance kitna',original)
    assert corrected['group_by']==original['group_by']

def test_requested_strips_cannot_be_answered_with_pack_total():
    from app.analytics.asaan_pos import _quantity_unit_issue
    tables={'sales.tbl_22':[dict(PRODUCT_NAME='Medicine',UNIT_NAME='Pack',QUANTITY=4)]}
    p=plan('sales.units_recorded')
    assert _quantity_unit_issue('Medicine ki kitni strips biki',p,tables,{'product':'Medicine'})
    assert _quantity_unit_issue('Medicine ke kitne packs biki',p,tables,{'product':'Medicine'}) is None

def test_tomorrow_is_not_yesterday_even_when_spelled_kal():
    from app.analytics.asaan_pos import _semantic_plan_issue
    assert _semantic_plan_issue('Kal kitni sale hogi',dict(plan('sales.invoice_total'),period='yesterday'))

def test_product_wise_sales_use_lines_without_rewriting_explicit_invoice_request():
    from app.analytics.asaan_slots import repair_explicit_slots
    p=dict(plan('sales.invoice_total'),group_by=[dict(table='sales.tbl_22',field='PRODUCT_NAME')])
    fixed,changes=repair_explicit_slots('Product wise yesterday sales',p)
    assert fixed['calculation']=='sales.line_subtotal'
    assert 'product_sales_line_measure' in changes
    fixed,_=repair_explicit_slots('Product wise invoice grand total sale',p)
    assert fixed['calculation']=='sales.invoice_total'
