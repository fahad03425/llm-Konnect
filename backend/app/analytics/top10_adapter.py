"""Experimental actual LoRA inference with a bounded, read-only invoice executor."""
import ast
import hashlib
import json
import math
import re
from datetime import datetime, date, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import urllib.request
from app.core.config import settings
from app.analytics.asaan_pos import selected_sources, read_snapshot

MODEL = 'asaan-top10-lora:latest'
ROOT = Path(__file__).resolve().parents[2] / 'training/roman_urdu_planner/top10_experiment/imported_results'


def system_prompt():
    for node in ast.parse((ROOT / 'run_experiment.py').read_text(encoding='utf-8')).body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'SYSTEM' for t in node.targets):
            return ast.literal_eval(node.value)
    raise ValueError('Training prompt is missing')


def predict(question):
    body = {'model': MODEL, 'stream': False, 'messages': [{'role':'system','content':system_prompt()}, {'role':'user','content':question}], 'options': {'temperature':0, 'num_predict':120, 'num_ctx':2048}, 'keep_alive':'30m'}
    request = urllib.request.Request(settings.ollama_host.rstrip('/')+'/api/chat', data=json.dumps(body).encode(), headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(request, timeout=90) as response:
        result = json.load(response)
    raw = result['message']['content']
    try:
        plan = json.loads(raw.strip())
    except ValueError:
        match = re.fullmatch(r'```(?:json)?\s*(\{.*\})\s*```', raw.strip(), re.S)
        if not match: raise ValueError('Adapter returned invalid JSON')
        plan = json.loads(match[1])
    return plan, raw


def validate(plan):
    if not isinstance(plan, dict) or set(plan) != {'status','operation','period','reason'}:
        raise ValueError('Adapter JSON does not match its trained contract')
    reasons = {'morning_start_time','payment_allocation_policy','return_policy','net_sales_policy'}
    if plan['status'] == 'clarification':
        if plan['operation'] is not None or plan['period'] is not None or plan['reason'] not in reasons:
            raise ValueError('Invalid clarification plan')
        return
    operations = {'invoice_total','invoice_count','compare_invoice_totals','largest_invoice'}
    if plan['status'] != 'ready' or plan['reason'] is not None or plan['operation'] not in operations or plan['period'] not in {'today','previous_friday','month_to_date','today_vs_yesterday'}:
        raise ValueError('Invalid ready plan')
    if (plan['operation'] == 'compare_invoice_totals') != (plan['period'] == 'today_vs_yesterday'):
        raise ValueError('Comparison operation and period do not agree')


def calculate(plan, conn, alias, today):
    validate(plan)
    if plan['status'] != 'ready': return None
    if alias not in {'main','sales'}: raise ValueError('Invalid database alias')
    period = plan['period']
    start = end = today
    if period == 'month_to_date': start = today.replace(day=1)
    elif period == 'previous_friday': start = end = today - timedelta(days=(today.weekday()-4)%7 or 7)
    table = f'"{alias}"."tbl_21"'
    def query(expr, first, last):
        value = conn.execute(f'SELECT {expr} FROM {table} WHERE substr(TIME_STAMP,1,10) BETWEEN ? AND ?', (str(first),str(last))).fetchone()[0]
        if value is not None and not math.isfinite(float(value)): raise ValueError('Nonfinite invoice amount')
        return value
    op = plan['operation']
    if op == 'compare_invoice_totals':
        current = query('COALESCE(SUM(GRAND_TOTAL),0)',today,today)
        yesterday = today-timedelta(days=1)
        previous = query('COALESCE(SUM(GRAND_TOTAL),0)',yesterday,yesterday)
        return {'today':current,'yesterday':previous,'difference':current-previous}
    expression = {'invoice_total':'COALESCE(SUM(GRAND_TOTAL),0)','invoice_count':'COUNT(DISTINCT ID)','largest_invoice':'MAX(GRAND_TOTAL)'}[op]
    return {'value':query(expression,start,end),'date_from':str(start),'date_to':str(end)}


def answer(question, request):
    from app.ingestion.registry import file_registry
    values = {'planner':'top10_actual_lora','model':MODEL,'experimental':True,'read_only':True}
    try:
        sources = selected_sources(request.file_ids, request.source_files, file_registry)
        if sources is None: raise ValueError('Select the registered Asaan sales database')
        paths, scope = sources
        if 'sales' not in paths or (scope.get('sales') is not None and 'tbl_21' not in scope['sales']):
            raise ValueError('Select the Asaan sales invoice table')
        plan, raw = predict(question)
        values.update(plan=plan, raw_output=raw, adapter_sha256=hashlib.sha256((ROOT/'adapter/adapter_model.safetensors').read_bytes()).hexdigest())
        validate(plan)
        if plan['status']=='clarification':
            explanations = {'morning_start_time':'Subah ka start time kya hai?', 'payment_allocation_policy':'Cash/online payment allocation ka rule confirm karein; invoice total received cash nahi hai.', 'return_policy':'Returns ko sale se minus karne ka accounting rule confirm karein.', 'net_sales_policy':'Net sale mein returns, tax aur discounts ka rule confirm karein.'}
            values['status']='clarification'
            text=explanations[plan['reason']]
        else:
            today=datetime.now(ZoneInfo('Asia/Karachi')).date()
            with read_snapshot(paths, {'sales':{'tbl_21'},'inventory':set()}) as (_,conn,aliases):
                result=calculate(plan,conn,aliases['sales'],today)
            values.update(status='ok',result=result,as_of=str(today))
            if plan['operation']=='compare_invoice_totals': text=f"**Aaj:** PKR {result['today']:,.2f} · **Kal:** PKR {result['yesterday']:,.2f} · **Farq:** PKR {result['difference']:,.2f}"
            elif plan['operation']=='invoice_count': text=f"**Invoices ki Tadaad:** {result['value']}\n\nMuddat: {result['date_from']} se {result['date_to']}"
            elif result['value'] is None: text='Is date range mein koi invoice record nahi mila.'
            else: text=f"**Total Raqam:** PKR {result['value']:,.2f}\n\nMuddat: {result['date_from']} se {result['date_to']}"
    except (ValueError,OSError,KeyError,TypeError) as exc:
        values.update(status='unavailable',error=str(exc))
        text='Jawab calculate nahi ho saka: '+str(exc)
    return {'answer':text,'values':values,'source_rows':[]}
