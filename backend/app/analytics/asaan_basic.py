"""Additional scoped operations, separately tested from the frozen planner."""
import re
from datetime import date
from decimal import Decimal


def basic_calculation(question, tables, today):
    q = ' '.join(re.sub(r'[^a-z0-9\s]', '', question.casefold()).split())
    discount = bool(re.fullmatch(r'(?:aaj|aj|today) kitni dafa discount (?:lagaya gaya|laga|diya gaya)', q))
    quarter = bool(re.fullmatch(r'is quarter (?:mein|me) total kitne items (?:niklay|nikle|bikay|bike)', q))
    if not (discount or quarter):
        return None
    needed = {'sales.tbl_21', 'sales.tbl_22'}
    if not needed.issubset(tables):
        raise ValueError('Select sales invoice and sales item tables')
    start = today if discount else date(today.year, ((today.month-1)//3)*3+1, 1)
    headers = {r['ID']: r for r in tables['sales.tbl_21'] if start.isoformat() <= str(r.get('TIME_STAMP', ''))[:10] <= today.isoformat()}
    lines = [r for r in tables['sales.tbl_22'] if r.get('TRANSACTION_ID') in headers]
    if discount:
        if any('TOTAL_DISCOUNT' not in r for r in headers.values()) or any('DISCOUNT' not in r for r in lines):
            raise ValueError('Discount columns are missing')
        discounted = {r['ID'] for r in headers.values() if Decimal(str(r.get('TOTAL_DISCOUNT') or 0)) != 0}
        discounted.update(r['TRANSACTION_ID'] for r in lines if Decimal(str(r.get('DISCOUNT') or 0)) != 0)
        value = len(discounted)
        answer = f'Aaj {value} bills par recorded discount laga. Har bill aik dafa count hua; header ya item discount dono check hue.'
        metric = 'sales.discounted_invoice_count'
    else:
        groups = {}
        for r in lines:
            unit = str(r.get('UNIT_NAME') or 'unit unspecified')
            groups[unit] = groups.get(unit, Decimal(0)) + Decimal(str(r.get('QUANTITY') or 0))
            sub = Decimal(str(r.get('SUB_ITEMS') or 0))
            if sub:
                subunit = str(r.get('SUB_UNIT_NAME') or 'subunit unspecified')
                groups[subunit] = groups.get(subunit, Decimal(0)) + sub
        value = {unit: float(qty) for unit, qty in groups.items()}
        answer = 'Is quarter ab tak recorded sold quantities: ' + (', '.join(f'{qty:g} {unit}' for unit, qty in value.items()) or '0 (koi sales item record nahi)') + '. Mukhtalif units alag dikhaye gaye hain.'
        metric = 'sales.quarter_quantities_by_unit'
    answer += f' Date: {start} se {today}. Tamam recorded statuses shamil; returns adjust nahi kiye.'
    return {'answer': answer, 'values': {'status': 'ok', 'metric': metric, 'value': value, 'planner': 'asaan_basic_extension', 'pilot': True, 'qwen_called': False, 'plan': {'calculation': metric, 'date_from': str(start), 'date_to': str(today)}, 'read_only': True}, 'source_rows': []}
