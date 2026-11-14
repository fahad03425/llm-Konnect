"""Record-grain operations using only approved semantic relations."""
from datetime import datetime
from zoneinfo import ZoneInfo

def execute_records(plan,ds,today,context):
    from app.analytics.capability_engine import answer,clarify,unsupported,number,day,index,_period,_within,_entity,_group
    kind=context.get('calculation_kind')
    if kind not in {'distinct_sold_products','latest_purchase_date','invoice_record_max','intraday_invoice_count','purchased_quantity'}:return None
    if plan['group'] and kind!='purchased_quantity':return unsupported('record calculation cannot substitute grouped aggregates')
    allowed={'product','distinct'} if kind=='distinct_sold_products' else {'product'} if kind in {'latest_purchase_date','purchased_quantity'} else set()
    if set(plan['filters'])-allowed:return unsupported('unverified condition for record calculation')
    rel=ds.relations
    if kind=='purchased_quantity':
        bounds=_period(plan,context,today)
        if isinstance(bounds,dict):return bounds
        products=rel.get('products',[]);pindex=index(products)
        entity=_entity(plan,context,products)
        if isinstance(entity,dict):return entity
        headers=index(rel.get('purchase_headers',[]));lines=rel.get('purchase_lines',[])
        if not headers or not lines:return unsupported('purchase_headers','purchase_lines')
        rows=[]
        for line in lines:
            if entity is not None and line.get('product_id') not in entity:continue
            header=headers.get(line.get('invoice_id'))
            if header is None:raise ValueError('Orphan purchase line')
            d=line.get('date') or header.get('date')
            row=dict(line,date=d)
            if not _within(row,bounds):continue
            if row.get('quantity') is None:return unsupported('purchase_lines.quantity')
            prod=pindex.get(row.get('product_id'),{})
            unit=row.get('unit') or prod.get('unit') or 'recorded_unit'
            rows.append(dict(row,product=row.get('name') or prod.get('name') or row.get('product_id'),unit=unit,quantity=number(row['quantity'])))
        groups=['product','unit'] if entity is not None or 'product' in plan.get('group',[]) else ['unit']
        return answer(dict(columns=groups+['value'],rows=_group(rows,'quantity',groups)),rows,ds,today,
            'Recorded purchased quantities from purchase lines; native units kept separate without conversion',
            date_range=[str(d) for d in bounds] if bounds else 'all selected records',
            match_status='matched_records' if rows else 'no_matching_records',calculation_kind='purchased_quantity')
    if kind=='latest_purchase_date':
        if plan['metric']!='purchase_amount' or plan['operation']!='list':return unsupported('latest purchase plan shape')
        products=rel.get('products',[]);entity=_entity(plan,context,products)
        if isinstance(entity,dict):return entity
        if entity is None:return clarify('product_selection','Latest purchase kis medicine ki chahiye? Verified naam ya code dein.')
        headers=index(rel.get('purchase_headers',[]));rows=[]
        if not headers or not rel.get('purchase_lines'):return unsupported('purchase headers and lines')
        for line in rel['purchase_lines']:
            if line.get('product_id') not in entity:continue
            header=headers.get(line.get('invoice_id'))
            if header is None:raise ValueError('Orphan purchase line')
            rows.append(dict(line,date=day(header.get('date'))))
        latest=max((r['date'] for r in rows),default=None)
        selected=[r for r in rows if r['date']==latest];seen=set();result=[]
        for r in sorted(selected,key=lambda r:(str(r['product_id']),str(r['invoice_id']),str(r['id']))):
            key=(r['product_id'],r['invoice_id'])
            if key not in seen:result.append([r['product_id'],r['invoice_id'],str(r['date'])]);seen.add(key)
        from app.analytics.pagination import page
        shown,paging=page(result,ds,plan,today,context)
        return answer(dict(columns=['product_id','purchase_id','recorded_purchase_date'],rows=shown,pagination=paging),selected,ds,today,
            'Latest recorded purchase date; all same-date purchases retained; date-only data cannot establish intraday ordering',
            rows_capped=paging['has_more'],match_status='matched_records' if selected else 'no_matching_records')
    if kind=='intraday_invoice_count':
        if plan['metric']!='invoice_count' or plan['operation']!='count':return unsupported('intraday invoice count plan shape')
        interval=context.get('intraday_interval')
        if not isinstance(interval,list) or len(interval)!=2:return unsupported('explicit intraday boundaries required')
        start,end=map(datetime.fromisoformat,interval)
        if start.tzinfo is None or end.tzinfo is None or end<=start:raise ValueError('Invalid zoned intraday interval')
        rows=rel.get('headers',[])
        if not rows:return unsupported('headers')
        precision=ds.evidence.get('source_date_precision')
        if precision=='date_only' or context.get('source_timestamp_precision')=='date_only':return unsupported('source dates lack time-of-day precision')
        if precision=='unconfirmed' and context.get('source_timestamp_precision')!='timestamp':
            return clarify('source_timestamp_precision','File ki dates ko full original timestamps kehna verified hai? Date-only values ko midnight timestamps nahin samjha jayega.',[('Original values full timestamps hain','timestamp'),('Sirf calendar dates hain','date_only')])
        parsed=[];naive=False
        for row in rows:
            value=row.get('date');raw=str(value)
            if len(raw)<=10:return unsupported('source dates lack time-of-day precision')
            stamp=datetime.fromisoformat(raw);naive|=stamp.tzinfo is None;parsed.append((row,stamp))
        zone=ds.policies.get('timestamp_timezone') or ds.evidence.get('source_options',{}).get('timezone') or context.get('source_timestamp_timezone')
        if naive and not zone:return clarify('source_timestamp_timezone','Source ke timezone-naive timestamps kis timezone mein recorded hain? Source owner se confirm karein.',[('Asia/Karachi local time','Asia/Karachi'),('UTC timestamps','UTC')])
        selected=[row for row,stamp in parsed if start<=(stamp.replace(tzinfo=ZoneInfo(zone)) if stamp.tzinfo is None else stamp)<end]
        return answer(dict(value=len(selected)),selected,ds,today,'Count of recorded invoices within explicit start-inclusive/end-exclusive zoned timestamps',
            timestamp_interval=interval,source_timestamp_timezone=zone or 'offset-aware source values',match_status='matched_records' if selected else 'no_matching_records')
    bounds=_period(plan,context,today)
    if isinstance(bounds,dict):return bounds
    if kind=='invoice_record_max':
        if plan['metric']!='invoice_amount' or plan['operation']!='max':return unsupported('per-invoice maximum shape')
        source=rel.get('headers',[])
        if not source:return unsupported('headers')
        selected=[r for r in source if _within(r,bounds)]
        value=max((number(r.get('amount')) for r in selected),default=None)
        return answer(dict(value=value),selected,ds,today,'Maximum individual recorded invoice amount; not a maximum grouped sum',
            date_range=[str(d) for d in bounds] if bounds else 'all selected records',match_status='matched_records' if selected else 'no_matching_records')
    if plan['metric']!='sold_quantity' or plan['operation']!='count' or plan['filters'].get('distinct')!='product':return unsupported('distinct product count plan shape')
    if 'product' in plan['filters']:return unsupported('distinct product count with a named product requires separate entity resolution')
    source=rel.get('lines',[]);headers=index(rel.get('headers',[]));selected=[]
    if not source:return unsupported('lines')
    for line in source:
        row=dict(line);header=headers.get(line.get('invoice_id'))
        if row.get('date') is None:
            if header is None:raise ValueError('Orphan sales line')
            row['date']=header.get('date')
        if _within(row,bounds):selected.append(row)
    if any(r.get('product_id') is None for r in selected):return unsupported('verified product identity on every selected sales line; labels cannot substitute')
    return answer(dict(value=len({r['product_id'] for r in selected})),selected,ds,today,
        'Distinct verified recorded product IDs appearing on sales lines; not units, invoice count or never-sold products',
        date_range=[str(d) for d in bounds] if bounds else 'all selected records',match_status='matched_records' if selected else 'no_matching_records')
