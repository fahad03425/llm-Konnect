from datetime import date
import sqlite3
import pytest
from app.analytics.top10_adapter import calculate, validate


def plan(op, period):
    return dict(status='ready',operation=op,period=period,reason=None)


def test_readonly_invoice_operations_and_dates():
    c=sqlite3.connect(':memory:')
    c.execute('CREATE TABLE tbl_21(ID INTEGER,TIME_STAMP TEXT,GRAND_TOTAL REAL)')
    c.executemany('INSERT INTO tbl_21 VALUES (?,?,?)',[(1,'2026-10-11 12:00',40),(2,'2026-10-11',60),(3,'2026-10-10',25),(4,'2026-10-09',90),(5,'2026-09-30',500)])
    c.execute('PRAGMA query_only=ON')
    today=date(2026,10,11)
    assert calculate(plan('invoice_total','today'),c,'main',today)['value']==100
    assert calculate(plan('invoice_count','month_to_date'),c,'main',today)['value']==4
    assert calculate(plan('largest_invoice','today'),c,'main',today)['value']==60
    assert calculate(plan('invoice_total','previous_friday'),c,'main',today)['value']==90
    assert calculate(plan('compare_invoice_totals','today_vs_yesterday'),c,'main',today)==dict(today=100,yesterday=25,difference=75)
    # "previous Friday" always precedes today, including when today is Friday.
    assert calculate(plan('invoice_total','previous_friday'),c,'main',date(2026,10,16))['value']==90
    c.close()


def test_incoherent_json_cannot_execute():
    with pytest.raises(ValueError):validate(plan('compare_invoice_totals','month_to_date'))
    with pytest.raises(ValueError):validate(plan('DROP TABLE tbl_21','today'))
    validate(dict(status='clarification',operation=None,period=None,reason='return_policy'))


def test_selected_adapter_routes_both_chat_modes(monkeypatch):
    from app.rag import chat as module
    from app.analytics import top10_adapter
    from app.rag.models import ChatRequest
    from types import SimpleNamespace
    import json
    calls=[]
    def answer(question, request):
        calls.append(question)
        return {'answer':'actual adapter test','values':{'planner':'top10_actual_lora'}}
    monkeypatch.setattr(module.llm,'model','asaan-top10-lora:latest')
    monkeypatch.setattr(top10_adapter,'answer',answer)
    monkeypatch.setattr(module,'session_manager',SimpleNamespace(append_turn=lambda *a,**kw:None))
    chat=module.RAGChat.__new__(module.RAGChat)
    chat._rewrite_follow_up=lambda q,s:q
    chat._protected_question_answer=lambda *a:None
    request=ChatRequest(question='Aaj total billing kitni hai?',session_id='adapter-route')
    assert chat.ask(request).computed_values['planner']=='top10_actual_lora'
    assert json.loads(next(chat.ask_stream(request)))['computed_values']['planner']=='top10_actual_lora'
    assert len(calls)==2
