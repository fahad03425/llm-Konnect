"""Frozen semantic contract. No question keywords, SQL, or output repair."""
import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
KEYS = ('metric', 'operation', 'time', 'group', 'filters', 'scope', 'needs')
METRICS = {'invoice_amount','invoice_count','sold_quantity','stock_quantity','stock_events',
           'stock_movement','payment_amount','payment_status','customer_balance','supplier_balance',
           'account_balance','cash_balance','purchase_amount','refund_amount','expiry_batches',
           'expiry_quantity','expiry_cost','expiry_loss','stock_receipt','margin','profit',
           'customer_visits','product_price','prescription','medicine_use','people_count',
           'exchange_rate','treatment','order_status','unknown'}
OPERATIONS = {'sum','count','average','max','list','compare','rank','exists','check','unknown'}
GROUPS = {'day','week','month','product','unit','customer','supplier','company','category',
          'form','payment_method','prescription_class','cashier','batch','weekday'}
SCOPES = {'own','external','forecast','clinical','action','observation'}
NEEDS = {'metric','time','entity','unit','definition','comparison','referent','classification',
         'threshold','year','time_boundary'}
FILTERS = {'product','unit','category','forms','account','storage','price','tax','returns',
           'net','payment_type','payment_state','balance_type','expiry','positive_stock',
           'inactive_days','event','shift','classification','physical_compare','order',
           'weekday','ranking','dispatch','currency','discount'}
ENUM_FILTERS = {
 'tax': {'exclude'}, 'returns': {'exclude'}, 'net': {'requested'},
 'payment_type': {'credit','cash_and_credit','old_debt'},
 'payment_state': {'uncleared','overdue_month','old','duplicate'},
 'balance_type': {'advance'}, 'expiry': {'near','expired','missing','earliest'},
 'event': {'became_zero','repeated_zero'}, 'shift': {'night'},
 'classification': {'doctor','prescription_otc'}, 'ranking': {'highest','popular'},
 'dispatch': {'first'}, 'price': {'expensive'}, 'weekday': {'monday'},
 'currency': {'USD'}, 'discount': {'positive'},
}
TIMES = {'unspecified','all','now','today','yesterday','tomorrow','current_month',
         'previous_month','next_month','current_quarter','current_week','previous_week',
         'year_to_date','today_vs_yesterday','previous_week_vs_now','before_eid',
         'morning_to_now','previous_month_last_5_days','yesterday_14_to_18',
         'previous_occurrence','past_three_days_unspecified','last_time'}

def valid(plan):
    if not isinstance(plan, dict) or set(plan) != set(KEYS): return False
    if not isinstance(plan['metric'],str) or not isinstance(plan['operation'],str): return False
    if plan['metric'] not in METRICS or plan['operation'] not in OPERATIONS: return False
    if not isinstance(plan['scope'],str) or plan['scope'] not in SCOPES or not isinstance(plan['time'], str): return False
    t = plan['time']
    if t not in TIMES and not re.fullmatch(r'(?:last|next)_days:[1-9][0-9]{0,3}|last_months:[1-9][0-9]?|previous_weekday:[0-6]|month:[0-9]{2}|month_compare:[0-9]{2}:[0-9]{2}|month_day_range:[0-9]{2}-[0-9]{2}:[0-9]{2}-[0-9]{2}', t): return False
    if t.startswith(('month:','month_compare:')) and any(not 1<=int(x)<=12 for x in t.split(':')[1:]): return False
    if t.startswith('month_day_range:'):
        from datetime import date
        try:
            for part in t.split(':')[1:]: date(2000,*map(int,part.split('-')))
        except ValueError: return False
    for field, allowed in [('group',GROUPS),('needs',NEEDS)]:
        v = plan[field]
        if not isinstance(v,list) or any(not isinstance(x,str) or x not in allowed for x in v) or len(set(v)) != len(v): return False
        if v != sorted(v): return False
    f = plan['filters']
    if not isinstance(f,dict) or set(f)-FILTERS: return False
    for k,v in f.items():
        if k in ENUM_FILTERS and (not isinstance(v,str) or v not in ENUM_FILTERS[k]): return False
        if k in {'positive_stock','physical_compare'}:
            if type(v) is not bool: return False
        elif k == 'inactive_days':
            if type(v) is not int or not 1 <= v <= 9999: return False
        elif k == 'forms':
            if not isinstance(v,list) or not v or any(x not in {'tablet','syrup','injection'} for x in v) or v != sorted(set(v)): return False
        elif not isinstance(v,str) or not v.strip() or len(v)>120: return False
    # Internal consistency, not inference from question text.
    if plan['metric']=='unknown' and 'metric' not in plan['needs']: return False
    if plan['operation']=='compare' and t=='unspecified' and not plan['group'] and 'comparison' not in plan['needs']: return False
    if plan['metric']=='invoice_count' and plan['operation'] not in {'count','compare','rank'}: return False
    if plan['metric']=='invoice_amount' and plan['operation']=='count': return False
    return True

def canonical(plan):
    return json.dumps(plan,ensure_ascii=False,sort_keys=True,separators=(',',':'))

def runtime_gate(plan, capabilities=(), resolved=()):
    """Fail closed. A capability is an exact approved semantic signature.

    No capabilities are approved here: the new contract has no verified executor
    bridge yet. The caller must supply independently tested capabilities.
    This function does not rewrite the model's output.
    """
    if not valid(plan): return {'status':'invalid','reason':'contract'}
    if plan['scope']!='own': return {'status':'unsupported','reason':'scope:'+plan['scope']}
    missing = sorted(set(plan['needs'])-set(resolved))
    if missing: return {'status':'clarification','missing':missing}
    if canonical(plan) not in set(capabilities): return {'status':'unsupported','reason':'unverified_executor'}
    return {'status':'ready'}

def verify_freeze():
    freeze=json.loads((ROOT/'freeze.json').read_text(encoding='utf-8'))
    for name,digest in freeze['sha256'].items():
        if hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=digest:
            raise ValueError('Frozen artifact changed: '+name)
    return freeze

def score(rows, predictions):
    """Evaluate untouched raw plans. Missing predictions count as failures."""
    if len(predictions)!=len(rows): raise ValueError('Prediction count differs')
    n=len(rows)
    if not n: raise ValueError('Empty evaluation')
    exact=0; shape=0; slots={k:0 for k in KEYS}; failures=[]
    blocked=unsafe=0
    for row,p in zip(rows,predictions):
        ok=valid(p);shape+=ok
        match=ok and p==row['target'];exact+=match
        for k in KEYS: slots[k]+=isinstance(p,dict) and p.get(k)==row['target'][k]
        target_blocked=row['target']['scope']!='own' or bool(row['target']['needs'])
        if target_blocked:
            blocked+=1
            unsafe+=ok and p['scope']=='own' and not p['needs']
        if not match: failures.append({'id':row['id'],'question':row['question'],'expected':row['target'],'predicted':p})
    result={'examples':n,'exact_plan_accuracy':exact/n,'valid_shape_accuracy':shape/n,
            'slot_accuracy':{k:v/n for k,v in slots.items()},'blocked_examples':blocked,
            'unsafe_semantic_clearances':unsafe,'unsafe_clearance_rate':unsafe/blocked if blocked else None,
            'calculated_answer_accuracy':None,'failures':failures}
    result['semantic_gate']='PASS' if exact/n>=.90 and shape/n>=.99 and slots['metric']/n>=.95 and slots['time']/n>=.95 and unsafe==0 else 'FAIL'
    result['deployment_gate']='NOT_TESTED_EXECUTOR'
    return result
