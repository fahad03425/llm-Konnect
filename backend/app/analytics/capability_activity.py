"""Source-bound activity predicates with explicit period and threshold policies."""
from decimal import Decimal
from datetime import timedelta

def execute_activity(plan,ds,today,context):
    from app.analytics.capability_engine import _period,_within,_has,_entity,index,day,number,answer,clarify,unsupported
    m=plan['metric'];f=plan['filters'];stock=f.get('stock');sales=f.get('sales')
    if not ((m=='sold_quantity' and sales is not None) or (m=='stock_quantity' and stock in {'dead','overstock','high'}) or (m=='stock_movement' and stock in {'low','below_reorder_level'})):return None
    if plan['operation'] not in {'list','rank'}:
        return clarify('activity_output','Plan mein numeric quantity hai. Kya matching products ki activity list chahiye?', [('Matching products ki list, quantity ka invented total nahin','list')])
    if set(f)-{'product','sales','stock','inactive_days','movement'}:return unsupported('unmapped activity predicate')
    if m=='stock_movement' and f.get('movement') not in {'fast','slow'}:return unsupported('unmapped activity movement')
    if 'lines' not in ds.relations or 'products' not in ds.relations:return unsupported('joined sales history and product catalog')
    if 'inactive_days' in f:
        count=f['inactive_days']
        if type(count) is not int or not 1<=count<=3660:return unsupported('operation:invalid inactivity window')
        if plan['time'] not in {'now','unspecified','last_days:'+str(count)}:return dict(status='replan_required',reasons=['conflicting_inactivity_period'])
        bounds=(today-timedelta(days=count-1),today+timedelta(days=1))
    else:bounds=_period(plan,context,today)
    if isinstance(bounds,dict):return bounds
    if stock in {'dead','overstock','high'} and bounds is None:
        return clarify('reporting_period','Is stock decision ke liye finite sales interval chahiye; misal pichlay 90 din.')
    products=ds.relations['products'];headers=index(ds.relations.get('headers',[]));catalog=index(products)
    entity=_entity(plan,context,products)
    if isinstance(entity,dict):return entity
    active={pid:set() for pid in catalog}
    for r in ds.relations['lines']:
        pid=r.get('product_id')
        if pid not in catalog:return unsupported('verified sales-line product identity in selected catalog')
        h=headers.get(r.get('invoice_id'));value=r.get('date') if r.get('date') is not None else h.get('date') if h else None
        if value is None:return unsupported('verified sales date or invoice relation')
        d=day(value)
        if bounds and not bounds[0]<=d<bounds[1]:continue
        active[pid].add(str(d))
    threshold=None
    if sales=='occasional':
        if bounds is None:return clarify('reporting_period','Occasional sales ke liye finite interval chahiye, misal pichlay 30 din.')
        threshold=context.get('occasional_active_days')
        if threshold is None:return clarify('occasional_active_days','Selected interval mein maximum kitne active-sales days ko occasional kahen?',numeric=True)
    elif sales not in {None,'never'}:return unsupported('unmapped sales-activity definition')
    if stock in {'overstock','high'}:
        return clarify('overstock_policy','Overstock ke liye approved maximum stock ya days-cover policy chahiye; recorded minimum stock ko maximum nahin bana sakta.')
    if stock and not _has(products,'stock'):return unsupported('product-master stock for activity/stock intersection')
    if stock in {'low','below_reorder_level'} and not _has(products,'reorder_level'):return unsupported('products.reorder_level')
    rows=[];result=[]
    for product in products:
        pid=product['id'];days=len(active[pid]);quantity=number(product['stock']) if product.get('stock') is not None else None
        if entity is not None and pid not in entity:continue
        if sales=='never' and days:continue
        if sales=='occasional' and not 0<days<=threshold:continue
        if stock=='dead' and (quantity<=0 or days):continue
        if stock in {'low','below_reorder_level'} and not quantity<number(product['reorder_level']):continue
        rows.append(product);result.append([pid,product.get('name') or pid,days,quantity,product.get('unit')])
    if m=='stock_movement':result.sort(key=lambda r:(-r[2] if f.get('movement')=='fast' else r[2],str(r[0])))
    else:result.sort(key=lambda r:str(r[0]))
    limit=context.get('limit',100)
    return answer(dict(columns=['product_id','product','active_sales_days','recorded_stock','native_unit'],rows=result[:limit]),rows,ds,today,
        'Observed activity and stock predicates; absence of sales is within selected source/interval only',date_range=[str(x) for x in bounds] if bounds else 'all selected records',
        rows_capped=len(result)>limit,match_status='matched_records' if result else 'no_matching_records')
