"""Source-scoped parsing contract stored next to confirmed schema mappings."""

import hashlib
import json
import os
import tempfile

DATE_FORMATS={'auto','day_first','month_first','iso','excel_serial'}
NUMBER_FORMATS={'dot_decimal','comma_decimal'}
KINDS={'unspecified','sales','purchases','inventory','customers','suppliers'} | {'orders','order_lines','refunds','catalog','reviews'}
RECORD_GRAINS={'unspecified','sales_invoice','sales_line','purchase_invoice','purchase_line','product','inventory_batch','customer_balance_snapshot','supplier_balance_snapshot'} | {'order_header','order_line','refund_event','refund_line','product_variant','inventory_observation','review'}

def validate_options(options):
    result=dict(options or {})
    if result.get('record_kind')=='products':result['record_kind']='catalog'
    allowed={'date_format','number_format','record_kind','timezone','record_grain'} | {'encoding','delimiter','header_row','currency','store_id'}
    if set(result)-allowed:raise ValueError('Unknown source parsing setting')
    for key,choices in [('date_format',DATE_FORMATS),('number_format',NUMBER_FORMATS),('record_kind',KINDS),('record_grain',RECORD_GRAINS)]:
        if key in result and result[key] not in choices:raise ValueError('Invalid '+key)
    grain=result.get('record_grain','unspecified');kind=result.get('record_kind','unspecified')
    compatible={'sales':{'sales_invoice','sales_line','order_header','order_line'},'purchases':{'purchase_invoice','purchase_line'},
                'inventory':{'product','inventory_batch','product_variant','inventory_observation'},'customers':{'customer_balance_snapshot'},'suppliers':{'supplier_balance_snapshot'},
                'orders':{'order_header','order_line'},'order_lines':{'order_line'},'refunds':{'refund_event','refund_line'},'catalog':{'product_variant','product'},'reviews':{'review'}}
    if grain!='unspecified' and kind in compatible and grain not in compatible[kind]:raise ValueError('Record grain conflicts with record type')
    if result.get('timezone')=='':result.pop('timezone',None)
    if 'timezone' in result:
        from zoneinfo import ZoneInfo,ZoneInfoNotFoundError
        try:ZoneInfo(result['timezone'])
        except (ZoneInfoNotFoundError,ValueError,TypeError):raise ValueError('Invalid source timezone')
    if 'header_row' in result and result['header_row'] not in (None,''):
        try:
            if int(result['header_row'])<0:raise ValueError('Invalid header_row')
        except (ValueError,TypeError):raise ValueError('Invalid header_row')
    return result

def _path(path,domain):
    from app.schema.profile import _get_store_dir,source_identity
    key=hashlib.sha256((source_identity(path)+'::'+domain).encode()).hexdigest()
    return _get_store_dir()/'source_contracts'/f'{key}.json'

def get_contract(path,domain):
    target=_path(path,domain)
    if not target.is_file():return None
    try:
        result=json.loads(target.read_text(encoding='utf-8'))
        result['options']=validate_options(result.get('options'))
        return result
    except (ValueError,TypeError):raise ValueError('Saved source settings are invalid; review this source again')

def save_contract(path, domain, sheet, signature, options, analytics_review=None, query=None):
    target=_path(path,domain);target.parent.mkdir(parents=True,exist_ok=True)
    payload=dict(version=1,sheet_name=sheet or None,query=query or None,signature=signature,options=validate_options(options))
    if analytics_review is not None:payload['analytics_review']=analytics_review
    fd,name=tempfile.mkstemp(dir=target.parent,suffix='.tmp')
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as handle:json.dump(payload,handle,indent=2)
        os.replace(name,target)
    finally:
        if os.path.exists(name):os.remove(name)

def read_frame(connector,path,domain,*,sheet=None,query=None,preview=None,options=None,force_refresh=False,publish_snapshot=False,allow_cached_snapshot=False):
    """Use the reviewed sheet/query contract on subsequent reads; explicit selections take priority."""
    from app.ingestion.domain_scope import require_source_domain
    require_source_domain(domain, path=str(path))
    contract=get_contract(path,domain)
    selected=sheet if sheet is not None else (contract or {}).get('sheet_name')
    selected_query=query if query is not None else (contract or {}).get('query')
    same_sheet=not contract or selected==contract.get('sheet_name')
    same_query=not contract or selected_query==contract.get('query')
    parsing=validate_options(options) if options is not None else (contract.get('options',{}) if contract and same_sheet and same_query else {})
    kwargs={}
    if selected:kwargs['sheet_name']=selected
    if selected_query:kwargs['table_or_query']=selected_query
    if parsing.get('number_format')=='comma_decimal':kwargs['number_format']='comma_decimal'
    if parsing.get('record_grain') not in (None,'','unspecified'):kwargs['record_grain']=parsing['record_grain']
    for opt_key in ('encoding','delimiter','header_row'):
        if parsing.get(opt_key) not in (None,''):kwargs[opt_key]=parsing[opt_key]
    if str(path).startswith('shopify://'):
        kwargs['use_snapshot']=not force_refresh
        if publish_snapshot:kwargs['publish_snapshot']=True
        if allow_cached_snapshot:kwargs['allow_cached_snapshot']=True
    elif allow_cached_snapshot and str(path).startswith(('tally://','tally+odbc://','http://','https://')):
        kwargs['allow_cached_snapshot']=True
    frame=connector.preview(n=preview,**kwargs) if preview is not None else connector.fetch(**kwargs)
    frame.attrs['source_options']=parsing
    frame.attrs['selected_sheet']=frame.attrs.get('selected_sheet') or selected
    frame.attrs['selected_query']=frame.attrs.get('selected_query') or selected_query
    return frame

def approved_mapping(path,domain,connector,frame):
    from app.schema.profile import source_signature,source_identity,confirmed_mapping
    selected_sheet=frame.attrs.get('selected_sheet')
    selected_query=frame.attrs.get('selected_query')
    contract=get_contract(path,domain)
    if contract and contract.get('query') and selected_query and contract.get('query')!=selected_query:
        return None
    signature=source_signature(list(frame.columns),connector.__class__.__name__,domain,source_identity(path,selected_sheet,selected_query))
    return confirmed_mapping(signature,frame,domain)

def prepare_values(frame,mapping,domain=None):
    """Coerce approved columns once with the same rules used by ingestion."""
    from app.schema.normalize import _get_money_fields,_DATE_FIELDS,_PERCENT_FIELDS,parse_source_date,parse_source_number,parse_source_percent
    options=frame.attrs.get('source_options',{})
    result=frame.copy()
    for column,role in mapping.items():
        if column not in result.columns:continue
        if role in _PERCENT_FIELDS:
            result[column]=result[column].map(lambda value:parse_source_percent(value,options))
        elif role in _get_money_fields('pharmacy') or role in {'stock_qty','closing_stock_qty','supplier_payable_amount'}:
            result[column]=result[column].map(lambda value:parse_source_number(value,options or {'number_format':'dot_decimal'}))
        elif role in _get_money_fields(domain or 'ecommerce') or role in _get_money_fields('ecommerce'):
            result[column]=result[column].map(lambda value:parse_source_number(value,options or {'number_format':'dot_decimal'}))
        elif role in _DATE_FIELDS and options:
            result[column]=result[column].map(lambda value:parse_source_date(value,options,role))
        elif role in {'order_date','processed_at','cancelled_at','updated_at','refund_date','review_date','observed_at','cost_observed_at'} and options:
            result[column]=result[column].map(lambda value:parse_source_date(value,options,role))
    return result
