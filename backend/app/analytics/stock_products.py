"""Per-product stock aggregation in recorded units, without cross-product totals."""
from decimal import Decimal,InvalidOperation
from app.analytics.recorded_execution import aggregate,stop


def execute_stock_products(p,tables,today):
    if p['time']!='now':return stop('unsupported','inventory_snapshot_date_not_mapped')
    if p['operation'] not in {'list','sum'}:return stop('unsupported','inventory_operation_not_mapped')
    if p['filters']:return stop('unsupported','unmapped_inventory_group_filter')
    if p['needs']:return stop('clarify',*p['needs'])
    products=tables['inventory.tbl_3']
    if products and all('CURRENT_STOCK_UNITS' in r for r in products):
        seen=set();rows=[];sources=[]
        for r in products:
            if r['ID'] is None or r['ID'] in seen:return stop('blocked','duplicate_catalog_id')
            seen.add(r['ID'])
            if not r.get('UNIT_NAME'):return stop('blocked','missing_stock_unit_metadata')
            try:value=aggregate([r['CURRENT_STOCK_UNITS']])
            except ValueError:return stop('blocked','invalid_stock_source_value')
            rows.append([r['ID'],r['NAME'],r['UNIT_NAME'],value])
            sources.append(dict(source_file=r['source_file'],source_row=r['source_row'],label='Product '+str(r['ID'])))
        return dict(status='answer',result=dict(columns=['product_id','name','unit','quantity_native'],rows=rows),
            sources=sources[:100],source_count=len(sources),provenance=dict(reference_date=str(today),read_only=True,
            measure='Recorded product CurrentStockUnits per product; not a batch-derived sum',
            snapshot_asof='not independently verified',calculator='KPIEngine.recorded_sum',stock_basis='product_master_current_stock',source_rows_capped=len(sources)>100))
    catalog={};seen=set();groups={};sources=[]
    for r in tables['inventory.tbl_3']:
        if r['ID'] in catalog:return stop('blocked','duplicate_catalog_id')
        if not r.get('UNIT_NAME'):return stop('blocked','missing_stock_unit_metadata')
        catalog[r['ID']]=r
    for row in tables['inventory.tbl_10']:
        if row['ID'] is None or row['ID'] in seen:return stop('blocked','duplicate_stock_record_id')
        seen.add(row['ID']);product=catalog.get(row['PRODUCT_ID'])
        if product is None:return stop('blocked','unresolved_stock_product')
        try:
            q=Decimal(str(row['QUANTITY']));sub=Decimal(str(row['SUB_ITEMS']))
            if not q.is_finite() or not sub.is_finite():raise ValueError('nonfinite')
        except (ValueError,InvalidOperation,KeyError):return stop('blocked','invalid_stock_source_value')
        groups.setdefault(product['ID'],([],[]))[0].append(q)
        groups[product['ID']][1].append(sub)
        sources.append(dict(source_file=row['source_file'],source_row=row['source_row'],label='Stock record '+str(row['ID'])))
    if set(catalog)-set(groups):return stop('blocked','product_without_stock_records')
    rows=[]
    for key in sorted(groups,key=lambda k:str(k)):
        r=catalog[key]
        rows.append([key,r['NAME'],r['UNIT_NAME'],aggregate(groups[key][0]),aggregate(groups[key][1])])
    return dict(status='answer',result=dict(columns=['product_id','name','unit','quantity_native','sub_items_native'],rows=rows),
        sources=sources[:100],source_count=len(sources),provenance=dict(reference_date=str(today),
        read_only=True,measure='Per-product recorded stock quantities; native main and sub-items separate',
        snapshot_asof='not independently verified',calculator='KPIEngine.recorded_sum',
        matched_stock_records=len(sources),source_rows_capped=len(sources)>100))
