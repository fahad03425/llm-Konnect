"""Bridge verified fine-tuned plans to role-based analytical capabilities."""
import re

from sqlalchemy.exc import SQLAlchemyError

from app.analytics.capability_data import load_dataset
from app.analytics.capability_engine import METRICS,execute,clarify


def describe_calculation_capability(question, request):
    """Answer a capability inquiry from source readiness without running a report."""
    inquiry = re.fullmatch(
        r"(?:(?:can|could)\s+you|are\s+you\s+able\s+to)\s+(?:please\s+)?"
        r"(?:calculate|compute|determine|estimate|measure|count|sum|compare|work out)\s+(.+?)[?.!]*",
        question.strip().casefold(),
    )
    if not inquiry:
        return None

    target = re.sub(r"^(?:(?:my|our|the|total|recorded|current)\s+)+", "", inquiry.group(1))
    target = re.sub(r"\s+(?:from|using|in)\s+(?:the\s+|my\s+|our\s+)?(?:selected\s+)?(?:data(?:set)?|records|files|sources|database)$", "", target)
    measures = (
        (r"(?:sales |invoice )?revenue|sales(?: totals?)?|invoice (?:amount|total)", "invoice_amount", "sales revenue", "recorded invoice totals"),
        (r"(?:number of |count of )?(?:sales )?(?:invoices?|bills?)", "invoice_count", "the number of sales invoices", "dated sales invoices"),
        (r"(?:units|quantity) sold|sold (?:units|quantity)", "sold_quantity", "units sold", "dated sales lines with quantities and units"),
        (r"(?:gross )?profit(?: margin)?", "profit", "gross profit" if "margin" not in target else "gross profit margin", "sales amounts and recorded historical costs"),
        (r"purchases?(?: amounts?| totals?| spend)?", "purchase_amount", "purchase totals", "dated purchase totals"),
        (r"stock(?: quantities| levels?)?|inventory(?: quantities)?|on.hand (?:stock|quantities)", "stock_quantity", "on-hand stock", "current inventory quantities and units"),
        (r"(?:inventory|stock) value", "stock_value", "inventory value", "on-hand quantities and a verified purchase-price basis"),
        (r"(?:number of )?customers?", "customer_count", "the number of sales customers", "dated invoices with customer identifiers"),
    )
    measure = next((item for item in measures if re.fullmatch(item[0], target)), None)
    if measure is None:
        return "I cannot confirm that calculation from this description. Specify the measure and any comparison or filters you need."

    from app.analytics.generic_source import resolve_data_sources
    from app.ingestion.registry import file_registry

    _, metric, label, required = measure
    try:
        sources = resolve_data_sources(request.file_ids, request.source_files, file_registry)
        if not sources:
            return f"I can calculate {label} once you select data with {required}."
        readiness = load_dataset(sources, request.domain).evidence.get("source_readiness", {})
        status = readiness.get("metrics", {}).get(metric, {}).get("status")
    except (ValueError, OSError, SQLAlchemyError):
        status = None
    if status == "prerequisites_present":
        return f"Yes, I can calculate {label} from the selected data using {required}."
    if status == "missing_prerequisites":
        return f"I cannot calculate {label} from the selected data. It needs complete, verified {required}."
    return f"I cannot verify {label} from the selected data. The calculation requires {required}."


def rank_suppliers_by_spend(file_ids, source_files, domain, limit, direction):
    from dataclasses import replace
    from datetime import date
    from app.analytics.capability_data import apply_file_kind, parse_file_dates
    from app.analytics.generic_source import resolve_data_sources
    from app.analytics.recorded_execution import render_result
    from app.ingestion.registry import file_registry

    plan = {
        "metric": "purchase_amount", "operation": "rank", "group": ["supplier"],
        "filters": {"limit": limit, "ranking": direction}, "time": "all", "scope": "own", "needs": [],
    }
    unmatched = 0
    try:
        sources = resolve_data_sources(file_ids, source_files, file_registry)
        if not sources:
            raise ValueError("No selected source")
        dataset = load_dataset(sources, domain)
        if dataset.evidence.get("adapter") == "approved_flat_profile_v1":
            if dataset.policies.get("file_record_kind") != "purchases":
                raise ValueError("Purchase records must be verified")
            dataset = apply_file_kind(dataset, "purchases")
            if parse_file_dates(dataset, {}):
                raise ValueError("Purchase dates must be verified")
        supplier_ids = {row["id"] for row in dataset.relations.get("suppliers", []) if str(row.get("name") or "").strip()}
        purchases = dataset.relations.get("purchase_headers", [])
        linked = [row for row in purchases if row.get("supplier_id") in supplier_ids]
        if not linked:
            raise ValueError("No verified supplier links")
        unmatched = len(purchases) - len(linked)
        dataset = replace(dataset, relations={**dataset.relations, "purchase_headers": linked})
        outcome = execute(plan, dataset, date.today())
    except (ValueError, OSError, SQLAlchemyError):
        outcome = None
    if outcome and outcome.get("status") == "answer":
        text = render_result(outcome, plan, language="en")
        if unmatched:
            heading = "**Suppliers by recorded purchase spend among matched orders**"
            note = f"\n\n{unmatched} of {len(purchases)} purchase orders have no verified supplier match and were excluded. This ranking covers the matched orders only."
        else:
            heading = "**Suppliers by recorded purchase spend across all selected records**"
            note = ""
        return f"{heading} ({direction} first)\n\n{text}{note}", outcome.get("sources", []), "answer"
    return "I cannot rank suppliers by purchase spend from the selected data. This requires purchase totals linked to verified supplier records.", [], "unsupported"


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
            from app.analytics.capability_data import apply_file_kind,parse_file_dates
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


