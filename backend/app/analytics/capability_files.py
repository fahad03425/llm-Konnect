"""Approved column roles for file snapshots. No filename or header guessing."""
import hashlib
from pathlib import Path
import pandas as pd
from app.analytics.capability_data import Dataset,validate_dataset


def build_file_dataset(frame,mapping,record,signature):
    original_dates=[value for source,role in mapping.items() if role=='date' for value in frame[source].dropna().tolist()]
    date_only=any(isinstance(v,str) and len(v.strip())==10 for v in original_dates)
    from app.schema.source_contract import prepare_values
    frame=prepare_values(frame,mapping)
    def column(*roles):
        for role in roles:
            matches=[source for source,target in mapping.items() if target==role]
            if len(matches)>1:raise ValueError('Ambiguous approved role: '+role)
            if matches:return matches[0]
        return None
    roles={
        'invoice_id':column('invoice_id','purchase_order_no'),'date':column('date'),
        'invoice_amount':column('invoice_total','net_payable'), 'amount':column('amount','sales_subtotal'),
        'quantity':column('quantity'),'unit':column('unit_name'),'sub_quantity':column('sub_items'),
        'product_id':column('product_code','product_id'),'name':column('description','product_name'),
        'supplier_id':column('supplier_id'),'supplier_name':column('supplier_name'),
        'customer_id':column('customer_id'),'category':column('category'),'company':column('manufacturer'),
        'payment_method':column('payment_method'),'tax':column('line_tax_amount','tax','tax_amount'),
        'discount':column('line_discount_amount','discount_amount','discount'),
        'invoice_tax':column('invoice_tax'),'invoice_discount':column('invoice_discount'),
        'unit_cost':column('cost'),'cost_amount':column('line_cost'),
        'stock':column('stock_qty','closing_stock_qty'),'reorder_level':column('reorder_level'),
        'batch':column('batch_no'),'expiry':column('expiry_date'),'pack_size':column('pack_size'),
        'sale_price':column('unit_price'),'purchase_price':column('cost'),
        'customer_balance':column('customer_balance'),'supplier_balance':column('supplier_payable_amount'),
        'status':column('status'),'cancelled':column('is_cancelled'),'location':column('warehouse','rack_location')}
    headers={};products={};suppliers={};lines=[];raw=[]
    def merge(target,key,row,fields):
        if key is None:return
        if key in target:
            if any(target[key].get(k)!=row.get(k) for k in fields):raise ValueError('Conflicting repeated snapshot identity: '+str(key))
        else:target[key]=row
    for i,(_,source) in enumerate(frame.iterrows(),1):
        row={}
        for role,col in roles.items():
            if col is None:continue
            value=source[col]
            if pd.isna(value):value=None
            elif hasattr(value,'item'):value=value.item()
            row[role]=value
        ref=dict(source_file=record.filename,source_row=i+1)
        raw.append(dict(row,**ref))
        invoice=row.get('invoice_id');pid=row.get('product_id')
        header={k:row.get(k) for k in ['date','customer_id','payment_method','supplier_id','status','cancelled']}
        header.update(id=invoice,amount=row.get('invoice_amount'),tax=row.get('invoice_tax'),discount=row.get('invoice_discount'),**ref)
        merge(headers,invoice,header,['date','amount','customer_id','payment_method','supplier_id','status','cancelled','tax','discount'])
        product={k:row.get(k) for k in ['name','unit','category','company','pack_size','reorder_level']}
        product.update(id=pid,**ref);merge(products,pid,product,['name','unit','category','company','pack_size','reorder_level'])
        sid=row.get('supplier_id')
        merge(suppliers,sid,dict(id=sid,name=row.get('supplier_name'),**ref),['name'])
        line={k:v for k,v in row.items() if k not in {'invoice_amount','invoice_tax','invoice_discount','stock','customer_balance','supplier_balance'}}
        line.update(id=i,**ref);lines.append(line)
    dataset=Dataset(dict(headers=list(headers.values()),lines=lines,products=list(products.values()),suppliers=list(suppliers.values())),{},
        dict(adapter='approved_flat_profile_v1',mapping_signature=signature,columns=roles,complete_selected_relations=True,
             snapshot_sha256=hashlib.sha256(Path(record.file_path).read_bytes()).hexdigest()))
    dataset.file_rows=raw
    dataset.evidence['source_date_precision']='date_only' if date_only else 'unconfirmed'
    dataset.policies['file_record_kind']=frame.attrs.get('source_options',{}).get('record_kind')
    dataset.evidence['selected_sheet']=frame.attrs.get('selected_sheet')
    dataset.evidence['source_options']=frame.attrs.get('source_options',{})
    return validate_dataset(dataset)


def apply_file_kind(dataset,kind):
    """Explicit file grain narrows relations; transaction data never becomes stock implicitly."""
    grain=dataset.evidence.get('source_options',{}).get('record_grain','unspecified')
    raw=getattr(dataset,'file_rows',[])
    if grain in {'sales_invoice','purchase_invoice'}:
        ids=[r.get('invoice_id') for r in raw]
        if any(v is None for v in ids) or len(set(ids))!=len(ids):raise ValueError('Invoice grain requires one unique invoice identity per row')
    if kind=='inventory' and grain=='product' and any(r.get('batch') is not None for r in raw):
        raise ValueError('Product grain conflicts with mapped batch records')
    if kind=='inventory' and grain=='inventory_batch' and any(r.get('batch') is None for r in raw):
        raise ValueError('Inventory batch grain requires a batch identity on every row')
    if kind=='sales':
        dataset.relations={k:v for k,v in dataset.relations.items() if k in {'headers','lines','products'}}
    elif kind=='purchases':
        dataset.relations=dict(purchase_headers=dataset.relations['headers'],purchase_lines=dataset.relations['lines'],
            products=dataset.relations['products'],suppliers=dataset.relations.get('suppliers',[]))
        for line in dataset.relations['purchase_lines']:
            if 'unit_cost' in line:line['unit_price']=line['unit_cost']
    elif kind=='inventory':
        products={r['id']:dict(r) for r in dataset.relations['products']};batches=[];seen=set()
        raw=getattr(dataset,'file_rows',[])
        if any(r.get('product_id') is None for r in raw):raise ValueError('Inventory requires an approved product identity column')
        has_batch=any(r.get('batch') is not None for r in raw)
        for i,row in enumerate(raw,1):
            pid=row['product_id'];quantity=row.get('stock',row.get('quantity'))
            if quantity is None:raise ValueError('Inventory record has no approved stock/quantity value')
            if has_batch:
                if row.get('batch') is None:raise ValueError('Mixed batch and non-batch stock grain')
                key=(pid,row['batch'],row.get('location'))
                if key in seen:raise ValueError('Duplicate batch snapshot key; confirm grain instead of summing duplicates')
                batches.append(dict(id=i,product_id=pid,batch=row['batch'],expiry=row.get('expiry'),quantity=quantity,
                    sub_quantity=row.get('sub_quantity',0),purchase_price=row.get('purchase_price'),sale_price=row.get('sale_price'),
                    source_file=row['source_file'],source_row=row['source_row']))
            else:
                key=pid
                if key in seen:raise ValueError('Duplicate product snapshot key; select one snapshot or confirm batch grain')
                products[pid]['stock']=quantity
            seen.add(key)
        dataset.relations=dict(products=list(products.values()),batches=batches)
    elif kind in {'customers','suppliers'}:
        identity='customer_id' if kind=='customers' else 'supplier_id';balance='customer_balance' if kind=='customers' else 'supplier_balance'
        accounts={}
        for row in getattr(dataset,'file_rows',[]):
            key=row.get(identity)
            if key is None or row.get(balance) is None:raise ValueError('Account snapshot requires approved account ID and account-balance columns')
            if key in accounts and accounts[key]['balance']!=row[balance]:raise ValueError('Conflicting account snapshots; choose an as-of snapshot')
            accounts[key]=dict(id=key,name=row.get('supplier_name') if kind=='suppliers' else None,balance=row[balance],source_file=row['source_file'],source_row=row['source_row'])
        dataset.relations={kind:list(accounts.values())}
    else:raise ValueError('Unknown explicitly selected file record kind')
    dataset.evidence['record_kind']=kind
    return validate_dataset(dataset)


def parse_file_dates(dataset,context):
    """Ambiguous date text needs a source-bound format choice, never day-first guessing."""
    from datetime import datetime,date
    from zoneinfo import ZoneInfo
    from app.analytics.capability_engine import clarify
    formats={'dmy_slash':'%d/%m/%Y','mdy_slash':'%m/%d/%Y','dmy_dash':'%d-%m-%Y','mdy_dash':'%m-%d-%Y'}
    selected=context.get('source_date_format');needs_format=False
    for rows in dataset.relations.values():
        for row in rows:
            for field in ['date','expiry']:
                value=row.get(field)
                if value is None:continue
                try:
                    if isinstance(value,datetime):stamp=value
                    elif isinstance(value,date):stamp=datetime.combine(value,datetime.min.time())
                    else:stamp=datetime.fromisoformat(str(value))
                except ValueError:
                    if selected not in formats:needs_format=True;continue
                    stamp=datetime.strptime(str(value),formats[selected])
                if stamp.tzinfo is not None:stamp=stamp.astimezone(ZoneInfo(dataset.evidence.get('source_options',{}).get('timezone','Asia/Karachi')))
                row[field]=stamp.isoformat()
    if needs_format:
        return clarify('source_date_format','Selected file ki date format kaunsi hai? Ambiguous day/month ko guess nahin karunga.',
            [('DD/MM/YYYY','dmy_slash'),('MM/DD/YYYY','mdy_slash'),('DD-MM-YYYY','dmy_dash'),('MM-DD-YYYY','mdy_dash')])
    dataset.evidence['date_policy']='ISO/Excel typed dates, or explicit source format; offset timestamps converted to '+dataset.evidence.get('source_options',{}).get('timezone','Asia/Karachi')
    return None
