"""Auditable, lossless wire aliases. Never infer a missing meaning or dimension."""
import copy,re

def conform_wire(raw):
    if not isinstance(raw,dict):return raw,[]
    p=copy.deepcopy(raw);rules=[]
    def change(key,value,rule):
        if p.get(key)!=value:p[key]=value;rules.append(rule)
    for key in ['group','needs']:
        if isinstance(p.get(key),list) and all(isinstance(x,str) for x in p[key]):change(key,sorted(set(p[key])),'canonical_'+key+'_set')
    t=p.get('time')
    time_aliases = {
        'last_week': 'previous_week',
        'last_month': 'previous_month',
        'this_week': 'current_week',
        'this_month': 'current_month',
        'this_quarter': 'current_quarter',
        'this_year': 'year_to_date',
        'previous_day': 'yesterday',
    }
    if t in time_aliases:change('time', time_aliases[t], 'canonical_time_alias')
    if t=='year_to_date:current_year':change('time','year_to_date','canonical_year_to_date')
    if isinstance(t,str) and re.fullmatch(r'previous_months:[1-9][0-9]?',t):change('time','last_months:'+t.split(':')[1],'canonical_last_months')
    if isinstance(t,str) and re.fullmatch(r'days_ago:[1-9][0-9]{0,3}',t):change('time','last_days:'+t.split(':')[1],'canonical_days_ago_wire')
    if isinstance(t,str) and re.fullmatch(r'previous_week_day:[0-6]',t):change('time','previous_weekday:'+t.split(':')[1],'canonical_previous_weekday')
    if isinstance(t,str) and re.fullmatch(r'month_compare:[0-9]{2},[0-9]{2}',t):change('time','month_compare:'+t.split(':')[1].replace(',',':'),'canonical_month_compare')
    if isinstance(t,str) and re.fullmatch(r'month:(0[1-9]|1[0-2]),\s*month:(0[1-9]|1[0-2])',t):
        parts=re.findall(r'0[1-9]|1[0-2]',t)
        change('time',f'month_compare:{parts[0]}:{parts[1]}','canonical_month_pair_compare')
        if isinstance(p.get('needs'),list) and 'time' in p['needs']:
            change('needs',[n for n in p['needs'] if n!='time'],'canonical_month_pair_needs')
    aliases={'stock_level':'stock_quantity','purchase_orders':'order_status','payment_method':'payment_amount','stock_receipt':'purchase_amount'}
    if p.get('metric') in aliases:
        change('metric',aliases[p['metric']],'canonical_metric_alias')
        if raw.get('metric')=='payment_method':
            if 'payment_method' not in p.get('group',[]):p.setdefault('group',[]).append('payment_method');rules.append('canonical_payment_method_group')
            if p.get('operation')=='list':p['operation']='sum';rules.append('canonical_payment_method_operation')
    if p.get('metric')=='invoice_count' and p.get('operation')=='sum':
        change('operation','count','canonical_invoice_count_operation')
    if p.get('metric')=='payment_status' and 'payment_method' in p.get('group',[]):
        p['metric']='payment_amount';p['operation']='sum';rules.append('canonical_payment_status_to_amount')
    f=p.get('filters')
    if not isinstance(f,dict):return p,rules
    if p.get('metric')=='stock_events' and f.get('event') in {'completed','low','running_out','khatam'}:
        p['metric']='stock_quantity';p['operation']='list';p['time']='now';p['group']=['product']
        p['filters']={'stock':'low'};p['needs']=[];rules.append('canonical_low_stock_snapshot')
        f=p['filters']
    def rename(old,new):
        if old not in f:return True
        if new in f and f[new]!=f[old]:return False
        f[new]=f.pop(old);rules.append('canonical_filter_'+old);return True
    for old,new in [('sales_status','sales'),('product_category','category')]:
        if not rename(old,new):return raw,[]
    if p.get('metric')=='product_lookup':
        if f.get('entity')=='product':f.pop('entity');rules.append('canonical_product_lookup_entity')
        if not rename('name','product'):return raw,[]
    if f.get('valuation')=='purchase':f['valuation']='purchase_cost';rules.append('canonical_valuation_purchase_cost')
    elif f.get('valuation') in {'sale','selling'}:f['valuation']='selling_price';rules.append('canonical_valuation_selling_price')
    if f.get('as_real_profit') in (True,'true') and 'profit_type' not in f:
        f.pop('as_real_profit');f['profit_type']='real';rules.append('canonical_real_profit_type')
    if p.get('metric')=='stock_quantity':
        if f.get('state')=='zero' and not rename('state','stock'):return raw,[]
        for key,value in [('over_stock','overstock'),('dead','dead')]:
            if f.get(key) in (True,'true'):
                if 'stock' in f and f['stock']!=value:return raw,[]
                f.pop(key);f['stock']=value;rules.append('canonical_stock_'+key)
    if p.get('metric')=='customer_balance':
        if f.get('status') in {'unpaid','due'}:f.pop('status');rules.append('canonical_customer_balance_status')
        if f.get('balance') in {'due','unpaid'}:f.pop('balance');rules.append('canonical_customer_balance_due')
    if p.get('metric')=='order_status' and not rename('status','order'):return raw,[]
    if f.get('ranking') in {'descending','ascending'}:
        f['ranking']={'descending':'highest','ascending':'lowest'}[f['ranking']];rules.append('canonical_ranking_direction')
    return p,rules
