"""Role-based deterministic calculations and evidence-specific clarifications.

No question IDs, known answers, model calls or generated SQL enter this module.
"""
import copy
import hashlib
import json
import re
import unicodedata
from datetime import date,timedelta
from decimal import Decimal,InvalidOperation
from itertools import combinations

from app.analytics.recorded_execution import aggregate


METRICS={'invoice_amount','invoice_count','sales_line_amount','sold_quantity','purchase_amount',
 'customer_count','discount_amount','tax_collected','product_pairs','stock_value','stock_movement',
 'stock_turnover','reorder_recommendation','product_recommendation','supplier_products','profit','margin','price_difference','stock_quantity',
 'customer_balance','supplier_balance','product_price','expiry_batches','cost_amount','multi_request','order_status','product_lookup'}


def clarify(slot,question,options=(),*,numeric=False):
    return dict(status='clarify',reasons=[slot],clarification=dict(slot=slot,question=question,
        options=[dict(label=label,value=value) for label,value in options],numeric=numeric))


def unsupported(*fields):
    capability=any(str(f).startswith(('filter:','operation:','unmapped ','capability:','group roles','stock filter','profit filter')) for f in fields)
    return dict(status='unsupported',reasons=['execution_capability_not_implemented' if capability else 'required_source_roles_missing'],missing_roles=list(fields),
        message='Is selected source mein is calculation ke verified roles nahin mile: '+', '.join(fields))


def number(value):
    if value is None or isinstance(value,bool):raise ValueError('Missing numeric source value')
    try:n=Decimal(str(value))
    except InvalidOperation:raise ValueError('Invalid numeric source value')
    if not n.is_finite():raise ValueError('Non-finite numeric source value')
    return n


def day(value):
    if value is None:raise ValueError('Missing source date')
    return date.fromisoformat(str(value)[:10])


def norm(value):return ' '.join(str(value).casefold().split())


def index(rows):
    out={}
    for row in rows:
        if row.get('id') is None or row['id'] in out:raise ValueError('Missing/duplicate identity')
        out[row['id']]=row
    return out


def _period(plan,context,today):
    from app.analytics.fine_tuned_chat import period
    token=context.get('reporting_period',plan['time'])
    if token in {'now','unspecified'}:
        return clarify('reporting_period','Kis reporting period ka hisaab chahiye? Misal: is mahine, pichlay 30 din, ya tamam selected records.')
    if token.startswith('last_months:'):
        import calendar
        count=int(token.split(':')[1])
        if not 1<=count<=99:raise ValueError('Month count outside supported range')
        mode=context.get('months_policy')
        if mode not in {'complete_calendar','rolling_to_date'}:
            return clarify('months_policy','Pichlay mahino se kaunsa interval murad hai?', [('Pichlay mukammal calendar months','complete_calendar'),('Aaj se itne mahine pehle tak, aaj shamil','rolling_to_date')])
        total=today.year*12+today.month-1-count;year,month=divmod(total,12);month+=1
        return (date(year,month,1),today.replace(day=1)) if mode=='complete_calendar' else (date(year,month,min(today.day,calendar.monthrange(year,month)[1])),today+timedelta(days=1))
    try:return period(token,today)
    except ValueError:
        return clarify('reporting_period','Is time convention ke liye exact supported range dein, ya tamam selected records kahen: '+str(token))


def _within(row,bounds):
    d=day(row.get('date'))
    return bounds is None or bounds[0]<=d<bounds[1]


def _has(rows,field):return bool(rows) and all(field in r and r[field] is not None for r in rows)


def _entity(plan,context,products):
    value=context.get('product_query',plan['filters'].get('product'))
    if not value and 'entity' not in plan['needs']:return None
    if context.get('product_selection') is not None:
        selected=context['product_selection']
        actual={str(r['id']):r for r in products}
        if any(str(k) not in actual or actual[str(k)].get('name')!=name for k,name in selected):
            return dict(status='replan_required',reasons=['entity_catalog_changed'])
        return {actual[str(k)]['id'] for k,name in selected}
    if not value:return clarify('product_selection','Kis medicine ki baat hai? Naam ya verified product code dein.')
    exact=[r for r in products if norm(r.get('name'))==norm(value) or norm(r.get('id'))==norm(value)]
    if len(exact)==1:return {exact[0]['id']}
    # Word-boundary prefixes admit abbreviations but never silently merge variants.
    tokens=re.findall(r'[a-z]+|\d+(?:\.\d+)?',norm(value))
    candidates=exact or [r for r in products if tokens and re.findall(r'[a-z]+|\d+(?:\.\d+)?',norm(r.get('name','')))[:len(tokens)]==tokens]
    if not candidates and tokens:
        candidates=[r for r in products if set(tokens).issubset(set(re.findall(r'[a-z]+|\d+(?:\.\d+)?',norm(r.get('name','')))))]
    if not candidates:return clarify('product_selection','Selected product catalog mein exact match nahin mila. Verified naam ya code dein.')
    if len(candidates)>20:return clarify('product_selection','Bohat se variants mile hain; strength ya form bhi batayein.')
    return clarify('product_selection','Ek se zyada product match hue. Kaunsa variant chahiye?',
        [(str(r.get('name'))+' ['+str(r['id'])+']',[(r['id'],r.get('name'))]) for r in candidates])


def _refs(rows):
    return [dict(source_file=r.get('source_file','selected source'),source_row=r.get('source_row'),label='Record '+str(r['id'])) for r in rows[:100]]


def answer(result,rows,ds,today,measure,**policy):
    return dict(status='answer',result=result,sources=_refs(rows),source_count=len(rows),
        provenance=dict(reference_date=str(today),measure=measure,calculator='KPIEngine.recorded_sum',
            source_contract=ds.evidence,read_only=True,matched_records=len(rows),source_rows_capped=len(rows)>100,
            monetary_currency='not independently verified',**policy))


def _group(rows,value,groups):
    buckets={}
    for row in rows:
        key=tuple(row.get(g) for g in groups)
        if any(x is None for x in key):raise ValueError('Missing grouping role')
        buckets.setdefault(key,[]).append(row[value])
    if len(buckets)>2000:raise ValueError('Group budget exceeded')
    return [list(key)+[aggregate(values)] for key,values in sorted(buckets.items(),key=lambda p:tuple(map(str,p[0])))]


def _rank_result(plan,context,rows,value,groups):
    values=_group(rows,value,groups)
    operation=plan['operation'];descending=plan['filters'].get('ranking','highest')!='lowest'
    if operation in {'rank','max','min'}:
        if not groups:raise ValueError('Ranking requires a dimension')
        reverse=operation!='min' and descending
        values.sort(key=lambda r: ((-r[-1]) if reverse else r[-1],tuple(map(str,r[:-1]))))
        limit=plan.get('filters',{}).get('limit') or (context or {}).get('requested_limit') or (context or {}).get('limit') or (1 if operation in {'max','min'} else 10)
        values=values[:limit]
    return dict(columns=groups+['value'],rows=values) if groups else dict(value=aggregate([r[value] for r in rows]) if rows else None)


def _numeric(plan,ds,context,today):
    metric=plan['metric'];relations=ds.relations
    bounds=_period(plan,context,today)
    if isinstance(bounds,dict):return bounds
    filters=plan['filters'];allowed={'product','products','unit','ranking','payment_method','distinct','category','limit','discount'}
    if set(filters)-allowed:return unsupported('filter:'+','.join(sorted(set(filters)-allowed)))
    if filters.get('distinct') and (metric!='customer_count' or filters['distinct']!='customer'):return unsupported('distinct predicate for '+metric)
    header_metric=metric in {'invoice_amount','invoice_count','customer_count','discount_amount','tax_collected','purchase_amount'}
    role='purchase_headers' if metric=='purchase_amount' else 'headers' if header_metric else 'lines'
    component={'discount_amount':'discount','tax_collected':'tax'}.get(metric)
    if component and not any(r.get(component) is not None for r in relations.get(role,[])) and any(r.get(component) is not None for r in relations.get('lines',[])):
        role='lines';header_metric=False
    source=relations.get(role,[])
    if not source:return unsupported(role)
    if 'limit' in filters:
        if type(filters['limit']) is not int or not 1<=filters['limit']<=100:return unsupported('operation:requested limit outside 1..100')
        context=dict(context,limit=filters['limit'])
    required_field={'invoice_amount':'amount','sales_line_amount':'amount','sold_quantity':'quantity',
        'purchase_amount':'amount','discount_amount':'discount','tax_collected':'tax','customer_count':'customer_id'}.get(metric)
    if required_field and not any(r.get(required_field) is not None for r in source):return unsupported(role+'.'+required_field)
    products=relations.get('products',[]);pindex=index(products);headers=index(relations.get('headers',[]))
    if not header_metric and headers:
        enriched=[]
        for original in source:
            r=dict(original)
            h=headers.get(r.get('invoice_id'))
            if h:
                for h_field in ('date','payment_method','cashier','customer_id','supplier_id'):
                    if r.get(h_field) is None and h.get(h_field) is not None:
                        r[h_field]=h[h_field]
            enriched.append(r)
        source=enriched
    if filters.get('payment_method') and not _has(source,'payment_method'):return unsupported('explicit payment_method; customer type is not payment method')
    payment_selection=context.get('payment_selection')
    observed={str(r['payment_method']) for r in source if r.get('payment_method') is not None}
    if filters.get('payment_method') and payment_selection is None and norm(filters['payment_method']) not in {norm(x) for x in observed}:
        return clarify('payment_selection','Requested payment category ki verified value mapping chahiye. Source mein kaunsa recorded method select karna hai?',[(v,[v]) for v in sorted(observed)])
    selected_categories=context.get('category_selection')
    if filters.get('category'):
        categories=sorted({str(r['category']) for r in products+source if r.get('category') is not None})
        if not categories:return unsupported('verified product category role')
        if selected_categories is None:
            q_cat=norm(filters['category'])
            exact=[c for c in categories if norm(c)==q_cat or norm(c).rstrip('s')==q_cat.rstrip('s')]
            if exact:selected_categories=exact
            else:return clarify('category_selection','Category alias ki tasdeeq chahiye. Source ki kaunsi exact category chahiye? Named category ko kisi medicine se replace nahin karunga.',[(c,[c]) for c in categories[:40]])
        if not isinstance(selected_categories,list) or not selected_categories or not set(selected_categories)<=set(categories):return dict(status='replan_required',reasons=['category_catalog_changed_or_invalid_selection'])
        if header_metric:return dict(status='replan_required',reasons=['category_filter_requires_line_measure'])
    multi_entities=None
    if filters.get('products') and isinstance(filters['products'],list):
        multi_entities=set()
        for p_val in filters['products']:
            p_tokens=re.findall(r'[a-z]+|\d+(?:\.\d+)?',norm(p_val))
            p_exact=[r for r in products if norm(r.get('name'))==norm(p_val) or norm(r.get('id'))==norm(p_val)]
            p_cands=p_exact or [r for r in products if p_tokens and re.findall(r'[a-z]+|\d+(?:\.\d+)?',norm(r.get('name','')))[:len(p_tokens)]==p_tokens]
            if not p_cands and p_tokens:
                p_cands=[r for r in products if set(p_tokens).issubset(set(re.findall(r'[a-z]+|\d+(?:\.\d+)?',norm(r.get('name','')))))]
            for r in p_cands:multi_entities.add(r['id'])
        if not multi_entities:
            return clarify('product_selection','Selected product catalog mein requested products nahin mile. Verified naam ya code dein.')
    entity=multi_entities if multi_entities is not None else _entity(plan,context,products)
    if isinstance(entity,dict) and entity.get('status')=='replan_required':return entity
    if isinstance(entity,dict) and entity.get('status')=='clarify' and not entity.get('clarification',{}).get('options') and filters.get('product') and not selected_categories:
        categories=sorted({str(r['category']) for r in products+source if r.get('category') is not None})
        q_cat=norm(filters['product'])
        exact_cat=[c for c in categories if norm(c)==q_cat or norm(c).rstrip('s')==q_cat.rstrip('s')]
        if exact_cat and not header_metric:
            selected_categories=exact_cat
            entity=None
    label_resolution=None
    named=bool((filters.get('product') and not selected_categories) or context.get('sales_label_query') or context.get('sales_label_selection') or ('entity' in plan['needs'] and not selected_categories and multi_entities is None))
    complete_catalog=bool(products) and all(r.get('product_id') in pindex for r in source)
    label_fallback=(metric in {'sales_line_amount','sold_quantity'} and not header_metric and named and
        (context.get('sales_label_selection') is not None or not complete_catalog or
         isinstance(entity,dict) and entity.get('status')=='clarify' and not entity.get('clarification',{}).get('options')))
    if label_fallback:
        eligible=[]
        for original in source:
            row=dict(original)
            if row.get('date') is None:
                h=headers.get(row.get('invoice_id'))
                if h is None:raise ValueError('Orphan line or missing invoice date')
                row['date']=h.get('date')
            if _within(row,bounds):eligible.append(row)
        label_resolution=_resolve_sales_labels(plan,context,ds,source,eligible)
        if 'status' in label_resolution:return label_resolution
        entity=None
    if isinstance(entity,dict):return entity
    if entity is not None and header_metric:return dict(status='replan_required',reasons=['product_filter_requires_line_measure'])
    if entity is not None and not _has(source,'product_id'):return unsupported('unambiguous sales-line to product identity mapping')
    rows=[]
    for original in source:
        row=dict(original)
        if not header_metric:
            if label_resolution is not None:
                if _sales_label_row_key(row,label_resolution['scope']) not in label_resolution['keys']:continue
            if row.get('date') is None:
                h=headers.get(row.get('invoice_id'))
                if h is None:raise ValueError('Orphan line or missing invoice relation')
                row['date']=h.get('date')
            product=pindex.get(row.get('product_id'))
            if product and label_resolution is None:
                for field in ['name','unit','pack_size','category','company']:
                    row.setdefault(field,product.get(field))
            if entity is not None and row.get('product_id') not in entity:continue
        if not _within(row,bounds):continue
        if selected_categories is not None and row.get('category') not in selected_categories:continue
        if filters.get('unit'):
            if row.get('unit') is None:return unsupported('verified native unit for unit filter')
            if norm(row['unit'])!=norm(filters['unit']):continue
        if filters.get('payment_method'):
            if row.get('payment_method') is None:return unsupported('explicit payment_method; customer type is not payment method')
            wanted=payment_selection or [filters['payment_method']]
            if norm(row['payment_method']) not in {norm(v) for v in wanted}:continue
        rows.append(row)
    groups=list(plan['group']);field={'invoice_amount':'amount','sales_line_amount':'amount','sold_quantity':'quantity',
        'purchase_amount':'amount','discount_amount':'discount','tax_collected':'tax'}.get(metric)
    if set(groups)-{'day','month','product','unit','category','company','supplier','cashier'}:return unsupported('group roles')
    if metric=='discount_amount' and context.get('discount_basis')!='recorded_component':
        return clarify('discount_basis','Sirf source ka recorded discount component chahiye? Is mein unrecorded additional discounts shamil nahin honge.', [('Recorded discount field ka total','recorded_component')])
    if metric=='tax_collected' and context.get('tax_basis')!='recorded_invoice_tax':
        return clarify('tax_basis','Source ka recorded invoice tax total chahiye? Is se cash collection ya tax remittance verify nahin hoti.', [('Recorded invoice tax','recorded_invoice_tax')])
    if metric=='customer_count':
        if not rows:return answer(dict(value=None),rows,ds,today,'No matching recorded invoices; not a confirmed zero customer count',
            date_range=[str(x) for x in bounds] if bounds else 'all selected records',match_status='no_matching_records')
        if not _has(rows,'customer_id'):return unsupported('verified customer_id on invoices; patient names are not customer identities')
        count=len({r['customer_id'] for r in rows})
        return answer(dict(value=count),rows,ds,today,'Distinct recorded customer identifiers, not names',date_range=[str(x) for x in bounds] if bounds else 'all selected records')
    if metric=='invoice_count':
        for row in rows:row['_value']=1
        field='_value'
    if field and rows and not _has(rows,field):return unsupported(role+'.'+field)
    unranked_components=None
    if metric=='sold_quantity':
        # Native bases stay separate. Cross-basis ranks require an explicit policy.
        has_explicit_unit = any(r.get('unit') is not None for r in rows)
        for row in rows:
            if not has_explicit_unit or row.get('unit') is None:
                row['unit'] = 'units'
            if 'loose' in row:
                row['unit']=f"{'loose' if row['loose'] else 'non-loose'}; {row['unit']}; pack size {row.get('pack_size')}"
        if any(number(r.get('sub_quantity',0)) or number(r.get('bonus',0)) for r in rows):
            expanded=[]
            for row in rows:
                expanded.append(dict(row,component='billed'))
                for component,field_name in [('bonus','bonus'),('sub_items','sub_quantity')]:
                    if number(row.get(field_name,0)):
                        expanded.append(dict(row,quantity=row[field_name],component=component,
                            unit=row.get('sub_unit') or 'recorded '+component+' for product '+str(row.get('product_id'))+' (unit unverified)'))
            rows=expanded
            if 'component' not in groups:groups.append('component')
        if plan['operation']=='rank' and any(r.get('component')=='bonus' for r in rows):
            bonuses={}
            for row in rows:
                if row.get('component')!='bonus':continue
                key=(row.get('product_id'),row.get('name'))
                if key[0] is None:return unsupported('product identity for unranked bonus quantities')
                bonuses.setdefault(key,[]).append(number(row['quantity']))
            unranked_components=dict(columns=['product_id','product','recorded_bonus_units'],rows=[[k[0],k[1],aggregate(v)] for k,v in sorted(bonuses.items(),key=lambda p:str(p[0][0]))])
            rows=[r for r in rows if r.get('component')!='bonus']
        bases={row['unit'] for row in rows}
        if plan['operation']=='rank' and len(bases)>1 and context.get('quantity_basis')!='separate':
            return clarify('quantity_basis','Mukhtalif native units ko aik ranking mein jama nahin kar sakta. Har unit ki alag ranking chahiye?', [('Har native unit ki alag ranking','separate')])
        if 'unit' not in groups:groups.append('unit')
    supplier_index=index(relations.get('suppliers',[]))
    for row in rows:
        row['day']=str(day(row['date']));row['month']=str(day(row['date']))[:7]
        row['product']=row.get('name') or row.get('product_id')
        if 'supplier' in groups:
            supplier=supplier_index.get(row.get('supplier_id'))
            if supplier is None:return unsupported('supplier relation/identity')
            row['supplier']=supplier.get('name') or supplier['id']
        if field:row[field]=number(row[field])
    if plan['operation'] not in {'sum','count','average','rank','min','max','list'}:return unsupported('operation:'+plan['operation'])
    missing=[g for g in groups if any(r.get(g) is None for r in rows)]
    if missing:return unsupported(*['verified grouping role:'+g for g in missing])
    if metric=='sold_quantity' and plan['operation']=='rank' and len({r['unit'] for r in rows})>1:
        output=[]
        for basis in sorted({(r['unit'],r.get('component','billed')) for r in rows}):
            output+=_rank_result(plan,context,[r for r in rows if (r['unit'],r.get('component','billed'))==basis],field,groups)['rows']
        result=dict(columns=groups+['value'],rows=output)
    else:result=_rank_result(plan,context,rows,field,groups)
    if plan['operation']=='average' and not groups:result['value']=aggregate([r[field] for r in rows])/len(rows) if rows else None
    elif plan['operation']=='average':
        counts={}
        for row in rows:
            key=tuple(row[g] for g in groups);counts[key]=counts.get(key,0)+1
        for r in result['rows']:
            r[-1]/=counts[tuple(r[:-1])]
    if metric=='invoice_count' and plan['operation']!='average':
        if result.get('value') is not None:
            result['value']=int(round(result['value']))
        if result.get('rows'):
            for r in result['rows']:
                if isinstance(r[-1],(int,float)):r[-1]=int(round(r[-1]))
    if unranked_components:result['unranked_components']=unranked_components
    if context.get('requested_output_order') and groups and plan['operation'] in {'sum','count','average'} and result.get('rows'):
        descending=context['requested_output_order']=='highest'
        result['rows'].sort(key=lambda r:((-r[-1] if descending else r[-1]),tuple(map(str,r[:-1]))))
    measure='Recorded '+metric+'; source-defined amounts, all recorded statuses; no inferred return/tax adjustments'
    averaging={}
    if label_resolution is not None:
        averaging['sales_label_resolution']=label_resolution['evidence']
        measure+='; selected source recorded-label match only; not verified cross-catalog product history'
    if plan['operation']=='average':
        measure+='; arithmetic mean of recorded rows'+(' within each displayed group' if groups else ' across the selected period')+'; not an average of period totals'
        averaging.update(averaging_basis='recorded_rows',aggregation_groups=list(groups),
                         matched_record_denominator=len(rows) if not groups else 'record count within each output group')
    return answer(result,rows,ds,today,measure,
        date_range=[str(x) for x in bounds] if bounds else 'all selected records',match_status='matched_records' if rows else 'no_matching_records',
        ranking_policy='within native units only' if metric=='sold_quantity' else 'value with deterministic dimension tie-breaks',**averaging)


def _stock(plan,ds,context,today):
    if plan['time']!='now':return unsupported('historical stock snapshots for valuation')
    products=index(ds.relations.get('products',[]));batches=ds.relations.get('batches',[])
    if not products or not batches:return unsupported('products','batches')
    entity=_entity(plan,context,list(products.values()))
    if isinstance(entity,dict):return entity
    filters=plan['filters']
    if set(filters)-{'product','expiry','ranking'}:return unsupported('unmapped stock valuation predicate')
    basis=context.get('valuation_basis')
    if basis not in {'purchase_price','sale_price'}:
        return clarify('valuation_basis','Stock ki value kis basis par chahiye?', [('Recorded purchase cost','purchase_price'),('Recorded sale value, realized revenue nahin','sale_price')])
    if not _has(batches,basis):return unsupported('batches.'+basis)
    price_units=ds.policies.get('stock_price_basis') or context.get('stock_price_basis')
    if price_units not in {'same_native_unit','main_unit_with_sub_items','price_per_pack_stock_units'}:
        return clarify('stock_price_basis','Recorded price aur StockUnits ka verified relation kaunsa hai?', [('Price per recorded StockUnit hai','same_native_unit'),('Price per pack hai; StockUnits individual units hain; PackSize conversion verified hai','price_per_pack_stock_units')])
    horizon=context.get('expiry_horizon_days')
    if filters.get('expiry')=='near' and not horizon:
        return clarify('expiry_horizon_days','Near expiry ke liye kitne din ka interval chahiye?',numeric=True)
    rows=[]
    for original in batches:
        row=dict(original);product=products.get(row.get('product_id'))
        if product is None:raise ValueError('Orphan stock product')
        if entity is not None and row['product_id'] not in entity:continue
        quantity=number(row.get('quantity'))
        if filters.get('expiry'):
            expiry=day(row.get('expiry'))
            if quantity<=0:continue
            if filters['expiry']=='expired' and not expiry<today:continue
            if filters['expiry']=='near' and not today<=expiry<=today+timedelta(days=horizon):continue
            if filters['expiry'] not in {'near','expired'}:return unsupported('expiry predicate')
        price=number(row.get(basis));sub=number(row.get('sub_quantity',0))
        value=quantity*price
        if price_units=='price_per_pack_stock_units':
            factor=number(product.get('pack_size'))
            if factor<=0:raise ValueError('Invalid verified pack conversion')
            value/=factor
        if sub:
            if price_units!='main_unit_with_sub_items':return unsupported('declared sub-unit price conversion policy')
            factor=number(product.get('pack_size'))
            if factor<=0:raise ValueError('Invalid verified unit factor')
            value+=sub*price/factor
        rows.append(dict(row,product=product.get('name') or product['id'],value=value))
    groups=plan['group']
    if set(groups)-{'product'}:return unsupported('stock grouping')
    return answer(_rank_result(plan,context,rows,'value',groups),rows,ds,today,
        'Recorded stock valuation at '+basis+'; price/quantity basis confirmed; not profit or realized revenue',valuation_basis=basis,stock_price_basis=price_units,
        match_status='matched_records' if rows else 'no_matching_records')


def _stock_quantity(plan,ds,context,today):
    if plan['time']!='now':return unsupported('historical stock snapshots')
    if set(plan['group'])-{'product','unit','category','company'}:return unsupported('stock quantity grouping')
    if set(plan['filters'])-{'product','stock'}:return unsupported('stock filter')
    condition=plan['filters'].get('stock')
    if condition not in {None,'zero','low','below_reorder_level','running_out'}:return unsupported('stock filter:'+str(condition))
    if condition in {'low','running_out'} and context.get('low_stock_basis')!='recorded_minimum':
        return clarify('low_stock_basis','Low stock ke liye source ka recorded minimum level use karna hai?', [('Recorded minimum se kam stock','recorded_minimum')])
    products=ds.relations.get('products',[])
    if not products:return unsupported('product catalog')
    entity=_entity(plan,context,products)
    if isinstance(entity,dict):return entity
    rows=[]
    if _has(products,'stock'):
        for p in products:
            if entity is not None and p['id'] not in entity:continue
            if not p.get('unit'):return clarify('quantity_basis','Stock source mein verified native unit mapping chahiye.')
            rows.append(dict(p,product=p.get('name') or p['id'],quantity=number(p['stock'])))
        basis='Recorded product-master stock, not a sum of batch and master snapshots'
    else:
        pindex=index(products)
        for b in ds.relations.get('batches',[]):
            p=pindex.get(b.get('product_id'))
            if p is None:raise ValueError('Orphan stock product')
            if entity is not None and p['id'] not in entity:continue
            if not p.get('unit'):return clarify('quantity_basis','Stock source mein verified native unit mapping chahiye.')
            if number(b.get('sub_quantity',0))!=0:return clarify('quantity_basis','Main stock aur sub-items dono recorded hain; unit conversion policy chahiye. Batch listing se dono alag dekhein.')
            rows.append(dict(b,product=p.get('name') or p['id'],unit=p['unit'],category=p.get('category'),company=p.get('company'),quantity=number(b.get('quantity'))))
        basis='Recorded batch main quantities; no product-master double counting'
    if condition:
        totals={}
        for row in rows:
            pid=row.get('product_id',row['id']);totals[pid]=totals.get(pid,Decimal(0))+row['quantity']
        catalog=index(products);keep=set()
        for pid,total in totals.items():
            if condition=='zero' and total==0:keep.add(pid)
            elif condition in {'low','below_reorder_level','running_out'}:
                threshold=catalog[pid].get('reorder_level')
                if threshold is None:return unsupported('products.reorder_level')
                if total<number(threshold):keep.add(pid)
        rows=[r for r in rows if r.get('product_id',r['id']) in keep]
    extra_groups=[g for g in plan['group'] if g in {'category','company'}]
    if extra_groups:
        missing_g=[g for g in extra_groups if any(r.get(g) is None for r in rows)]
        if missing_g:return unsupported(*['verified grouping role:'+g for g in missing_g])
        groups=extra_groups+(['product','unit'] if 'product' in plan['group'] or entity is not None else ['unit'])
    else:
        groups=['product','unit'] if plan['operation']=='list' or entity is not None or plan['group']==['product'] else ['unit']
    if 'product' in groups:
        labels={}
        for row in rows:labels.setdefault(str(row['product']),set()).add(row.get('product_id',row['id']))
        for row in rows:
            if len(labels[str(row['product'])])>1:
                row['product']=str(row['product'])+' [ID: '+str(row.get('product_id',row['id']))+']'
    return answer(dict(columns=groups+['value'],rows=_group(rows,'quantity',groups)),rows,ds,today,basis,
        match_status='matched_records' if rows else 'no_matching_records',quantity_policy='native units reported separately; no conversion')


def _profit(plan,ds,context,today):
    if plan['metric']=='margin' and plan['time']=='now' and plan['filters'].get('profit_type') is None and context.get('price_measure')!='realized_gross_margin':
        return _prices(plan,ds,context,today)
    if plan['filters'].get('profit_type') not in {None,'gross'}:return unsupported('net profit requires verified operating expenses and accounting policy')
    if set(plan['filters'])-{'profit_type','ranking','product'}:return unsupported('profit filter')
    bounds=_period(plan,context,today)
    if isinstance(bounds,dict):return bounds
    lines=ds.relations.get('lines',[]);headers=index(ds.relations.get('headers',[]));products=index(ds.relations.get('products',[]))
    if not lines:return unsupported('sales lines')
    if not _has(lines,'cost_amount') and not _has(lines,'unit_cost'):
        return unsupported('historical recorded line cost; current batch prices cannot establish actual gross profit')
    if not _has(lines,'cost_amount'):
        if any(number(r.get('bonus',0)) or number(r.get('sub_quantity',0)) for r in lines):return unsupported('historical line cost including bonus/sub-unit costs')
        if context.get('unit_cost_basis')!='per_recorded_quantity':
            return clarify('unit_cost_basis','Kya approved unit cost har recorded quantity ki isi unit par hai? Compatible units ke baghair cost multiply nahin karunga.', [('Haan, cost per recorded quantity unit hai','per_recorded_quantity')])
    if plan['metric']=='profit' and plan['filters'].get('profit_type') is None and context.get('profit_basis')!='recorded_gross':
        return clarify('profit_basis','Recorded gross profit chahiye? Net profit ke liye verified operating expenses bhi chahiye.', [('Recorded sales minus recorded line cost','recorded_gross')])
    entity=_entity(plan,context,list(products.values()))
    if isinstance(entity,dict):return entity
    if entity is not None and not _has(lines,'product_id'):return unsupported('unambiguous sales-line to product identity mapping')
    rows=[]
    for original in lines:
        row=dict(original)
        if row.get('date') is None:
            h=headers.get(row.get('invoice_id'))
            if h is None:raise ValueError('Orphan line')
            row['date']=h.get('date')
        if not _within(row,bounds):continue
        if entity is not None and row.get('product_id') not in entity:continue
        revenue=number(row.get('amount'));cost=number(row['cost_amount']) if 'cost_amount' in row else number(row.get('quantity'))*number(row.get('unit_cost'))
        row.update(value=cost if plan['metric']=='cost_amount' else revenue-cost,revenue=revenue,product=row.get('name') or products.get(row.get('product_id'),{}).get('name'))
        rows.append(row)
    groups=plan['group']
    if set(groups)-{'product','day','month'}:return unsupported('profit grouping')
    for row in rows:row.update(day=str(day(row['date'])),month=str(day(row['date']))[:7])
    result=_rank_result(plan,context,rows,'value',groups)
    if plan['metric']=='margin':
        profit=_group(rows,'value',groups);revenue={tuple(r[:-1]):r[-1] for r in _group(rows,'revenue',groups)}
        margin=[r[:-1]+[None if revenue[tuple(r[:-1])]==0 else 100*r[-1]/revenue[tuple(r[:-1])]] for r in profit]
        if any(r[-1] is None for r in margin):return clarify('zero_revenue_margin','Kuch groups ka revenue zero hai; margin undefined hai. Profit amounts alag report karein?')
        margin.sort(key=lambda r:r[-1],reverse=plan['filters'].get('ranking')!='lowest')
        result=dict(columns=groups+['value'],rows=margin[:context.get('limit',10)]) if groups else dict(value=margin[0][-1] if margin else None)
    return answer(result,rows,ds,today,'Recorded gross '+plan['metric']+' from sales-line revenue minus recorded line cost; excludes operating expenses',
        date_range=[str(x) for x in bounds] if bounds else 'all selected records',match_status='matched_records' if rows else 'no_matching_records')


def _prices(plan,ds,context,today):
    if plan['time']!='now':return unsupported('historical price snapshots')
    if plan['operation'] not in {'rank','list'}:return unsupported('quoted prices require per-batch list/rank, not an additive total')
    if set(plan['filters'])-{'product','ranking'}:return unsupported('quoted price filter')
    batches=ds.relations.get('batches',[]);products=index(ds.relations.get('products',[]))
    if not _has(batches,'purchase_price') or not _has(batches,'sale_price'):return unsupported('paired recorded purchase_price and sale_price')
    measure=context.get('price_measure')
    if measure not in {'quoted_margin','price_difference'}:
        return clarify('price_measure','Kis recorded price measure ki batch-wise list chahiye? Actual sales margin ke liye historical line cost chahiye.',
            [('Har batch ka quoted gross price margin (%)','quoted_margin'),('Har batch ka sale price minus purchase price','price_difference')])
    paired_basis=ds.policies.get('paired_price_basis') or context.get('paired_price_basis')
    if paired_basis not in {'same_unit','purchase_pack_sale_unit','purchase_unit_sale_pack'}:
        return clarify('paired_price_basis','PurchasePrice aur SalePrice ki verified pricing basis kaunsi hai?', [('Dono aik hi pricing unit ke hain','same_unit'),('Purchase per pack, sale per individual unit; PackSize verified','purchase_pack_sale_unit'),('Purchase per individual unit, sale per pack; PackSize verified','purchase_unit_sale_pack')])
    entity=_entity(plan,context,list(products.values()))
    if isinstance(entity,dict):return entity
    rows=[];values=[]
    for row in batches:
        if entity is not None and row.get('product_id') not in entity:continue
        p=products.get(row.get('product_id'))
        if p is None:raise ValueError('Orphan batch product')
        purchase=number(row['purchase_price']);sale=number(row['sale_price'])
        raw_prices=[float(purchase),float(sale)]
        if paired_basis!='same_unit':
            factor=number(p.get('pack_size'))
            if factor<=0:raise ValueError('Invalid verified price pack conversion')
            if paired_basis=='purchase_pack_sale_unit':purchase/=factor
            else:sale/=factor
        value=None if measure=='quoted_margin' and sale==0 else float(100*(sale-purchase)/sale) if measure=='quoted_margin' else float(sale-purchase)
        values.append([p.get('name') or p['id'],row.get('batch') or row['id']]+raw_prices+([float(purchase),float(sale)] if paired_basis!='same_unit' else [])+[value]);rows.append(row)
    descending=plan['filters'].get('ranking')!='lowest'
    values.sort(key=lambda r:(r[-1] is None,0 if r[-1] is None else -r[-1] if descending else r[-1],str(r[0]),str(r[1])))
    columns=['product','batch','recorded_purchase_price','recorded_sale_price']+(['normalized_purchase_unit_price','normalized_sale_unit_price'] if paired_basis!='same_unit' else [])+[measure]
    return answer(dict(columns=columns,rows=values[:context.get('limit',100)]),
        rows,ds,today,'Per-batch '+measure+' from paired recorded price fields; not actual realized sales profit',price_measure=measure,
        paired_price_basis=paired_basis,zero_sale_price_policy='margin undefined, never zero; rows with undefined margin sort last')


def _decision(plan,ds,context,today):
    if set(plan['filters'])-{'recommendation'}:return unsupported('unmapped decision filter')
    goal=plan['filters'].get('recommendation')
    method=context.get('decision_method')
    if goal=='focus_sales':
        if method not in {'recorded_revenue','recorded_gross_profit'}:
            return clarify('decision_method','Focus list ke liye kaunsa measurable rule chahiye? Business improvement ki guarantee nahin hogi.',
                [('Selected period mein highest recorded revenue','recorded_revenue'),('Selected period mein highest recorded gross profit','recorded_gross_profit')])
        p=dict(plan,metric='sales_line_amount' if method=='recorded_revenue' else 'profit',operation='rank',group=['product'],
            filters={'ranking':'highest'} if method=='recorded_revenue' else {'ranking':'highest','profit_type':'gross'})
        result=_numeric(p,ds,context,today) if method=='recorded_revenue' else _profit(p,ds,context,today)
        if result['status']=='answer':result['provenance']['decision_rule']=method+'; descriptive focus list, not a forecast or guarantee'
        return result
    if goal in {'discount','sell_soon'}:
        if not ds.relations.get('products') or not ds.relations.get('batches'):return unsupported('product catalog','dated batch stock and expiry')
        if method!='positive_near_expiry':
            return clarify('decision_method','Positive stock jo expiry ke qareeb hai us ki assessment list chahiye? Yeh automatic discount ya dispensing instruction nahin.',
                [('Future near-expiry stock, expired medicines excluded','positive_near_expiry')])
        horizon=context.get('expiry_horizon_days')
        if not horizon:return clarify('expiry_horizon_days','Kitne din ke andar expiry wali positive stock list chahiye?',numeric=True)
        products=index(ds.relations.get('products',[]));rows=[];output=[]
        for r in ds.relations.get('batches',[]):
            expiry=day(r.get('expiry'));quantity=number(r.get('quantity'))
            if quantity<=0 or not today<=expiry<=today+timedelta(days=horizon):continue
            p=products.get(r.get('product_id'))
            if p is None:raise ValueError('Orphan stock product')
            rows.append(r);output.append([p.get('name') or p['id'],r.get('batch') or r['id'],str(expiry),float(quantity)])
        output.sort(key=lambda r:(r[2],str(r[0]),str(r[1])))
        return answer(dict(columns=['product','batch','expiry_date','recorded_quantity'],rows=output),rows,ds,today,
            'Observed positive near-expiry assessment list; expired stock excluded; no automatic discount decision',decision_rule=method)
    return unsupported('declared decision criteria for recommendation:'+str(goal))


def _observations(plan,ds,context,today):
    metric=plan['metric'];filters=plan['filters']
    if metric in {'product_pairs','stock_movement'}:
        if set(plan['group'])-({'product'} if metric=='stock_movement' else set()):return unsupported('observation grouping')
        permitted={'relation'} if metric=='product_pairs' else {'movement'}
        if set(filters)-permitted:return unsupported('unmapped observation filter')
        bounds=_period(plan,context,today)
        if isinstance(bounds,dict):return bounds
        lines=ds.relations.get('lines',[]);headers=index(ds.relations.get('headers',[]));products=index(ds.relations.get('products',[]))
        if not lines:return unsupported('sales lines')
        if metric=='stock_movement' and context.get('movement_basis')!='active_days':
            return clarify('movement_basis','Movement ko selected period mein product bikne walay dinon ki tadaad se rank karna hai? Yeh demand forecast nahin.', [('Recorded active sales days','active_days')])
        observations={};used=[]
        for row in lines:
            invoice=headers.get(row.get('invoice_id'))
            d=row.get('date') if 'date' in row else invoice.get('date') if invoice else None
            if d is None:raise ValueError('Missing sales date')
            if bounds and not bounds[0]<=day(d)<bounds[1]:continue
            pid=row.get('product_id')
            if pid is None:return unsupported('unambiguous sales-line to product identity mapping')
            key=row.get('invoice_id') if metric=='product_pairs' else pid
            observations.setdefault(key,set()).add(pid if metric=='product_pairs' else str(day(d)));used.append(row)
        if metric=='stock_movement':
            for pid in products:observations.setdefault(pid,set())
            records=[[k,products.get(k,{}).get('name') or k,len(days)] for k,days in observations.items()]
            records.sort(key=lambda r:((-r[-1]) if filters.get('movement')=='fast' else r[-1],str(r[0])))
            result=dict(columns=['product_id','name','active_sales_days'],rows=records[:context.get('limit',100)])
        else:
            if set(filters)-{'relation'} or filters.get('relation') not in {None,'co_purchased'}:return unsupported('basket relation')
            counts={}
            for basket in observations.values():
                if len(basket)>100:raise ValueError('Basket pair budget')
                for a,b in combinations(sorted(basket,key=str),2):counts[(a,b)]=counts.get((a,b),0)+1
                if len(counts)>100000:raise ValueError('Pair budget')
            result=dict(columns=['product_a','product_b','shared_invoices'],rows=[[products.get(a,{}).get('name') or a,products.get(b,{}).get('name') or b,n]
                for (a,b),n in sorted(counts.items(),key=lambda p:(-p[1],tuple(map(str,p[0]))))[:context.get('limit',100)]])
        return answer(result,used,ds,today,'Observed '+metric+' within selected records; counts, not a forecast',date_range=[str(x) for x in bounds] if bounds else 'all selected records')
    if metric=='reorder_recommendation':
        if set(filters)-{'recommendation'}:return unsupported('unmapped reorder filter')
        if context.get('reorder_basis')!='stored_threshold':
            return clarify('reorder_basis','Recorded minimum stock level ke neeche products chahiye? Yeh demand-based order forecast nahin hai.', [('Stored reorder threshold ki list','stored_threshold')])
        if filters.get('recommendation') not in {None,'increase_stock','reorder'}:return dict(status='replan_required',reasons=['recommendation_goal_conflicts_with_threshold_list'])
        products=ds.relations.get('products',[])
        if not _has(products,'stock') or not _has(products,'reorder_level'):return unsupported('product stock','recorded reorder threshold')
        selected=[r for r in products if number(r['stock'])<number(r['reorder_level'])]
        result=dict(columns=['product_id','name','stock','reorder_level'],rows=[[r['id'],r.get('name'),float(number(r['stock'])),float(number(r['reorder_level']))] for r in selected])
        return answer(result,selected,ds,today,'Products below their recorded minimum; not a purchase quantity forecast')
    if metric=='product_recommendation':return _decision(plan,ds,context,today)
    if metric=='stock_turnover':
        return unsupported('time-indexed average inventory history and comparable cost/quantity basis; a current stock snapshot is not average inventory')
    if metric=='price_difference':return _prices(plan,ds,context,today)
    if metric=='supplier_products':
        if set(filters)-{'product','relation'}:return unsupported('unmapped supplier history filter')
        if filters.get('relation') is not None:return dict(status='replan_required',reasons=['supplier_history_requires_supplier_relation_not_co_purchase_relation'])
        bounds=None if plan['time']=='now' else _period(plan,context,today)
        if isinstance(bounds,dict):return bounds
        entity=_entity(plan,context,ds.relations.get('products',[]))
        if isinstance(entity,dict):return entity
        headers=index(ds.relations.get('purchase_headers',[]));suppliers=index(ds.relations.get('suppliers',[]));rows=[]
        if not ds.relations.get('purchase_lines'):return unsupported('purchase lines')
        for line in ds.relations['purchase_lines']:
            if entity is not None and line.get('product_id') not in entity:continue
            h=headers.get(line.get('invoice_id'))
            if h is None:raise ValueError('Orphan purchase line')
            if not _within(h,bounds):continue
            s=suppliers.get(h.get('supplier_id'))
            if s is None:return unsupported('verified purchase header to supplier identity link')
            rows.append(dict(line,supplier=s.get('name') or s['id'],date=h.get('date')))
        if filters.get('relation') is not None:return clarify('supplier_price_basis','Supplier/product history chahiye ya comparable historical unit prices? Co-purchase relation supplier price comparison nahin hai.')
        return answer(dict(columns=['supplier','product_id','recorded_date','recorded_unit_price'],rows=[[r['supplier'],r.get('product_id'),str(r['date']),r.get('unit_price')] for r in rows[:100]]),rows,ds,today,'Recorded supplier/product purchase history; not current supplier quotes')
    return unsupported('capability:'+metric)


def execute(plan,dataset,today,context=None):
    context=copy.deepcopy(context or {});p=copy.deepcopy(plan)
    if p['scope']!='own':return clarify('forecast_policy','Forecast ke liye horizon, verified history aur uncertainty method chahiye; historical total ko future estimate nahin bana sakta.')
    if p['metric'] not in METRICS:return None
    if set(p['needs'])-{'definition','time','unit','entity'}:
        return clarify(sorted(set(p['needs'])-{'definition','time','unit','entity'})[0],
            'Sawal mein abhi yeh requirement missing hai: '+', '.join(p['needs']))
    try:
        from app.analytics.capability_operations import execute_extension
        extended=execute_extension(p,dataset,today,context)
        if extended is not None:return extended
    except (ValueError,KeyError,TypeError,InvalidOperation,OverflowError) as exc:
        return dict(status='blocked',reasons=['source_or_operation_validation'],error=str(exc))
    if p['operation'] in {'rank','max','min'} and not p['group']:
        return clarify('ranking_dimension','Ranking mein kis dimension ka naam chahiye? Original plan ne dimension nahin diya.', [('Product','product'),('Company','company'),('Category','category'),('Calendar day','day'),('Supplier','supplier')])
    operations={
        'invoice_amount':{'sum','average','rank','min','max','list'},'invoice_count':{'count','rank','list'},
        'sales_line_amount':{'sum','average','rank','min','max','list'},'sold_quantity':{'sum','rank','list'},
        'purchase_amount':{'sum','rank','list'},'customer_count':{'count'},'discount_amount':{'sum'},'tax_collected':{'sum'},
        'stock_value':{'sum','rank','list'},'stock_quantity':{'sum','list'},'profit':{'sum','rank','list'},'margin':{'sum','rank','list'},'cost_amount':{'sum','rank','list'},
        'price_difference':{'sum','rank','list'},'product_pairs':{'list'},'stock_movement':{'list','rank'},
        'reorder_recommendation':{'check','list'},'product_recommendation':{'check','list'},'supplier_products':{'list'},'stock_turnover':{'rank','sum'}}
    if p['operation'] not in operations.get(p['metric'],set()):return unsupported('operation:'+p['operation'])
    try:
        if p['metric'] in {'invoice_amount','invoice_count','sales_line_amount','sold_quantity','purchase_amount','customer_count','discount_amount','tax_collected'}:
            return _numeric(p,dataset,context,today)
        if p['metric']=='stock_value':return _stock(p,dataset,context,today)
        if p['metric']=='stock_quantity':return _stock_quantity(p,dataset,context,today)
        if p['metric'] in {'profit','margin','cost_amount'}:return _profit(p,dataset,context,today)
        return _observations(p,dataset,context,today)
    except (ValueError,KeyError,TypeError,InvalidOperation,OverflowError) as exc:
        return dict(status='blocked',reasons=['source_or_operation_validation'],error=str(exc))


def _sales_label_normal(value):
    return ' '.join(unicodedata.normalize('NFC', value).casefold().split()) if isinstance(value, str) else ''


def _sales_label_tokens(value):
    return re.findall(r'[^\W\d_]+|\d+(?:\.\d+)?', _sales_label_normal(value), re.UNICODE)


def _sales_label_stable_evidence(evidence):
    keys = {'adapter', 'database', 'bindings', 'mapping_signature', 'selected_sheet', 'source_options'}
    out = {k: v for k, v in evidence.items() if k in keys}
    if evidence.get('analytics_review'):
        out['schema_signature'] = evidence['analytics_review'].get('schema_signature')
        out['grains'] = evidence['analytics_review'].get('grains')
    if isinstance(evidence.get('sources'), dict):
        out['sources'] = {k: _sales_label_stable_evidence(v) for k, v in evidence['sources'].items()}
    return out


def _sales_label_scope_key(dataset):
    return hashlib.sha256(json.dumps(_sales_label_stable_evidence(dataset.evidence), sort_keys=True, default=str).encode()).hexdigest()


def _sales_label_row_key(row, scope):
    descriptor = [scope, _sales_label_normal(row.get('name'))]
    for field in ['source_file', 'product_id', 'unit', 'sub_unit', 'pack_size']:
        value = row.get(field)
        descriptor.append([field, type(value).__name__, value])
    return hashlib.sha256(json.dumps(descriptor, default=str, ensure_ascii=False).encode()).hexdigest()


def _resolve_sales_labels(plan, context, dataset, source, eligible):
    scope = _sales_label_scope_key(dataset)
    groups = {}
    for row in source:
        if not _sales_label_normal(row.get('name')):
            continue
        key = _sales_label_row_key(row, scope)
        group = groups.setdefault(key, dict(rows=[], names=set()))
        group['rows'].append(row)
        group['names'].add(row['name'])
    if any(not _sales_label_normal(r.get('name')) for r in eligible):
        return unsupported('complete recorded sales labels in the selected reporting period')
    selected = context.get('sales_label_selection')
    if selected is not None:
        if (
            not isinstance(selected, dict)
            or set(selected) != {'version', 'scope', 'key', 'names'}
            or selected.get('version') != 1
            or selected.get('scope') != scope
            or selected.get('key') not in groups
            or selected.get('names') != sorted(groups[selected['key']]['names'])
        ):
            return dict(status='replan_required', reasons=['recorded_sales_label_or_mapping_changed'])
        group = groups[selected['key']]
        if context.get('sales_label_measure') not in {'amount', 'quantity'}:
            return clarify(
                'sales_label_measure',
                'Selected recorded label ka kaunsa hisaab chahiye? Yeh inventory identity ya price conversion nahin hai.',
                [
                    ('Recorded sales-line amount; source ke recorded adjustments ke mutabiq', 'amount'),
                    ('Recorded native quantities; units aur sub-items alag, conversion nahin', 'quantity'),
                ],
            )
        return dict(
            keys={selected['key']},
            scope=scope,
            evidence=dict(
                version=1,
                mode='selected_source_recorded_sales_label',
                labels=sorted(group['names']),
                unit=group['rows'][0].get('unit'),
                pack_size=group['rows'][0].get('pack_size'),
                sub_unit=group['rows'][0].get('sub_unit'),
                recorded_product_id=group['rows'][0].get('product_id'),
                source_file=group['rows'][0].get('source_file'),
                selection_key=selected['key'],
                scope_key=scope,
                measure=context['sales_label_measure'],
                qualification='Matching recorded labels only; no canonical product ID, cross-catalog equivalence or unrecorded aliases inferred.',
            ),
        )
    query = context.get('sales_label_query') or context.get('product_query') or plan['filters'].get('product')
    if not isinstance(query, str) or not query.strip():
        return clarify('sales_label_selection', 'Kis recorded sales label ka hisaab chahiye? Naam ya exact recorded label dein.')
    exact = [(k, g) for k, g in groups.items() if _sales_label_normal(query) in {_sales_label_normal(n) for n in g['names']}]
    query_tokens = _sales_label_tokens(query)
    candidates = exact or [(k, g) for k, g in groups.items() if query_tokens and any(_sales_label_tokens(n)[: len(query_tokens)] == query_tokens for n in g['names'])]
    if not candidates and query_tokens:
        candidates = [(k, g) for k, g in groups.items() if any(set(query_tokens).issubset(set(_sales_label_tokens(n))) for n in g['names'])]
    if not candidates:
        return clarify('sales_label_selection', 'Selected sales records ke labels mein match nahin mila. Exact recorded naam dein; isay zero sales ya missing medicine ka proof nahin samjha gaya.')
    if len(candidates) > 20:
        return clarify('sales_label_selection', 'Bohat se recorded label variants mile. Strength, form, packaging ya exact label specify karein.')
    options = []
    for key, group in sorted(candidates, key=lambda item: (sorted(item[1]['names']), item[0])):
        row = group['rows'][0]
        name = sorted(group['names'])[0]
        description = name + ' | unit ' + str(row.get('unit', 'unmapped')) + ' | pack ' + str(row.get('pack_size', 'unmapped'))
        if row.get('product_id') is not None:
            description += ' | recorded code ' + str(row['product_id'])
        description += ' | ' + str(row.get('source_file', 'selected source'))
        options.append((description, dict(version=1, scope=scope, key=key, names=sorted(group['names']))))
    return clarify('sales_label_selection', 'Recorded sales label/variant select karein. Is selection se inventory ya cross-catalog link verify nahin hota.', options)
