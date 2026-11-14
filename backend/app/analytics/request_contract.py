"""Bounded request/plan checks; user confirmation precedes source reads."""
import copy,re

def normalized(q):return ' '.join(re.sub(r'[-_]',' ',q.casefold()).split())

def missing_measure(question):
    q=normalized(question)
    return bool(re.search(r'\b(?:total|hisaab|hisab|entries|records?|bana)\b',q) and not re.search(r'\b(?:sales?|purchases?|stock|invoices?|bills?|billing|quantity|units?|discounts?|tax(?:es)?|margin|costs?|revenue|sold|biki|bika|bikne|bikay|seller|buy|bought|khareed\w*|items?|products?|dawaiyan|dawa|dawai|medicines?|strips?|tablets?|packs?|bottles?|batches?|customers?|suppliers?|orders?|udhaar|due|balances?|profit|price|rate|expiry|expired|cash|payments?|returns?)\b',q))

def option(plan,label,rule,validate,context=None,**patch):
    p=copy.deepcopy(plan);p.update(patch);p['needs']=sorted(set(p['needs'])-{'metric','definition'})
    return (label,dict(plan=p,context=context or {},rule=rule)) if validate(p) else None

def apply_choice(plan,context,validate):
    choice=context.get('request_contract_choice')
    if choice is None:return plan
    if not isinstance(choice,dict) or set(choice)!={'plan','context','rule'} or not validate(choice['plan']):raise ValueError('Invalid confirmed request choice')
    if choice['rule'] not in {'measure','billing_basis','activity','distinct','latest','record_max','period','group','intraday','payment','overall_total','stock_output'} or set(choice['context'])-{'calculation_kind','intraday_interval'}:raise ValueError('Unknown request confirmation')
    context['confirmed_request_rules']=sorted(set(context.get('confirmed_request_rules',[]))|{choice['rule']})
    context.update(choice['context'])
    return copy.deepcopy(choice['plan'])

def check(question,plan,context,validate):
    if plan.get('scope')!='own':return None
    from app.analytics.capability_engine import clarify
    q=normalized(question);confirmed=context.get('confirmed_request_rules',[])
    if 'stock_output' not in confirmed and re.search(r'\bstock\b.*\b(?:haal|hal|health|overview)\b',q):
        specs=[('Current native stock quantities','stock_quantity','sum'),('Recorded minimum se kam products ki list','stock_quantity','list'),('Current stock ke batch dates aur expiry report','expiry_batches','list')]
        choices=[]
        for label,m,op in specs:
            filters=dict(plan['filters'])
            if op=='list' and m=='stock_quantity':filters['stock']='low'
            item=option(plan,label,'stock_output',validate,metric=m,operation=op,time='now',group=[],filters=filters)
            if item:choices.append(item)
        return clarify('request_contract_choice','Stock ke bare mein kaunsa report chahiye?',choices)
    if 'measure' not in confirmed and (missing_measure(q) or plan['metric']=='unknown' or 'metric' in plan['needs']):
        specs=[('Recorded sales invoices ki raqam','invoice_amount','sum'),('Recorded invoices ki tadaad','invoice_count','count'),('Recorded sales lines ki raqam','sales_line_amount','sum'),('Biki hui native quantities','sold_quantity','sum'),('Recorded purchase invoices ki raqam','purchase_amount','sum')]
        choices=[option(plan,label,'measure',validate,metric=m,operation=op) for label,m,op in specs]
        return clarify('request_contract_choice','Kis measure ka hisaab chahiye? Grouping ya entry ka lafz akela calculation define nahin karta.',[x for x in choices if x])
    if 'billing_basis' not in confirmed and re.search(r'\bbilling\b',q) and not re.search(r'\b(?:rupay|rupees?|raqam|amounts?|total|count|tadaad|number)\b',q):
        specs=[('Billing ki recorded raqam','invoice_amount','sum'),('Invoices ki tadaad','invoice_count','count')]
        return clarify('request_contract_choice','Billing se raqam murad hai ya invoices ki tadaad?',[x for x in (option(plan,label,'billing_basis',validate,metric=m,operation=op) for label,m,op in specs) if x])
    if 'billing_basis' not in confirmed and re.search(r'\b(?:billing|invoices?|bills?)\b',q) and plan['metric'] in {'invoice_amount','invoice_count'}:
        amount=bool(re.search(r'\b(?:rupay|rupees?|raqam|amounts?)\b',q));count=bool(re.search(r'\b(?:count|tadaad|number)\b',q))
        if amount!=count:
            metric,op=('invoice_amount','sum') if amount else ('invoice_count','count')
            if plan['metric']!=metric:
                item=option(plan,'Recorded invoice '+('amount' if amount else 'count'),'billing_basis',validate,metric=metric,operation=op)
                return clarify('request_contract_choice','Amount aur count ki request plan se match nahin karti. Confirm karein:',[item] if item else [])
    # Explicit request evidence constrains a model plan; contradictions are
    # confirmed, never silently repaired. Source roles still govern execution.
    desired=None;rule=None;label=None;extra={};filters=copy.deepcopy(plan['filters'])
    if re.search(r'\b(?:sold|bechi|biki|bech[ae]|nikl[aiy]+)\b',q) and plan['metric']=='stock_quantity':
        rule='activity';label='Biki hui native quantity ka total; current stock nahin'
        desired=dict(metric='sold_quantity',operation='sum',group=[])
    elif re.search(r'\b(?:distinct|unique|alag)\b',q) and re.search(r'\bproducts?\b',q) and re.search(r'\b(?:sold|bike|bikay|biki)\b',q):
        rule='distinct';label='Period mein bikne walay distinct product IDs ki tadaad; never-sold ya quantity total nahin'
        filters.pop('sales',None);filters['distinct']='product'
        desired=dict(metric='sold_quantity',operation='count',group=[],filters=filters)
        extra={'calculation_kind':'distinct_sold_products'}
    elif re.search(r'\b(?:last|latest|aakhri|akhri)\s+purchase\b',q) and re.search(r'\b(?:kab|date|tareekh)\b',q) and plan['time'] in {'unspecified','now','all'}:
        rule='latest';label='Sab se latest recorded purchase date; largest purchase amount nahin'
        desired=dict(metric='purchase_amount',operation='list',group=[],time='all')
        extra={'calculation_kind':'latest_purchase_date'}
    elif re.search(r'\b(?:largest|biggest|bara|bari)\s+(?:single\s+)?(?:bill|invoice)\b',q):
        rule='record_max';label='Selected period ke aik sab se baray recorded invoice ka amount; grouped total nahin'
        desired=dict(metric='invoice_amount',operation='max',group=[])
        extra={'calculation_kind':'invoice_record_max'}
    if desired is not None and rule not in confirmed:
        equal=all(plan[k]==v for k,v in desired.items())
        if equal:context.update(extra)
        else:
            item=option(plan,label,rule,validate,context=extra,**desired)
            return clarify('request_contract_choice','Request aur planner ki calculation match nahin karti. Yeh maqsad confirm karein:',[item] if item else [])
    if 'intraday' not in confirmed and re.search(r'\b(?:baje|hours?|:\d\d)\b',q) and re.search(r'\b(?:aaj|today)\b',q) and re.search(r'\b(?:kitne|count|number)\b.*\b(?:bills|invoices)\b',q):
        match=re.search(r'\b(\d{1,2})(?::(\d{2}))?\s*(?:se|to)\s*(\d{1,2})(?::(\d{2}))?',q)
        if match:
            from datetime import datetime,time,timedelta
            from zoneinfo import ZoneInfo
            h1,m1,h2,m2=[int(x or 0) for x in match.groups()]
            if re.search(r'\b(?:dopahar|afternoon)\b',q) and h2<12:h2+=12
            if 0<=h1<h2<=23 and m1<60 and m2<60:
                day=datetime.now(ZoneInfo('Asia/Karachi')).date()
                interval=[datetime.combine(day,time(h,m),ZoneInfo('Asia/Karachi')).isoformat() for h,m in [(h1,m1),(h2,m2)]]
                desired=dict(metric='invoice_count',operation='count',group=[],time='today')
                item=option(plan,'Invoices count: '+interval[0]+' se '+interval[1]+' se pehle tak','intraday',validate,
                    context=dict(calculation_kind='intraday_invoice_count',intraday_interval=interval),**desired)
                return clarify('request_contract_choice','Time window aur invoice count confirm karein:',[item] if item else [])
    from app.analytics.planner_request_constraints import explicit_period
    requested=explicit_period(question)
    if requested and plan['metric'] in {'invoice_amount','invoice_count','sales_line_amount','sold_quantity','purchase_amount'} and plan['time'] not in {'unspecified',requested} and 'period' not in confirmed:
        item=option(plan,'Requested period: '+requested,'period',validate,time=requested)
        return clarify('request_contract_choice','Requested period aur plan mein conflict hai. Kya yeh period use karna hai?',[item] if item else [])
    from app.analytics.aggregation_contract import DIMENSIONS,_negated
    groups=[]
    patterns=dict(DIMENSIONS,month=r'(?:per month|monthly|month wise|by month|mahine ke hisaab|mahine ke hisab)')
    for dimension,pattern in patterns.items():
        if any(not _negated(q[max(0,m.start()-16):m.start()],q[m.end():m.end()+28]) for m in re.finditer(r'\b'+pattern+r'\b',q)):groups.append(dimension)
    groups=sorted(set(groups))
    if plan['metric'] in {'invoice_amount','invoice_count','sales_line_amount','sold_quantity'} and re.search(r'\bcash\b',q) and plan['filters'].get('payment_method')!='cash' and 'payment' not in confirmed:
        filters=dict(plan['filters'],payment_method='cash')
        item=option(plan,'Sirf verified recorded cash payment-method records','payment',validate,filters=filters)
        return clarify('request_contract_choice','Cash condition plan mein missing ya mukhtalif hai. Confirm karein:',[item] if item else [])
    if plan['metric'] in {'sold_quantity','stock_quantity'} and re.search(r'\b(?:strips?|tablets?|bottles?|packs?)\b',q) and not re.search(r'\b(?:native|unconverted)\b',q):
        basis=context.get('requested_unit_basis')
        if basis=='conversion_required':
            from app.analytics.capability_engine import unsupported
            return unsupported('verified historical/native unit conversion policy required; no pack conversion assumed')
        if basis!='native_separate':return clarify('requested_unit_basis','Requested dispensing unit aur recorded pack unit ek hi cheez nahin ho saktay. Kaunsa output chahiye?', [('Recorded native quantities, har unit alag; conversion nahin','native_separate'),('Requested tablets/strips mein conversion; verified policy zaroori','conversion_required')])
        context['quantity_basis']='separate'
    if not groups and plan['group'] and re.search(r'\btotal\b',q) and plan['operation'] in {'sum','count'} and 'overall_total' not in confirmed:
        item=option(plan,'Overall total, native quantity units alag; per-product/day breakdown nahin','overall_total',validate,group=[])
        return clarify('request_contract_choice','Total maanga gaya hai lekin plan breakdown deta hai. Confirm karein:',[item] if item else [])
    if groups and groups!=sorted(plan['group']) and plan['operation']!='average' and 'group' not in confirmed:
        item=option(plan,'Requested grouping: '+', '.join(groups),'group',validate,group=groups)
        return clarify('request_contract_choice','Breakdown ki grouping plan se mukhtalif hai. Confirm karein:',[item] if item else [])
    return None
