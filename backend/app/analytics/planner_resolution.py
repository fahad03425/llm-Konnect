"""Versioned staging resolution over trusted schema/policy evidence, never gold.

No question text, evaluation IDs or expected answers enter this module. The
caller must authorize Context and Policy; dataclasses are not credentials.
"""
from dataclasses import dataclass
import copy
from pathlib import Path
import sqlite3
import unicodedata
from app.analytics.planner_shadow import Context, execute, execute_inventory_sample, file_sha, outcome

VERSION='structured-resolution-v2'

@dataclass(frozen=True)
class Policy:
    adapter: str
    # Explicit schema semantics approved by the backend, not inferred from labels.
    recorded_net_columns: tuple = ()
    unit_aliases: tuple = ()
    snapshot_sha256: str = ''

def normalize(value):return unicodedata.normalize('NFKC',value).casefold().strip()

def inspect(context,policy):
    path=Path(context.snapshot).resolve()
    if not context.tenant or not path.is_file() or file_sha(path)!=context.snapshot_sha256:
        raise ValueError('snapshot_identity')
    if policy.adapter=='inventory_sample' and context.tenant!='sample_single_scope':raise ValueError('sample_scope')
    c=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)
    try:
        c.execute('PRAGMA query_only=ON')
        tables={row[0] for row in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if len(tables)>100:raise ValueError('resolution_schema_budget')
        steps=[0]
        def budget():
            steps[0]+=1
            return int(steps[0]>1000)
        c.set_progress_handler(budget,1000)
        schema={t:{row[1] for row in c.execute('PRAGMA table_info("'+t.replace('"','""')+'")')} for t in tables}
        # Fixed adapter mappings; introspection verifies these mappings, not an
        # automatic guess that arbitrary similar column names share semantics.
        if policy.adapter=='inventory_sample':
            required={'inventory':{'id','product','qty'}}
            if not all(cols<=schema.get(t,set()) for t,cols in required.items()):raise ValueError('snapshot_schema')
            catalog=c.execute('SELECT id,product FROM inventory ORDER BY id LIMIT 1001').fetchall()
            units=[]
        elif policy.adapter=='relational':
            catalog=c.execute('SELECT id,name FROM products WHERE tenant=? ORDER BY id LIMIT 1001',(context.tenant,)).fetchall() if {'tenant','id','name'}<=schema.get('products',set()) else []
            units=set()
            for table in ['sales_lines','stock_batches']:
                if {'tenant','unit'}<=schema.get(table,set()):
                    units.update(row[0] for row in c.execute('SELECT DISTINCT unit FROM '+table+' WHERE tenant=? LIMIT 101',(context.tenant,)))
            units=sorted(units)
        else:raise ValueError('unregistered_adapter')
        if len(catalog)>1000 or len(units)>100:raise ValueError('resolution_budget')
        return schema,catalog,units
    finally:c.close()

def resolve(plan,context,policy,validator):
    original=copy.deepcopy(plan)
    trace=[]
    def finish(result,resolved=None):
        return dict(original_plan=original,resolved_plan=resolved,evidence=trace,execution=result,resolver=VERSION)
    if not isinstance(context,Context):return finish(outcome('blocked',['trusted_context_required']))
    if not isinstance(policy,Policy) or policy.snapshot_sha256!=context.snapshot_sha256:
        return finish(outcome('blocked',['resolution_policy_snapshot_mismatch']))
    if not callable(validator) or not validator(plan):return finish(outcome('invalid',['plan_contract']))
    try:schema,catalog,units=inspect(context,policy)
    except (ValueError,sqlite3.Error) as e:return finish(outcome('blocked',[str(e) if isinstance(e,ValueError) else 'snapshot_schema']))
    p=copy.deepcopy(plan);f=p['filters'];metric=p['metric'];needs=set(p['needs'])
    trace.append(dict(kind='snapshot_schema',snapshot_sha256=context.snapshot_sha256,adapter=policy.adapter,tenant=context.tenant))
    # Contradictions are structural, irrespective of missing model prerequisites.
    if f.get('stock')=='zero' and (f.get('positive_stock') is True or f.get('expiry') in {'expired','near','earliest'}):
        return finish(outcome('invalid',['contradictory_stock_constraints']))
    if context.unit and f.get('unit') and normalize(context.unit)!=normalize(f['unit']):
        aliases=dict(policy.unit_aliases)
        if aliases.get(normalize(f['unit']),normalize(f['unit']))!=normalize(context.unit):
            return finish(outcome('blocked',['unit_context_conflict']))
    if p['scope']!='own':return finish(outcome('unsupported',['scope']))
    # Dataset capability precedes optional questions about unavailable calculations.
    if policy.adapter=='inventory_sample':
        if metric!='stock_quantity':return finish(outcome('unsupported',['sample_missing_capability']))
        if p['time'] not in {'now','unspecified'}:return finish(outcome('unsupported',['historical_stock_snapshot_unavailable']))
    else:
        required={
            'invoice_amount':{'invoices':{'tenant','id','sold_at','net_amount_cents'}},
            'invoice_count':{'invoices':{'tenant','id','sold_at'}},
            'sales_line_amount':{'invoices':{'tenant','id','sold_at'},'sales_lines':{'tenant','id','invoice_id','product_id','unit','quantity','net_amount_cents'},'products':{'tenant','id','name'}},
            'sold_quantity':{'invoices':{'tenant','id','sold_at'},'sales_lines':{'tenant','id','invoice_id','product_id','unit','quantity'},'products':{'tenant','id','name'}},
            'stock_quantity':{'stock_batches':{'tenant','id','product_id','unit','quantity','expiry_date'},'products':{'tenant','id','name'}},
            'expiry_batches':{'stock_batches':{'tenant','id','product_id','unit','quantity','expiry_date'},'products':{'tenant','id','name'}},
            'expiry_quantity':{'stock_batches':{'tenant','id','product_id','unit','quantity','expiry_date'},'products':{'tenant','id','name'}},
        }
        if metric=='unknown':return finish(outcome('clarify',['metric']))
        if metric not in required:return finish(outcome('unsupported',['metric_operation']))
        if any(not columns<=schema.get(table,set()) for table,columns in required[metric].items()):
            return finish(outcome('unsupported',['dataset_missing_capability']))
    # Resolve only explicit literals; never infer a missing product from a question.
    if f.get('product'):
        matches=[(id,name) for id,name in catalog if normalize(name)==normalize(f['product'])]
        if len(matches)==1:
            id,name=matches[0];f['product']=name;needs.discard('entity')
            trace.append(dict(kind='unique_catalog_match',literal=plan['filters']['product'],id=id,canonical_name=name))
        else:needs.add('entity')
    if f.get('unit'):
        literal=normalize(f['unit']);canonical=dict(policy.unit_aliases).get(literal,literal)
        if canonical in units:
            f['unit']=canonical;needs.discard('unit')
            trace.append(dict(kind='unit_catalog_match',literal=literal,canonical=canonical))
        else:needs.add('unit')
    elif context.unit and context.unit in units:
        needs.discard('unit');trace.append(dict(kind='trusted_context_unit',canonical=context.unit))
    column={'invoice_amount':'invoices.net_amount_cents','sales_line_amount':'sales_lines.net_amount_cents'}.get(metric)
    if f.get('net')=='requested' and column in policy.recorded_net_columns:
        # Consume a representation annotation only when mapped column semantics
        # explicitly prove it; never clear profit/cost definitions this way.
        f.pop('net');needs.discard('definition')
        trace.append(dict(kind='configured_measure_definition',column=column,definition='recorded_net_amount'))
    if f.get('stock') in {'low','running_out','high','overstock'}:
        needs.update(['threshold','unit'])
    if f.get('expiry')=='near' and not f.get('expiry_within_days'):needs.add('time_boundary')
    if p['time'].startswith(('month:','month_day_range:')):needs.add('year')
    needs.update(context.unresolved)
    p['needs']=sorted(needs)
    if needs:return finish(outcome('clarify',needs),p)
    executor=execute_inventory_sample if policy.adapter=='inventory_sample' else execute
    return finish(executor(p,context,validator),p)
