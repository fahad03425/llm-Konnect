"""Schema-verified Pharmacy POS binding; no question-specific rules or invented facts."""
import hashlib
import json
from sqlalchemy import inspect, text


CONTRACT={
 'tbl_SalesHeader':(['BillNo','InvoiceDateTime','NetTotalAmount','IsCancelled'],['BillNo']),
 'tbl_SalesDetails':(['SaleDetailID','BillNo','ProductCode','ProductName','Quantity','BonusUnits','Amount','IsLooseUnit'],['SaleDetailID']),
 'tbl_Products':(['Code','Name','Unit','PackSize','CurrentStockUnits','MinStockLevel'],['Code']),
 'tbl_Batches':(['BatchID','ProductCode','BatchNumber','ExpiryDate','StockUnits'],['BatchID']),
 'tbl_PurchaseHeader':(['TransactionNumber','InvoiceDate','NetPayable','IsCancelled'],['TransactionNumber']),
}


def _unique(rows,key):
    result={}
    for row in rows:
        value=row.get(key)
        if value is None or value in result:raise ValueError('Missing or duplicate source key: '+key)
        result[value]=row
    return result


def bind_frames(frames,metric,database):
    """Bind checked source fields. Technical row references never replace business IDs."""
    def tagged(row,table,index):
        return dict(row,source_file=f'sql://{database}/{table}',source_row=index+1)
    tables={}
    if metric in {'invoice_amount','invoice_count','sales_line_amount','sold_quantity'}:
        headers=frames['tbl_SalesHeader'];_unique(headers,'BillNo')
        tables['sales.tbl_21']=[tagged(dict(ID=r['BillNo'],TIME_STAMP=r['InvoiceDateTime'],
            GRAND_TOTAL=r['NetTotalAmount'],IS_CANCELLED=r['IsCancelled']), 'tbl_SalesHeader',i) for i,r in enumerate(headers)]
        if metric in {'sales_line_amount','sold_quantity'}:
            products=_unique(frames['tbl_Products'],'Code');lines=frames['tbl_SalesDetails']
            _unique(lines,'SaleDetailID');output=[]
            for i,r in enumerate(lines):
                product=products.get(r['ProductCode'])
                if product is None:raise ValueError('Sales line has no verified product key')
                unit=product['Unit'];pack=product['PackSize'];loose=r['IsLooseUnit']
                if unit is None or pack is None or loose not in {False,True,0,1}:raise ValueError('Quantity basis is missing')
                # Preserve the source's loose/non-loose flag and pack-size basis.
                # No conversion or assumed Pack label is introduced.
                basis=f"{'loose' if loose else 'non-loose'}; {unit}; recorded pack size {pack}"
                bonus=r['BonusUnits']
                if bonus is None:raise ValueError('Bonus quantity is missing')
                output.append(tagged(dict(ID=r['SaleDetailID'],TRANSACTION_ID=r['BillNo'],
                    PRODUCT_NAME=r['ProductName'],QUANTITY=r['Quantity'],SUB_ITEMS=0,
                    RECORDED_BONUS_UNITS=bonus,SUB_TOTAL=r['Amount'],UNIT_NAME=basis,
                    SUB_UNIT_NAME=None,PRODUCT_CODE=r['ProductCode']), 'tbl_SalesDetails',i))
            tables['sales.tbl_22']=output
    elif metric=='purchase_amount':
        rows=frames['tbl_PurchaseHeader'];_unique(rows,'TransactionNumber')
        tables['inventory.tbl_14']=[tagged(dict(ID=r['TransactionNumber'],SENT_DATE=r['InvoiceDate'],
            TOTAL=r['NetPayable'],IS_CANCELLED=r['IsCancelled']),'tbl_PurchaseHeader',i) for i,r in enumerate(rows)]
    elif metric in {'stock_quantity','expiry_batches'}:
        products=frames['tbl_Products'];_unique(products,'Code')
        batches=frames['tbl_Batches'];_unique(batches,'BatchID')
        tables['inventory.tbl_3']=[tagged(dict(ID=r['Code'],NAME=r['Name'],UNIT_NAME=r.get('Unit'),CURRENT_STOCK_UNITS=r.get('CurrentStockUnits')),'tbl_Products',i) for i,r in enumerate(products)]
        tables['inventory.tbl_10']=[tagged(dict(ID=r['BatchID'],PRODUCT_ID=r['ProductCode'],
            QUANTITY=r['StockUnits'],SUB_ITEMS=0,EXPIRY_DATE=r['ExpiryDate'],
            BATCH_NUMBER=r['BatchNumber']),'tbl_Batches',i) for i,r in enumerate(batches)]
    else:raise ValueError('No verified source binding for metric: '+metric)
    return tables


def load(sql_connector,records,plan,database):
    """Validate table scope, declared keys, FKs and columns before reading values."""
    metric=plan['metric']
    if metric in {'invoice_amount','invoice_count'}:required={'tbl_SalesHeader'}
    elif metric in {'sales_line_amount','sold_quantity'}:required={'tbl_SalesHeader','tbl_SalesDetails','tbl_Products'}
    elif metric=='purchase_amount':required={'tbl_PurchaseHeader'}
    elif metric in {'stock_quantity','expiry_batches'}:required={'tbl_Products','tbl_Batches'}
    else:raise ValueError('No verified source binding for metric: '+metric)
    selected={r.table_name for r in records if getattr(r,'table_name',None)}
    if not required.issubset(selected):raise ValueError('Required tables are outside selected scope: '+', '.join(sorted(required-selected)))
    engine=sql_connector._get_engine();inspector=inspect(engine)
    metadata={}
    for table in sorted(required):
        columns,pk=CONTRACT[table]
        actual={c['name'] for c in inspector.get_columns(table)}
        if not set(columns).issubset(actual):raise ValueError('Unverified source columns: '+table)
        if inspector.get_pk_constraint(table)['constrained_columns']!=pk:raise ValueError('Unverified primary key: '+table)
        metadata[table]=dict(columns=columns,pk=pk)
    for child,key,parent,parentkey in [('tbl_SalesDetails','BillNo','tbl_SalesHeader','BillNo'),
                                       ('tbl_Batches','ProductCode','tbl_Products','Code')]:
        if child not in required:continue
        if not any(f['constrained_columns']==[key] and f['referred_table']==parent and f['referred_columns']==[parentkey]
                   for f in inspector.get_foreign_keys(child)):raise ValueError('Unverified foreign key: '+child)
    frames={}
    with engine.connect() as conn:
        if engine.dialect.name=='mssql':conn.exec_driver_sql('SET LOCK_TIMEOUT 2000')
        quote=engine.dialect.identifier_preparer.quote
        for table in sorted(required):
            cols=CONTRACT[table][0]
            query='SELECT '+','.join(quote(c) for c in cols)+' FROM '+quote(table)+' ORDER BY '+','.join(quote(c) for c in CONTRACT[table][1])
            rows=conn.execute(text(query)).mappings()
            values=[]
            for row in rows:
                if len(values)>=100000:raise ValueError('Source row budget exceeded')
                values.append(dict(row))
            frames[table]=values
    tables=bind_frames(frames,metric,database)
    manifest=dict(adapter='declared_relational_source_v1',database=database,bindings=metadata,
        snapshot_sha256=hashlib.sha256(json.dumps(frames,sort_keys=True,default=str).encode()).hexdigest(),
        date_policy='actual source local timestamps; no default dates',
        quantity_policy='native quantity by loose flag, unit and pack size; BonusUnits separate, no packaging conversion')
    return tables,manifest
