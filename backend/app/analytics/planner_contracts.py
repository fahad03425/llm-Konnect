"""Planner wire conformance, request/averaging contracts, rejected-plan recovery, and response rendering."""
import copy
from datetime import datetime, time, timedelta
import re
from zoneinfo import ZoneInfo


# ---------------------------------------------------------------------------
# Wire conformance (merged from planner_conformance.py)
# ---------------------------------------------------------------------------

def conform_wire(raw):
    """Auditable, lossless wire aliases. Never infer a missing meaning or dimension."""
    if not isinstance(raw, dict):
        return raw, []
    p = copy.deepcopy(raw)
    rules = []

    def change(key, value, rule):
        if p.get(key) != value:
            p[key] = value
            rules.append(rule)

    for key in ['group', 'needs']:
        if isinstance(p.get(key), list) and all(isinstance(x, str) for x in p[key]):
            change(key, sorted(set(p[key])), 'canonical_' + key + '_set')
    t = p.get('time')
    time_aliases = {
        'last_week': 'previous_week',
        'last_month': 'previous_month',
        'this_week': 'current_week',
        'this_month': 'current_month',
        'this_quarter': 'current_quarter',
        'this_year': 'year_to_date',
        'previous_day': 'yesterday',
    }
    if t in time_aliases:
        change('time', time_aliases[t], 'canonical_time_alias')
    if t == 'year_to_date:current_year':
        change('time', 'year_to_date', 'canonical_year_to_date')
    if isinstance(t, str) and re.fullmatch(r'previous_months:[1-9][0-9]?', t):
        change('time', 'last_months:' + t.split(':')[1], 'canonical_last_months')
    if isinstance(t, str) and re.fullmatch(r'days_ago:[1-9][0-9]{0,3}', t):
        change('time', 'last_days:' + t.split(':')[1], 'canonical_days_ago_wire')
    if isinstance(t, str) and re.fullmatch(r'previous_week_day:[0-6]', t):
        change('time', 'previous_weekday:' + t.split(':')[1], 'canonical_previous_weekday')
    if isinstance(t, str) and re.fullmatch(r'month_compare:[0-9]{2},[0-9]{2}', t):
        change('time', 'month_compare:' + t.split(':')[1].replace(',', ':'), 'canonical_month_compare')
    if isinstance(t, str) and re.fullmatch(r'month:(0[1-9]|1[0-2]),\s*month:(0[1-9]|1[0-2])', t):
        parts = re.findall(r'0[1-9]|1[0-2]', t)
        change('time', f'month_compare:{parts[0]}:{parts[1]}', 'canonical_month_pair_compare')
        if isinstance(p.get('needs'), list) and 'time' in p['needs']:
            change('needs', [n for n in p['needs'] if n != 'time'], 'canonical_month_pair_needs')
    aliases = {'stock_level': 'stock_quantity', 'purchase_orders': 'order_status', 'payment_method': 'payment_amount', 'stock_receipt': 'purchase_amount'}
    if p.get('metric') in aliases:
        change('metric', aliases[p['metric']], 'canonical_metric_alias')
        if raw.get('metric') == 'payment_method':
            if 'payment_method' not in p.get('group', []):
                p.setdefault('group', []).append('payment_method')
                rules.append('canonical_payment_method_group')
            if p.get('operation') == 'list':
                p['operation'] = 'sum'
                rules.append('canonical_payment_method_operation')
    if p.get('metric') == 'invoice_count' and p.get('operation') == 'sum':
        change('operation', 'count', 'canonical_invoice_count_operation')
    if p.get('metric') == 'payment_status' and 'payment_method' in p.get('group', []):
        p['metric'] = 'payment_amount'
        p['operation'] = 'sum'
        rules.append('canonical_payment_status_to_amount')
    f = p.get('filters')
    if not isinstance(f, dict):
        return p, rules
    if p.get('metric') == 'stock_events' and f.get('event') in {'completed', 'low', 'running_out', 'khatam'}:
        p['metric'] = 'stock_quantity'
        p['operation'] = 'list'
        p['time'] = 'now'
        p['group'] = ['product']
        p['filters'] = {'stock': 'low'}
        p['needs'] = []
        rules.append('canonical_low_stock_snapshot')
        f = p['filters']

    def rename(old, new):
        if old not in f:
            return True
        if new in f and f[new] != f[old]:
            return False
        f[new] = f.pop(old)
        rules.append('canonical_filter_' + old)
        return True

    for old, new in [('sales_status', 'sales'), ('product_category', 'category')]:
        if not rename(old, new):
            return raw, []
    if p.get('metric') == 'product_lookup':
        if f.get('entity') == 'product':
            f.pop('entity')
            rules.append('canonical_product_lookup_entity')
        if not rename('name', 'product'):
            return raw, []
    if f.get('valuation') == 'purchase':
        f['valuation'] = 'purchase_cost'
        rules.append('canonical_valuation_purchase_cost')
    elif f.get('valuation') in {'sale', 'selling'}:
        f['valuation'] = 'selling_price'
        rules.append('canonical_valuation_selling_price')
    if f.get('as_real_profit') in (True, 'true') and 'profit_type' not in f:
        f.pop('as_real_profit')
        f['profit_type'] = 'real'
        rules.append('canonical_real_profit_type')
    if p.get('metric') == 'stock_quantity':
        if f.get('state') == 'zero' and not rename('state', 'stock'):
            return raw, []
        for key, value in [('over_stock', 'overstock'), ('dead', 'dead')]:
            if f.get(key) in (True, 'true'):
                if 'stock' in f and f['stock'] != value:
                    return raw, []
                f.pop(key)
                f['stock'] = value
                rules.append('canonical_stock_' + key)
    if p.get('metric') == 'customer_balance':
        if f.get('status') in {'unpaid', 'due'}:
            f.pop('status')
            rules.append('canonical_customer_balance_status')
        if f.get('balance') in {'due', 'unpaid'}:
            f.pop('balance')
            rules.append('canonical_customer_balance_due')
    if p.get('metric') == 'order_status' and not rename('status', 'order'):
        return raw, []
    if f.get('ranking') in {'descending', 'ascending'}:
        f['ranking'] = {'descending': 'highest', 'ascending': 'lowest'}[f['ranking']]
        rules.append('canonical_ranking_direction')
    return p, rules


# ---------------------------------------------------------------------------
# Aggregation / averaging contract (merged from aggregation_contract.py)
# ---------------------------------------------------------------------------

DIMENSIONS = {
    'day': r'(?:per day|per date|daily|day wise|date wise|har din|har tareekh|by day|by date)',
    'month': r'(?:per month|monthly|month wise|har mahin[ae]|by month)',
    'product': r'(?:per product|per medicine|product wise|har product|har dawa|by product)',
    'category': r'(?:per category|category wise|har category|by category)',
    'company': r'(?:per company|company wise|har company|by company)',
    'cashier': r'(?:per cashier|cashier wise|har cashier|by cashier)',
    'supplier': r'(?:per supplier|supplier wise|har supplier|by supplier)',
    'unit': r'(?:per unit|unit wise|har unit|by unit)',
}

RECORDS = {
    'invoice_amount': r'(?:invoice|bill|receipt)s?',
    'sales_line_amount': r'(?:sales? line|line item)s?',
    'purchase_amount': r'(?:purchase invoice|purchase order)s?',
}


def _negated(before, after):
    return (
        re.search(r'\b(?:not|without|no)(?:\s+(?:a|an|the|by))?\s*$', before)
        or re.match(r'\s*(?:average\s+)?(?:nahin|nahi|naheen|mat)\b', after)
    )


def requested_average(question, metric):
    q = ' '.join(re.sub(r'[-_]', ' ', question.casefold()).split())
    if not re.search(r'\b(?:average|avg|ausat|aosat)\b', q):
        return None
    groups = []
    for dimension, pattern in DIMENSIONS.items():
        for match in re.finditer(r'\b' + pattern + r'\b', q):
            before = q[max(0, match.start() - 16) : match.start()]
            after = q[match.end() : match.end() + 28]
            if _negated(before, after):
                continue
            groups.append(dimension)
    has_records = metric in RECORDS and any(
        not _negated(q[max(0, m.start() - 16) : m.start()], q[m.end() : m.end() + 28])
        for m in re.finditer(r'\b' + RECORDS[metric] + r'\b', q)
    )
    if has_records:
        return dict(basis='recorded_rows', group=sorted(set(groups)))
    return dict(basis='unconfirmed', group=sorted(set(groups)))


def apply_confirmed_grain(plan, context):
    """Only bounded server-generated clarification values can modify grouping."""
    choice = context.get('aggregation_grain')
    if choice is None:
        return False
    if (
        plan.get('operation') != 'average'
        or plan.get('metric') not in RECORDS
        or not isinstance(choice, dict)
        or set(choice) != {'basis', 'group'}
        or choice['basis'] != 'recorded_rows'
        or not isinstance(choice['group'], list)
        or len(choice['group']) != len(set(choice['group']))
        or any(g not in DIMENSIONS for g in choice['group'])
    ):
        raise ValueError('Invalid confirmed averaging grain')
    plan['group'] = list(choice['group'])
    return True


def average_clarification(question, plan, context):
    if plan.get('scope') != 'own' or plan.get('operation') != 'average' or plan.get('metric') not in RECORDS:
        return None
    expected = requested_average(question, plan['metric'])
    from app.analytics.capability_engine import clarify, unsupported
    if context.get('average_basis') == 'period_totals':
        return unsupported('period_total_average_requires_verified_period_denominator_and_missing_period_policy')
    if expected is None:
        return None
    if expected['basis'] == 'unconfirmed' and context.get('average_basis') == 'recorded_rows':
        expected['basis'] = 'recorded_rows'
    if expected['basis'] == 'unconfirmed':
        return clarify(
            'average_basis',
            'Average ka denominator confirm karein: har recorded transaction ka amount, ya din/mahine ke totals ka average? Period totals ke liye missing din/mahine ki policy bhi chahiye.',
            [
                ('Recorded transactions ke amounts ka average', 'recorded_rows'),
                ('Din/mahine ke totals ka average; transaction average nahin', 'period_totals'),
            ],
        )
    if set(plan['group']) == set(expected['group']):
        return None
    labels = ', '.join(expected['group']) or 'poore selected period ka ek overall average'
    return clarify(
        'aggregation_grain',
        'Planner ki grouping aap ke requested average se match nahin karti. Kya recorded transactions ka average is grouping par chahiye: ' + labels + '?',
        [('Requested recorded-transaction average confirm karein', expected)],
    )


# ---------------------------------------------------------------------------
# Request contract (merged from request_contract.py)
# ---------------------------------------------------------------------------

def normalized(q):
    return ' '.join(re.sub(r'[-_]', ' ', q.casefold()).split())


def missing_measure(question):
    q = normalized(question)
    return bool(
        re.search(r'\b(?:total|hisaab|hisab|entries|records?|bana)\b', q)
        and not re.search(
            r'\b(?:sales?|purchases?|stock|invoices?|bills?|billing|quantity|units?|discounts?|tax(?:es)?|margin|costs?|revenue|sold|biki|bika|bikne|bikay|seller|buy|bought|khareed\w*|items?|products?|dawaiyan|dawa|dawai|medicines?|strips?|tablets?|packs?|bottles?|batches?|customers?|suppliers?|orders?|udhaar|due|balances?|profit|price|rate|expiry|expired|cash|payments?|returns?)\b',
            q,
        )
    )


def option(plan, label, rule, validate, context=None, **patch):
    p = copy.deepcopy(plan)
    p.update(patch)
    p['needs'] = sorted(set(p['needs']) - {'metric', 'definition'})
    return (label, dict(plan=p, context=context or {}, rule=rule)) if validate(p) else None


def apply_choice(plan, context, validate):
    choice = context.get('request_contract_choice')
    if choice is None:
        return plan
    if not isinstance(choice, dict) or set(choice) != {'plan', 'context', 'rule'} or not validate(choice['plan']):
        raise ValueError('Invalid confirmed request choice')
    if (
        choice['rule'] not in {'measure', 'billing_basis', 'activity', 'distinct', 'latest', 'record_max', 'period', 'group', 'intraday', 'payment', 'overall_total', 'stock_output'}
        or set(choice['context']) - {'calculation_kind', 'intraday_interval'}
    ):
        raise ValueError('Unknown request confirmation')
    context['confirmed_request_rules'] = sorted(set(context.get('confirmed_request_rules', [])) | {choice['rule']})
    context.update(choice['context'])
    return copy.deepcopy(choice['plan'])


def check(question, plan, context, validate):
    if plan.get('scope') != 'own':
        return None
    from app.analytics.capability_engine import clarify
    q = normalized(question)
    confirmed = context.get('confirmed_request_rules', [])
    if 'stock_output' not in confirmed and re.search(r'\bstock\b.*\b(?:haal|hal|health|overview)\b', q):
        specs = [
            ('Current native stock quantities', 'stock_quantity', 'sum'),
            ('Recorded minimum se kam products ki list', 'stock_quantity', 'list'),
            ('Current stock ke batch dates aur expiry report', 'expiry_batches', 'list'),
        ]
        choices = []
        for label, m, op in specs:
            filters = dict(plan['filters'])
            if op == 'list' and m == 'stock_quantity':
                filters['stock'] = 'low'
            item = option(plan, label, 'stock_output', validate, metric=m, operation=op, time='now', group=[], filters=filters)
            if item:
                choices.append(item)
        return clarify('request_contract_choice', 'Stock ke bare mein kaunsa report chahiye?', choices)
    if 'measure' not in confirmed and (missing_measure(q) or plan['metric'] == 'unknown' or 'metric' in plan['needs']):
        specs = [
            ('Recorded sales invoices ki raqam', 'invoice_amount', 'sum'),
            ('Recorded invoices ki tadaad', 'invoice_count', 'count'),
            ('Recorded sales lines ki raqam', 'sales_line_amount', 'sum'),
            ('Biki hui native quantities', 'sold_quantity', 'sum'),
            ('Recorded purchase invoices ki raqam', 'purchase_amount', 'sum'),
        ]
        choices = [option(plan, label, 'measure', validate, metric=m, operation=op) for label, m, op in specs]
        return clarify('request_contract_choice', 'Kis measure ka hisaab chahiye? Grouping ya entry ka lafz akela calculation define nahin karta.', [x for x in choices if x])
    if 'billing_basis' not in confirmed and re.search(r'\bbilling\b', q) and not re.search(r'\b(?:rupay|rupees?|raqam|amounts?|total|count|tadaad|number)\b', q):
        specs = [('Billing ki recorded raqam', 'invoice_amount', 'sum'), ('Invoices ki tadaad', 'invoice_count', 'count')]
        return clarify('request_contract_choice', 'Billing se raqam murad hai ya invoices ki tadaad?', [x for x in (option(plan, label, 'billing_basis', validate, metric=m, operation=op) for label, m, op in specs) if x])
    if 'billing_basis' not in confirmed and re.search(r'\b(?:billing|invoices?|bills?)\b', q) and plan['metric'] in {'invoice_amount', 'invoice_count'}:
        amount = bool(re.search(r'\b(?:rupay|rupees?|raqam|amounts?)\b', q))
        count = bool(re.search(r'\b(?:count|tadaad|number)\b', q))
        if amount != count:
            metric, op = ('invoice_amount', 'sum') if amount else ('invoice_count', 'count')
            if plan['metric'] != metric:
                item = option(plan, 'Recorded invoice ' + ('amount' if amount else 'count'), 'billing_basis', validate, metric=metric, operation=op)
                return clarify('request_contract_choice', 'Amount aur count ki request plan se match nahin karti. Confirm karein:', [item] if item else [])
    desired = None
    rule = None
    label = None
    extra = {}
    filters = copy.deepcopy(plan['filters'])
    if re.search(r'\b(?:sold|bechi|biki|bech[ae]|nikl[aiy]+)\b', q) and plan['metric'] == 'stock_quantity':
        rule = 'activity'
        label = 'Biki hui native quantity ka total; current stock nahin'
        desired = dict(metric='sold_quantity', operation='sum', group=[])
    elif re.search(r'\b(?:distinct|unique|alag)\b', q) and re.search(r'\bproducts?\b', q) and re.search(r'\b(?:sold|bike|bikay|biki)\b', q):
        rule = 'distinct'
        label = 'Period mein bikne walay distinct product IDs ki tadaad; never-sold ya quantity total nahin'
        filters.pop('sales', None)
        filters['distinct'] = 'product'
        desired = dict(metric='sold_quantity', operation='count', group=[], filters=filters)
        extra = {'calculation_kind': 'distinct_sold_products'}
    elif re.search(r'\b(?:last|latest|aakhri|akhri)\s+purchase\b', q) and re.search(r'\b(?:kab|date|tareekh)\b', q) and plan['time'] in {'unspecified', 'now', 'all'}:
        rule = 'latest'
        label = 'Sab se latest recorded purchase date; largest purchase amount nahin'
        desired = dict(metric='purchase_amount', operation='list', group=[], time='all')
        extra = {'calculation_kind': 'latest_purchase_date'}
    elif re.search(r'\b(?:largest|biggest|bara|bari)\s+(?:single\s+)?(?:bill|invoice)\b', q):
        rule = 'record_max'
        label = 'Selected period ke aik sab se baray recorded invoice ka amount; grouped total nahin'
        desired = dict(metric='invoice_amount', operation='max', group=[])
        extra = {'calculation_kind': 'invoice_record_max'}
    if desired is not None and rule not in confirmed:
        equal = all(plan[k] == v for k, v in desired.items())
        if equal:
            context.update(extra)
        else:
            item = option(plan, label, rule, validate, context=extra, **desired)
            return clarify('request_contract_choice', 'Request aur planner ki calculation match nahin karti. Yeh maqsad confirm karein:', [item] if item else [])
    if 'intraday' not in confirmed and re.search(r'\b(?:baje|hours?|:\d\d)\b', q) and re.search(r'\b(?:aaj|today)\b', q) and re.search(r'\b(?:kitne|count|number)\b.*\b(?:bills|invoices)\b', q):
        match = re.search(r'\b(\d{1,2})(?::(\d{2}))?\s*(?:se|to)\s*(\d{1,2})(?::(\d{2}))?', q)
        if match:
            h1, m1, h2, m2 = [int(x or 0) for x in match.groups()]
            if re.search(r'\b(?:dopahar|afternoon)\b', q) and h2 < 12:
                h2 += 12
            if 0 <= h1 < h2 <= 23 and m1 < 60 and m2 < 60:
                day_val = datetime.now(ZoneInfo('Asia/Karachi')).date()
                interval = [datetime.combine(day_val, time(h, m), ZoneInfo('Asia/Karachi')).isoformat() for h, m in [(h1, m1), (h2, m2)]]
                desired = dict(metric='invoice_count', operation='count', group=[], time='today')
                item = option(
                    plan,
                    'Invoices count: ' + interval[0] + ' se ' + interval[1] + ' se pehle tak',
                    'intraday',
                    validate,
                    context=dict(calculation_kind='intraday_invoice_count', intraday_interval=interval),
                    **desired,
                )
                return clarify('request_contract_choice', 'Time window aur invoice count confirm karein:', [item] if item else [])
    from app.analytics.planner_request_constraints import explicit_period
    requested = explicit_period(question)
    if requested and plan['metric'] in {'invoice_amount', 'invoice_count', 'sales_line_amount', 'sold_quantity', 'purchase_amount'} and plan['time'] not in {'unspecified', requested} and 'period' not in confirmed:
        item = option(plan, 'Requested period: ' + requested, 'period', validate, time=requested)
        return clarify('request_contract_choice', 'Requested period aur plan mein conflict hai. Kya yeh period use karna hai?', [item] if item else [])
    groups = []
    patterns = dict(DIMENSIONS, month=r'(?:per month|monthly|month wise|by month|mahine ke hisaab|mahine ke hisab)')
    for dimension, pattern in patterns.items():
        if any(not _negated(q[max(0, m.start() - 16) : m.start()], q[m.end() : m.end() + 28]) for m in re.finditer(r'\b' + pattern + r'\b', q)):
            groups.append(dimension)
    groups = sorted(set(groups))
    if plan['metric'] in {'invoice_amount', 'invoice_count', 'sales_line_amount', 'sold_quantity'} and re.search(r'\bcash\b', q) and plan['filters'].get('payment_method') != 'cash' and 'payment' not in confirmed:
        filters = dict(plan['filters'], payment_method='cash')
        item = option(plan, 'Sirf verified recorded cash payment-method records', 'payment', validate, filters=filters)
        return clarify('request_contract_choice', 'Cash condition plan mein missing ya mukhtalif hai. Confirm karein:', [item] if item else [])
    if plan['metric'] in {'sold_quantity', 'stock_quantity'} and re.search(r'\b(?:strips?|tablets?|bottles?|packs?)\b', q) and not re.search(r'\b(?:native|unconverted)\b', q):
        basis = context.get('requested_unit_basis')
        if basis == 'conversion_required':
            from app.analytics.capability_engine import unsupported
            return unsupported('verified historical/native unit conversion policy required; no pack conversion assumed')
        if basis != 'native_separate':
            return clarify(
                'requested_unit_basis',
                'Requested dispensing unit aur recorded pack unit ek hi cheez nahin ho saktay. Kaunsa output chahiye?',
                [
                    ('Recorded native quantities, har unit alag; conversion nahin', 'native_separate'),
                    ('Requested tablets/strips mein conversion; verified policy zaroori', 'conversion_required'),
                ],
            )
        context['quantity_basis'] = 'separate'
    if not groups and plan['group'] and re.search(r'\btotal\b', q) and plan['operation'] in {'sum', 'count'} and 'overall_total' not in confirmed:
        item = option(plan, 'Overall total, native quantity units alag; per-product/day breakdown nahin', 'overall_total', validate, group=[])
        return clarify('request_contract_choice', 'Total maanga gaya hai lekin plan breakdown deta hai. Confirm karein:', [item] if item else [])
    if groups and groups != sorted(plan['group']) and plan['operation'] != 'average' and 'group' not in confirmed:
        item = option(plan, 'Requested grouping: ' + ', '.join(groups), 'group', validate, group=groups)
        return clarify('request_contract_choice', 'Breakdown ki grouping plan se mukhtalif hai. Confirm karein:', [item] if item else [])
    return None


# ---------------------------------------------------------------------------
# Rejected-plan recovery (merged from rejected_plan.py)
# ---------------------------------------------------------------------------

def clarification(question, raw, validate):
    options = []
    if (
        isinstance(raw, dict)
        and set(raw) == {'metric', 'operation', 'time', 'group', 'filters', 'scope', 'needs'}
        and raw.get('metric') == 'unknown'
        and raw.get('scope') == 'own'
        and isinstance(raw.get('needs'), list)
        and all(isinstance(n, str) for n in raw['needs'])
    ):
        outcome = check(question, raw, {}, validate)
        if outcome and outcome.get('clarification', {}).get('options'):
            return outcome
    if (
        isinstance(raw, dict)
        and set(raw) == {'metric', 'operation', 'time', 'group', 'filters', 'scope', 'needs'}
        and raw.get('metric') == 'expiry_batches'
        and raw.get('operation') == 'list'
        and raw.get('scope') == 'own'
        and raw.get('time') == 'now'
        and raw.get('group') == []
        and isinstance(raw.get('filters'), dict)
        and isinstance(raw.get('needs'), list)
    ):
        filters = raw['filters']
        bad = [k for k in filters if re.fullmatch(r'expiry:(?:near|earliest|expired)', k)]
        if len(bad) == 1 and not set(filters) - {'product', 'positive_stock', 'limit', 'distinct', bad[0]}:
            n = filters[bad[0]]
            if type(n) is int and 1 <= n <= 100:
                base = copy.deepcopy(raw)
                base['filters'].pop(bad[0])
                counts = {int(next(g for g in m.groups() if g)) for m in re.finditer(r'\b(?:top|first)\s+(\d{1,3})\b|\b(\d{1,3})\s+batches\b', question, re.I)}
                if re.search(r'\b(?:next|agle|aglay|agly)\s+\d+\s+(?:days|din)\b', question, re.I):
                    return generic(raw)
                if len(counts) > 1:
                    return generic(raw)
                existing = filters.get('limit')
                requested = next(iter(counts), existing)
                if existing is not None and requested != existing:
                    return generic(raw)
                if requested is not None and not 1 <= requested <= 100:
                    return generic(raw)
                for mode in ['earliest', 'near']:
                    p = copy.deepcopy(base)
                    p['filters']['expiry'] = mode
                    if requested is not None:
                        p['filters']['limit'] = requested
                    if mode == 'earliest':
                        if requested is not None and requested != n:
                            continue
                        p['filters']['limit'] = n
                        label = f'Abhi stock mein sab se pehle expire honay walay {n} batches; {n} din ki window nahin'
                    else:
                        p['filters']['expiry_within_days'] = n
                        label = f'Abhi stock mein aglay {n} din ke andar expire honay walay batches'
                        if requested is not None:
                            label += f'; maximum {requested} batches'
                    p['filters']['positive_stock'] = True
                    if validate(p):
                        options.append(dict(label=label, value=p))
    if len(options) >= 2:
        return dict(
            status='clarify',
            reasons=['rejected_plan_requires_confirmation'],
            clarification=dict(
                slot='rejected_expiry_meaning',
                question='Planner ka expiry plan invalid tha; abhi koi calculation nahin hui. Kaunsa maqsad confirm karte hain?',
                options=options,
                numeric=False,
            ),
        )
    return generic(raw)


def generic(raw):
    missing = sorted({'metric', 'operation', 'time', 'group', 'filters', 'scope', 'needs'} - set(raw)) if isinstance(raw, dict) else []
    hint = ('Plan mein ' + ', '.join(missing) + ' missing hain. ') if missing else 'Planner ki calculation ya conditions valid contract se match nahin kartin. '
    return dict(
        status='clarify',
        reasons=['rejected_plan_requires_rephrasing'],
        clarification=dict(
            slot='rejected_plan_rephrase',
            question=hint + 'Sawal dobara likhein: kis cheez ka total/list, kaunsi tareekh, aur kaunsa product? Koi hisaab execute nahin hua.',
            options=[],
            numeric=False,
        ),
    )


def confirmed_prediction(raw, text, choice, validate):
    if not validate(choice):
        raise ValueError('Recovery choice no longer satisfies the frozen plan contract')
    return dict(
        raw_plan=copy.deepcopy(raw),
        raw_plan_valid=False,
        invalid_raw_plan=copy.deepcopy(raw),
        raw_response_text=text,
        repaired_plan=copy.deepcopy(choice),
        confirmed_recovery_plan=copy.deepcopy(choice),
        repair_rules=[],
        plan_origin='user_confirmed_recovery',
        actual_model_inference=False,
        recovery_confirmed=True,
    )


# ---------------------------------------------------------------------------
# Planner response rendering (merged from planner_response.py)
# ---------------------------------------------------------------------------

QUESTIONS = {
    'purchase_definition': (
        'Purchase se kya murad hai?\n'
        '1) Source mein recorded purchase total aur us ki purchase date\n'
        '2) Received stock ki value\n'
        '3) Supplier payments\n'
        'Option ka number (1, 2 ya 3) dein.'
    ),
    'product_sales_definition': (
        'Product sales se kya murad hai?\n'
        '1) Har product ki biki hui quantity (packs aur units)\n'
        '2) Har product ki total sales raqam (revenue)\n'
        'Option ka number (1 ya 2) dein.'
    ),
    'sales_definition': (
        'Sales se kya murad hai?\n'
        '1) Invoices ki total raqam (Grand Total)\n'
        '2) Sales lines ki total raqam (Sub Total)\n'
        'Option ka number (1 ya 2) dein.'
    ),
    'selection_scope': 'Tamam selected records chahiye ya ek specific date range? Selection confirm karein.',
    'inventory_grain': 'Inventory rows, distinct product identifiers, ya batches chahiye?',
    'time': 'Kis date range ka hisaab chahiye? (Misal: aaj, kal, is mahine, pichlay 30 din, ya tamam selected records)',
    'year': 'Is tareekh ya mahine ka saal kya hai?',
    'unit': 'Quantity kis unit mein chahiye: tablets, packs, ya koi aur unit?',
    'threshold': 'Low stock ki numeric limit kya hai?',
    'time_boundary': 'Near expiry ke liye kitne din ka interval chahiye? (Misal: 30 din, 60 din, 90 din)',
    'entity': 'Kis product, customer ya supplier ki baat ho rahi hai? Naam ya ID batayein.',
    'metric': 'Kis cheez ka report chahiye: raqam, tadaad, stock ya koi aur measure?',
    'definition': 'Is calculation ki business definition confirm karein.',
    'classification': 'Records ko kis category se group ya filter karna hai?',
}

QUESTIONS_EN = {
    'purchase_definition': (
        'How would you like to calculate purchases?\n'
        '1) Recorded purchase total by purchase date\n'
        '2) Received stock value\n'
        '3) Supplier payments\n'
        'Please reply with 1, 2, or 3.'
    ),
    'product_sales_definition': (
        'What would you like to see for product sales?\n'
        '1) Sold quantity of each product (packs and units)\n'
        '2) Total sales revenue of each product\n'
        'Please reply with 1 or 2.'
    ),
    'sales_definition': (
        'How would you like to calculate total sales?\n'
        '1) Total invoice amount (Grand Total)\n'
        '2) Total sales line items amount (Sub Total)\n'
        'Please reply with 1 or 2.'
    ),
    'selection_scope': 'Do you want to include all selected records or a specific date range?',
    'inventory_grain': 'Would you like to view inventory rows, unique products, or batches?',
    'time': 'Which time period would you like to check? (e.g., today, yesterday, this month, last 30 days, or all records)',
    'year': 'Which year should be used for this date or month?',
    'unit': 'Which unit would you like to filter by (e.g., tablets, packs, bottles)?',
    'threshold': 'What numeric threshold should be used for low stock?',
    'time_boundary': 'How many days ahead should be checked for near-expiry items? (e.g., 30 days, 60 days, 90 days)',
    'entity': 'Which specific product, customer, or supplier are you looking for?',
    'metric': 'Which measure do you need: sales amount, quantity, invoice count, or stock?',
    'definition': 'Please clarify how you would like this metric calculated.',
    'classification': 'Which category or grouping should be applied to the records?',
}

REASON_MESSAGES_EN = {
    'scope': 'This question asks about external or market-wide data outside your pharmacy database.',
    'metric_not_supported_by_executor': 'This specific metric or calculation is not yet supported for the selected data source.',
    'select_registered_Asaan_sales_source': 'Please select a valid sales database or table in Data Scope to run this query.',
    'select_mapped_database_and_tables': 'Please select the relevant database tables in Data Scope to run this calculation.',
    'select_sales_invoice_table': 'Sales invoice table is not included in the current Data Scope.',
    'select_sales_line_tables': 'Sales line-item tables are not included in the current Data Scope.',
    'select_purchase_order_table': 'Purchase order table is not included in the current Data Scope.',
    'source_table_empty': 'The selected table contains no records.',
}

REASON_MESSAGES_UR = {
    'scope': 'Yeh sawal aap ke pharmacy database se bahar (market ya external data) ke mutabiq hai.',
    'metric_not_supported_by_executor': 'Selected data source mein yeh specific metric abhi supported nahin hai.',
    'select_registered_Asaan_sales_source': 'Is hisaab ke liye Data Scope mein relevant database ya table select karein.',
    'select_mapped_database_and_tables': 'Is calculation ke liye Data Scope mein mutalliqah tables select karein.',
    'select_sales_invoice_table': 'Data Scope mein sales invoice table shamil nahin hai.',
    'select_sales_line_tables': 'Data Scope mein sales line tables shamil nahin hain.',
    'select_purchase_order_table': 'Data Scope mein purchase order table shamil nahin hai.',
    'source_table_empty': 'Selected table mein koi records maujood nahin hain.',
}


def response(execution, language='ur'):
    status = execution['status']
    reasons = list(execution.get('reasons', []))
    output = dict(action=status, reasons=reasons)
    questions_map = QUESTIONS_EN if language == 'en' else QUESTIONS
    reason_map = REASON_MESSAGES_EN if language == 'en' else REASON_MESSAGES_UR
    if status == 'answer':
        output.update(result=execution['result'], source_ids=execution.get('source_ids', []), provenance=execution.get('provenance', {}))
    elif status == 'clarify':
        default_q = 'Please specify: ' if language == 'en' else 'Wazahat karein: '
        output['questions'] = [dict(requirement=reason, question=questions_map.get(reason, default_q + reason.replace('_', ' '))) for reason in reasons]
    elif status == 'unsupported':
        custom = [reason_map[r] for r in reasons if r in reason_map]
        if custom:
            output['message'] = ' '.join(custom)
        else:
            output['message'] = 'The selected data source does not support this calculation.' if language == 'en' else 'Selected data source is calculation ko support nahin karta.'
    elif status == 'unavailable':
        custom = [reason_map[r] for r in reasons if r in reason_map]
        if custom:
            output['message'] = ' '.join(custom)
        else:
            output['message'] = 'Required records are not available in the selected data source.' if language == 'en' else 'Selected source mein required records available nahin hain.'
    elif status == 'replan_required':
        output['message'] = 'The requested filter or grouping conflicts with the query plan. Please rephrase your question.' if language == 'en' else 'Selected scope ya filter mein conflict hai. Sawal dobara wazeh likhein.'
    else:
        output['message'] = 'Could not complete the calculation due to invalid or missing source values.' if language == 'en' else 'Source data mein kami ki wajah se calculation mukammal nahin ho saki.'
    return output
