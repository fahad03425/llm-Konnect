"""Reviewed analytics profiles: preview actual records, then approve that preview."""
import hashlib
import json
import os
import tempfile
from sqlalchemy import inspect

GRAINS={'headers':'sales_invoice','lines':'sales_line','products':'product',
        'batches':'inventory_batch','purchase_headers':'purchase_invoice',
        'purchase_lines':'purchase_line','customers':'customer_balance_snapshot',
        'suppliers':'supplier_balance_snapshot'}
FIELDS={
 'headers':['id','date','amount','customer_id','payment_method','paid','balance','tax','discount','cancelled','status','cashier'],
 'lines':['id','invoice_id','product_id','product_code','barcode','name','strength','form','quantity','bonus','loose','sub_quantity','unit','sub_unit','pack_size','amount','cost_amount','category','company','payment_method','batch','date','customer_id','cashier','status','cancelled'],
 'products':['id','product_code','barcode','name','strength','form','unit','pack_size','stock','reorder_level','category','company','salt'],
 'batches':['id','product_id','quantity','sub_quantity','expiry','batch','purchase_price','sale_price','reorder_level'],
 'purchase_headers':['id','date','amount','supplier_id','status','posted','cancelled','paid','balance'],
 'purchase_lines':['id','invoice_id','product_id','quantity','unit_price','amount','unit','pack_size','name','category','company','batch','date','supplier_id','status','posted','cancelled'],
 'customers':['id','name','balance','business_key'], 'suppliers':['id','name','balance','business_key']}
INHERITABLE={
 'lines':{'headers':['date','payment_method','customer_id','cashier','status','cancelled'],
          'products':['name','unit','pack_size','category','company']},
 'purchase_lines':{'purchase_headers':['date','supplier_id','status','posted','cancelled'],
                   'products':['name','unit','pack_size','category','company']},
 'batches':{'products':['name','unit','pack_size']}}


def schema_signature(engine,database,tables):
    inspector=inspect(engine)
    identity=engine.url.render_as_string(hide_password=True)
    if engine.dialect.name=='sqlite':
        # Creator-based SQLite engines have a generic URL; bind approval to the
        # actual database file so equal schemas at different paths do not share it.
        with engine.connect() as conn:
            identity=next((row[2] for row in conn.exec_driver_sql('PRAGMA database_list') if row[1]=='main'),identity) or identity
    source_hash=hashlib.sha256(str(identity).encode()).hexdigest()
    payload=dict(database=database,dialect=engine.dialect.name,source_sha256=source_hash,tables={
        t:[dict(name=c['name'],type=str(c['type'])) for c in inspector.get_columns(t)] for t in sorted(tables)})
    return hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest()


def profile_path(signature):
    from app.schema.profile import _get_store_dir
    return _get_store_dir()/'relational_roles'/f'{signature}.json'


def review(engine,database,tables,profile,grains,policies=None):
    from app.analytics.capability_data import load_relational
    from app.analytics.relational_contract import validate_profile
    validate_profile(profile)
    if not tables or len(set(tables))!=len(tables):raise ValueError('Select distinct tables for analytics review')
    if not set(tables)<=set(inspect(engine).get_table_names()):raise ValueError('Selected tables no longer exist')
    if set(profile)-set(GRAINS):raise ValueError('Unknown analytics relation role')
    if set(grains)!=set(profile) or any(grains[r]!=GRAINS[r] for r in profile):
        raise ValueError('Confirm the record grain for every mapped relation')
    if len({s['table'] for s in profile.values()})!=len(profile):
        raise ValueError('One physical table cannot have multiple unqualified grains')
    if not {s['table'] for s in profile.values()}<=set(tables):
        raise ValueError('Mapped relations must stay inside selected scope')
    for role,spec in profile.items():
        if set(spec.get('fields',{}))-set(FIELDS[role]):raise ValueError('Unknown semantic fields: '+role)
        for field,(parent,parent_field) in spec.get('inherit',{}).items():
            if field!=parent_field or field not in INHERITABLE.get(role,{}).get(parent,[]):
                raise ValueError('Only invariant parent context may be inherited; measures cannot cross record grains: '+role+'.'+field)
    from app.analytics.relational_contract import REFERENCE_ROLES
    for (role,field),parent in REFERENCE_ROLES.items():
        if role in profile and parent in profile and field in profile[role]['fields']:
            column=profile[role]['fields'][field]
            if not any(link[0]==column and link[1]==parent for link in profile[role].get('links',[])):
                raise ValueError('Review the relationship for '+role+'.'+field+' -> '+parent)
    policies=policies or {}
    if set(policies)-{'stock_price_basis'}:raise ValueError('Unsupported source policy')
    if 'stock_price_basis' in policies and policies['stock_price_basis'] not in {'same_native_unit','main_unit_with_sub_items'}:
        raise ValueError('Invalid stock price basis')
    # Explicitly reviewed joins need not have database-declared constraints.
    # Actual keys, target cardinality and coverage are always checked.
    ds=load_relational(engine,tables,profile,database,policies=policies,require_fk=False)
    signature=schema_signature(engine,database,tables)
    payload=dict(relations=profile,grains=grains,policies=policies,require_fk=False,
                 schema_signature=signature,version=2)
    token=hashlib.sha256(json.dumps(dict(profile=payload,snapshot=ds.evidence['snapshot_sha256']),sort_keys=True).encode()).hexdigest()
    return dict(preview_token=token,signature=signature,profile=payload,
                unmapped_tables=sorted(set(tables)-{s['table'] for s in profile.values()}),
                readiness=ds.evidence['source_readiness'],relationships=ds.evidence['relationships'],
                qualification='Prerequisite coverage only; business meanings and units require reviewer confirmation')


def approve(engine,database,tables,profile,grains,policies,preview_token):
    result=review(engine,database,tables,profile,grains,policies)
    if not preview_token or result['preview_token']!=preview_token:
        raise ValueError('Source records or review settings changed. Preview again before approval.')
    path=profile_path(result['signature']);path.parent.mkdir(parents=True,exist_ok=True)
    payload=dict(result['profile'],approved_preview_token=preview_token)
    fd,name=tempfile.mkstemp(dir=path.parent,suffix='.tmp')
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as handle:json.dump(payload,handle,indent=2)
        os.replace(name,path)
    finally:
        if os.path.exists(name):os.remove(name)
    return dict(result,approved=True)


def reviewed_profile_available(sources):
    """Check configuration without reading record data or guessing a layout."""
    mode,payload=sources
    if mode=='asaan_sqlite':
        from pathlib import Path
        import sqlite3
        from sqlalchemy import create_engine
        from app.analytics.capability_data import ASAAN
        paths,scope=payload
        for alias,path in paths.items():
            if alias not in ASAAN or not Path(path).is_file():continue
            engine=create_engine('sqlite://',creator=lambda p=Path(path):sqlite3.connect(p.resolve().as_uri()+'?mode=ro',uri=True))
            try:
                selected=scope.get(alias)
                if selected is None:selected=set(inspect(engine).get_table_names())
                saved=profile_path(schema_signature(engine,alias,selected))
                if saved.is_file() and json.loads(saved.read_text()).get('version')==2:return True
            except Exception:
                continue
            finally:engine.dispose()
        return False
    if mode!='connected_db':return False
    from app.connectors.sql import SQLConnector
    from sqlalchemy import create_engine
    name,records,registry=payload;record=registry.get_db_connection(name)
    if record is None:return False
    connector=SQLConnector(record.connection_string,db_type=record.db_type);engine=connector._get_engine()
    if not hasattr(engine,'dialect'):
        engine.close()
        engine=create_engine('sqlite://',creator=connector._get_engine)
    try:
        tables={r.table_name for r in records if getattr(r,'table_name',None)}
        path=profile_path(schema_signature(engine,name,tables))
        return path.is_file() and json.loads(path.read_text()).get('version')==2
    finally:engine.dispose()
