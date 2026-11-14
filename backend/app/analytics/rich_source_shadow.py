"""Read-only execution over reviewed, pseudonymized v3 source mappings.
Not a schema guesser, live router, account ledger, or model inference service.
"""
from datetime import date,timedelta
from pathlib import Path
import sqlite3
from app.analytics.planner_shadow import file_sha,outcome,bounds

def execute(plan,snapshot,snapshot_sha256,policy,validator,*,request_basis=None):
    if not callable(validator) or not validator(plan):return outcome('invalid',['plan_contract'])
    path=Path(snapshot).resolve()
    if not path.is_file() or file_sha(path)!=snapshot_sha256:return outcome('blocked',['snapshot_identity'])
    # The semantic planner cannot prove that the user accepts an undated export
    # as the evidence basis. Trusted caller context must establish it separately.
    if request_basis!='supplied_extract':return outcome('blocked',['source_basis_not_confirmed'])
    try:date.fromisoformat(policy['reference_date']);policy['snapshot_asof']
    except (KeyError,ValueError,TypeError):return outcome('blocked',['policy_configuration'])
    if plan['scope']!='own':return outcome('unsupported',['scope'])
    m,op,f=plan['metric'],plan['operation'],plan['filters']
    if len(set(plan['group']))!=len(plan['group']):return outcome('invalid',['duplicate_group'])
    # Capabilities derive from explicit source mappings, never plausible totals.
    if m=='supplier_balance':return outcome('unsupported',['supplier_paid_and_balance_amounts_missing'])
    if m=='payment_amount':return outcome('unsupported',['dated_payment_ledger_missing'])
    if m in {'profit','margin','expiry_loss'}:return outcome('unsupported',['required_cost_or_loss_ledger_missing'])
    if m=='expiry_batches':return outcome('unsupported',['batch_identity_missing'])
    if m=='stock_value':return outcome('unsupported',['native_unit_cost_basis_unverified'])
    if m=='customer_balance' and plan['time']!='all':return outcome('unsupported',['balance_asof_unverified'])
    if m=='stock_quantity' and plan['time']!='now':return outcome('unsupported',['historical_stock_unavailable'])
    if m=='stock_quantity' and op=='sum':return outcome('clarify',['unit'])
    allowed={'invoice_amount':{'sum','average'},'invoice_count':{'count'},'sales_line_amount':{'sum'},'purchase_amount':{'sum'},'customer_balance':{'sum'},'stock_quantity':{'list','count','exists'}}
    if m not in allowed or op not in allowed[m]:return outcome('unsupported',['metric_operation'])
    if f.get('stock')=='zero' and (f.get('positive_stock') is True or f.get('expiry') in {'expired','near'}):return outcome('invalid',['contradictory_stock_constraints'])
    if plan['needs']:return outcome('clarify',plan['needs'])
    if m=='stock_quantity':
        permitted={'expiry','positive_stock','expiry_within_days','stock','product'}
        groupmap={};table='inventory_records';idcol='id';datecol=None;value=None
        if f.get('stock') not in {None,'zero'}:return outcome('clarify',['threshold','unit'])
    elif m=='sales_line_amount':
        table='sale_lines l JOIN invoices i ON i.id=l.invoice_id';idcol='l.id';datecol='i.invoice_date';value='l.amount_cents'
        groupmap={'product':'l.product_id','customer':'i.customer_id','day':'i.invoice_date','month':'substr(i.invoice_date,1,7)'};permitted=set()
    elif m=='purchase_amount':
        table='purchases';idcol='id';datecol='purchase_date';value='invoice_amount_cents';groupmap={'supplier':'supplier_id','day':'purchase_date','month':'substr(purchase_date,1,7)'};permitted=set()
    else:
        table='invoices';idcol='id';datecol='invoice_date';value='balance_cents' if m=='customer_balance' else 'amount_cents'
        groupmap={'customer':'customer_id','day':'invoice_date','month':'substr(invoice_date,1,7)'};permitted=set()
    if set(f)-permitted:return outcome('unsupported',['unmapped_filter'])
    if set(plan['group'])-set(groupmap):return outcome('unsupported',['unmapped_group'])
    where=[];parameters=[]
    if datecol:
        if plan['time']=='unspecified':return outcome('clarify',['time'])
        try:period=bounds(plan['time'],policy['reference_date'])
        except ValueError:return outcome('unsupported',['time_mapping'])
        if period:where += [datecol+'>=?',datecol+'<?'];parameters+=list(period)
    else:
        # now is only the semantic stock-record token here. Policy explicitly
        # states snapshot_asof=null; callers must not claim real current stock.
        if f.get('positive_stock') is True:where+=['quantity_native>0']
        if f.get('stock')=='zero':where+=['quantity_native=0']
        expiry=f.get('expiry')
        if expiry=='expired':where+=['expiry_date<?','quantity_native>0'];parameters+=[policy['reference_date']]
        elif expiry=='near':
            if not f.get('expiry_within_days'):return outcome('clarify',['time_boundary'])
            end=date.fromisoformat(policy['reference_date'])+timedelta(days=f['expiry_within_days'])
            where+=['expiry_date>=?','expiry_date<=?','quantity_native>0'];parameters += [policy['reference_date'],end.isoformat()]
        elif expiry is not None:return outcome('unsupported',['expiry_mapping'])
        if 'expiry_within_days' in f and expiry!='near':return outcome('invalid',['orphan_expiry_horizon'])
        if f.get('product'):where+=['product_id=?'];parameters+=[f['product']]
    clause=(' WHERE '+' AND '.join(where)) if where else ''
    c=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)
    try:
        c.execute('PRAGMA query_only=ON');steps=[0]
        def budget():steps[0]+=1;return int(steps[0]>1000)
        c.set_progress_handler(budget,1000)
        sources=[row[0] for row in c.execute('SELECT '+idcol+' FROM '+table+clause+' ORDER BY '+idcol+' LIMIT 10001',parameters)]
        if len(sources)>10000:return outcome('blocked',['source_budget'])
        if op=='list':
            rows=c.execute('SELECT id,product_id,quantity_native,expiry_date FROM '+table+clause+' ORDER BY id',parameters).fetchall()
            result=dict(columns=['record_id','product_id','recorded_quantity_native','expiry_date'],rows=[list(r) for r in rows],quantity_unit='unverified')
        elif op=='exists':result=dict(value=bool(c.execute('SELECT 1 FROM '+table+clause+(' AND ' if where else ' WHERE ')+'quantity_native>0 LIMIT 1',parameters).fetchone()))
        else:
            expression='COUNT(*)' if op=='count' else 'AVG('+value+')' if op=='average' else 'COALESCE(SUM('+value+'),0)'
            groups=[groupmap[g] for g in plan['group']]
            if groups:
                cols=','.join(groups)
                rows=c.execute('SELECT '+cols+','+expression+' FROM '+table+clause+' GROUP BY '+cols+' ORDER BY '+cols,parameters).fetchall()
                result=dict(columns=plan['group']+['value'],rows=[list(r) for r in rows])
            else:result=dict(value=c.execute('SELECT '+expression+' FROM '+table+clause,parameters).fetchone()[0])
            if op!='count':result['value_unit']='source_money_cent_units'
        return outcome('answer',result=result,source_ids=sources,provenance=dict(snapshot_asof=policy['snapshot_asof'],reference_date=policy['reference_date'],source_bound=True,ledger_verified=False))
    except sqlite3.Error:return outcome('blocked',['schema_or_query_failure'])
    finally:c.close()
