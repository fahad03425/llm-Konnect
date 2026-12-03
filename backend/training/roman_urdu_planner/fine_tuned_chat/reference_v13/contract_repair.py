"""Explicit-request contract repair experiment. Never executes SQL.

No question IDs, saved predictions, gold plans or exact-question lookup tables.
Only set-valued lists are sorted; ordered multi-output lists retain order.
Each applied rule is logged. Raw model output must always be retained.
"""
import copy
import re
from v8_temporal_parser import parse_time

def canonical_sets(p):
    p=copy.deepcopy(p)
    if not isinstance(p,dict):return p
    for key in ['group','needs']:
        if isinstance(p.get(key),list) and all(isinstance(x,str) for x in p[key]):p[key]=sorted(set(p[key]))
    f=p.get('filters')
    if isinstance(f,dict):
        for key in ['products','forms']:
            if isinstance(f.get(key),list) and all(isinstance(x,str) for x in f[key]):f[key]=sorted(set(f[key]))
        if isinstance(f.get('outputs'),list):f['outputs']=[canonical_sets(x) for x in f['outputs']]
        if isinstance(f.get('selection'),dict):f['selection']=canonical_sets(f['selection'])
    return p

def repair(question,prediction):
    q=' '.join(question.casefold().split());p=canonical_sets(prediction);rules=['canonical_set_order'] if p!=prediction else []
    if not isinstance(p,dict) or set(p)!={'metric','operation','time','group','filters','scope','needs'}:return p,rules
    if not isinstance(p['filters'],dict) or not isinstance(p['needs'],list):return p,rules
    if re.search(r'\b(?:supplier|cashier|medicine|product) (?:wise|ke hisaab se).{0,8}\b(?:nahi|not)\b',q):return p,['abstain_negated_group']
    if re.search(r'\b(?:aaj|today|kal|yesterday).{0,5}\b(?:nahi|not)\b',q):return p,['abstain_negated_period']
    def has(pattern):return bool(re.search(pattern,q))
    def change(rule,**values):
        before=copy.deepcopy(p)
        p.update(values)
        if p!=before:rules.append(rule)
    def needs(add=(),remove=()):return sorted((set(p['needs'])-set(remove))|set(add))
    # Explicit user-approved business idiom. Clinical/patient/market context vetoes it.
    if has(r'\b(?:kaun si|kon si|kaunsi|konsi) (?:dawa|medicine)\b.{0,15}\bchal(?:ti| rahi| raha)?\b') and not has(r'\b(?:patient|mareez|doctor|treatment|ilaj|prescription|dose|infection|bukhar|market|bazaar|hospital)\b'):
        resolved=parse_time(question)
        change('approved_best_seller_idiom',metric='sold_quantity',operation='rank',time=resolved['code'] if resolved else 'unspecified',group=['product'],filters={'ranking':'highest'},scope='own',needs=['unit'] if resolved else ['time','unit'])
    # Nested requests are not edited by scalar rules. Explicit two-output cost/revenue is separately parsed.
    cost_revenue=has(r'\b(?:total )?cost\b') and has(r'\b(?:total )?revenue\b')
    if p['metric']=='multi_request' and not cost_revenue:return p,rules
    # Calendar recognition resolves time only; never resolves entity, policy or external data.
    time=parse_time(question)
    if has(r'\b(?:subah|morning|baje|dopahar|ke din \d+)\b'):time=None
    if p['operation']=='compare' and time and not time['code'].startswith('month_compare:'):time=None
    if p['time']=='now' and has(r'\b(?:abhi|live|is waqt|aaj ke waqt)\b') and time and time['code']=='today':time=None
    if time and time['code'].startswith(('month:','month_compare:')) and has(r'\b(?:is saal|isi saal|this year)\b'):time['year_explicit']=True
    if has(r'\bjanuary se (?:isi saal )?ab tak\b'):time={'code':'year_to_date','year_explicit':True}
    if not time:
        if has(r'\b(?:pichlay mahine ke aakhri 5 din|(?:last|final) 5 days of (?:previous|last) month)\b'):time={'code':'previous_month_last_5_days','year_explicit':True}
        elif has(r'\b(?:pichlay (\d+) calendar mahino|(?:last|past) (\d+) calendar months)\b'):
            m=re.search(r'\b(?:pichlay (\d+) calendar mahino|(?:last|past) (\d+) calendar months)\b',q)
            time={'code':'last_months:'+(m[1] or m[2]),'year_explicit':True}
        elif has(r'\bis saal ab tak\b|\bis saal january se ab tak\b|\bthis year so far\b|\byear to date\b'):time={'code':'year_to_date','year_explicit':True}
        elif has(r'\b(?:pichlay mahine|previous month|last month) ke (?:muqable|muqablay|versus|vs)\b') and has(r'\b(?:is mahine|this month|current month)\b'):time={'code':'current_month_vs_previous_month','year_explicit':True}
        elif has(r'\b(?:pichlay|past|last) (\d+) din\b') and not has(r'\b(?:aglay|next|expiry|overdue)\b'):
            time={'code':'last_days:'+re.search(r'\b(?:pichlay|past|last) (\d+) din\b',q)[1],'year_explicit':True}
        elif has(r'\b(?:abhi|now)\b') and has(r'\b(?:overdue|kharay log)\b'):time={'code':'now','year_explicit':True}
    if time and p['metric']!='multi_request':
        n=needs(remove=['time','year'] if time['year_explicit'] else ['time'])
        if not time['year_explicit']:n=sorted(set(n)|{'year'})
        change('explicit_period',time=time['code'],needs=n)
    # Unknown record type: generic record is not a licence to fabricate several outputs.
    unknown_record=has(r'\b(?:record|report)\b') and not has(r'\b(?:spelling|match|milta|likha hua|lookup)\b') and (has(r'(?:measure|metric|report ka type).{0,45}(?:nahi|unspecified|missing|decide nahi)') or (has(r'\b(?:ka record|record do)\b') and not has(r'\b(?:sale|sales|purchase|stock|billing|invoice|payment|profit)\b')))
    if unknown_record and p['scope']=='own':
        f=copy.deepcopy(p['filters']);f.pop('outputs',None)
        change('unknown_record_metric',metric='unknown',operation='list',group=[],filters=f,needs=needs(add=['metric'],remove=['definition']))
    # Explicit aggregation dimensions override model omission, not intrinsic row grain.
    group=[]
    for token,dimension in [('supplier','supplier'),('cashier','cashier'),('medicine','product'),('product','product'),('payment method','payment_method'),('category','category')]:
        if has(r'\b'+token+r'(?: ke)? (?:hisaab se|mutabiq|wise)\b') or has(r'\bhar '+token+r'\b') or has(r'\bby '+token+r'\b') or has(r'\bper '+token+r'\b') or has(r'\b(?:each|for each) '+token+r'\b'):group.append(dimension)
    coordinated=re.search(r'\b(supplier|cashier|medicine|product)(?: (?:aur|and) (supplier|cashier|medicine|product)) (?:ke )?(?:hisaab se|mutabiq|wise)\b',q)
    if not coordinated:
        coordinated=re.search(r'\bby (supplier|cashier|medicine|product) and (supplier|cashier|medicine|product)\b',q)
    if coordinated:group.extend('product' if x=='medicine' else x for x in coordinated.groups() if x)
    if group and p['metric']!='multi_request' and not unknown_record:
        if p['metric']=='stock_quantity' and (has(r'\bunit(?:s)?\b') or 'unit' in p['group']):group.append('unit')
        change('explicit_group',group=sorted(set(group)))
        if 'product' in group and p['metric']=='invoice_amount' and has(r'\b(?:sale|sales)\b'):change('product_revenue_grain',metric='sales_line_amount')
        if 'payment_method' in group and p['metric']=='sales_line_amount' and has(r'\bpayment\b'):change('payment_method_grain',metric='payment_amount')
    if p['metric'] in {'purchase_amount','invoice_amount','sales_line_amount','payment_amount'} and p['time']=='now' and not time and not has(r'\b(?:abhi|now|current|is waqt|aaj|kal|today|yesterday|mahine|haftay|din|week|month|day|year)\b'):
        change('transaction_period_missing',time='unspecified',needs=needs(add=['time']))
    # Price list intrinsic product rows are not GROUP BY requests.
    if p['metric']=='product_price' and p['operation']=='list' and has(r'\b(?:prices|price list|rates|medicine prices)\b') and not has(r'\b(?:wise|hisaab|mutabiq|har|average|mean|by|per)\b'):
        change('price_list_row_grain',group=[])
    # Stock transitions versus snapshots. Do not interpret explicit negated events.
    if has(r'\bstock\b') and has(r'\bzero\b') and has(r'\b(?:hua|hui|honay|pohancha|transition)\b') and not has(r'\b(?:nahi|not|agar|if)\b'):
        event='repeated_zero' if has(r'\b(?:baar baar|repeat|repeated)\b') else 'became_zero'
        f={k:v for k,v in p['filters'].items() if k not in ['stock','event']};f['event']=event
        change('stock_event_vs_snapshot',metric='stock_events',operation='list',group=[],filters=f)
    # Expired inventory follows the user-approved positive-stock business default.
    if has(r'\b(?:expired|expire ho chuki|expire ho gayi)\b') and has(r'\b(?:medicines|batches|inventory|stock|dawa)\b') and not has(r'\b(?:loss|nuksan|cost|value|valuation|raqam|qeemat|quantity|history|historical|zero|sold|biki|sale|not|nahi)\b'):
        f={k:v for k,v in p['filters'].items() if k not in ['stock','expiry']};f.update(expiry='expired',positive_stock=True)
        change('expired_remaining_inventory',metric='expiry_batches',operation='list',time='now',group=[],filters=f,needs=needs(remove=['entity','time']))
    if p['metric']=='expiry_loss' and has(r'\b(?:nuksan|loss)\b') and not has(r'\b(?:near|jald|aglay|next)\b'):
        f=copy.deepcopy(p['filters']);f.pop('expiry',None);change('loss_not_near_expiry',filters=f)
    # Near-expiry horizon explicitly missing. Never substitute now as a horizon.
    if has(r'\b(?:expiry jald|near expiry)\b') and has(r'\b(?:horizon|limit|kitne din|days)\b') and has(r'\b(?:nahi|unspecified|missing)\b'):
        f=copy.deepcopy(p['filters']);f['expiry']='near'
        if has(r'\b(?:baqi|bachi|remaining)\b'):f['positive_stock']=True
        change('missing_expiry_horizon',metric='expiry_batches',operation='list',time='unspecified',group=[],filters=f,needs=needs(add=['time'],remove=['threshold']))
    # Duplicate-payment detection is different from payment flow or payment method.
    if has(r'\b(?:duplicate|double|dobara|do baar)\b') and has(r'\bpayment\b|\bpayments\b') and not has(r'\b(?:not|nahi hui|single|sirf aik)\b'):
        f=copy.deepcopy(p['filters'])
        if not has(r'\b(?:cash|card|digital|method)\b'):f.pop('payment_method',None)
        if not has(r'\bcredit\b'):f.pop('payment_type',None)
        f['payment_state']='duplicate'
        n=needs(remove=['classification','definition'])
        if not time:n=sorted(set(n)|{'time'})
        change('duplicate_payment_check',metric='payment_status',operation='check',time=time['code'] if time else 'unspecified',group=['supplier'] if has(r'\bsupplier') else p['group'],filters=f,needs=n)
    if has(r'\boverdue\b') and has(r'\bcustomers?\b') and has(r'\b(?:abhi|current|now)\b'):
        change('overdue_current_status',metric='payment_status',operation='list',time='now',needs=needs(remove=['time']))
    # Customer debt is current balance, not money received.
    if (has(r'\b(?:customer|customers)\b') or has(r'\bwhich customer\b')) and has(r'\b(?:udhaar|outstanding|receivable|zimay|dues|unpaid|due)\b') and not has(r'\b(?:payment|paid|received|vasool|advance|supplier)\b'):
        rank=has(r'\b(?:sab se zyada|highest|top|rank|most)\b')
        f=copy.deepcopy(p['filters'])
        f.pop('status',None);f.pop('balance',None)
        if rank:f['ranking']='highest'
        change('customer_outstanding_balance',metric='customer_balance',operation='rank' if rank else 'sum',time='now',group=['customer'],filters=f,needs=needs(remove=['time','entity']))
    # Company inventory uses classification and retains unlike units separately.
    if has(r'\bcompany wise\b') and has(r'\b(?:inventory|stock)\b') and not has(r'\b(?:sale|sales|purchase)\b'):
        change('company_inventory_units',metric='stock_quantity',operation='sum',time='now',group=['company','unit'],needs=needs(add=['classification'],remove=['time']))
    if has(r'\b(?:brands|brand)\b') and has(r'\b(?:quantity|stock)\b') and not has(r'\b(?:sale|sales|sold|biki|purchase)\b'):
        change('brand_quantity_current_stock',metric='stock_quantity',operation='sum',time='now',group=['product','unit'],needs=needs(remove=['time']))
    # A specifically named account must survive extraction and identity resolution.
    match=re.search(r'([A-Z][A-Za-z0-9]*(?:\s+[A-Z][A-Za-z0-9]*){0,5})\s+ke account',question)
    if match and has(r'\bbalance\b'):
        f=copy.deepcopy(p['filters']);f['account']=match[1]
        change('named_account_resolution',metric='account_balance',operation='sum',time='now',group=[],filters=f,needs=needs(add=['definition','entity'],remove=['time']))
    # Explicit lack of comparison dates must not become a guessed period.
    if has(r'\b(?:compare|comparison)\b') and has(r'(?:din|dates|periods).{0,35}(?:nahi bataya|nahi di|missing|unspecified)'):
        n=needs(add=['comparison'],remove=['time'])
        if has(r'\b(?:billing|invoice|bills)\b'):change('comparison_measure',metric='invoice_amount')
        if has(r'\bmeasure\b') and has(r'\b(?:nahi|missing|unspecified)\b'):n=sorted(set(n)|{'metric'});change('missing_comparison_measure',metric='unknown')
        change('missing_comparison_dates',operation='compare',time='unspecified',needs=n)
    # Explicit gross qualifier is not generic profit.
    if p['metric']=='profit' and has(r'\bgross\b'):
        f=copy.deepcopy(p['filters']);f['profit_type']='gross';change('gross_profit_qualifier',filters=f)
    # Sales totals without product selectors are invoice revenue under the contract.
    if p['metric']=='sales_line_amount' and has(r'\b(?:revenue|sale)\b') and not p['group'] and not p['filters'] and not has(r'\b(?:medicine|product|dawa|cash|category|company)\b'):
        change('overall_sales_invoice_grain',metric='invoice_amount')
    if p['metric']=='sales_line_amount' and p['group']==['month'] and not p['filters'] and has(r'\brevenue\b'):
        change('overall_month_revenue',metric='invoice_amount')
    # Distinct purchasers are not visit counts; this does not count anonymous visitors.
    if has(r'\bcustomers?\b') and (has(r'\b(?:purchase ki|khareeda|unique|distinct)\b') or has(r'\b(?:how many|unique|distinct) customers\b')) and not has(r'\b(?:visits|visit|aaye|entered)\b') and has(r'\b(?:kitne|count|tadaad|ginti|how many)\b'):
        f=copy.deepcopy(p['filters']);f['distinct']='customer';change('distinct_purchasers',metric='customer_count',operation='count',filters=f)
    # Generic model self-consistency requirements can add blockers, never clear them.
    if p['metric']=='purchase_amount' and 'definition' not in p['needs']:
        change('purchase_definition_requirement',needs=needs(add=['definition']))
    if p['metric']=='unknown':change('unknown_metric_blocker',needs=needs(add=['metric']))
    if p['operation']=='compare' and p['time']=='unspecified' and not p['group']:change('comparison_blocker',needs=needs(add=['comparison']))
    if has(r'\b(?:stock|inventory)\b') and has(r'\b(?:kya haal|overall haal|overall situation)\b') and not has(r'\b(?:unit|threshold|zero|low|value|quantity|expiry|expired)\b'):
        change('vague_stock_definition',needs=needs(add=['definition']))
    if p['metric']=='multi_request':
        children=p['filters'].get('outputs',[])
        if isinstance(children,list) and all(isinstance(x,dict) for x in children):
            before=copy.deepcopy(p)
            for child in children:
                if child.get('metric')=='unknown' and isinstance(child.get('needs'),list):child['needs']=sorted(set(child['needs'])|{'metric'})
            if all(isinstance(x.get('needs'),list) for x in children):p['needs']=sorted({n for child in children for n in child['needs']})
            if p!=before:rules.append('nested_clarification_union')
    return canonical_sets(p),rules
