"""Bridge verified fine-tuned plans to role-based analytical capabilities."""
from app.analytics.capability_data import load_dataset
from app.analytics.capability_engine import METRICS,execute,clarify


def handles(plan):
    metric=plan['metric']
    if metric not in METRICS:return False
    if metric=='expiry_batches':return plan['operation']=='list' or plan['filters'].get('expiry')=='earliest' or 'batches' in plan['filters']
    classic={'invoice_amount','invoice_count','sales_line_amount','sold_quantity','purchase_amount','stock_quantity'}
    return (metric not in classic or plan['operation'] in {'rank','max','min','list','compare'} and metric!='stock_quantity'
        or plan['time'].startswith('last_months:')
        or bool(set(plan['group'])&{'company','category','supplier','cashier'})
        or bool(set(plan['filters'])&{'payment_method','distinct','sales','category','products'})
        or metric=='stock_quantity' and 'stock' in plan['filters']
        or 'entity' in plan['needs']
        or metric=='stock_quantity' and plan['operation']=='sum' and not plan['filters']
        or 'definition' in plan['needs'] and plan['group'] in [['day'],['month']])


def try_execute(plan,sources,today,context=None,domain='pharmacy'):
    if sources is None:return None
    from pathlib import Path
    if sources[0]=='asaan_sqlite' and isinstance(sources[1],tuple) and isinstance(sources[1][0],dict):
        if not all(Path(str(p)).is_file() for p in sources[1][0].values()):
            return None
    try:
        confirmed_batch_dates=(plan['metric']=='expiry_batches' and plan['operation']=='list' and (context or {}).get('inventory_expiry_mode')=='all_current')
        has_calc_kind=bool((context or {}).get('calculation_kind'))
        if not handles(plan) and not confirmed_batch_dates and not has_calc_kind and not (sources[0]=='generic_files' and plan['metric'] in METRICS):
            from app.schema.relational_review import reviewed_profile_available
            # Opt reviewed sources into the numeric compiler only. Inventory
            # count/exists retain their established dispatcher. Expiry lists
            # are handled above by the semantic batch-record compiler.
            numeric={'invoice_amount','invoice_count','sales_line_amount','sold_quantity','purchase_amount'}
            if plan['metric'] not in numeric or not reviewed_profile_available(sources):return None
        dataset=load_dataset(sources,domain)
        if dataset.evidence.get('adapter')=='approved_flat_profile_v1':
            kind=(context or {}).get('file_record_kind') or dataset.policies.get('file_record_kind')
            if kind not in {'sales','purchases','inventory','customers','suppliers'}:
                return dict(clarify('file_record_kind','Selected file ki transaction grain confirm karein; sales ko purchase nahin samjha jayega.',
                    [('Recorded sales transactions','sales'),('Recorded purchase transactions','purchases'),('Inventory snapshot; rows are stock records','inventory'),('Customer account balances snapshot','customers'),('Supplier account balances snapshot','suppliers')]),capability_engine='semantic_capabilities_v1')
            required=('purchases' if plan['metric'] in {'purchase_amount','supplier_products','product_price','order_status'} else 'inventory' if plan['metric'] in {'stock_quantity','stock_value','expiry_batches','price_difference','reorder_recommendation'} or plan['metric']=='margin' and plan['time']=='now' else 'customers' if plan['metric']=='customer_balance' else 'suppliers' if plan['metric']=='supplier_balance' else 'sales')
            if kind!=required:
                return dict(status='unsupported',reasons=['selected_file_record_kind_conflicts_with_metric'])
            from app.analytics.capability_files import apply_file_kind,parse_file_dates
            dataset=apply_file_kind(dataset,kind)
            date_issue=parse_file_dates(dataset,context or {})
            if date_issue:return dict(date_issue,capability_engine='semantic_capabilities_v1')
        result=execute(plan,dataset,today,context)
    except ValueError as exc:
        return dict(status='unsupported',reasons=['semantic_source_mapping_required'],error=str(exc),
            message='Is layout ki verified semantic mapping chahiye: '+str(exc))
    if result is not None:
        result['capability_engine']='semantic_capabilities_v1'
        result.setdefault('provenance',{}).update(source_contract=dataset.evidence,read_only=True)
        if result['status']=='answer':
            result['provenance']['definition_resolution']='source-bound recorded measure; raw model needs remain in audit'
    return result


_CLARIFICATION_QUESTIONS_EN = {
    'Kis reporting period ka hisaab chahiye? Misal: is mahine, pichlay 30 din, ya tamam selected records.': 'Which reporting period would you like to check? (e.g., this month, last 30 days, or all selected records)',
    'Konsa product chahiye? Exact recorded product select karein.': 'Which product are you looking for? Please select from the matching products:',
    'Mukhtalif native units ko aik ranking mein jama nahin kar sakta. Har unit ki alag ranking chahiye?': 'Products have different units (e.g., packs, tablets). Would you like to rank them separately by unit?',
    'Stock value kis recorded price basis par nikalni hai?': 'Which price basis should be used for stock valuation?',
    'Fast/slow movement ka standard formula source mein darj nahin. Kis recorded method se list banayein?': 'How would you like to measure product movement?',
    'Selected period mein revenue zero hai; percentage margin defined nahin. Gross profit (sales minus cost) dikhayein?': 'Revenue is zero for the selected period, so percentage margin is undefined. Would you like to view gross profit instead?',
    'Zero ya negative stock se kya murad hai?': 'Which stock condition would you like to check?',
    'Near-expiry check ke liye kitne din ka horizon chahiye?': 'How many days ahead should be checked for near-expiry batches?',
    'Discount recommendation ke liye source mein automated pricing policy nahin. Positive stock walay near-expiry batches dikhayein?': 'Would you like to view positive-stock batches that are approaching expiry for discount consideration?',
    'Product sales se kya murad hai?': 'What would you like to see for product sales?',
    'Sales measure confirm karein:': 'Which sales measure would you like to see?',
    'Selected file ki transaction grain confirm karein; sales ko purchase nahin samjha jayega.': 'Please confirm the record type of the selected file:',
    'Kis measure ka hisaab chahiye? Grouping ya entry ka lafz akela calculation define nahin karta.': 'Which metric would you like to calculate? Please select a measure:',
    'Stock ke bare mein kaunsa report chahiye?': 'Which stock report would you like to view?',
    'Billing se raqam murad hai ya invoices ki tadaad?': 'Do you mean the total billing amount or the number of invoices?',
    'Amount aur count ki request plan se match nahin karti. Confirm karein:': 'Your request specifies amount or count. Please confirm:'
}

_SLOT_QUESTIONS_EN = {
    'reporting_period': 'Which reporting period would you like to check? (e.g., today, yesterday, this month, last 30 days, or all selected records)',
    'expiry_horizon_days': 'How many days ahead should be checked for near-expiry batches? (e.g., 30 days, 60 days, 90 days)',
    'valuation_basis': 'Which price basis should be used to calculate stock value?',
    'movement_basis': 'How would you like to measure product movement?',
    'quantity_basis': 'How should quantities across different units be handled?',
    'stock_status_basis': 'Which stock filter would you like to apply?',
    'aggregation_grain': 'How would you like the average calculated?',
    'average_basis': 'Which average calculation would you like to use?',
    'sales_label_selection': 'Multiple matching product labels were found. Please select one:',
    'sales_label_measure': 'Which sales measure would you like to calculate for this product?',
}

_OPTION_LABELS_EN = {
    'Har native unit ki alag ranking': 'Rank separately within each unit',
    'Purchase / cost price': 'Purchase / cost price',
    'Sale / retail price': 'Sale / retail price',
    'Active sales days in selected period': 'Active sales days in the selected period',
    'Gross profit dikhayein': 'Show gross profit (sales minus cost)',
    'Exactly zero recorded stock': 'Out of stock (exactly zero stock)',
    'Zero ya negative recorded stock': 'Zero or negative stock',
    'Positive stock near-expiry batches': 'Positive-stock batches approaching expiry',
    'Har product ki biki hui quantity (native units alag)': 'Sold quantity per product (by unit)',
    'Har product ki sales raqam (revenue)': 'Total sales revenue per product',
    'Invoices ki total raqam (Grand Total)': 'Total invoice amount (Grand Total)',
    'Sales lines ki total raqam (Sub Total)': 'Total sales line amount (Sub Total)',
    'Invoices / bills ki ginti (Count)': 'Number of invoices / bills (Count)',
    'Recorded sales amount (Sub Total)': 'Sales revenue (Sub Total)',
    'Recorded sold quantity (native unit)': 'Sold quantity (by unit)',
    'Har recorded invoice / bill ka ausat (overall average)': 'Average per invoice / bill (overall average)',
    'Har din ke اندر recorded bills ka ausat': 'Average invoice amount within each day',
    'Recorded sales invoices ki raqam': 'Total recorded sales invoice amount',
    'Recorded invoices ki tadaad': 'Total number of recorded invoices',
    'Recorded sales lines ki raqam': 'Total sales line amount',
    'Biki hui native quantities': 'Total quantities sold (by unit)',
    'Recorded purchase invoices ki raqam': 'Total recorded purchase invoice amount',
    'Current native stock quantities': 'Current stock quantities',
    'Recorded minimum se kam products ki list': 'Products below recorded minimum stock',
    'Current stock ke batch dates aur expiry report': 'Stock batch dates and expiry report',
    'Billing ki recorded raqam': 'Total recorded billing amount',
    'Invoices ki tadaad': 'Number of invoices'
}


def format_clarification(item, language='ur'):
    is_en = (language == 'en')
    question = item['question']
    slot = item.get('slot', '')
    if is_en:
        question = _CLARIFICATION_QUESTIONS_EN.get(question) or _SLOT_QUESTIONS_EN.get(slot) or question
    for i, option in enumerate(item.get('options', []), 1):
        lbl = option['label']
        if is_en:
            lbl = _OPTION_LABELS_EN.get(lbl, lbl)
        question += f"\n{i}) {lbl}"
    if item.get('options'):
        question += '\nPlease reply with an option number.' if is_en else '\nOption ka number dein.'
    return question


