"""Verified Roman Urdu planner -> read-only Asaan tables -> allowlisted arithmetic."""
from __future__ import annotations
from contextlib import contextmanager
from datetime import date,datetime
from functools import lru_cache
from pathlib import Path
import json,re,sqlite3,time
from urllib.parse import urlsplit,unquote
from zoneinfo import ZoneInfo

ROOT=Path(__file__).resolve().parents[2]/'training/roman_urdu_planner/asaan_pos'
SCHEMA=json.loads((ROOT/'schema.json').read_text(encoding='utf-8'))
TABLES={d['alias']:{t['name']:{c['name'] for c in t['columns']} for t in d['tables'] if t['kind']=='table'} for d in SCHEMA['databases']}

@lru_cache(maxsize=1)
def get_planner():
    from training.roman_urdu_planner.asaan_pos.predict_qwen_assisted import AssistedPlanner
    return AssistedPlanner()

@contextmanager
def read_snapshot(paths,selected=None,*,row_budget=100000,timeout_seconds=15):
    """One read transaction; paths and table scope come from trusted registry code."""
    if not paths or set(paths)-set(TABLES):raise ValueError('Unknown Asaan database alias')
    aliases=sorted(paths);first=aliases[0]
    conn=sqlite3.connect(Path(paths[first]).resolve().as_uri()+'?mode=ro',uri=True,timeout=2)
    conn.row_factory=sqlite3.Row
    deadline=time.monotonic()+timeout_seconds
    conn.set_progress_handler(lambda: int(time.monotonic()>deadline),1000)
    try:
        attached={first:'main'}
        for alias in aliases[1:]:
            conn.execute(f'ATTACH DATABASE ? AS "{alias}"',(Path(paths[alias]).resolve().as_uri()+'?mode=ro',));attached[alias]=alias
        conn.execute('PRAGMA query_only=ON');conn.execute('BEGIN')
        tables={};total_rows=0
        for alias in aliases:
            names=TABLES[alias] if selected is None or selected.get(alias) is None else selected.get(alias,set())
            if set(names)-set(TABLES[alias]):raise ValueError('Selected table is outside the Asaan catalog')
            for name in names:
                actual={x['name'] for x in conn.execute(f'PRAGMA "{attached[alias]}".table_info("{name}")')}
                if not TABLES[alias][name].issubset(actual):raise ValueError(f'Attached schema does not match {alias}.{name}')
                rows=[]
                for i,row in enumerate(conn.execute(f'SELECT * FROM "{attached[alias]}"."{name}"'),1):
                    total_rows+=1
                    if total_rows>row_budget:raise ValueError('Selected source exceeds the read-only row budget')
                    if time.monotonic()>deadline:raise ValueError('Selected source read exceeded its time budget')
                    rows.append({**dict(row),'source_file':f'sql://{alias}/{name}','source_row':i})
                tables[f'{alias}.{name}']=rows
        yield tables,conn,attached
    finally:conn.close()


def _entity_bindings(question,plan,tables):
    bindings={};q=' '.join(question.casefold().split())
    for f in plan['filters']:
        value=f.get('value')
        if not isinstance(value,dict) or 'from_question' not in value:continue
        if value['from_question']!='product':raise ValueError('This named entity needs explicit resolution')
        names={str(x['NAME']) for x in tables.get('inventory.tbl_3',[]) if x.get('NAME')}
        names.update(str(x['PRODUCT_NAME']) for x in tables.get('sales.tbl_22',[]) if x.get('PRODUCT_NAME'))
        matches=[]
        for name in names:
            normalized=' '.join(name.casefold().split());pattern=r'(?<!\w)'+re.escape(normalized)+r'(?!\w)'
            matches.extend((m.start(),m.end(),name) for m in re.finditer(pattern,q))
        matches=[x for x in matches if not any(y[0]<=x[0] and y[1]>=x[1] and (y[1]-y[0])>(x[1]-x[0]) for y in matches)]
        found={x[2] for x in matches}
        if not found:
            # Accept a contiguous, exact short-name prefix only if it resolves
            # to one canonical product. Normalize dosage units (500mg -> 500).
            def tokens(text):
                text=re.sub(r"(?i)(\d+(?:[.,]\d+)?)\s*(?:mcg|mg|ml|iu|g)\b",r"\1",text)
                return re.findall(r"[a-z]+|\d+(?:[.,]\d+)?",text.casefold())
            qtokens=tokens(q);candidate_names=set()
            for start_at in range(len(qtokens)):
                matches_at=[]
                for name in names:
                    nt=tokens(name);variants=[nt,[t for t in nt if not re.fullmatch(r"\d+(?:[.,]\d+)?",t)]];best=0
                    for variant in variants:
                        for length in range(1,min(len(variant),len(qtokens)-start_at)+1):
                            if qtokens[start_at:start_at+length]==variant[:length]:best=max(best,length)
                            else:break
                    if best:
                        # An explicit strength immediately after a matched brand
                        # must occur in the canonical name. Never discard it
                        # through the strength-free shorthand variant.
                        following=qtokens[start_at+best:start_at+best+1]
                        strengths={t for t in nt if re.fullmatch(r"\d+(?:[.,]\d+)?",t)}
                        if following and re.fullmatch(r"\d+(?:[.,]\d+)?",following[0]) and following[0] not in strengths:
                            continue
                        matches_at.append((best,name))
                longest=max((length for length,_ in matches_at),default=0)
                candidate_names.update(name for length,name in matches_at if length==longest)
            found=candidate_names
        if len(found)!=1:raise ValueError('Medicine name is missing, ambiguous, or not an exact database name')
        bindings['product']=next(iter(found))
    return bindings


def _semantic_plan_issue(question,plan):
    """Refuse a ready calculation when the plan omits a stated date or dimension."""
    q=' '.join(question.casefold().split());calc=plan.get('calculation');period=plan.get('period');groups=plan.get('group_by') or []
    if re.search(r'\b(tomorrow)\b',q) or (re.search(r'\bkal\b',q) and re.search(r'\b(hoga|hogi|aayega|aayegi)\b',q)):return 'clarify_time_range:future_day_not_supported'
    if re.search(r'\b(quarter|quarterly)\b',q):return 'clarify_time_range:quarter_not_supported'
    if re.search(r'\b(subah|shaam|dopahar|evening|morning|afternoon)\b|\b\d{1,2}\s*(?:se|to|tak)\s*\d{1,2}\s*(?:baje|pm|am)?\b',q):return 'clarify_time_range:time_of_day_not_supported'
    if re.search(r'\b(return|returns|wapas|wapsi)\b',q):return 'clarify_return_status:unmapped'
    if re.search(r'\b(average|avg|ausat)\b',q):return 'unsupported_operation:average_not_in_catalog'
    if re.search(r'\b(rate|price)\b.*\b(quantity|stock|qty)\b|\b(quantity|stock|qty)\b.*\b(rate|price)\b',q):return 'clarify_metric:multiple_outputs_requested'
    if re.search(r'\b(entry|entries|record|record kholo)\b',q) and not re.search(r'\b(invoice|bill|purchase|stock|customer|supplier)\b',q):return 'clarify_referent:record_type_missing'
    if re.search(r'\b(kitni dawaiyan|kitni items|items niklay|items sold|quantity|kitni strips)\b',q) and calc not in {'sales.units_recorded','inventory.on_hand_quantity','inventory.near_expiry_quantity'}:return 'clarify_metric:quantity_not_selected'
    if re.search(r'\b(distinct|alag products|kitne alag product)\b',q):return 'unsupported_operation:distinct_product_count_not_in_catalog'
    if re.search(r'\b(top|sab se bara|largest|bara bill)\b',q) and not (plan.get('sort') and plan.get('limit')):return 'unsupported_operation:ranking_or_max_not_in_plan'
    if re.search(r'\b(sale|sales|bik|biki|bika)\b',q) and calc=='sales.invoice_count' and not re.search(r'\b(bills|invoices|entries)\b',q):return 'clarify_metric:sales_amount_or_quantity_not_bill_count'
    if re.search(r'\beid\b',q):return 'clarify_time_range:holiday_dates_not_in_database'
    if re.search(r'\b(company|brand)\b',q) and not any(g.get('field','').casefold() in {'company','brand'} for g in groups):return 'clarify_dimension:company_or_brand_not_in_schema'
    if re.search(r'\bcashier\b',q) and not groups:return 'clarify_grouping:cashier_dimension_missing'
    if re.search(r'\b(shift|shifts)\b',q):return 'clarify_grouping:shift_dimension_not_supported'
    if re.search(r'\b(category|category ke hisab|category wise)\b',q) and not any(g.get('field')=='CATEGORY' or g.get('table')=='inventory.tbl_2' for g in groups):return 'clarify_grouping:category_missing'
    if re.search(r'\b(har din|har roz|daily|rozana|day wise)\b',q) and not any(g.get('field') in {'TIME_STAMP','DATED'} for g in groups):return 'clarify_grouping:daily_breakdown_missing'
    if groups and not (calc=='sales.units_recorded' and all(g.get('field')=='UNIT_NAME' for g in groups)) and not re.search(r'\b(har|wise|hisab se|ke hisaab|alag alag|daily|rozana|per|by)\b',q):return 'clarify_grouping:unrequested_breakdown'
    if re.search(r'\b(compare|comparison|muqabla)\b',q) and calc=='sales.compare_periods' and not plan.get('comparison_period'):return 'clarify_comparison:second_period_missing'
    if calc=='sales.compare_periods' and not re.search(r'\b(compare|comparison|muqabla|zyada ya kam|difference)\b',q):return 'clarify_comparison:not_requested'
    if calc=='sales.compare_periods' and re.search(r'\b(compare|muqabla)\b',q) and period=='current_calendar_week' and not re.search(r'\b(pichlay haftay|last week|previous week)\b',q):return 'clarify_comparison:second_period_missing'
    if re.search(r'\b(pichlay haftay se ab tak|last week to now)\b',q):return 'clarify_time_range:custom_range_not_supported'
    if re.search(r'\b(pichlay mahine se.*(zyada|kam)|more than last month|less than last month)\b',q):return 'clarify_referent:comparison_metric_missing'
    if re.search(r'\b(koi item hai|naam se koi item|likha hua ho)\b',q):return 'clarify_product_name:exact_database_name_required'
    if re.search(r'\b(neeli packing|blue pack|color|colour)\b',q):return 'unsupported_filter:package_color_not_stored'
    if re.search(r'\b(kitni bach gayi|kitnay bachay|woh supplier|us brand|woh kal wali|important cheezen)\b',q):return 'clarify_referent:missing_context'
    # Detect date expressions by grammar, without test-specific dates/names.
    months=r'january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|aug|sep|oct|nov|dec'
    weekdays=r'monday|tuesday|wednesday|thursday|friday|saturday|sunday|peer|mangal|budh|jumerat|jumay|hafta|itwar'
    custom_patterns=[rf'\b(?:{months})\b',rf'\b(?:last|pichlay)\s+(?:{weekdays})\b',r'\b\d{4}-\d{2}-\d{2}\b',r'\b\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?\b',r'\b\d+\s*(?:tareekh|tareekhon)\b',r'\b(?:first|pehli)\s+\d+\s+(?:days|din|tareekhon)\b',r'\b(?:aakhri|last)\s+(?:haftay|week)\b']
    if any(re.search(pattern,q) for pattern in custom_patterns):return 'clarify_time_range:custom_dates_not_supported'
    if re.search(r'\b(pehli tareekh se aaj|month ke start se)\b',q) and period!='current_month':return 'clarify_time_range:month_to_date_expected'
    if re.search(r'\b(today|aaj)\b',q) and not re.search(r'\b(pehli\s+\d+\s+tareekhon|first\s+\d+\s+days)\b',q) and period!=('current_month' if re.search(r'\b(pehli tareekh se aaj|month ke start se)\b',q) else 'today'):return 'clarify_time_range:today_not_encoded'
    if re.search(r'\b(yesterday|kal)\b',q) and period not in {'yesterday','last_n_days'}:return 'clarify_time_range:yesterday_not_encoded'
    if re.search(r'\b(is haftay|this week|is monday se)\b',q) and period!='current_calendar_week':return 'clarify_time_range:this_week_not_encoded'
    if re.search(r'\b(pichlay haftay|last week)\b',q) and period!='previous_calendar_week':return 'clarify_time_range:last_week_not_encoded'
    if re.search(r'\b(is mahine|this month|mahine bhar)\b',q) and period!='current_month':return 'clarify_time_range:this_month_not_encoded'
    if re.search(r'\b(pichlay mahine|last month)\b',q) and period!='previous_calendar_month':return 'clarify_time_range:last_month_not_encoded'
    m=re.search(r'\b(?:last|pichlay)\s+(\d+)\s+(?:days|din)\b',q)
    if m and (period!='last_n_days' or plan.get('days')!=int(m.group(1))):return 'clarify_time_range:rolling_days_not_encoded'
    count_word=bool(re.search(r'\b(kitne bills|bill bane|bills bane|tadaad|ginti|count)\b',q))
    money_word=bool(re.search(r'\b(rupay|paisa|amount|billing|collection|revenue)\b',q))
    if count_word and calc not in {'sales.invoice_count','inventory.expired_batch_count','inventory.near_expiry_batch_count','inventory.below_reorder_batch_count','inventory.at_or_below_reorder_batch_count'}:return 'clarify_metric:requested_count_not_selected'
    if money_word and calc in {'sales.invoice_count','sales.units_recorded','inventory.on_hand_quantity'}:return 'clarify_metric:requested_amount_not_selected'
    return None

def _quantity_unit_issue(question,plan,tables,bindings):
    if plan.get('calculation')!='sales.units_recorded':return None
    match=re.search(r'\b(?:kitni|kitne|kitnay|how many)\s+(strips?|tablets?|capsules?|packs?|boxes|bottles?)\b',question.casefold())
    if not match:return None
    def unit(text):
        value=str(text).strip().casefold()
        return 'box' if value=='boxes' else value.removesuffix('s')
    requested=unit(match.group(1))
    rows=tables.get('sales.tbl_22',[])
    product=bindings.get('product')
    if product:rows=[r for r in rows if r.get('PRODUCT_NAME')==product]
    observed={unit(r.get('UNIT_NAME','')) for r in rows}
    # Even an empty result cannot establish a unit conversion. The main-unit
    # calculation never converts sub-items or interprets packaging as strips.
    if not observed or observed!={requested}:return 'Requested quantity unit differs from recorded sales units; confirm the conversion'
    return None


def _blocked(status,reason,plan=None):
    return {'answer':'Calculation unavailable: '+reason.replace('_',' '), 'values':{'status':status,'reason':reason,'plan':plan,'planner':'asaan_assisted_qwen'},'source_rows':[]}


def execute_question(question,paths,*,selected=None,today=None,planner=None,answerability_veto=True,repair_product_filter=False):
    from training.roman_urdu_planner.asaan_pos.cpu_planner import feature_text
    from training.roman_urdu_planner.asaan_pos.compact_planner import expand_compact
    from training.roman_urdu_planner.asaan_pos.executor import execute_plan,CalculationDataError
    planner=planner or get_planner();today=today or datetime.now(ZoneInfo('Asia/Karachi')).date()
    # Separately trained answerability head vetoes ready decisions. It never
    # promotes a blocked request, and requires no Qwen call or phrase dictionary.
    proposal=planner.cpu.predict(question,planner.scope)
    if answerability_veto and proposal['status']=='ready':
        status=planner.cpu.status.predict(feature_text(question))
        if status!='ready':return _blocked(status,str(planner.cpu.reason.predict(feature_text(question))))
    prediction=planner.predict(question);compact,slot_repairs=repair_explicit_slots(question,prediction['plan'])
    if compact['status']!='ready':return _blocked(compact['status'],compact['reason'],compact)
    if compact['calculation'] != proposal.get('calculation'):
        return _blocked('clarification','The calculation planners disagree; specify the metric explicitly',compact)
    try:
        plan=expand_compact(compact)
        issue=_semantic_plan_issue(question,compact)
        if issue:return _blocked('clarification',issue,compact)
        required=set(plan['source_tables'])
        required.update(g['table'] for g in plan['group_by'])
        required.update(f['table'] for f in plan['filters'])
        # Catalog names are needed to detect omitted medicine filters. Do not
        # load unrelated users, credentials, logs or shift tables per query.
        required.update({'inventory.tbl_3','sales.tbl_22'})
        narrowed={}
        for alias in paths:
            allowed=set(TABLES[alias]) if selected is None or selected.get(alias) is None else set(selected.get(alias,set()))
            narrowed[alias]={name for name in allowed if f'{alias}.{name}' in required}
        with read_snapshot(paths,narrowed) as (tables,conn,attached):
            missing=set(plan['source_tables'])-set(tables)
            missing.update(g['table'] for g in plan['group_by'] if g['table'] not in tables)
            if missing:raise CalculationDataError('Required tables are outside the selected scope: '+', '.join(sorted(missing)))
            has_product_filter=any(f.get('table')=='inventory.tbl_3' and f.get('field')=='NAME' for f in plan.get('filters',[])) or any(f.get('table')=='sales.tbl_22' and f.get('field')=='PRODUCT_NAME' for f in plan.get('filters',[]))
            if not has_product_filter:
                names=[str(x.get('NAME','')) for x in tables.get('inventory.tbl_3',[]) if x.get('NAME')]
                heads={re.findall(r'[a-z]+',name.casefold())[0] for name in names if re.findall(r'[a-z]+',name.casefold())}
                qtokens=set(re.findall(r'[a-z]+',question.casefold()))
                try:resolved=_entity_bindings(question,{'filters':[{'value':{'from_question':'product'}}]},tables)
                except ValueError:
                    if heads & qtokens:return _blocked('clarification','A named medicine was omitted from the plan filter',compact)
                else:
                    if repair_product_filter and compact['calculation'] in {'inventory.on_hand_quantity','sales.line_subtotal','sales.units_recorded'}:
                        table,field=('inventory.tbl_3','NAME') if compact['calculation']=='inventory.on_hand_quantity' else ('sales.tbl_22','PRODUCT_NAME')
                        literal=dict(table=table,field=field,op='eq',value={'from_question':'product'})
                        plan['filters'].append(literal);compact['filters'].append(dict(literal))
                        slot_repairs.append('uniquely_resolved_product_filter')
                    else:return _blocked('clarification','A named medicine was omitted from the plan filter',compact)
            bindings=_entity_bindings(question,plan,tables)
            unit_issue=_quantity_unit_issue(question,compact,tables,bindings)
            if unit_issue:return _blocked('clarification',unit_issue,compact)
            result=execute_plan(plan,tables,today=today,entity_bindings=bindings)
            if _nonfinite(result):raise CalculationDataError('Source values produced a non-finite result')
            evidence={'tables_read':{k:len(v) for k,v in tables.items()},'source_tables':plan['source_tables'],'as_of':today.isoformat(),'read_only':True}
        return {'answer':_format_result(compact,result,today), 'values':{'status':'ok','metric':compact['calculation'],'value':result,'plan':compact,'provenance':evidence,'planner':'asaan_assisted_qwen','qwen_called':prediction['qwen_called'],'slot_repairs':slot_repairs},'source_rows':[]}
    except (ValueError,TypeError,KeyError,sqlite3.Error) as exc:return _blocked('unavailable',str(exc),compact)


def _format_result(plan,result,today):
    labels={
        'sales.invoice_total':'Recorded invoice total','sales.line_subtotal':'Recorded sales-line subtotal',
        'sales.invoice_count':'Invoice count','sales.units_recorded':'Recorded sales quantity',
        'balances.customer':'Customer balance','balances.supplier':'Supplier balance',
        'expenses.total':'Recorded expenses','purchases.order_total':'Recorded purchase-order total',
        'inventory.value_at_purchase_cost':'Stock value at purchase cost',
        'inventory.estimated_sale_value':'Estimated stock value at sale price',
        'inventory.near_expiry_stock_value':'Expiring stock value at purchase cost',
    }
    calc=plan['calculation'];label=labels.get(calc,calc.replace('inventory.','').replace('purchases.','').replace('_',' ').capitalize())
    monetary=calc in {'sales.invoice_total','sales.line_subtotal','balances.customer','balances.supplier','expenses.total','purchases.order_total'}
    value=f"PKR {result:,.2f}" if monetary and isinstance(result,(int,float)) else json.dumps(result,ensure_ascii=False,allow_nan=False)
    period=plan['period'].replace('_',' ')
    note=' Amounts include all recorded statuses; this is not verified net revenue.' if calc in {'sales.invoice_total','sales.line_subtotal','purchases.order_total'} else ''
    return f"{label} ({period}; as of {today.isoformat()}): {value}.{note}"


def _nonfinite(value):
    import math
    if isinstance(value,float):return not math.isfinite(value)
    if isinstance(value,dict):return any(_nonfinite(x) for x in value.values())
    if isinstance(value,(list,tuple)):return any(_nonfinite(x) for x in value)
    return False


def selected_sources(file_ids,source_files,registry):
    """Resolve only explicitly selected registered files/groups; retain table scope."""
    if not file_ids and not source_files:return None
    records=registry.list_files();selected=[];whole=set()
    for wanted in file_ids or []:
        exact=[r for r in records if r.file_id==wanted]
        matches=exact or [r for r in records if (r.group_name or '').casefold()==wanted.casefold()]
        if wanted.casefold() in TABLES:
            whole.add(wanted.casefold());continue
        if not matches and 'asaan' in wanted.casefold():
            whole.update({'inventory', 'sales'});continue
        if not matches:return None
        selected.extend(matches)
    for wanted in source_files or []:
        if wanted.startswith('db://'):
            aliases={x.strip().casefold() for x in wanted[5:].split(',')}
            if not aliases.issubset(TABLES):
                matches=[r for r in records if (r.group_name or '').casefold()==wanted[5:].casefold()]
                if not matches:return None
                selected.extend(matches);continue
            whole.update(aliases);continue
        matches=[r for r in records if r.file_path==wanted]
        if not matches and 'asaan' in wanted.casefold():
            whole.update({'inventory', 'sales'});continue
        if not matches:return None
        selected.extend(matches)
    scope={alias:None for alias in whole}
    for rec in selected:
        if rec.status!='active':raise ValueError('Selected source is not active')
        u=urlsplit(rec.file_path)
        if u.scheme=='sql' and u.netloc.casefold() in TABLES:
            alias=u.netloc.casefold();table=u.path.lstrip('/')
            if table not in TABLES[alias]:return None
            if alias not in scope:scope[alias]=set()
            if scope[alias] is not None:scope[alias].add(table)
        elif Path(rec.file_path).name.casefold() in {a+'.stardb' for a in TABLES}:
            alias=Path(rec.file_path).stem.casefold();scope[alias]=None
        else:return None
    paths={}
    for alias in scope:
        physical=next((r.file_path for r in selected if Path(r.file_path).name.casefold()==alias+'.stardb'),None)
        if not physical:
            connection=registry.get_db_connection(alias)
            if not connection or connection.db_type!='sqlite':raise ValueError('Selected Asaan source needs a registered local SQLite connection')
            raw=connection.connection_string
            physical=unquote(raw[len('sqlite:///'):]) if raw.startswith('sqlite:///') else raw
        paths[alias]=physical
    return (paths,scope) if paths else None


def answer_selected_asaan(question,request,lang):
    from app.core.config import settings
    if request.domain!='pharmacy' or lang!='roman_urdu' or not settings.asaan_planner_enabled:return None
    from app.ingestion.registry import file_registry
    try:
        sources=selected_sources(request.file_ids,request.source_files,file_registry)
        if sources is None:return None
        return execute_question(question,sources[0],selected=sources[1])
    except (ValueError,OSError,RuntimeError,ImportError) as exc:return _blocked('unavailable',str(exc))


# ---------------------------------------------------------------------------
# Explicit slot repairs (merged from asaan_slots.py)
# ---------------------------------------------------------------------------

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
    """Conservative repairs for explicit slots; no status promotion or inferred periods."""
    from copy import deepcopy
    plan = deepcopy(original)
    changes = []
    if plan.get('status') != 'ready':
        return plan, changes
    q = ' '.join(question.casefold().split())
    comparing = plan.get('calculation') == 'sales.compare_periods'
    periods = {period for period, pattern in PERIOD_RULES if re.search(pattern, q)}
    if re.search(PERIOD_RULES[0][1], q):
        periods.discard('today')
    future = bool(re.search(r'\b(?:hoga|hogi|honay|aayega|aayegi|tomorrow)\b', q))
    custom = bool(re.search(r'\b(?:first|pehli)\s+\d+|\b\d+\s*(?:tareekh|tareekhon)|\b(?:se ab tak|to now)\b', q))
    if len(periods) == 1 and not comparing and not future and not custom:
        period = next(iter(periods))
        if plan.get('period') != period:
            plan.update(period=period, days=None, comparison_period=None)
            changes.append('explicit_period')
    product_breakdown = any(g.get('table') == 'sales.tbl_22' and g.get('field') == 'PRODUCT_NAME' for g in plan.get('group_by', []))
    if (
        plan.get('calculation') == 'sales.invoice_total'
        and product_breakdown
        and re.search(r'\b(?:medicine|product|dawa)\s+wise\b', q)
        and re.search(r'\b(?:sale|sales|revenue)\b', q)
        and not re.search(r'\b(?:invoice|bill|grand)\b', q)
    ):
        plan['calculation'] = 'sales.line_subtotal'
        changes.append('product_sales_line_measure')
    if plan.get('calculation') in {'balances.customer', 'balances.supplier'}:
        breakdown = bool(re.search(r'\b(?:wise|har|each|per|by|alag|hisab|hisaab)\b', q))
        if re.search(r'\b(?:total|kul|overall|kitna paisa|kitni amount)\b', q) and not breakdown and plan.get('group_by'):
            plan['group_by'] = []
            changes.append('scalar_balance_total')
    return plan, changes
