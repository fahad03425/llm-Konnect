"""V5 trusted query selection, distinct from dataset availability or model intent.

No question strings, case IDs or gold enter this module. Backend authorization
must establish these selections; a dataclass/evidence string is not a credential.
"""
from dataclasses import dataclass,asdict
from datetime import date
from pathlib import Path
import copy
import re
import sqlite3
from app.analytics.planner_shadow import bounds,file_sha,outcome
from app.analytics.rich_source_resolution import resolve as previous_resolve

VERSION='trusted-query-selection-v5'
FINANCIAL=frozenset({'invoice_amount','invoice_count','sales_line_amount','purchase_amount'})
INVENTORY=frozenset({'stock_quantity','expiry_quantity','expiry_batches','stock_events','stock_movement','stock_receipt','stock_value'})

@dataclass(frozen=True)
class TimeSelection:
    kind: str # all_selected_records OR date_range (exclusive end)
    reference_date: str
    timezone: str
    source: str
    evidence_id: str
    start: str | None = None
    end: str | None = None

@dataclass(frozen=True)
class GrainSelection:
    kind: str # inventory_record, source_product_identifier, batch
    source: str
    evidence_id: str

@dataclass(frozen=True)
class RequestSelection:
    request_sha256: str
    snapshot_sha256: str
    time: TimeSelection | None = None
    grain: GrainSelection | None = None

def _canonical_date(value):
    return isinstance(value,str) and date.fromisoformat(value).isoformat()==value

def _validate(selection,request_sha256,snapshot_sha256,policy,allow_fixture):
    if not isinstance(selection,RequestSelection):return 'selection_type'
    if not isinstance(request_sha256,str) or not re.fullmatch('[0-9a-f]{64}',request_sha256):return 'request_identity'
    if selection.request_sha256!=request_sha256 or selection.snapshot_sha256!=snapshot_sha256:return 'selection_binding'
    sources={'explicit_ui_selection','user_confirmed'}|({'simulation_fixture'} if allow_fixture else set())
    if selection.time is None and selection.grain is None:return 'empty_selection'
    if selection.time is not None and not isinstance(selection.time,TimeSelection):return 'time_selection_type'
    if selection.grain is not None and not isinstance(selection.grain,GrainSelection):return 'grain_selection_type'
    for field in [selection.time,selection.grain]:
        if field is not None and (not isinstance(field.source,str) or field.source not in sources or not isinstance(field.evidence_id,str) or not field.evidence_id.strip() or not 1<=len(field.evidence_id)<=200):return 'unverified_selection_evidence'
    t=selection.time
    if t:
        if not isinstance(t,TimeSelection):return 'time_selection_type'
        if t.reference_date!=policy.get('reference_date') or t.timezone!=policy.get('timezone'):return 'calendar_binding'
        try:
            if not _canonical_date(t.reference_date):return 'calendar_reference'
        except ValueError:return 'calendar_reference'
        if t.kind=='all_selected_records':
            if t.start is not None or t.end is not None:return 'all_scope_has_dates'
        elif t.kind=='date_range':
            try:
                if not _canonical_date(t.start) or not _canonical_date(t.end) or t.start>=t.end:return 'date_interval'
            except ValueError:return 'date_interval'
        else:return 'time_scope_kind'
    if selection.grain and (not isinstance(selection.grain,GrainSelection) or not isinstance(selection.grain.kind,str) or selection.grain.kind not in {'inventory_record','source_product_identifier','batch'}):return 'grain_kind'
    return None

def inventory_capabilities(snapshot,snapshot_sha256):
    if file_sha(snapshot)!=snapshot_sha256:raise ValueError('snapshot_identity')
    c=sqlite3.connect(Path(snapshot).resolve().as_uri()+'?mode=ro',uri=True)
    try:
        columns={row[1]:row for row in c.execute('PRAGMA table_info(inventory_records)')}
        return dict(inventory_record=bool(columns.get('id') and columns['id'][5]),
            source_product_identifier='product_id' in columns,batch='batch_id' in columns,
            meaning='source identifiers only; not inferred medicine or batch identities')
    finally:c.close()

def _execute_interval(p,snapshot,interval):
    """Physical compilation of a proven interval; no change to semantic filters."""
    m=p['metric'];op=p['operation']
    allowed={'invoice_amount':{'sum','average'},'invoice_count':{'count'},'sales_line_amount':{'sum'},'purchase_amount':{'sum'}}
    if op not in allowed[m]:return outcome('unsupported',['metric_operation'])
    if p['filters']:return outcome('unsupported',['unmapped_filter'])
    if p['needs']:return outcome('clarify',p['needs'])
    if m=='sales_line_amount':
        table='sale_lines l JOIN invoices i ON i.id=l.invoice_id';id='l.id';dc='i.invoice_date';value='l.amount_cents'
        groups={'day':'i.invoice_date','month':'substr(i.invoice_date,1,7)','product':'l.product_id','customer':'i.customer_id'}
    elif m=='purchase_amount':
        table='purchases';id='id';dc='purchase_date';value='invoice_amount_cents'
        groups={'day':dc,'month':'substr(purchase_date,1,7)','supplier':'supplier_id'}
    else:
        table='invoices';id='id';dc='invoice_date';value='amount_cents'
        groups={'day':dc,'month':'substr(invoice_date,1,7)','customer':'customer_id'}
    if len(set(p['group']))!=len(p['group']) or set(p['group'])-set(groups):return outcome('unsupported',['unmapped_group'])
    clause=' WHERE '+dc+'>=? AND '+dc+'<?'
    aggregate='COUNT(*)' if op=='count' else 'AVG('+value+')' if op=='average' else 'COALESCE(SUM('+value+'),0)'
    c=sqlite3.connect(Path(snapshot).resolve().as_uri()+'?mode=ro',uri=True)
    try:
        c.execute('PRAGMA query_only=ON');steps=[0]
        def budget():steps[0]+=1;return int(steps[0]>1000)
        c.set_progress_handler(budget,1000)
        sources=[r[0] for r in c.execute('SELECT '+id+' FROM '+table+clause+' ORDER BY '+id+' LIMIT 10001',interval)]
        if len(sources)>10000:return outcome('blocked',['source_budget'])
        if p['group']:
            cols=','.join(groups[g] for g in p['group'])
            data=c.execute('SELECT '+cols+','+aggregate+' FROM '+table+clause+' GROUP BY '+cols+' ORDER BY '+cols,interval).fetchall()
            result=dict(columns=p['group']+['value'],rows=[list(r) for r in data])
        else:result=dict(value=c.execute('SELECT '+aggregate+' FROM '+table+clause,interval).fetchone()[0])
        if op!='count':result['value_unit']='source_money_cent_units'
        return outcome('answer',result=result,source_ids=sources,provenance=dict(effective_interval=list(interval),source_bound=True,ledger_verified=False))
    except sqlite3.Error:return outcome('blocked',['schema_or_query_failure'])
    finally:c.close()

def resolve(plan,snapshot,snapshot_sha256,policy,profile,validator,*,request_basis=None,selection=None,request_sha256=None,allow_simulated_context=False):
    original=copy.deepcopy(plan)
    def stop(status,reason,p=None,evidence=None,ir=None):
        return dict(original_plan=original,resolved_plan=p,evidence=evidence or [],execution=outcome(status,[reason]),resolver=VERSION,execution_ir=ir)
    if not callable(validator) or not validator(plan):return stop('invalid','plan_contract')
    if request_basis!='supplied_extract':return stop('blocked','source_basis_not_confirmed')
    path=Path(snapshot).resolve()
    if not isinstance(profile,dict) or not isinstance(policy,dict) or not path.is_file() or file_sha(path)!=snapshot_sha256 or profile.get('snapshot_sha256')!=snapshot_sha256:return stop('blocked','snapshot_or_policy_identity')
    if selection is None:
        r=previous_resolve(plan,path,snapshot_sha256,policy,profile,validator,request_basis=request_basis)
        r['resolver']=VERSION;r['selection_context']='not_observed';return r
    error=_validate(selection,request_sha256,snapshot_sha256,policy,allow_simulated_context)
    if error:return stop('blocked',error)
    p=copy.deepcopy(plan);evidence=[dict(kind='trusted_request_selection',selection=asdict(selection),simulated=allow_simulated_context)]
    ir={}
    if selection.time:
        if p['metric'] not in FINANCIAL:return stop('replan_required','time_selection_not_applicable',p,evidence)
        t=selection.time
        if t.kind=='all_selected_records':
            if p['time'] not in {'all','unspecified'}:return stop('replan_required','time_scope_conflict',p,evidence)
            p['time']='all';p['needs']=sorted(set(p['needs'])-{'time'})
            ir['time_scope']='all_selected_records'
        else:
            interval=(t.start,t.end)
            if p['time']!='unspecified':
                try:model_interval=bounds(p['time'],policy['reference_date'])
                except ValueError:return stop('replan_required','model_time_not_comparable',p,evidence)
                if model_interval!=interval:return stop('replan_required','time_scope_conflict',p,evidence)
            p['needs']=sorted(set(p['needs'])-{'time'})
            ir['date_interval']=list(interval)
    if selection.grain:
        if p['metric'] not in INVENTORY:return stop('replan_required','inventory_selection_not_applicable',p,evidence)
        try:caps=inventory_capabilities(path,snapshot_sha256)
        except (sqlite3.Error,ValueError):return stop('blocked','inventory_capability_inspection',p,evidence,ir)
        evidence.append(dict(kind='source_grain_capabilities',capabilities=caps))
        grain=selection.grain.kind;ir['inventory_grain']=grain
        if grain=='batch':return stop('unsupported','batch_execution_not_verified' if caps['batch'] else 'batch_identity_missing',p,evidence,ir)
        if grain=='inventory_record':
            if not caps['inventory_record']:return stop('unsupported','record_identity_missing',p,evidence,ir)
            if p['metric'] not in {'stock_quantity','expiry_quantity'}:return stop('replan_required','metric_grain_conflict',p,evidence,ir)
            if p['filters'].get('distinct')=='product' or 'product' in p['group']:return stop('replan_required','record_vs_product_conflict',p,evidence,ir)
        else:
            if not caps['source_product_identifier']:return stop('unsupported','product_identity_missing',p,evidence,ir)
            if p['metric']!='stock_quantity' or p['operation'] not in {'list','count'} or p['group']:
                return stop('replan_required','product_grain_operation_conflict',p,evidence,ir)
            if p['filters'].get('distinct')!='product':return stop('replan_required','product_distinct_not_in_plan',p,evidence,ir)
            # Physical lowering, not a semantic-plan rewrite: retrieve matching
            # records under the unchanged predicates, then DISTINCT source IDs.
            physical=copy.deepcopy(p);physical['operation']='list';physical['filters'].pop('distinct')
            fetched=previous_resolve(physical,path,snapshot_sha256,policy,profile,validator,request_basis=request_basis)
            result=fetched['execution']
            if result['status']=='answer':
                index=result['result']['columns'].index('product_id')
                ids=sorted({row[index] for row in result['result']['rows']})
                value=dict(value=len(ids)) if p['operation']=='count' else dict(columns=['source_product_id'],rows=[[id] for id in ids])
                result=dict(result,result=value)
            ir['distinct_on']='source_product_identifier'
            return dict(original_plan=original,resolved_plan=p,evidence=evidence+fetched['evidence'],execution=result,resolver=VERSION,execution_ir=ir)
    if 'date_interval' not in ir:
        r=previous_resolve(p,path,snapshot_sha256,policy,profile,validator,request_basis=request_basis)
        r['original_plan']=original;r['resolver']=VERSION;r['evidence']=evidence+r['evidence'];r['execution_ir']=ir
        return r
    # Prepare only the established measure annotation for direct interval SQL;
    # do not run the old all-record executor before applying a selected interval.
    column=profile.get('recorded_net_columns',{}).get(p['metric'])
    registered={'invoice_amount':'invoices.amount_cents','sales_line_amount':'sale_lines.amount_cents'}
    if column and p['filters'].get('net')=='requested' and column==registered.get(p['metric']):
        p['filters'].pop('net');p['needs']=sorted(set(p['needs'])-{'definition'})
        evidence.append(dict(kind='configured_recorded_amount',column=column))
    if p['scope']!='own':return stop('unsupported','scope',p,evidence,ir)
    r=dict(original_plan=original,resolved_plan=p,evidence=evidence,resolver=VERSION,execution_ir=ir)
    r['execution']=_execute_interval(p,path,tuple(ir['date_interval']))
    return r
