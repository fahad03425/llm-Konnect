"""Conservative repairs for explicit slots; no status promotion or inferred periods.

The model remains responsible for intent. This module corrects only literal
periods and redundant balance grouping with a directly stated scalar total.
Unknown expressions remain subject to semantic validation in the service.
"""
from copy import deepcopy
import re

PERIOD_RULES = (
    ('current_month', r'\b(?:pehli tareekh se aaj|month ke start se)\b'),
    ('today', r'\b(?:aaj|today)\b'),
    ('yesterday', r'\b(?:kal|yesterday)\b'),
    ('current_calendar_week', r'\b(?:is haftay|is hafte|this week|is monday se)\b'),
    ('previous_calendar_week', r'\b(?:pichlay haftay|pichle hafte|last week|previous week)\b'),
    ('current_month', r'\b(?:is mahine|is mahinay|this month|mahine bhar)\b'),
    ('previous_calendar_month', r'\b(?:pichlay mahine|pichle mahine|last month|previous month)\b'),
)

def repair_explicit_slots(question, original):
    plan=deepcopy(original); changes=[]
    if plan.get('status')!='ready':return plan,changes
    q=' '.join(question.casefold().split())
    comparing=plan.get('calculation')=='sales.compare_periods'
    # Month-to-date contains today; choose the compound expression first.
    periods={period for period,pattern in PERIOD_RULES if re.search(pattern,q)}
    if re.search(PERIOD_RULES[0][1],q):periods.discard('today')
    # A future "kal" is tomorrow, which the current catalog cannot encode.
    future=bool(re.search(r'\b(?:hoga|hogi|honay|aayega|aayegi|tomorrow)\b',q))
    custom=bool(re.search(r'\b(?:first|pehli)\s+\d+|\b\d+\s*(?:tareekh|tareekhon)|\b(?:se ab tak|to now)\b',q))
    if len(periods)==1 and not comparing and not future and not custom:
        period=next(iter(periods))
        if plan.get('period')!=period:
            plan.update(period=period,days=None,comparison_period=None)
            changes.append('explicit_period')
    product_breakdown=any(g.get('table')=='sales.tbl_22' and g.get('field')=='PRODUCT_NAME' for g in plan.get('group_by',[]))
    if plan.get('calculation')=='sales.invoice_total' and product_breakdown and re.search(r'\b(?:medicine|product|dawa)\s+wise\b',q) and re.search(r'\b(?:sale|sales|revenue)\b',q) and not re.search(r'\b(?:invoice|bill|grand)\b',q):
        # A product belongs to an invoice line. Header GRAND_TOTAL cannot be
        # attributed separately to every medicine in the same invoice.
        plan['calculation']='sales.line_subtotal';changes.append('product_sales_line_measure')
    if plan.get('calculation') in {'balances.customer','balances.supplier'}:
        breakdown=bool(re.search(r'\b(?:wise|har|each|per|by|alag|hisab|hisaab)\b',q))
        if re.search(r'\b(?:total|kul|overall|kitna paisa|kitni amount)\b',q) and not breakdown and plan.get('group_by'):
            plan['group_by']=[];changes.append('scalar_balance_total')
    return plan,changes
