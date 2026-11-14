"""Request-to-plan averaging checks over semantic dimensions, never source names.

AVG(recorded invoices) and AVG(daily totals) have different denominators. A
syntactically valid grouped AVG must not silently substitute for either one.
Conflicts require a scope-bound user confirmation; raw model plans stay intact.
"""
import re

DIMENSIONS={
    'day':r'(?:per day|per date|daily|day wise|date wise|har din|har tareekh|by day|by date)',
    'month':r'(?:per month|monthly|month wise|har mahin[ae]|by month)',
    'product':r'(?:per product|per medicine|product wise|har product|har dawa|by product)',
    'category':r'(?:per category|category wise|har category|by category)',
    'company':r'(?:per company|company wise|har company|by company)',
    'cashier':r'(?:per cashier|cashier wise|har cashier|by cashier)',
    'supplier':r'(?:per supplier|supplier wise|har supplier|by supplier)',
    'unit':r'(?:per unit|unit wise|har unit|by unit)',
}
RECORDS={
    'invoice_amount':r'(?:invoice|bill|receipt)s?',
    'sales_line_amount':r'(?:sales? line|line item)s?',
    'purchase_amount':r'(?:purchase invoice|purchase order)s?',
}


def _negated(before,after):
    return (re.search(r'\b(?:not|without|no)(?:\s+(?:a|an|the|by))?\s*$',before)
        or re.match(r'\s*(?:average\s+)?(?:nahin|nahi|naheen|mat)\b',after))


def requested_average(question,metric):
    q=' '.join(re.sub(r'[-_]', ' ',question.casefold()).split())
    if not re.search(r'\b(?:average|avg|ausat|aosat)\b',q):return None
    # Negated grouping phrases cannot become positive grouping evidence.
    groups=[]
    for dimension,pattern in DIMENSIONS.items():
        for match in re.finditer(r'\b'+pattern+r'\b',q):
            before=q[max(0,match.start()-16):match.start()]
            after=q[match.end():match.end()+28]
            if _negated(before,after):continue
            groups.append(dimension)
    has_records=metric in RECORDS and any(not _negated(q[max(0,m.start()-16):m.start()],q[m.end():m.end()+28])
        for m in re.finditer(r'\b'+RECORDS[metric]+r'\b',q))
    if has_records:return dict(basis='recorded_rows',group=sorted(set(groups)))
    # Period-average language without an explicit record denominator remains
    # ambiguous: mean of records within a day != mean of daily totals.
    return dict(basis='unconfirmed',group=sorted(set(groups)))


def apply_confirmed_grain(plan,context):
    """Only bounded server-generated clarification values can modify grouping."""
    choice=context.get('aggregation_grain')
    if choice is None:return False
    if (plan.get('operation')!='average' or plan.get('metric') not in RECORDS
        or not isinstance(choice,dict) or set(choice)!={'basis','group'}
        or choice['basis']!='recorded_rows' or not isinstance(choice['group'],list)
        or len(choice['group'])!=len(set(choice['group']))
        or any(g not in DIMENSIONS for g in choice['group'])):
        raise ValueError('Invalid confirmed averaging grain')
    plan['group']=list(choice['group'])
    return True


def average_clarification(question,plan,context):
    if plan.get('scope')!='own' or plan.get('operation')!='average' or plan.get('metric') not in RECORDS:return None
    expected=requested_average(question,plan['metric'])
    from app.analytics.capability_engine import clarify,unsupported
    if context.get('average_basis')=='period_totals':
        return unsupported('period_total_average_requires_verified_period_denominator_and_missing_period_policy')
    if expected is None:return None
    if expected['basis']=='unconfirmed' and context.get('average_basis')=='recorded_rows':
        expected['basis']='recorded_rows'
    if expected['basis']=='unconfirmed':
        return clarify('average_basis',
            'Average ka denominator confirm karein: har recorded transaction ka amount, ya din/mahine ke totals ka average? Period totals ke liye missing din/mahine ki policy bhi chahiye.',
            [('Recorded transactions ke amounts ka average','recorded_rows'),
             ('Din/mahine ke totals ka average; transaction average nahin','period_totals')])
    if set(plan['group'])==set(expected['group']):return None
    labels=', '.join(expected['group']) or 'poore selected period ka ek overall average'
    return clarify('aggregation_grain',
        'Planner ki grouping aap ke requested average se match nahin karti. Kya recorded transactions ka average is grouping par chahiye: '+labels+'?',
        [('Requested recorded-transaction average confirm karein',expected)])
