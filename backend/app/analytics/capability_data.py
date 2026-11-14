"""Trusted semantic roles for pharmacy analytics, independent of question wording.

Chroma discovers sources; calculations read complete selected source relations.
Unknown layouts require an approved role profile, never first-name-match SQL.
"""
from dataclasses import dataclass,field
import hashlib
import json
from pathlib import Path
import sqlite3
import time

from sqlalchemy import create_engine,inspect,text


@dataclass
class Dataset:
    relations: dict
    policies: dict=field(default_factory=dict)
    evidence: dict=field(default_factory=dict)


def relation(table,key,fields,links=()):
    return dict(table=table,key=key,fields=dict(id=key,**fields),links=list(links))


POS={
 'headers':relation('tbl_SalesHeader','BillNo',dict(date='InvoiceDateTime',amount='NetTotalAmount',
    cancelled='IsCancelled',discount='ItemDiscountTotal',paid='PaidAmount',balance='BalanceAmount',cashier='CashierUser')),
 'lines':relation('tbl_SalesDetails','SaleDetailID',dict(invoice_id='BillNo',product_id='ProductCode',
    name='ProductName',quantity='Quantity',bonus='BonusUnits',amount='Amount',loose='IsLooseUnit',batch='BatchNumber'),
    [('BillNo','headers','BillNo')]),
 'products':relation('tbl_Products','Code',dict(name='Name',unit='Unit',pack_size='PackSize',stock='CurrentStockUnits',
    reorder_level='MinStockLevel',category='Group',company='Manufacturer',salt='GenericSalt')),
 'batches':relation('tbl_Batches','BatchID',dict(product_id='ProductCode',quantity='StockUnits',expiry='ExpiryDate',
    batch='BatchNumber',purchase_price='PurchasePrice',sale_price='SalePrice'),[('ProductCode','products','Code')]),
 'purchase_headers':relation('tbl_PurchaseHeader','TransactionNumber',dict(date='InvoiceDate',amount='NetPayable',
    supplier_id='SupplierID',posted='IsPosted',loose_purchase='IsLoosePurchase',cancelled='IsCancelled'),[('SupplierID','suppliers','SupplierID')]),
 'purchase_lines':relation('tbl_PurchaseDetails','PurchaseDetailID',dict(invoice_id='TransactionNumber',product_id='ProductCode',
    quantity='Quantity',unit_price='PurchasePrice',pack_size='PackSize',amount='TotalAmount'),[('TransactionNumber','purchase_headers','TransactionNumber')]),
 'suppliers':relation('tbl_Suppliers','SupplierID',dict(name='Name',balance='Balance')),
 'customers':relation('tbl_Customers','CustomerID',dict(balance='KhataBalance')),
}

ASAAN={
 'sales':{
  'headers':relation('tbl_21','ID',dict(date='TIME_STAMP',amount='GRAND_TOTAL',tax='TOTAL_TAX',discount='TOTAL_DISCOUNT',
    customer_id='CUSTOMER_ID',payment_method='PAYMENT_TYPE',paid='PAID',balance='AMOUNT_DUE')),
  'lines':relation('tbl_22','ID',dict(invoice_id='TRANSACTION_ID',name='PRODUCT_NAME',quantity='QUANTITY',
    sub_quantity='SUB_ITEMS',unit='UNIT_NAME',sub_unit='SUB_UNIT_NAME',amount='SUB_TOTAL',cost_amount='PURCHASE_SUB_TOTAL'))},
 'inventory':{
  'products':relation('tbl_3','ID',dict(name='NAME',unit='UNIT_NAME',pack_size='ITEMS_PER_UNIT')),
  'batches':relation('tbl_10','ID',dict(product_id='PRODUCT_ID',quantity='QUANTITY',sub_quantity='SUB_ITEMS',expiry='EXPIRY_DATE',
    batch='BATCH_NUMBER',purchase_price='PURCHASE_PRICE',sale_price='SALE_PRICE',reorder_level='REORDER_LEVEL')),
  'purchase_headers':relation('tbl_14','ID',dict(date='SENT_DATE',amount='TOTAL',supplier_id='VENDOR_ID')),
  'purchase_lines':relation('tbl_15','ID',dict(invoice_id='PORDER_ID',product_id='PRODUCT_ID',quantity='QUANTITY',unit_price='UNIT_PRICE',amount='LINE_TOTAL')),
  'suppliers':relation('tbl_5','ID',dict(name='NAME',balance='BALANCE')),
  'customers':relation('tbl_8','ID',dict(balance='BALANCE'))},
}


def validate_dataset(dataset):
    """Verify identities before any join; unknown values are not defaulted."""
    for role,rows in dataset.relations.items():
        seen=set()
        for row in rows:
            if row.get('id') is None or row['id'] in seen:raise ValueError('Missing/duplicate semantic key: '+role)
            seen.add(row['id'])
    from app.analytics.source_readiness import assess_source
    dataset.evidence['source_readiness']=assess_source(dataset.relations,dataset.policies)
    from app.analytics.product_identity import audit_product_references
    dataset.evidence['product_identity']=audit_product_references(dataset)
    return dataset


def load_relational(engine,selected,profile,database,*,policies=None,require_fk=True):
    from app.analytics.relational_contract import validate_profile,bind_relationships
    validate_profile(profile)
    inspector=inspect(engine);available=set(inspector.get_table_names())
    selected=set(selected);relations={};mapping={};total=0;start=time.monotonic()
    for role,spec in profile.items():
        table=spec['table']
        if table not in selected:continue
        if table not in available:raise ValueError('Mapped table missing: '+role)
        cols={c['name'] for c in inspector.get_columns(table)}
        if spec['key'] not in cols:raise ValueError('Role profile key missing: '+role)
        actual_pk=inspector.get_pk_constraint(table).get('constrained_columns')
        if actual_pk!=[spec['key']] and spec.get('identity_kind')!='approved_unique_business_key':raise ValueError('Role profile primary key mismatch: '+role)
        missing=set(spec['fields'].values())-cols
        if missing:raise ValueError('Mapped columns missing: '+role+': '+', '.join(sorted(missing)))
        fields=dict(spec['fields'])
        if require_fk:
            for child,parent_role,parent_col in spec.get('links',[]):
                parent=profile[parent_role]['table']
                if parent not in selected:continue
                if not any(f['constrained_columns']==[child] and f['referred_table']==parent and f['referred_columns']==[parent_col]
                           for f in inspector.get_foreign_keys(table)):
                    raise ValueError('Role profile relationship mismatch: '+role)
        mapping[role]=dict(table=table,fields=fields)
    with engine.connect() as conn:
        if engine.dialect.name=='mssql':conn.exec_driver_sql('SET LOCK_TIMEOUT 2000')
        if engine.dialect.name=='sqlite':conn.exec_driver_sql('PRAGMA query_only=ON')
        quote=engine.dialect.identifier_preparer.quote
        for role,spec in mapping.items():
            fields=spec['fields'];physical=list(dict.fromkeys(fields.values()))
            sql='SELECT '+','.join(quote(c) for c in physical)+' FROM '+quote(spec['table'])+' ORDER BY '+quote(fields['id'])
            rows=[]
            for i,row in enumerate(conn.execute(text(sql)).mappings(),1):
                total+=1
                if total>100000 or time.monotonic()-start>20:raise ValueError('Semantic source read budget')
                rows.append(dict({k:row[v] for k,v in fields.items()},source_file=f'sql://{database}/{spec["table"]}',source_row=i))
            relations[role]=rows
    validate_dataset(Dataset(relations))
    relations,relationships=bind_relationships(relations,profile)
    evidence=dict(adapter='semantic_role_profiles_v1',database=database,bindings=mapping,relationships=relationships,complete_selected_relations=True,
        snapshot_sha256=hashlib.sha256(json.dumps(relations,sort_keys=True,default=str).encode()).hexdigest())
    return validate_dataset(Dataset(relations,policies or {},evidence))


def _file_dataset(records,domain):
    if len(records)!=1:raise ValueError('Select one file snapshot; overlapping files are not automatically merged')
    from app.connectors.base import detect_connector
    from app.schema.profile import source_signature,source_identity,confirmed_mapping
    from app.schema.source_contract import read_frame
    rec=records[0];connector=detect_connector(rec.file_path);frame=read_frame(connector,rec.file_path,domain)
    if len(frame)>100000:raise ValueError('Semantic source row budget')
    sig=source_signature(list(frame.columns),connector.__class__.__name__,domain,source_identity(rec.file_path,frame.attrs.get('selected_sheet')))
    mapping=confirmed_mapping(sig,frame,domain)
    if mapping is None:raise ValueError('Source requires an approved column mapping')
    from app.analytics.capability_files import build_file_dataset
    return build_file_dataset(frame,mapping,rec,sig)


def load_dataset(sources,domain='pharmacy'):
    mode,payload=sources
    if mode=='generic_files':return _file_dataset(payload,domain)
    if mode=='connected_db':
        from app.connectors.sql import SQLConnector
        name,records,registry=payload;rec=registry.get_db_connection(name)
        if rec is None:raise ValueError('Selected database is not registered')
        connector=SQLConnector(rec.connection_string,db_type=rec.db_type);engine=connector._get_engine()
        if not hasattr(engine,'dialect'):
            engine.close()
            engine=create_engine('sqlite://',creator=connector._get_engine)
        selected={r.table_name for r in records if getattr(r,'table_name',None)}
        # Saved server-approved profiles can map renamed relations/columns. They
        # are never accepted from the model or natural-language question.
        from app.schema.profile import _get_store_dir
        from app.schema.relational_review import schema_signature,profile_path
        signature=schema_signature(engine,name,selected)
        saved=profile_path(signature)
        profile=json.loads(saved.read_text()) if saved.is_file() else None
        if profile is None:
            if not {'tbl_SalesHeader','tbl_Products'}<=set(inspect(engine).get_table_names()):raise ValueError('Unrecognized database layout needs an approved semantic role profile')
            profile=dict(relations=POS,policies={})
        result=load_relational(engine,selected,profile['relations'],name,policies=profile.get('policies',{}),require_fk=profile.get('require_fk',True))
        if profile.get('version')==2:result.evidence['analytics_review']=dict(version=2,grains=profile['grains'],schema_signature=signature)
        return result
    if mode=='asaan_sqlite':
        paths,scope=payload;all_relations={};bindings={};combined_policies={};legacy_sales=True
        for alias,path in paths.items():
            if alias not in ASAAN:continue
            engine=create_engine('sqlite://',creator=lambda p=Path(path):sqlite3.connect(p.resolve().as_uri()+'?mode=ro',uri=True))
            selected=scope.get(alias)
            if selected is None:selected=set(inspect(engine).get_table_names())
            from app.schema.relational_review import schema_signature,profile_path
            saved=profile_path(schema_signature(engine,alias,selected))
            profile=json.loads(saved.read_text()) if saved.is_file() else dict(relations=ASAAN[alias],policies={'stock_price_basis':'main_unit_with_sub_items'})
            if alias=='sales' and profile.get('version')==2:legacy_sales=False
            try:ds=load_relational(engine,selected,profile['relations'],alias,
                    policies=profile.get('policies',{}),require_fk=profile.get('require_fk',False))
            finally:engine.dispose()
            if set(all_relations)&set(ds.relations):raise ValueError('Overlapping semantic relations across selected databases need a reviewed federation contract')
            for policy,value in ds.policies.items():
                if policy in combined_policies and combined_policies[policy]!=value:raise ValueError('Conflicting source policies: '+policy)
                combined_policies[policy]=value
            all_relations.update(ds.relations);bindings[alias]=ds.evidence
        # Only a unique exact catalog name may link legacy name-only lines.
        by_name={}
        for product in all_relations.get('products',[]):
            by_name.setdefault(str(product.get('name','')).strip().casefold(),[]).append(product['id'])
        for row in all_relations.get('lines',[]) if legacy_sales else []:
            matches=by_name.get(str(row.get('name','')).strip().casefold(),[])
            if len(matches)==1:row['product_id']=matches[0]
        return validate_dataset(Dataset(all_relations,combined_policies,dict(adapter='registered_asaan_roles_v1',sources=bindings)))
    raise ValueError('Unsupported semantic source mode')
