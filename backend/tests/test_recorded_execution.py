"""Calculation contracts checked against hand totals and independent SQLite SQL."""
import copy
from contextlib import contextmanager
from datetime import date
import json
import sqlite3
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app.analytics import fine_tuned_chat as f
from app.analytics.asaan_pos import TABLES, read_snapshot
from app.analytics.recorded_execution import aggregate, render_result


TODAY=date(2026,3,1)


def plan(**kw):
    return dict(dict(metric='sales_line_amount',operation='sum',time='yesterday',
                     group=[],filters={},scope='own',needs=[]),**kw)


@pytest.fixture
def tables():
    return {'sales.tbl_21':[
        dict(ID=1,TIME_STAMP='2026-02-28 23:59:59',GRAND_TOTAL='999',STATUS='cancelled'),
        dict(ID=2,TIME_STAMP='2026-03-01 00:00:00',GRAND_TOTAL='900')],
        'sales.tbl_22':[
        dict(ID=10,TRANSACTION_ID=1,SUB_TOTAL='0.10',QUANTITY='2',SUB_ITEMS=3,
             UNIT_NAME='pack',SUB_UNIT_NAME='tablet',PRODUCT_NAME='A'),
        dict(ID=11,TRANSACTION_ID=1,SUB_TOTAL='0.20',QUANTITY='4',SUB_ITEMS=0,
             UNIT_NAME='tablet',SUB_UNIT_NAME='',PRODUCT_NAME='B'),
        dict(ID=12,TRANSACTION_ID=2,SUB_TOTAL='100',QUANTITY='1',SUB_ITEMS=0,
             UNIT_NAME='bottle',SUB_UNIT_NAME='',PRODUCT_NAME='C')],
        'inventory.tbl_14':[
        dict(ID=1,SENT_DATE='2026-02-15',TOTAL='100',STATUS='draft'),
        dict(ID=2,SENT_DATE='2026-02-28',TOTAL='20.05',STATUS='received'),
        dict(ID=3,SENT_DATE='2026-03-01',TOTAL='30',STATUS='sent')]}


def test_decimal_sum_uses_existing_kpi_engine():
    assert aggregate(['0.1','0.2'])==0.3
    for bad in [None,True,'NaN','Infinity','not-a-number']:
        with pytest.raises(ValueError):aggregate([1,bad])


def test_main_and_sub_units_are_kept_separate(tables):
    p=plan(metric='sold_quantity'); original=copy.deepcopy(p)
    out=f.execute_plan(p,tables,TODAY)
    assert out['result']==dict(columns=['unit','sub_unit','value','sub_quantity'],
                              rows=[['pack','tablet',2.0,3.0],['tablet','',4.0,0.0]])
    assert out['provenance']['effective_group']==['unit']
    assert p==original


def test_sub_unit_and_product_filters_do_not_invent_conversions(tables):
    out=f.execute_plan(plan(metric='sold_quantity',filters={'product':'a'},group=['product']),tables,TODAY)
    assert out['result']['rows']==[['A','pack','tablet',2.,3.]]
    tables['sales.tbl_22'][0]['SUB_UNIT_NAME']=None
    assert f.execute_plan(plan(metric='sold_quantity'),tables,TODAY)['reasons']==['missing_sub_unit']


@pytest.mark.parametrize('value',[None,'bad','NaN',True])
def test_missing_quantity_cannot_become_zero(tables,value):
    tables['sales.tbl_22'][0]['QUANTITY']=value
    assert f.execute_plan(plan(metric='sold_quantity'),tables,TODAY)['status']=='blocked'


def test_zero_no_matches_and_empty_sources_are_different(tables):
    assert f.execute_plan(plan(),tables,TODAY)['result']['value']==.3
    tables['sales.tbl_22'][0]['SUB_TOTAL']=0
    tables['sales.tbl_22'][1]['SUB_TOTAL']=0
    zero=f.execute_plan(plan(),tables,TODAY)
    assert zero['result']['value']==0 and zero['source_count']==2
    no_match=f.execute_plan(plan(time='date_range:2020-01-01:2020-01-02'),tables,TODAY)
    assert no_match['result']['value'] is None
    assert no_match['provenance']['match_status']=='no_matching_records'
    assert 'matching record' in render_result(no_match,plan()).lower()
    tables['sales.tbl_22']=[]
    assert f.execute_plan(plan(),tables,TODAY)['status']=='unavailable'


def test_counts_do_not_require_unused_money_column(tables):
    tables['sales.tbl_21'][0]['GRAND_TOTAL']=None
    out=f.execute_plan(plan(metric='invoice_count',operation='count'),tables,TODAY)
    assert out['result']['value']==1
    assert f.execute_plan(plan(metric='invoice_amount'),tables,TODAY)['status']=='blocked'


def test_recorded_policy_does_not_silently_apply_net_sales_policy(tables):
    out=f.execute_plan(plan(),tables,TODAY)
    assert out['result']['value']==.3
    assert 'all recorded statuses' in out['provenance']['measure']


@pytest.mark.parametrize('token,start,end',[
    ('last_days:1','2026-03-01','2026-03-02'),
    ('last_days:15','2026-02-15','2026-03-02'),
    ('previous_month','2026-02-01','2026-03-01'),
    ('date_range:2026-02-28:2026-03-01','2026-02-28','2026-03-02')])
def test_half_open_date_boundaries(token,start,end):
    assert tuple(map(str,f.period(token,TODAY)))==(start,end)


def test_purchase_basis_must_be_explicit_and_other_needs_remain(tables):
    p=plan(metric='purchase_amount',time='last_days:15',needs=['definition'])
    assert f.execute_plan(p,tables,TODAY)['reasons']==['purchase_definition']
    p['needs']=[]
    assert f.execute_plan(p,tables,TODAY,{'purchase_basis':'order_total'})['result']['value']==150.05
    assert f.execute_plan(p,tables,TODAY,{'purchase_basis':'payments'})['status']=='unsupported'
    p['needs']=['entity']
    assert f.execute_plan(p,tables,TODAY,{'purchase_basis':'order_total'})['reasons']==['entity']


def test_sqlite_independent_oracle_and_read_scope(tmp_path,tables):
    for alias,names in [('sales',['tbl_21','tbl_22']),('inventory',['tbl_14'])]:
        path=tmp_path/(alias+'.sqlite')
        with sqlite3.connect(path) as c:
            for name in names:
                c.execute('CREATE TABLE '+name+' ('+','.join('"'+field+'"' for field in TABLES[alias][name])+')')
                for row in tables[alias+'.'+name]:
                    keys=list(row)
                    c.execute('INSERT INTO '+name+' ('+','.join(keys)+') VALUES ('+','.join('?' for _ in keys)+')',list(row.values()))
        with read_snapshot({alias:path},{alias:set(names)}) as (snapshot,c,_):
            if alias=='sales':
                independent=c.execute("SELECT SUM(l.SUB_TOTAL) FROM tbl_22 l JOIN tbl_21 h ON h.ID=l.TRANSACTION_ID WHERE h.TIME_STAMP>=? AND h.TIME_STAMP<?",('2026-02-28','2026-03-01')).fetchone()[0]
                actual=f.execute_plan(plan(),snapshot,TODAY)['result']['value']
                assert actual==pytest.approx(independent)
                independent=c.execute("SELECT l.UNIT_NAME,COALESCE(l.SUB_UNIT_NAME,''),SUM(l.QUANTITY),SUM(l.SUB_ITEMS) FROM tbl_22 l JOIN tbl_21 h ON h.ID=l.TRANSACTION_ID WHERE h.TIME_STAMP>=? AND h.TIME_STAMP<? GROUP BY l.UNIT_NAME,COALESCE(l.SUB_UNIT_NAME,'') ORDER BY l.UNIT_NAME",('2026-02-28','2026-03-01')).fetchall()
                assert f.execute_plan(plan(metric='sold_quantity'),snapshot,TODAY)['result']['rows']==[list(row) for row in independent]
                with pytest.raises(sqlite3.OperationalError):c.execute('DELETE FROM tbl_21')
            else:
                independent=c.execute('SELECT SUM(TOTAL) FROM tbl_14 WHERE SENT_DATE>=? AND SENT_DATE<?',('2026-02-15','2026-03-02')).fetchone()[0]
                out=f.execute_plan(plan(metric='purchase_amount',time='last_days:15'),snapshot,TODAY,{'purchase_basis':'order_total'})
                assert out['result']['value']==pytest.approx(independent)
        with pytest.raises(ValueError,match='row budget'):
            with read_snapshot({alias:path},{alias:set(names)},row_budget=1):pass


@pytest.mark.parametrize('path',['/api/chat','/api/chat/stream'])
def test_purchase_clarification_executes_retained_plan_and_selected_source(monkeypatch,path,tables):
    from app.main import app
    from app.rag.chat import llm
    f.PENDING.clear()
    p=plan(metric='purchase_amount',time='all',needs=['definition'])
    inference=Mock(return_value=dict(raw_plan=p,repaired_plan=p,repair_rules=[]))
    monkeypatch.setattr(llm,'model',f.MODEL)
    monkeypatch.setattr(f,'predict',inference)
    monkeypatch.setattr('app.rag.chat.session_manager',Mock())
    monkeypatch.setattr('app.analytics.asaan_pos.selected_sources',lambda *args:({'inventory':'fixture'},{'inventory':{'tbl_14'}}))
    snapshots=Mock()
    @contextmanager
    def snapshot(paths,wanted):
        snapshots(paths,wanted)
        yield {'inventory.tbl_14':tables['inventory.tbl_14']},None,None
    monkeypatch.setattr('app.analytics.asaan_pos.read_snapshot',snapshot)
    client=TestClient(app)
    def ask(q):
        r=client.post(path,json=dict(question=q,session_id='purchase-choice-'+path,domain='pharmacy',file_ids=['orders']))
        assert r.status_code==200
        return json.loads(r.text.splitlines()[0]) if path.endswith('stream') else r.json()
    first=ask('Selected records ki purchase total batao.')
    assert first['computed_values']['execution']['reasons']==['purchase_definition']
    snapshots.assert_not_called()
    second=ask('1')
    assert second['computed_values']['execution']['result']['value']==150.05
    assert second['computed_values']['execution_plan']['needs']==[]
    assert second['computed_values']['repaired_plan']['needs']==['definition']
    text=second.get('answer',second.get('chunk'))
    assert '150.05' in text and '```json' not in text
    inference.assert_called_once()
    snapshots.assert_called_once_with({'inventory':'fixture'},{'inventory':{'tbl_14'}})
