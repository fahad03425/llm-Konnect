"""Role-based history, account and inventory operations shared by all connectors."""
from datetime import timedelta
from decimal import Decimal

def execute_extension(plan,ds,today,context):
    from app.analytics.record_calculations import execute_records
    recorded=execute_records(plan,ds,today,context)
    if recorded is not None:return recorded
    from app.analytics.capability_engine import (answer,clarify,unsupported,number,day,index,_has,_entity,_period,_within,norm,aggregate)
    metric=plan['metric'];op=plan['operation'];filters=plan['filters'];groups=plan['group'];rel=ds.relations
    from app.analytics.capability_activity import execute_activity
    activity=execute_activity(plan,ds,today,context)
    if activity is not None:return activity
    if metric=='product_lookup':
        if op not in {'exists','list'} or groups:return unsupported('operation:product_lookup')
        products=rel.get('products',[])
        if not products:return unsupported('products')
        query=filters.get('product') or filters.get('salt') or filters.get('category') or context.get('product_query')
        if not query or not isinstance(query,str):
            return clarify('product_selection','Kis medicine ya formula ko check karna hai? Naam ya salt dein.')
        import re
        q_norm=norm(query)
        q_tokens=re.findall(r'[a-z]+|\d+(?:\.\d+)?',q_norm)
        matched=[]
        for p in products:
            p_name=norm(p.get('name',''))
            p_salt=norm(p.get('salt','') or p.get('formula','') or '')
            p_cat=norm(p.get('category','') or '')
            p_id=norm(p.get('id',''))
            haystack=f"{p_name} {p_salt} {p_cat} {p_id}"
            h_tokens=re.findall(r'[a-z]+|\d+(?:\.\d+)?',haystack)
            if q_norm in haystack or (q_tokens and set(q_tokens).issubset(set(h_tokens))):
                matched.append(p)
        if not matched and q_tokens:
            def _edit_le2(a,b):
                if abs(len(a)-len(b))>2:return False
                dp=list(range(len(b)+1))
                for i,ca in enumerate(a,1):
                    ndp=[i]
                    for j,cb in enumerate(b,1):
                        ndp.append(min(dp[j]+1,ndp[-1]+1,dp[j-1]+(0 if ca==cb else 1)))
                    dp=ndp
                return dp[-1]<=2
            for p in products:
                p_tokens=re.findall(r'[a-z]+|\d+(?:\.\d+)?',norm(p.get('name','')))
                if all(any(qt==pt or (len(qt)>=4 and len(pt)>=4 and _edit_le2(qt,pt)) for pt in p_tokens) for qt in q_tokens):
                    matched.append(p)
        rows=[[p.get('id'),p.get('name'),p.get('unit'),p.get('stock')] for p in matched[:100]]
        return answer(dict(columns=['product_id','product','unit','recorded_stock'],rows=rows),matched,ds,today,
            'Recorded product catalog lookup; matched by name, code, formula or category',
            match_status='matched_records' if matched else 'no_matching_records')
    if metric=='multi_request':
        if op!='list' or groups or set(filters)!={'outputs'}:return unsupported('operation:multi-request shape')
        children=filters['outputs']
        if not isinstance(children,list) or not 2<=len(children)<=4 or any(c.get('metric')=='multi_request' for c in children):return unsupported('operation:nested or invalid multi-request')
        from app.analytics.capability_engine import execute
        outcomes=[execute(child,ds,today,context) for child in children]
        for i,result in enumerate(outcomes):
            if result is None:return unsupported('capability:'+children[i]['metric'])
            if result['status']!='answer':return dict(result,component_outcomes=outcomes,requested_outputs=[p['metric'] for p in children])
        if any('value' not in r['result'] for r in outcomes):return unsupported('operation:multi-request table composition')
        selected=[]
        for result in outcomes:selected.extend(result.get('sources',[]))
        out=answer(dict(columns=['measure','value'],rows=[[child['metric'],result['result']['value']] for child,result in zip(children,outcomes)]),[],ds,today,'Separate recorded measures; all requested outputs must validate')
        out['sources']=selected[:100];out['component_outcomes']=outcomes
        return out
    if metric in {'invoice_amount','sales_line_amount','invoice_count'} and op=='compare':
        from app.analytics.capability_comparisons import compare_recorded
        return compare_recorded(plan,ds,today,context)
    if metric=='supplier_products' and op=='rank':
        if groups!=['supplier'] or filters.get('distinct')!='product' or set(filters)-{'distinct','ranking','limit'}:
            return unsupported('unmapped supplier product-count ranking')
        if filters.get('ranking') not in {None,'highest','lowest'}:return unsupported('unmapped supplier ranking direction')
        bounds=_period(plan,context,today)
        if isinstance(bounds,dict):return bounds
        headers=index(rel.get('purchase_headers',[]));suppliers=index(rel.get('suppliers',[]))
        lines=rel.get('purchase_lines',[])
        if not lines:return unsupported('purchase_lines')
        identities={};used=[]
        for line in lines:
            header=headers.get(line.get('invoice_id'))
            if header is None:raise ValueError('Orphan purchase line')
            if not _within(header,bounds):continue
            sid=header.get('supplier_id');pid=line.get('product_id')
            if sid not in suppliers or pid is None:return unsupported('verified supplier and product identities')
            identities.setdefault(sid,set()).add(pid);used.append(line)
        descending=filters.get('ranking')!='lowest'
        ranked=sorted(identities,key=lambda sid:((-1 if descending else 1)*len(identities[sid]),str(sid)))
        limit=filters.get('limit',context.get('limit',10))
        if isinstance(limit,bool) or not isinstance(limit,int) or not 1<=limit<=100:raise ValueError('Ranking limit outside supported range')
        return answer(dict(columns=['supplier_id','supplier','distinct_product_count'],rows=[[sid,suppliers[sid].get('name') or str(sid),len(identities[sid])] for sid in ranked[:limit]]),used,ds,today,
            'Distinct recorded product IDs per supplier in selected purchase history; repeated purchase lines count once',rows_capped=len(ranked)>limit)
    if metric=='order_status':
        if op!='list' or groups or filters.get('order')!='pending' or set(filters)-{'order'}:return unsupported('unmapped order-status request')
        headers=rel.get('purchase_headers',[])
        if not headers:return unsupported('purchase_headers')
        basis=context.get('pending_order_basis');selected_status=context.get('pending_status_selection')
        if _has(headers,'posted') and _has(headers,'cancelled'):
            if basis!='unposted_not_cancelled':
                return clarify('pending_order_basis','Pending se source ke unposted aur not-cancelled orders murad hain? Unreceived ya unpaid status alag hai.', [('Unposted aur not cancelled recorded orders','unposted_not_cancelled')])
            if any(r['posted'] not in {True,False,0,1} or r['cancelled'] not in {True,False,0,1} for r in headers):return unsupported('verified posted/cancelled boolean encoding')
            selected=[r for r in headers if not r['posted'] and not r['cancelled']]
        elif _has(headers,'status'):
            observed=sorted({str(r['status']) for r in headers})
            if selected_status is None:return clarify('pending_status_selection','Source ka kaunsa recorded status pending maana jaye?',[(v,v) for v in observed])
            if selected_status not in observed:return dict(status='replan_required',reasons=['status_catalog_changed'])
            selected=[r for r in headers if str(r['status'])==selected_status]
        else:return unsupported('recorded order status or posted/cancelled fields')
        if plan['time'] not in {'now','all'}:
            bounds=_period(plan,context,today)
            if isinstance(bounds,dict):return bounds
            selected=[r for r in selected if _within(r,bounds)]
        selected.sort(key=lambda r:(str(r.get('date')),str(r['id'])),reverse=True)
        return answer(dict(columns=['purchase_id','recorded_date','recorded_amount','recorded_status','posted','cancelled'],rows=[[r['id'],str(r.get('date')),r.get('amount'),r.get('status'),r.get('posted'),r.get('cancelled')] for r in selected[:100]]),selected,ds,today,
            'Recorded orders under explicitly selected pending-state rule; not inferred receipt/payment state',pending_rule=basis or selected_status,rows_capped=len(selected)>100)
    if metric in {'customer_balance','supplier_balance'}:
        if plan['time']!='now' or filters:return unsupported('unmapped historical/filtered balance request')
        kind='customers' if metric=='customer_balance' else 'suppliers'
        if op not in {'sum','list','rank'} or set(groups)-{'customer' if kind=='customers' else 'supplier'}:return unsupported('operation:balance grouping')
        rows=rel.get(kind,[])
        if not _has(rows,'balance'):return unsupported(kind+'.balance')
        identity=context.get('account_identity')
        if 'entity' in plan['needs'] or identity is not None:
            if identity is None:
                return clarify('account_identity','Kis account ka balance chahiye? Unresolved account ko tamam accounts ka total nahin banaya jayega.',
                    [(str(r.get('name') or r['id'])+' ['+str(r['id'])+']',[r['id'],r.get('name')]) for r in sorted(rows,key=lambda r:str(r['id']))[:40]])
            matched=[r for r in rows if [r['id'],r.get('name')]==identity]
            if len(matched)!=1:return dict(status='replan_required',reasons=['account_identity_changed'])
            rows=matched
        basis=context.get('account_balance_basis')
        if basis not in {'signed_recorded','positive_only'}:
            return clarify('account_balance_basis','Recorded balances ka kaunsa hisaab chahiye? Positive/negative ki business interpretation source owner se confirm honi chahiye.',
                [('Signed recorded balance; advances/credits included','signed_recorded'),('Sirf positive recorded balances','positive_only')])
        chosen=[r for r in rows if basis!='positive_only' or number(r['balance'])>0]
        if op=='sum' and not groups:result={'value':aggregate([number(r['balance']) for r in chosen]) if chosen else 0.}
        else:
            chosen=sorted(chosen,key=lambda r:(-number(r['balance']),str(r['id'])))
            result=dict(columns=['account_id','account','recorded_balance'],rows=[[r['id'],r.get('name') or str(r['id']),number(r['balance'])] for r in chosen[:context.get('limit',100)]])
        return answer(result,chosen,ds,today,'Recorded account balances, not a sum of invoice and account snapshots',balance_basis=basis,
            snapshot_asof='not independently verified',rows_capped=(op!='sum' or bool(groups)) and len(chosen)>context.get('limit',100))
    if metric=='purchase_amount' and op=='list':
        if groups or filters:return unsupported('unmapped purchase-list grouping/filter')
        bounds=_period(plan,context,today)
        if isinstance(bounds,dict):return bounds
        headers=rel.get('purchase_headers',[]);suppliers=index(rel.get('suppliers',[]))
        if not headers:return unsupported('purchase_headers')
        if not _has(headers,'date') or not _has(headers,'amount'):return unsupported('purchase_headers.date/amount')
        selected=[r for r in headers if _within(r,bounds)];selected.sort(key=lambda r:(-day(r['date']).toordinal(),str(r['id'])))
        limit=context.get('limit',100);columns=['purchase_id','recorded_date','supplier_id','supplier','recorded_amount']
        result=dict(columns=columns,rows=[[r['id'],str(day(r['date'])),r.get('supplier_id'),suppliers.get(r.get('supplier_id'),{}).get('name'),number(r['amount'])] for r in selected[:limit]])
        return answer(result,selected,ds,today,'Recorded purchase transactions, latest date first; source ID breaks ties',
            date_range=[str(x) for x in bounds] if bounds else 'all selected records',total_matching_transactions=len(selected),rows_capped=len(selected)>limit)
    if metric=='product_price':
        if set(filters)-{'product','price_type'} or groups or op!='list':return unsupported('unmapped price-history request')
        if filters.get('price_type')!='purchase':return unsupported('verified selling price history')
        if plan['time'] not in {'last_time','all'}:return unsupported('unmapped purchase-price time convention')
        entity=_entity(dict(plan,needs=sorted(set(plan['needs'])|{'entity'})),context,rel.get('products',[]))
        if isinstance(entity,dict):return entity
        headers=index(rel.get('purchase_headers',[]));candidates=[]
        for r in rel.get('purchase_lines',[]):
            if r.get('product_id') not in entity:continue
            h=headers.get(r.get('invoice_id'))
            if h is None:raise ValueError('Purchase line has no header')
            if r.get('unit_price') is None:return unsupported('purchase_lines.unit_price')
            candidates.append(dict(r,date=h.get('date'),supplier_id=h.get('supplier_id')))
        candidates.sort(key=lambda r:(-day(r['date']).toordinal(),str(r['invoice_id']),str(r['id'])))
        # Keep every same-day record. Date-only fields cannot resolve order within a day.
        shown=[r for r in candidates if plan['time']=='all' or day(r['date'])==day(candidates[0]['date'])]
        result=dict(columns=['product_id','purchase_id','line_id','recorded_date','recorded_unit_price','recorded_pack_size'],rows=[[r.get('product_id'),r['invoice_id'],r['id'],str(day(r['date'])),number(r['unit_price']),r.get('pack_size')] for r in shown[:100]])
        return answer(result,shown,ds,today,'Recorded purchase-price entries; latest recorded date ties retained; pricing units unconverted',rows_capped=len(shown)>100,
            match_status='matched_records' if shown else 'no_matching_records')
    if metric=='expiry_batches' and op=='list':
        allowed={'product','positive_stock','expiry','expiry_within_days','limit','batches','ranking'}
        if set(filters)-allowed or set(groups)-{'product'}:return unsupported('unmapped batch-list condition')
        if plan['time']!='now':return unsupported('historical batch stock snapshots')
        if filters.get('batches') not in {None,'multiple'}:return unsupported('unmapped batch multiplicity')
        if filters.get('expiry') not in {None,'near','expired','earliest'}:return unsupported('unmapped expiry condition')
        if filters.get('ranking') not in {None,'earliest'}:return unsupported('unmapped batch ranking')
        if filters.get('expiry_within_days') is not None and filters.get('expiry')!='near':return unsupported('unmapped expiry-window predicate')
        horizon=filters.get('expiry_within_days') or context.get('expiry_horizon_days')
        if horizon is not None and (isinstance(horizon,bool) or not 1<=int(horizon)<=3660):raise ValueError('Expiry horizon outside supported range')
        if filters.get('expiry')=='near' and not horizon:return clarify('expiry_horizon_days','Kitne din ke andar expiry wali remaining stock chahiye?',numeric=True)
        products=index(rel.get('products',[]));batches=rel.get('batches',[])
        if not products or not batches:return unsupported('products','batches')
        selected_products=_entity(plan,context,list(products.values()))
        if isinstance(selected_products,dict):return selected_products
        selected=[]
        for r in batches:
            product=products.get(r.get('product_id'))
            if product is None:raise ValueError('Batch product identity missing')
            if selected_products is not None and product['id'] not in selected_products:continue
            quantity=number(r.get('quantity'));sub_quantity=number(r.get('sub_quantity',0));expiry=day(r.get('expiry'))
            if (filters.get('positive_stock') or filters.get('expiry') in {'near','expired','earliest'}) and quantity<=0 and sub_quantity<=0:continue
            if filters.get('expiry')=='expired' and expiry>=today:continue
            if filters.get('expiry') in {'near','earliest'} and expiry<today:continue
            if filters.get('expiry')=='near' and expiry>today+timedelta(days=int(horizon)):continue
            selected.append(dict(r,product=product.get('name') or product['id'],expiry_date=str(expiry),recorded_quantity=quantity,recorded_sub_quantity=sub_quantity))
        if filters.get('batches')=='multiple':
            identities={}
            for r in selected:
                if r.get('batch') is None:return unsupported('actual batch number for distinct-batch multiplicity')
                identities.setdefault(r['product_id'],set()).add(r['batch'])
            selected=[r for r in selected if len(identities[r['product_id']])>1]
        selected.sort(key=lambda r:(r['expiry_date'],str(r['id'])))
        limit=filters.get('limit') or context.get('limit',100)
        if isinstance(limit,bool) or not isinstance(limit,int) or not 1<=limit<=100:raise ValueError('Batch limit outside supported range')
        columns=['stock_record_id','product_id','product','batch','expiry_date','recorded_quantity']
        visible=selected[:limit];paging=None
        if 'limit' not in filters and context.get('display_grain')!='distinct_products_with_matching_stock_records':
            from app.analytics.pagination import page
            visible,paging=page(selected,ds,plan,today,context)
        if context.get('display_grain')=='distinct_products_with_matching_stock_records':
            identities=[]
            for r in selected:
                if r['product_id'] not in identities and len(identities)<limit:identities.append(r['product_id'])
            visible=[r for r in selected if r['product_id'] in identities]
        shown=[[r['id'],r['product_id'],r['product'],r.get('batch'),r['expiry_date'],r['recorded_quantity']] for r in visible]
        if any(number(r.get('sub_quantity',0))!=0 for r in batches):
            columns.append('recorded_sub_quantity')
            for output,r in zip(shown,visible):output.append(r['recorded_sub_quantity'])
        result=dict(columns=columns,rows=shown)
        if paging:result['pagination']=paging
        return answer(result,selected,ds,today,
            'Selected recorded batch stock; expiry-ordered; no assumed dispensing or discount action',rows_capped=len(visible)<len(selected),
            matched_stock_records=len(selected),requested_limit=limit,display_grain=context.get('display_grain','stock_records'),
            match_status='matched_records' if selected else 'no_matching_records')
    return None
