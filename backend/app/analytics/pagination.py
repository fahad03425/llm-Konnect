"""Snapshot-bound paging over complete semantic result rows."""
import hashlib,json

def page(rows,dataset,plan,today,context,size=100):
    relevant={k:context[k] for k in ['product_selection','product_query','display_grain','expiry_horizon_days','inventory_expiry_mode','reporting_period','calculation_kind'] if k in context}
    fingerprint=hashlib.sha256(json.dumps(dict(relations=dataset.relations,plan=plan,reference_date=str(today),context=relevant),sort_keys=True,default=str).encode()).hexdigest()
    request=context.get('pagination',{});offset=request.get('offset',0)
    if type(offset) is not int or offset<0 or offset>len(rows):raise ValueError('Invalid page offset')
    if request and request.get('fingerprint')!=fingerprint:raise ValueError('Source snapshot or query changed; restart the report')
    end=min(offset+size,len(rows));metadata=dict(offset=offset,page_size=size,total_records=len(rows),has_more=end<len(rows),next_offset=end if end<len(rows) else None,fingerprint=fingerprint)
    return rows[offset:end],metadata
