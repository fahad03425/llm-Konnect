"""Opt-in staging sidecar. Does not route chat, infer plans, or write databases.

Supported snapshot contract is explicit; production schemas need a reviewed ETL.
Never pass model/user-provided Context as trusted resolution evidence.
"""
from dataclasses import dataclass
from datetime import date, timedelta
import hashlib
from pathlib import Path
import sqlite3
from typing import Callable

VERSION = 'pharmacy-shadow-v1'


@dataclass(frozen=True)
class Context:
    snapshot: Path
    snapshot_sha256: str
    tenant: str
    reference_date: str
    unit: str | None = None
    # Independently identified omissions; these must not come from model needs.
    unresolved: tuple[str, ...] = ()


def file_sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def outcome(status, reasons=(), **extra):
    return dict(status=status, reasons=sorted(set(reasons)), **extra)


def bounds(token, reference):
    day = date.fromisoformat(reference)
    if token == 'today': return day.isoformat(), (day+timedelta(days=1)).isoformat()
    if token == 'yesterday': return (day-timedelta(days=1)).isoformat(), day.isoformat()
    if token == 'current_month': return day.replace(day=1).isoformat(), (day+timedelta(days=1)).isoformat()
    if token == 'previous_month':
        start = day.replace(day=1)
        return (start-timedelta(days=1)).replace(day=1).isoformat(), start.isoformat()
    if token == 'previous_week':
        end = day-timedelta(days=day.weekday())
        return (end-timedelta(days=7)).isoformat(), end.isoformat()
    if token == 'all': return None
    raise ValueError('Unmapped temporal convention')


def execute(plan, context: Context, validator: Callable[[dict], bool]):
    """Validate and compile a small supported semantic subset to fixed SQL.

    Returns source IDs and exact integer money in cents. No conversion between
    unit types, invented dates, raw SQL inputs, fallback tables, or silent filters.
    """
    if not isinstance(context, Context) or not context.tenant:
        return outcome('blocked', ['trusted_context_required'])
    if not callable(validator) or not validator(plan): return outcome('invalid', ['plan_contract'])
    if plan['scope'] != 'own': return outcome('unsupported', ['scope'])
    missing = set(plan['needs']) | set(context.unresolved)
    if plan['metric'] == 'unknown': missing.add('metric')
    if plan['operation'] == 'unknown': missing.add('definition')
    if missing: return outcome('clarify', missing)
    metric, op, filters = plan['metric'], plan['operation'], plan['filters']
    stock = metric in {'stock_quantity', 'expiry_batches', 'expiry_quantity'}
    allowed_ops = {
        'invoice_amount': {'sum','average'}, 'invoice_count': {'count'},
        'sales_line_amount': {'sum'}, 'sold_quantity': {'sum'},
        'stock_quantity': {'sum','exists'}, 'expiry_quantity': {'sum'},
        'expiry_batches': {'list'},
    }
    if metric not in allowed_ops or op not in allowed_ops[metric]: return outcome('unsupported', ['metric_operation'])
    allowed_filters = {'product','unit'} | ({'expiry','positive_stock','stock','expiry_within_days'} if stock else set())
    if set(filters)-allowed_filters: return outcome('unsupported', ['unmapped_filter'])
    groups = plan['group']
    allowed_groups = {'product','unit'} if stock else {'day','product','unit'}
    if len(groups)!=len(set(groups)) or set(groups)-allowed_groups: return outcome('unsupported', ['group'])
    if metric in {'invoice_amount','invoice_count'} and any(g!='day' for g in groups):
        return outcome('unsupported', ['header_amount_cannot_be_allocated_to_lines'])
    if metric in {'invoice_amount','invoice_count'} and 'unit' in filters:
        return outcome('unsupported', ['header_unit_filter'])
    if op in {'exists','list'} and groups: return outcome('unsupported', ['group_operation'])
    if plan['time']=='unspecified': return outcome('clarify',['time'])
    if stock and plan['time']!='now': return outcome('unsupported',['historical_stock_snapshot_unavailable'])
    if not stock:
        try: interval=bounds(plan['time'],context.reference_date)
        except ValueError:
            return outcome('clarify',['year']) if plan['time'].startswith(('month:','month_day_range:')) else outcome('unsupported',['time_mapping'])
    if filters.get('stock') not in {None,'zero'}: return outcome('clarify',['threshold','unit'])
    if filters.get('expiry') not in {None,'expired','near','earliest'}: return outcome('unsupported',['expiry_filter'])
    if filters.get('expiry')=='near' and not filters.get('expiry_within_days'): return outcome('clarify',['time_boundary'])
    if 'expiry_within_days' in filters and filters.get('expiry')!='near': return outcome('unsupported',['horizon_without_near_expiry'])
    if context.unit and filters.get('unit') and context.unit!=filters['unit']: return outcome('blocked',['unit_context_conflict'])
    path=Path(context.snapshot).resolve()
    if not context.snapshot_sha256 or not path.is_file() or file_sha(path)!=context.snapshot_sha256:
        return outcome('blocked',['snapshot_identity'])
    try: date.fromisoformat(context.reference_date)
    except ValueError: return outcome('blocked',['reference_date'])
    # URI read-only plus query_only: no externally supplied SQL or identifiers.
    connection=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)
    try:
        connection.execute('PRAGMA query_only=ON')
        steps=[0]
        def budget():
            steps[0]+=1
            return int(steps[0]>1000)
        connection.set_progress_handler(budget,1000)
        if metric in {'invoice_amount','invoice_count'}:
            table='invoices i'; tenant='i.tenant'; timecol='i.sold_at'; source='i.id'
            value='i.net_amount_cents'; unitcol=None; group_expr={'day':'substr(i.sold_at,1,10)'}
        elif stock:
            table='stock_batches b JOIN products p ON p.tenant=b.tenant AND p.id=b.product_id'
            tenant='b.tenant';source='b.id';value='b.quantity';unitcol='b.unit';group_expr={'product':'p.id','unit':'b.unit'}
        else:
            table='sales_lines l JOIN invoices i ON i.tenant=l.tenant AND i.id=l.invoice_id JOIN products p ON p.tenant=l.tenant AND p.id=l.product_id'
            tenant='l.tenant';timecol='i.sold_at';source='l.id'
            value='l.quantity' if metric=='sold_quantity' else 'l.net_amount_cents';unitcol='l.unit'
            group_expr={'product':'p.id','unit':'l.unit','day':'substr(i.sold_at,1,10)'}
        clauses=[tenant+'=?'];params=[context.tenant]
        if not stock and interval:
            clauses += [timecol+'>=?',timecol+'<?'];params+=list(interval)
        if filters.get('product'):
            if metric in {'invoice_amount','invoice_count'}: return outcome('unsupported',['header_product_filter'])
            matches=connection.execute('SELECT id FROM products WHERE tenant=? AND lower(name)=lower(?)',(context.tenant,filters['product'])).fetchall()
            if len(matches)!=1: return outcome('clarify',['entity'])
            clauses+=['p.id=?'];params+=[matches[0][0]]
        unit=filters.get('unit') or context.unit
        if unit and unitcol:
            known=connection.execute('SELECT 1 FROM '+table+' WHERE '+tenant+'=? AND '+unitcol+'=? LIMIT 1',(context.tenant,unit)).fetchone()
            if known is None: return outcome('clarify',['unit'])
        if unit and unitcol: clauses += [unitcol+'=?'];params+=[unit]
        if stock:
            if filters.get('positive_stock') is True: clauses+=['b.quantity>0']
            if filters.get('stock')=='zero': clauses+=['b.quantity=0']
            expiry=filters.get('expiry')
            if expiry=='expired':
                # Frozen application policy: expired reports only include stock still held.
                clauses+=['b.expiry_date<?','b.quantity>0'];params+=[context.reference_date]
            elif expiry=='near':
                end=date.fromisoformat(context.reference_date)+timedelta(days=filters['expiry_within_days'])
                clauses+=['b.expiry_date>=?','b.expiry_date<=?','b.quantity>0'];params += [context.reference_date,end.isoformat()]
            elif expiry=='earliest':
                clauses+=['b.quantity>0','b.expiry_date>=?'];params+=[context.reference_date]
            if metric.startswith('expiry_') and expiry is None: return outcome('clarify',['definition'])
        where=' WHERE '+' AND '.join(clauses)
        sources=connection.execute('SELECT '+source+' FROM '+table+where+' ORDER BY '+source+' LIMIT 1001',params).fetchall()
        if len(sources)>1000: return outcome('blocked',['source_row_budget'])
        if metric in {'stock_quantity','expiry_quantity','sold_quantity'} and op=='sum' and 'unit' not in groups and not unit:
            units=connection.execute('SELECT DISTINCT '+unitcol+' FROM '+table+where,params).fetchall()
            if len(units)>1: return outcome('clarify',['unit'])
        if op=='list':
            columns=['batch','product','expiry_date','quantity','unit']
            rows=connection.execute('SELECT b.id,p.id,b.expiry_date,b.quantity,b.unit FROM '+table+where+' ORDER BY b.expiry_date,b.id',params).fetchall()
            if filters.get('expiry')=='earliest' and rows: rows=[row for row in rows if row[2]==rows[0][2]]
            selected={row[0] for row in rows};sources=[row for row in sources if row[0] in selected]
            result=dict(columns=columns,rows=[list(row) for row in rows])
        elif op=='exists':
            result=dict(value=bool(connection.execute('SELECT EXISTS(SELECT 1 FROM '+table+where+' AND '+value+'>0)',params).fetchone()[0]))
        else:
            aggregate='COUNT(*)' if op=='count' else 'AVG('+value+')' if op=='average' else 'COALESCE(SUM('+value+'),0)'
            if groups:
                expressions=[group_expr[g] for g in groups];select=','.join(expressions)
                query='SELECT '+select+','+aggregate+' FROM '+table+where+' GROUP BY '+select+' ORDER BY '+select
                rows=connection.execute(query,params).fetchall()
                result=dict(columns=groups+['value'],rows=[list(row) for row in rows])
            else: result=dict(value=connection.execute('SELECT '+aggregate+' FROM '+table+where,params).fetchone()[0])
            if metric in {'invoice_amount','sales_line_amount'}: result['value_unit']='PKR_cents'
        return outcome('answer',result=result,source_ids=[row[0] for row in sources],executor=VERSION)
    except sqlite3.Error:
        return outcome('blocked',['snapshot_schema_or_query_failure'])
    finally: connection.close()


def execute_inventory_sample(plan, context: Context, validator):
    """Separate, deliberately small adapter for inventory(id, product, qty).

    This source is a single-scope file, not a multi-tenant relational dataset.
    It has no units or historical records. Never fabricate missing fields.
    """
    if not isinstance(context,Context) or context.tenant!='sample_single_scope':
        return outcome('blocked',['sample_scope'])
    if not validator(plan): return outcome('invalid',['plan_contract'])
    if plan['scope']!='own': return outcome('unsupported',['scope'])
    if plan['needs'] or context.unresolved: return outcome('clarify',set(plan['needs'])|set(context.unresolved))
    if plan['metric']!='stock_quantity': return outcome('unsupported',['sample_missing_capability'])
    if plan['time']!='now': return outcome('unsupported',['historical_stock_snapshot_unavailable'])
    if plan['filters'].get('stock')=='low': return outcome('clarify',['threshold','unit'])
    if set(plan['filters'])-{'product'} or plan['group']: return outcome('unsupported',['sample_unmapped_condition'])
    if plan['operation']=='sum': return outcome('clarify',['unit'])
    if plan['operation'] not in {'exists','list'}: return outcome('unsupported',['metric_operation'])
    p=Path(context.snapshot).resolve()
    if not p.is_file() or file_sha(p)!=context.snapshot_sha256:return outcome('blocked',['snapshot_identity'])
    c=sqlite3.connect(p.as_uri()+'?mode=ro',uri=True)
    try:
        c.execute('PRAGMA query_only=ON')
        rows=c.execute('SELECT id,product,qty FROM inventory ORDER BY id LIMIT 1001').fetchall()
        if len(rows)>1000:return outcome('blocked',['source_row_budget'])
        if plan['filters'].get('product'):
            matches=[r for r in rows if r[1].casefold()==plan['filters']['product'].casefold()]
            if len(matches)!=1:return outcome('clarify',['entity'])
            rows=matches
        if any(type(r[2]) is not int or r[2]<0 for r in rows):return outcome('blocked',['inventory_quality'])
        result=dict(value=any(r[2]>0 for r in rows)) if plan['operation']=='exists' else dict(columns=['product','stored_quantity'],rows=[[r[1],r[2]] for r in rows],quantity_unit='not_recorded')
        return outcome('answer',result=result,source_ids=[r[0] for r in rows],executor=VERSION+'-inventory-sample')
    except sqlite3.Error:return outcome('blocked',['snapshot_schema_or_query_failure'])
    finally:c.close()
