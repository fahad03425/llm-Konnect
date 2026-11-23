"""Verified source bindings for recorded metrics, using the existing KPI engine.

These measures deliberately do not inherit canonical net-revenue/status rules.
Only trusted source mappings supply field names; model output never supplies SQL.
"""
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import math
import re

import pandas as pd

from app.analytics.engine import KPIEngine, KPISpec
from app.analytics.models import KPIResult, Provenance, unavailable


def _recorded_sum(df, filters, domain):
    provenance = Provenance(row_count=len(df), columns_used=['recorded_value'],
                            assumptions=['Recorded values; no status, tax or return reinterpretation'])
    try:
        values = [_decimal(x) for x in df['recorded_value']]
        total = float(sum(values, Decimal(0)))
        if not math.isfinite(total):raise ValueError('Non-finite aggregate')
    except (KeyError, ValueError, InvalidOperation, TypeError, OverflowError):
        return unavailable('recorded_sum', 'Recorded sum', 'native', 'sum(recorded_value)',
                           'Missing or non-finite recorded numeric value', provenance)
    return KPIResult('recorded_sum', 'Recorded sum', total, 'native',
                     'sum(recorded_value)', provenance)


# Same orchestrator and result contract as dashboard KPIs, with a separate registry
# so these explicit recorded-data measures do not change existing dashboard packs.
recorded_engine = KPIEngine(register_core=False)
recorded_engine.register(KPISpec('recorded_sum', 'Recorded sum', 'native',
    'Decimal sum of validated source values; no business-status assumptions', _recorded_sum))


def _decimal(value):
    if value is None or isinstance(value, bool):raise ValueError('Missing numeric value')
    result = Decimal(str(value))
    if not result.is_finite():raise ValueError('Non-finite value')
    return result


def aggregate(values):
    result = recorded_engine.compute('recorded_sum', pd.DataFrame({'recorded_value':values}))
    if not result.is_available:raise ValueError(result.reason)
    return result.value


def stop(status, *reasons):
    return dict(status=status, reasons=list(reasons))


def _headers(rows, date_field):
    headers = {}
    for row in rows:
        key = row.get('ID')
        if key is None or key in headers:raise ValueError('invoice_identity_not_unique')
        try:
            raw = str(row[date_field])
            # Date-only and ISO local timestamps are supported. Offset timestamps
            # require an explicit conversion policy instead of truncating the offset.
            if len(raw)>10:
                from datetime import datetime
                stamp = datetime.fromisoformat(raw)
                if stamp.tzinfo is not None:raise ValueError('Offset timestamp needs conversion')
            day = date.fromisoformat(raw[:10])
        except (KeyError, ValueError):raise ValueError('invalid_source_date_or_amount')
        headers[key] = (day, row)
    return headers


def _provenance(headers, interval, today, measure, matched, tables):
    days = [day for day, _ in headers.values()]
    return dict(reference_date=today.isoformat(), timezone='Asia/Karachi',
        date_range=[str(x) for x in interval] if interval else 'all selected records',
        date_bounds='start inclusive, end exclusive',
        available_date_range=[str(min(days)), str(max(days))] if days else None,
        match_status='matched_records' if matched else 'no_matching_records',
        matched_records=matched, source_table_rows={k:len(v) for k,v in tables.items()},
        calculator='KPIEngine.recorded_sum', measure=measure, monetary_currency='not independently verified',
        status_policy='all recorded statuses; not adjusted net sales or cash received',
        read_only=True, source_rows_capped=matched>100)


def required_source(plan):
    """Single allowlist shared by source loading and execution dispatch."""
    metric = plan['metric']
    if metric in {'stock_quantity', 'expiry_batches'}:return 'inventory', {'tbl_3','tbl_10'}
    if metric in {'sales_line_amount','sold_quantity'}:return 'sales', {'tbl_21','tbl_22'}
    if metric in {'invoice_amount','invoice_count'}:return 'sales', {'tbl_21'}
    if metric == 'purchase_amount':return 'inventory', {'tbl_14'}
    return None, set()


def execute_lines(p, tables, today, interval):
    quantity = p['metric']=='sold_quantity'
    if p['operation']!='sum':return stop('unsupported','sales_line_operation_not_mapped')
    if set(p['group'])-{'day','month','product','unit'}:return stop('unsupported','unmapped_group')
    if set(p['filters'])-{'product','unit'}:return stop('unsupported','unmapped_filter')
    required = {'sales.tbl_21','sales.tbl_22'}
    if not required.issubset(tables):return stop('unsupported','select_sales_invoice_and_line_tables')
    if not tables['sales.tbl_21'] or not tables['sales.tbl_22']:return stop('unavailable','source_table_empty')
    if sum(len(tables[k]) for k in required)>100000:return stop('blocked','source_budget')
    try:headers = _headers(tables['sales.tbl_21'], 'TIME_STAMP')
    except ValueError as exc:return stop('blocked',str(exc))
    groups = {}; sources = []; seen = set();bonuses={}
    native_bonus=any('RECORDED_BONUS_UNITS' in row for row in tables['sales.tbl_22'])
    effective_groups = list(p['group'])
    if quantity and 'unit' not in effective_groups:effective_groups.append('unit')
    norm = lambda v:' '.join(str(v).casefold().split())
    for row in tables['sales.tbl_22']:
        key = row.get('ID'); invoice = row.get('TRANSACTION_ID')
        if key is None or key in seen:return stop('blocked','sales_line_identity_not_unique')
        seen.add(key)
        if invoice not in headers:return stop('blocked','orphan_sales_line')
        day, _ = headers[invoice]
        if interval and not interval[0]<=day<interval[1]:continue
        if any(norm(row.get('PRODUCT_NAME') if k=='product' else row.get('UNIT_NAME'))!=norm(v)
               for k,v in p['filters'].items()):continue
        dimensions = dict(day=day.isoformat(), month=day.isoformat()[:7],
                          product=row.get('PRODUCT_NAME'), unit=row.get('UNIT_NAME'))
        if any(not str(dimensions[g] or '').strip() for g in effective_groups):return stop('blocked','missing_group_value')
        try:
            value = _decimal(row.get('QUANTITY') if quantity else row.get('SUB_TOTAL'))
            sub = _decimal(row.get('SUB_ITEMS')) if quantity else Decimal(0)
        except (ValueError, InvalidOperation):
            return stop('blocked','invalid_sales_line_quantity' if quantity else 'invalid_sales_line_amount')
        sub_unit = str(row.get('SUB_UNIT_NAME') or '').strip() if quantity else ''
        if quantity and sub and not sub_unit:return stop('blocked','missing_sub_unit')
        bucket = tuple(str(dimensions[g]) for g in effective_groups) + ((sub_unit,) if quantity else ())
        main_values, sub_values = groups.setdefault(bucket, ([], []))
        if len(groups)>1000:return stop('blocked','group_budget')
        main_values.append(value); sub_values.append(sub)
        if quantity and native_bonus:
            try:bonus=_decimal(row.get('RECORDED_BONUS_UNITS'))
            except (ValueError,InvalidOperation):return stop('blocked','invalid_bonus_quantity')
            bonuses.setdefault(bucket,[]).append(bonus)
        sources.append(dict(source_file=row.get('source_file','sql://sales/tbl_22'),
                            source_row=row.get('source_row'), label='Sales line '+str(key)))
    try:
        if effective_groups:
            result = dict(columns=effective_groups+(['sub_unit'] if quantity else [])+['value']+(['sub_quantity'] if quantity else []),
                rows=[list(k)+[aggregate(v[0])]+([aggregate(v[1])] if quantity else []) for k,v in sorted(groups.items())])
        else:result = dict(value=aggregate(groups[()][0]) if groups else None)
        if quantity and native_bonus:
            result['columns'].append('recorded_bonus_units')
            for row,key in zip(result['rows'],sorted(groups)):row.append(aggregate(bonuses[key]))
    except ValueError as exc:return stop('blocked',str(exc))
    measure = ('Recorded main QUANTITY and SUB_ITEMS, kept separate by unit; no package conversion. '
               'All recorded statuses and signed quantities included.' if quantity else
               'Sum of recorded sales-line SUB_TOTAL, dated by its invoice; all recorded statuses included. '
               'No extra tax, return or discount adjustment applied.')
    provenance = _provenance(headers,interval,today,measure,len(sources),tables)
    provenance.update(effective_group=effective_groups, quantity_policy='main and sub-units separate; no conversions' if quantity else None)
    if native_bonus:provenance['bonus_policy']='BonusUnits retained separately; never repurposed as sub-items or added to billed quantity'
    provenance['source_bindings']=dict(line_table='sales.tbl_22',invoice_table='sales.tbl_21',
        join='tbl_22.TRANSACTION_ID = tbl_21.ID',date_field='tbl_21.TIME_STAMP',
        value_fields=['QUANTITY','SUB_ITEMS'] if quantity else ['SUB_TOTAL'])
    return dict(status='answer', result=result, sources=sources[:100], source_count=len(sources),provenance=provenance)


def execute_headers(p, tables, today, interval, purchase=False):
    table, date_field, amount_field = ('inventory.tbl_14','SENT_DATE','TOTAL') if purchase else ('sales.tbl_21','TIME_STAMP','GRAND_TOTAL')
    if table not in tables:return stop('unsupported','select_purchase_order_table' if purchase else 'select_sales_invoice_table')
    if p['filters']:return stop('unsupported','unmapped_filter')
    if set(p['group'])-{'day','month'}:return stop('unsupported','unmapped_group')
    if not tables[table]:return stop('unavailable','source_table_empty')
    if len(tables[table])>100000:return stop('blocked','source_budget')
    try:headers = _headers(tables[table],date_field)
    except ValueError as exc:return stop('blocked',str(exc))
    groups = {}; sources = []
    for key,(day,row) in headers.items():
        if interval and not interval[0]<=day<interval[1]:continue
        try:amount = Decimal(1) if p['operation']=='count' else _decimal(row.get(amount_field))
        except (ValueError,InvalidOperation):return stop('blocked','invalid_source_date_or_amount')
        bucket = tuple(day.isoformat() if g=='day' else day.isoformat()[:7] for g in p['group'])
        groups.setdefault(bucket,[]).append(amount)
        if len(groups)>1000:return stop('blocked','group_budget')
        sources.append(dict(source_file=row.get('source_file','sql://'+table.replace('.','/')),
                            source_row=row.get('source_row'),label=('Purchase order ' if purchase else 'Invoice ')+str(key)))
    def summarize(values):
        if p['operation']=='count':return len(values)
        value = aggregate(values)
        return value/len(values) if p['operation']=='average' else value
    try:
        result = dict(columns=p['group']+['value'], rows=[list(k)+[summarize(v)] for k,v in sorted(groups.items())]) if p['group'] else dict(value=summarize(groups[()]) if groups else None)
    except ValueError as exc:return stop('blocked',str(exc))
    measure = ('Purchase order TOTAL dated by SENT_DATE, all recorded statuses; not received stock or payments.' if purchase else
               'Recorded GRAND_TOTAL across all recorded invoice statuses; not received cash or adjusted net revenue')
    provenance=_provenance(headers,interval,today,measure,len(sources),tables)
    provenance['source_bindings']=dict(table=table,date_field=date_field,
                                      value_field='ID' if p['operation']=='count' else amount_field)
    return dict(status='answer',result=result,sources=sources[:100],source_count=len(sources),provenance=provenance)


def is_english(text):
    if not text:return False
    words = re.findall(r'[a-zA-Z]+', str(text).casefold())
    if not words:return False
    # Distinct Roman Urdu vocabulary and markers that never occur in English queries
    ur_unique = {
        'mein', 'men', 'ki', 'ka', 'ke', 'ko', 'se', 'hai', 'hain', 'tha', 'thi', 
        'kya', 'kitna', 'kitni', 'kitne', 'kitnay', 'konsi', 'konsa', 'konse', 'biki', 'bik', 'bikri',
        'dawai', 'dawain', 'dawa', 'mahina', 'mahine', 'hafta', 'hafte', 'haftay', 'saal',
        'pichle', 'pichla', 'pichli', 'pichlay', 'aglay', 'agle', 'aaj', 'kal', 'parson',
        'batayein', 'batao', 'dikhao', 'bataiye', 'dekhna', 'tadaad', 'raqam', 'munafa', 
        'khareed', 'farokht', 'sari', 'sab', 'sirf', 'hisaab', 'maal', 'kharay', 'udhaar', 'dukaan', 
        'zara', 'chahiye', 'karein', 'karo', 'mujhe', 'humara', 'meri', 'mera', 'mere', 'kahan', 
        'kab', 'kaun', 'waghera', 'dafa', 'kuch', 'hoga', 'hogi', 'honge', 'gaya', 'gayi', 'gaye',
        'jo', 'nahi', 'nahin', 'kiye', 'unse', 'nikalo', 'kisi', 'kisko'
    }
    if any(w in ur_unique for w in words):
        return False
    return True


def _format_period(date_range, is_en=True):
    if not date_range or not isinstance(date_range, list) or len(date_range) < 2:
        return ''
    start_s, end_s = str(date_range[0]), str(date_range[1])
    try:
        start_d = date.fromisoformat(start_s[:10])
        end_d = date.fromisoformat(end_s[:10]) - timedelta(days=1)
        if start_d == end_d:
            return f"Period: {start_d.isoformat()}" if is_en else f"Tareekh: {start_d.isoformat()}"
        if start_d < end_d:
            return f"Period: {start_d.isoformat()} to {end_d.isoformat()}" if is_en else f"Muddat: {start_d.isoformat()} se {end_d.isoformat()}"
    except ValueError:
        pass
    return f"Period: {start_s} to {end_s}" if is_en else f"Muddat: {start_s} se {end_s}"


def _format_cell(val, col_name='', metric=''):
    if val is None or val == '':
        return '—'
    if isinstance(val, bool):
        return 'Yes' if val else 'No'
    if isinstance(val, (int, float)):
        fval = float(val)
        id_cols = {'product_id', 'stock_record_id', 'purchase_id', 'account_id', 'id'}
        int_cols = {
            'quantity_native', 'recorded_quantity', 'sub_quantity', 'sub_items_native',
            'recorded_sub_quantity', 'recorded_stock', 'reorder_level', 'deficit',
            'active_sales_days', 'shared_invoices', 'distinct_product_count',
            'recorded_bonus_units'
        }
        pct_cols = {'change_percent'}
        if col_name in id_cols:
            return str(int(round(fval))) if fval.is_integer() else str(val)
        if col_name in pct_cols or (col_name == 'value' and metric == 'margin'):
            return f"{fval:,.2f}%"
        if col_name in int_cols or (col_name == 'value' and metric in {'sold_quantity', 'stock_quantity', 'invoice_count', 'customer_count'}):
            return f"{int(round(fval)):,}" if fval.is_integer() else f"{fval:,.2f}"
        if fval.is_integer() and col_name not in {'value', 'recorded_amount', 'recorded_balance', 'previous_recorded', 'current_recorded', 'change'}:
            return f"{int(round(fval)):,}"
        return f"{fval:,.2f}"
    return str(val)


def render_result(outcome, plan, language=None):
    """Deterministic presentation: no model can change a computed number."""
    if language is None:
        language = outcome.get('language') or plan.get('response_language') or ('en' if is_english(outcome.get('question','')) else 'ur')
    is_en = (language == 'en')
    result = outcome['result']; provenance = outcome['provenance']
    metric = plan.get('metric', '')
    is_count = (
        metric in {'invoice_count', 'customer_count'}
        or plan.get('operation') == 'count'
        or provenance.get('calculation_kind') in {'distinct_sold_products', 'intraday_invoice_count'}
    )
    if provenance.get('match_status')=='no_matching_records':
        text = 'No matching records found for the selected period and filters.' if is_en else 'Selected period aur filters ke mutabiq koi matching record nahin mila.'
    elif 'value' in result:
        if is_en:
            purchase_label = 'Total Purchases' if provenance.get('source_contract') else 'Purchase Orders Total'
            sold_label = 'Distinct Products Sold' if (plan.get('filters',{}).get('distinct')=='product' or provenance.get('calculation_kind')=='distinct_sold_products') else 'Total Sold Quantity'
            operation = str(plan.get('operation') or 'sum').lower()
            if operation in {'avg', 'average', 'mean'}:
                label = {
                    'sales_line_amount': 'Average Sales Line Amount',
                    'invoice_amount': 'Average Invoice Amount',
                    'purchase_amount': 'Average Purchase Amount',
                    'profit': 'Average Profit',
                    'cost_amount': 'Average Cost',
                    'discount_amount': 'Average Discount',
                    'tax_collected': 'Average Tax',
                    'payment_amount': 'Average Payment Amount',
                    'sold_quantity': 'Average Sold Quantity',
                    'stock_quantity': 'Average Stock Quantity',
                    'stock_value': 'Average Stock Value',
                }.get(metric, f"Average {metric.replace('_', ' ').title()}")
            elif operation in {'min', 'max'}:
                prefix = 'Minimum' if operation == 'min' else 'Maximum'
                base_name = {
                    'sales_line_amount': 'Sales Line Amount',
                    'invoice_amount': 'Invoice Amount',
                    'purchase_amount': 'Purchase Amount',
                    'profit': 'Profit',
                    'cost_amount': 'Cost',
                    'discount_amount': 'Discount',
                    'tax_collected': 'Tax',
                    'payment_amount': 'Payment Amount',
                    'sold_quantity': 'Sold Quantity',
                    'stock_quantity': 'Stock Quantity',
                    'stock_value': 'Stock Value',
                }.get(metric, metric.replace('_', ' ').title())
                label = f"{prefix} {base_name}"
            else:
                label = {
                    'sales_line_amount': 'Total Sales Revenue',
                    'invoice_amount': 'Total Invoice Revenue',
                    'invoice_count': 'Invoice Count',
                    'sold_quantity': sold_label,
                    'purchase_amount': purchase_label,
                    'customer_count': 'Unique Customers',
                    'stock_value': 'Stock Valuation',
                    'profit': 'Gross Profit',
                    'margin': 'Gross Margin',
                    'cost_amount': 'Total Cost',
                    'customer_balance': 'Customer Balance',
                    'supplier_balance': 'Supplier Balance',
                    'discount_amount': 'Total Discount',
                    'tax_collected': 'Total Tax',
                    'stock_quantity': 'Total Stock Quantity',
                    'payment_amount': 'Total Payment Amount',
                }.get(metric, 'Result')
            value = result['value']
            if value is None:
                formatted = 'No matching records'
            elif isinstance(value, bool):
                formatted = 'Yes' if value else 'No'
            elif is_count:
                formatted = f"{int(round(float(value))):,}"
            elif metric == 'margin':
                formatted = f"{float(value):,.2f}%"
            elif isinstance(value, (int, float)) and float(value).is_integer() and metric in {'sold_quantity', 'stock_quantity'}:
                formatted = f"{int(round(float(value))):,}"
            else:
                formatted = f"{float(value):,.2f}"
            text = f"**{label}:** {formatted}"
        else:
            purchase_label = 'Total Purchase Raqam' if provenance.get('source_contract') else 'Purchase Orders ki Raqam'
            sold_label = 'Mukhtalif Biki Hui Dawaiyan' if (plan.get('filters',{}).get('distinct')=='product' or provenance.get('calculation_kind')=='distinct_sold_products') else 'Total Biki Hui Miqdar'
            operation = str(plan.get('operation') or 'sum').lower()
            if operation in {'avg', 'average', 'mean'}:
                label = {
                    'sales_line_amount': 'Ausat Sales Line Raqam',
                    'invoice_amount': 'Ausat Invoice Raqam',
                    'purchase_amount': 'Ausat Purchase Raqam',
                    'profit': 'Ausat Munafa',
                    'cost_amount': 'Ausat Laagat (Cost)',
                    'discount_amount': 'Ausat Discount',
                    'tax_collected': 'Ausat Tax',
                    'payment_amount': 'Ausat Payment Raqam',
                    'sold_quantity': 'Ausat Biki Hui Miqdar',
                    'stock_quantity': 'Ausat Stock Miqdar',
                    'stock_value': 'Ausat Stock Value',
                }.get(metric, 'Ausat Natija')
            elif operation in {'min', 'max'}:
                prefix = 'Kam Az Kam' if operation == 'min' else 'Zyada Se Zyada'
                base_name = {
                    'sales_line_amount': 'Sales Line Raqam',
                    'invoice_amount': 'Invoice Raqam',
                    'purchase_amount': 'Purchase Raqam',
                    'profit': 'Munafa',
                    'cost_amount': 'Laagat (Cost)',
                    'discount_amount': 'Discount',
                    'tax_collected': 'Tax',
                    'payment_amount': 'Payment Raqam',
                    'sold_quantity': 'Biki Hui Miqdar',
                    'stock_quantity': 'Stock Miqdar',
                    'stock_value': 'Stock Value',
                }.get(metric, 'Natija')
                label = f"{prefix} {base_name}"
            else:
                label = {
                    'sales_line_amount': 'Total Sales Raqam',
                    'invoice_amount': 'Total Invoice Raqam',
                    'invoice_count': 'Invoices ki Tadaad',
                    'sold_quantity': sold_label,
                    'purchase_amount': purchase_label,
                    'customer_count': 'Unique Customers',
                    'stock_value': 'Stock ki Value',
                    'profit': 'Gross Munafa',
                    'margin': 'Gross Margin',
                    'cost_amount': 'Total Laagat (Cost)',
                    'customer_balance': 'Customer Balance',
                    'supplier_balance': 'Supplier Balance',
                    'discount_amount': 'Total Discount',
                    'tax_collected': 'Total Tax',
                    'stock_quantity': 'Total Stock Miqdar',
                    'payment_amount': 'Total Payment Raqam',
                }.get(metric, 'Natija')
            value = result['value']
            if value is None:
                formatted = 'Koi matching record nahin mila'
            elif isinstance(value, bool):
                formatted = 'Haan' if value else 'Nahin'
            elif is_count:
                formatted = f"{int(round(float(value))):,}"
            elif metric == 'margin':
                formatted = f"{float(value):,.2f}%"
            elif isinstance(value, (int, float)) and float(value).is_integer() and metric in {'sold_quantity', 'stock_quantity'}:
                formatted = f"{int(round(float(value))):,}"
            else:
                formatted = f"{float(value):,.2f}"
            text = f"**{label}:** {formatted}"
    elif 'columns' in result:
        val_label_en = 'Quantity' if metric in {'sold_quantity', 'stock_quantity'} else ('Margin (%)' if metric == 'margin' else ('Count' if is_count else 'Amount'))
        val_label_ur = 'Miqdar' if metric in {'sold_quantity', 'stock_quantity'} else ('Margin (%)' if metric == 'margin' else ('Tadaad' if is_count else 'Raqam'))
        labels_en = {
            'day': 'Date', 'month': 'Month', 'product': 'Product', 'name': 'Product',
            'product_id': 'Product ID', 'stock_record_id': 'Record ID',
            'unit': 'Unit', 'native_unit': 'Unit', 'sub_unit': 'Sub-Unit',
            'value': val_label_en, 'sub_quantity': 'Sub-Units',
            'sub_items_native': 'Sub-Units', 'recorded_sub_quantity': 'Sub-Units',
            'quantity_native': 'Quantity', 'recorded_quantity': 'Quantity',
            'recorded_stock': 'In Stock', 'reorder_level': 'Reorder Level', 'deficit': 'Shortfall',
            'batch': 'Batch', 'recorded_batch_number': 'Batch',
            'expiry': 'Expiry Date', 'expiry_date': 'Expiry Date',
            'active_sales_days': 'Active Sales Days',
            'recorded_bonus_units': 'Bonus Units', 'supplier': 'Supplier', 'cashier': 'Cashier',
            'category': 'Category', 'company': 'Company', 'payment_method': 'Payment Method',
            'customer': 'Customer', 'product_a': 'Product 1', 'product_b': 'Product 2',
            'shared_invoices': 'Shared Invoices', 'distinct_product_count': 'Unique Products',
            'purchase_id': 'Purchase ID', 'recorded_date': 'Date', 'recorded_amount': 'Amount',
            'account_id': 'Account ID', 'account': 'Account', 'recorded_balance': 'Balance',
            'previous_recorded': 'Previous Period', 'current_recorded': 'Current Period',
            'change': 'Change', 'change_percent': 'Change (%)', 'component': 'Component',
        }
        labels_ur = {
            'day': 'Tareekh', 'month': 'Mahina', 'product': 'Dawai / Product', 'name': 'Dawai / Product',
            'product_id': 'Product ID', 'stock_record_id': 'Record ID',
            'unit': 'Unit', 'native_unit': 'Unit', 'sub_unit': 'Sub-Unit',
            'value': val_label_ur, 'sub_quantity': 'Sub-Units',
            'sub_items_native': 'Sub-Units', 'recorded_sub_quantity': 'Sub-Units',
            'quantity_native': 'Miqdar', 'recorded_quantity': 'Miqdar',
            'recorded_stock': 'Stock', 'reorder_level': 'Reorder Level', 'deficit': 'Kami',
            'batch': 'Batch', 'recorded_batch_number': 'Batch',
            'expiry': 'Expiry Date', 'expiry_date': 'Expiry Date',
            'active_sales_days': 'Sales wale Din',
            'recorded_bonus_units': 'Bonus Units', 'supplier': 'Supplier', 'cashier': 'Cashier',
            'category': 'Category', 'company': 'Company', 'payment_method': 'Payment Method',
            'customer': 'Customer', 'product_a': 'Dawai 1', 'product_b': 'Dawai 2',
            'shared_invoices': 'Mushtarka Bills', 'distinct_product_count': 'Mukhtalif Products',
            'purchase_id': 'Purchase ID', 'recorded_date': 'Tareekh', 'recorded_amount': 'Raqam',
            'account_id': 'Account ID', 'account': 'Account', 'recorded_balance': 'Balance',
            'previous_recorded': 'Pichla Period', 'current_recorded': 'Maujooda Period',
            'change': 'Farq', 'change_percent': 'Tabdeeli (%)', 'component': 'Hissa',
        }
        labels = labels_en if is_en else labels_ur
        escape = lambda x: str(x).replace('|', r'\|').replace('\n', ' ').replace('\r', ' ')
        columns = result['columns']; rows = list(result['rows'])
        q_lower = str(outcome.get('question') or '').casefold()
        want_desc = bool(re.search(r'\b(highest|most|top|greatest|largest|best|maximum|zyada)\b', q_lower))
        want_asc = bool(re.search(r'\b(lowest|least|bottom|smallest|minimum|kam)\b', q_lower))
        if rows and (want_desc or want_asc) and not re.search(r'\btrend\b', q_lower):
            num_idx = next((i for i, c in enumerate(columns) if c in {'value', 'quantity_native', 'recorded_quantity', 'recorded_amount'}), None)
            if num_idx is not None:
                def _sort_key(r):
                    try:
                        return float(r[num_idx]) if r[num_idx] is not None else float('-inf')
                    except (TypeError, ValueError):
                        return float('-inf')
                rows.sort(key=_sort_key, reverse=want_desc)
                limit_val = (plan.get('filters') or {}).get('limit') if isinstance(plan, dict) else None
                try:
                    limit_int = int(limit_val) if limit_val is not None else 0
                except (TypeError, ValueError):
                    limit_int = 0
                if limit_int > 0 and len(rows) > limit_int:
                    rows = rows[:limit_int]
        if not rows:
            text = 'No matching records found for the selected period and filters.' if is_en else 'Selected period aur filters ke mutabiq koi matching record nahin mila.'
        else:
            text = '| ' + ' | '.join(labels.get(c, c.replace('_', ' ').title()) for c in columns) + ' |\n| ' + ' | '.join('---' for _ in columns) + ' |\n'
            text += '\n'.join('| ' + ' | '.join(escape(_format_cell(x, c, metric)) for c, x in zip(columns, row)) + ' |' for row in rows[:100])
            if len(rows) > 100:
                text += f"\n\nShowing first 100 of {len(rows):,} rows." if is_en else f"\n\nKul {len(rows):,} mein se pehli 100 rows dikhayi gayi hain."
    else:
        import json
        text = json.dumps(result, ensure_ascii=False)
    extra = result.get('unranked_components')
    if extra and extra.get('rows'):
        text += '\n\n**Bonus Units:**\n' if is_en else '\n\n**Bonus Units:**\n'
        text += '| ' + ' | '.join(c.replace('_', ' ').title() for c in extra['columns']) + ' |\n| ' + ' | '.join('---' for _ in extra['columns']) + ' |\n'
        text += '\n'.join('| ' + ' | '.join(str(_format_cell(v, c, metric)).replace('|', r'\|').replace('\n', ' ') for c, v in zip(extra['columns'], row)) + ' |' for row in extra['rows'][:100])
    period_line = _format_period(provenance.get('date_range'), is_en=is_en)
    if period_line:
        text += f"\n\n{period_line}"
    if provenance.get('match_status') == 'no_matching_records' and provenance.get('available_date_range'):
        avail = provenance['available_date_range']
        if is_en:
            text += f"\nAvailable data range: {avail[0]} to {avail[1]}"
        else:
            text += f"\nAvailable data range: {avail[0]} se {avail[1]}"
    return text


# ---------------------------------------------------------------------------
# Per-product stock aggregation (merged from stock_products.py)
# ---------------------------------------------------------------------------

def execute_stock_products(p, tables, today):
    """Per-product stock aggregation in recorded units, without cross-product totals."""
    from decimal import Decimal, InvalidOperation
    if p['time'] != 'now':
        return stop('unsupported', 'inventory_snapshot_date_not_mapped')
    if p['operation'] not in {'list', 'sum'}:
        return stop('unsupported', 'inventory_operation_not_mapped')
    if p['filters']:
        return stop('unsupported', 'unmapped_inventory_group_filter')
    if p['needs']:
        return stop('clarify', *p['needs'])
    products = tables['inventory.tbl_3']
    if products and all('CURRENT_STOCK_UNITS' in r for r in products):
        seen = set()
        rows = []
        sources = []
        for r in products:
            if r['ID'] is None or r['ID'] in seen:
                return stop('blocked', 'duplicate_catalog_id')
            seen.add(r['ID'])
            if not r.get('UNIT_NAME'):
                return stop('blocked', 'missing_stock_unit_metadata')
            try:
                value = aggregate([r['CURRENT_STOCK_UNITS']])
            except ValueError:
                return stop('blocked', 'invalid_stock_source_value')
            rows.append([r['ID'], r['NAME'], r['UNIT_NAME'], value])
            sources.append(dict(source_file=r['source_file'], source_row=r['source_row'], label='Product ' + str(r['ID'])))
        return dict(
            status='answer',
            result=dict(columns=['product_id', 'name', 'unit', 'quantity_native'], rows=rows),
            sources=sources[:100],
            source_count=len(sources),
            provenance=dict(
                reference_date=str(today),
                read_only=True,
                measure='Recorded product CurrentStockUnits per product; not a batch-derived sum',
                snapshot_asof='not independently verified',
                calculator='KPIEngine.recorded_sum',
                stock_basis='product_master_current_stock',
                source_rows_capped=len(sources) > 100,
            ),
        )
    catalog = {}
    seen = set()
    groups = {}
    sources = []
    for r in tables['inventory.tbl_3']:
        if r['ID'] in catalog:
            return stop('blocked', 'duplicate_catalog_id')
        if not r.get('UNIT_NAME'):
            return stop('blocked', 'missing_stock_unit_metadata')
        catalog[r['ID']] = r
    for row in tables['inventory.tbl_10']:
        if row['ID'] is None or row['ID'] in seen:
            return stop('blocked', 'duplicate_stock_record_id')
        seen.add(row['ID'])
        product = catalog.get(row['PRODUCT_ID'])
        if product is None:
            return stop('blocked', 'unresolved_stock_product')
        try:
            q = Decimal(str(row['QUANTITY']))
            sub = Decimal(str(row['SUB_ITEMS']))
            if not q.is_finite() or not sub.is_finite():
                raise ValueError('nonfinite')
        except (ValueError, InvalidOperation, KeyError):
            return stop('blocked', 'invalid_stock_source_value')
        groups.setdefault(product['ID'], ([], []))[0].append(q)
        groups[product['ID']][1].append(sub)
        sources.append(dict(source_file=row['source_file'], source_row=row['source_row'], label='Stock record ' + str(row['ID'])))
    if set(catalog) - set(groups):
        return stop('blocked', 'product_without_stock_records')
    rows = []
    for key in sorted(groups, key=lambda k: str(k)):
        r = catalog[key]
        rows.append([key, r['NAME'], r['UNIT_NAME'], aggregate(groups[key][0]), aggregate(groups[key][1])])
    return dict(
        status='answer',
        result=dict(columns=['product_id', 'name', 'unit', 'quantity_native', 'sub_items_native'], rows=rows),
        sources=sources[:100],
        source_count=len(sources),
        provenance=dict(
            reference_date=str(today),
            read_only=True,
            measure='Per-product recorded stock quantities; native main and sub-items separate',
            snapshot_asof='not independently verified',
            calculator='KPIEngine.recorded_sum',
            matched_stock_records=len(sources),
            source_rows_capped=len(sources) > 100,
        ),
    )
