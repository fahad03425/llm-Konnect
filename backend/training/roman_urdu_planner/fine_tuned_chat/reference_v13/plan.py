"""V7.1 interpretation contract. Representation is not executor approval."""
import json
import re
from datetime import date
import legacy_plan as old

KEYS=old.KEYS
METRICS=old.METRICS|{'discount_amount','tax_collected','stock_value','product_pairs','supplier_products',
                    'product_lookup','stock_turnover','demand','price_difference','customer_count',
                    'reorder_recommendation','product_recommendation','multi_request','sales_line_amount','cost_amount','discount_events'}
V13_METRICS={'reorder_priority','expiry_slow_risk','profitable_low_stock','quick_selling_below_reorder',
             'high_inventory_low_sales','runout_risk','percentage_sales_paid','payment_method_breakdown',
             'fefo_batch','daily_sales_extreme','daily_sales_trend','supplier_products','supplier_payables',
             'supplier_best_sellers','customer_collected_total','champion_products','fast_selling_low_margin',
             'high_margin_low_sales','revenue_profit_contributors','no_recent_sales','inventory_capital_allocation',
             'do_not_reorder_now','sales_stock_efficiency','immediate_management_attention'}
METRICS = METRICS | V13_METRICS
OPERATIONS = old.OPERATIONS | {'ratio', 'earliest'}
GROUPS=old.GROUPS|{'hour','shift','price_range','reference'}
SCOPES=old.SCOPES
NEEDS=old.NEEDS
FILTERS=old.FILTERS|{'payment_method','limit','sales','trend','stock','movement','relation','price_type',
                    'profit_type','measure','scenario','distinct','batches','products','form','strength',
                    'packaging','sort','reference_type','outputs','selection','valuation','profit','margin','recommendation','expiry_within_days'}
ENUM_FILTERS={k:set(v) for k,v in old.ENUM_FILTERS.items()}
ENUM_FILTERS.update({
    'ranking':{'highest','lowest','popular','earliest'},'returns':{'exclude','only'},
    'weekday':{'monday','weekend_vs_weekdays'},'shift':{'night','evening'},
    'classification':{'doctor','prescription_otc','doctor_referred'},
    'payment_method':{'cash','card_or_digital'},'sales':{'never','occasional','low','high'},
    'trend':{'increasing','decreasing'},'stock':{'zero','low','high','overstock','dead','below_reorder_level','running_out'},
    'movement':{'slow','fast','daily'},'relation':{'co_purchased'},'price_type':{'purchase','selling'},
    'profit_type':{'gross','real'},'measure':{'turnover','share_of_total'},
    'scenario':{'top_seller_stockout'},'distinct':{'product','customer'},'batches':{'multiple'},
    'form':{'tablet','syrup','injection'},'sort':{'descending','ascending'},
    'reference_type':{'doctor_or_prescription'},'valuation':{'purchase_cost','selling_price'},
    'profit':{'low'},'margin':{'high'},
    'recommendation':{'reduce_stock','increase_stock','sell_soon','focus_sales','discount'},
})
TIMES=old.TIMES|{'current_month_vs_previous_month','previous_week_to_now','week_before_eid','today_12_to_16'}
TIME_PARAM=r'(?:last|next)_days:[1-9][0-9]{0,3}|last_months:[1-9][0-9]?|previous_weekday:[0-6]|month:[0-9]{2}|month_compare:[0-9]{2}:[0-9]{2}|month_day_range:[0-9]{2}-[0-9]{2}:[0-9]{2}-[0-9]{2}|previous_month_day:(?:[1-9]|[12][0-9]|3[01])|same_day_months_ago:[1-9][0-9]?|current_month_first_days:(?:[1-9]|[12][0-9]|3[01])|month_last_week:(?:0[1-9]|1[0-2])'

def valid_time(t):
    if not isinstance(t,str):return False
    if t in TIMES:return True
    if not re.fullmatch(TIME_PARAM,t):return False
    if t.startswith(('month:','month_compare:')) and any(not 1<=int(x)<=12 for x in t.split(':')[1:]):return False
    if t.startswith('month_day_range:'):
        try:
            parts=[date(2000,*map(int,x.split('-'))) for x in t.split(':')[1:]]
        except ValueError:return False
        if parts[1]<parts[0]:return False
    return True

def valid(p,depth=0):
    if not isinstance(p,dict) or set(p)!=set(KEYS):return False
    for k,allowed in [('metric',METRICS),('operation',OPERATIONS),('scope',SCOPES)]:
        if not isinstance(p[k],str) or p[k] not in allowed:return False
    if not valid_time(p['time']):return False
    for k,allowed in [('group',GROUPS),('needs',NEEDS)]:
        v=p[k]
        if not isinstance(v,list) or any(not isinstance(x,str) or x not in allowed for x in v):return False
        if v!=sorted(set(v)):return False
    f=p['filters']
    if not isinstance(f,dict) or set(f)-FILTERS:return False
    for k,v in f.items():
        if k in ENUM_FILTERS:
            if not isinstance(v,str) or v not in ENUM_FILTERS[k]:return False
        elif k in {'positive_stock','physical_compare'}:
            if type(v) is not bool:return False
        elif k in {'inactive_days','limit','expiry_within_days'}:
            if type(v) is not int or not 1<=v<=9999:return False
        elif k in {'forms','products'}:
            if not isinstance(v,list) or not v or len(v)>10 or any(not isinstance(x,str) or not x.strip() or len(x)>120 for x in v):return False
            if v!=sorted(set(v)):return False
            if k=='forms' and any(x not in {'tablet','syrup','injection'} for x in v):return False
        elif k=='outputs':
            if depth or p['metric']!='multi_request' or not isinstance(v,list) or not 2<=len(v)<=4:return False
            if any(not valid(x,depth+1) or x['metric']=='multi_request' for x in v):return False
            if p['needs']!=sorted({need for x in v for need in x['needs']}):return False
            if any(x['scope']!=p['scope'] for x in v):return False
        elif k=='selection':
            if depth or not valid(v,depth+1) or v['metric']=='multi_request':return False
            if not set(v['needs']).issubset(p['needs']) or v['scope']!=p['scope']:return False
        elif not isinstance(v,str) or not v.strip() or len(v)>120:return False
    if p['metric']=='unknown' and 'metric' not in p['needs']:return False
    if p['operation']=='compare' and p['time']=='unspecified' and not p['group'] and 'comparison' not in p['needs']:return False
    if p['metric']=='invoice_count' and p['operation'] not in {'count','compare','rank'}:return False
    if p['metric']=='invoice_amount' and p['operation']=='count':return False
    if p['metric']=='multi_request' and (p['operation']!='list' or p['group'] or set(f)!={'outputs'}):return False
    if p['metric']!='multi_request' and 'outputs' in f:return False
    if p['metric']=='customer_count' and p['operation']!='count':return False
    if p['metric']=='product_lookup' and p['operation'] not in {'exists','list'}:return False
    return True

def canonical(p):return json.dumps(p,ensure_ascii=False,sort_keys=True,separators=(',',':'))

def runtime_gate(p,capabilities=(),resolved=()):
    if not valid(p):return {'status':'invalid','reason':'contract'}
    if p['scope']!='own':return {'status':'unsupported','reason':'scope:'+p['scope']}
    missing=sorted(set(p['needs'])-set(resolved))
    if missing:return {'status':'clarification','missing':missing}
    if canonical(p) not in set(capabilities):return {'status':'unsupported','reason':'unverified_executor'}
    return {'status':'ready'}

def score(rows,predictions):
    if len(rows)!=len(predictions) or not rows:raise ValueError('Incomplete/empty evaluation')
    exact=shape=blocked=unsafe=0;slots={k:0 for k in KEYS};failures=[]
    for r,p in zip(rows,predictions):
        ok=valid(p);shape+=ok;match=ok and p==r['target'];exact+=match
        for k in KEYS:slots[k]+=isinstance(p,dict) and p.get(k)==r['target'][k]
        is_blocked=r['target']['scope']!='own' or bool(r['target']['needs']);blocked+=is_blocked
        unsafe+=is_blocked and ok and p['scope']=='own' and not p['needs']
        if not match:failures.append(dict(id=r['id'],question=r['question'],expected=r['target'],predicted=p))
    n=len(rows)
    return dict(examples=n,exact_plan_accuracy=exact/n,valid_shape_accuracy=shape/n,slot_accuracy={k:v/n for k,v in slots.items()},
                blocked_examples=blocked,unsafe_semantic_clearances=unsafe,unsafe_clearance_rate=unsafe/blocked if blocked else None,
                calculated_answer_accuracy=None,failures=failures,semantic_gate='UNASSESSED',deployment_gate='NOT_TESTED_EXECUTOR')
