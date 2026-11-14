"""Independent fixed SQL formulas for audited expected plans, never model output."""
import calendar,json
from datetime import date,timedelta
AS_OF=date(2026,10,10)
BINDINGS={'qualification-012':'Risek 20mg Capsules','qualification-014':'Flagyl 400mg Tablets','qualification-024':'Concor 5mg Tablets (Bisoprolol)','qualification-025':'Panadol Extra 500mg/65mg Tablets','qualification-041':'Augmentin 625mg Tablets'}

def bounds(period,days=None):
 d=AS_OF
 if period in {'unspecified','all_available'}:return None
 if period=='today':return d,d
 if period=='yesterday':return d-timedelta(days=1),d-timedelta(days=1)
 if period=='current_month':return d.replace(day=1),d
 if period=='previous_calendar_month':
  end=d.replace(day=1)-timedelta(days=1);return end.replace(day=1),end
 if period=='current_calendar_week':return d-timedelta(days=d.weekday()),d
 if period=='previous_calendar_week':
  end=d-timedelta(days=d.weekday()+1);return end-timedelta(days=6),end
 if period=='next_calendar_month':
  first=(d.replace(day=28)+timedelta(days=4)).replace(day=1);return first,first.replace(day=calendar.monthrange(first.year,first.month)[1])
 if period=='last_n_days':return d-timedelta(days=days-1),d
 if period=='next_n_days':return d,d+timedelta(days=days)
 raise ValueError('Unknown audited reference period')

def reference(row,conn,schemas):
 p=row['expected_plan'];calc=p['calculation'];s=schemas['sales'];i=schemas['inventory'];where=[];args=[]
 product=BINDINGS.get(row['id'])
 if p['filters'] and any(isinstance(f.get('value'),dict) for f in p['filters']) and not product:raise ValueError('Independent product binding missing')
 def window(field,period=None):
  b=bounds(period or p['period'],p['days'])
  if b:where.append(f'date({field}) BETWEEN ? AND ?');args.extend(x.isoformat() for x in b)
 def run(sql,params=None,scalar=False):
  values=[dict(r) for r in conn.execute(sql,args if params is None else params)]
  return {'sql':sql,'parameters':args if params is None else params,'value':values[0]['value'] if scalar else values,'binding':product}
 def total(from_sql,field,groups=None):
  groups=groups or [];select=','.join(f'{expr} AS "{name}"' for expr,name in groups)
  query='SELECT '+(select+',' if groups else '')+f'COALESCE(SUM({field}),0) AS value FROM '+from_sql
  if where:query+=' WHERE '+' AND '.join(where)
  if groups:query+=' GROUP BY '+','.join(expr for expr,_ in groups)
  sort=p.get('sort')
  if sort:query+=' ORDER BY value '+sort['direction'].upper()
  elif groups:query+=' ORDER BY '+','.join('"'+name+'"' for _,name in groups)
  if p.get('limit'):query+=' LIMIT '+str(p['limit'])
  return run(query,scalar=not groups)
 if calc in {'sales.invoice_total','sales.invoice_count'}:
  window('h.TIME_STAMP');groups=[('date(h.TIME_STAMP)','TIME_STAMP')] if p['group_by'] else []
  if calc=='sales.invoice_total':return total(f'{s}.tbl_21 h','h.GRAND_TOTAL',groups)
  sql=f'SELECT COUNT(DISTINCT h.ID) AS value FROM {s}.tbl_21 h'+(' WHERE '+' AND '.join(where) if where else '')
  return run(sql,scalar=True)
 if calc in {'sales.line_subtotal','sales.units_recorded'}:
  window('h.TIME_STAMP')
  for f in p['filters']:
   if f['field']=='PRODUCT_NAME':where.append('l.PRODUCT_NAME=?');args.append(product)
   elif f['field']=='CATEGORY':where.append('l.CATEGORY=?');args.append(f['value'])
  groups=[]
  for g in p['group_by']:
   field=g['field'];groups.append(('date(h.TIME_STAMP)' if field=='TIME_STAMP' else 'l.'+field,field))
  return total(f'{s}.tbl_22 l JOIN {s}.tbl_21 h ON h.ID=l.TRANSACTION_ID','l.QUANTITY' if calc=='sales.units_recorded' else 'l.SUB_TOTAL',groups)
 if calc in {'balances.customer','balances.supplier'}:
  bt,nt,key=('tbl_8','tbl_7','CUSTOMER_ID') if calc=='balances.customer' else ('tbl_5','tbl_4','VENDOR_ID')
  return total(f'{i}.{bt} b JOIN {i}.{nt} n ON n.ID=b.{key}','b.BALANCE',[('n.NAME','NAME')] if p['group_by'] else [])
 if calc=='expenses.total':
  window('e.DATED');return total(f'{i}.tbl_17 e LEFT JOIN {i}.tbl_16 c ON c.ID=e.CATEGORY_ID','e.AMOUNT',[('c.NAME','NAME')] if p['group_by'] else [])
 if calc=='purchases.order_total':window('h.SENT_DATE');return total(f'{i}.tbl_14 h','h.TOTAL')
 if calc=='inventory.on_hand_quantity':
  if product:where.append('p.NAME=?');args.append(product)
  groups=[]
  for g in p['group_by']:
   field=g['field'];expr='c.NAME' if g['table']=='inventory.tbl_2' else 'p.'+field;groups.append((expr,field))
  return total(f'{i}.tbl_10 b JOIN {i}.tbl_3 p ON p.ID=b.PRODUCT_ID LEFT JOIN {i}.tbl_2 c ON c.ID=p.CATEGORY_ID','b.QUANTITY',groups)
 if calc=='inventory.zero_stock_products':
  sql=f'SELECT p.ID AS product_id,p.NAME AS product_name,SUM(b.QUANTITY) AS quantity,p.UNIT_NAME AS unit FROM {i}.tbl_3 p JOIN {i}.tbl_10 b ON b.PRODUCT_ID=p.ID WHERE COALESCE(p.SERVICE_ITEM,0)=0 GROUP BY p.ID,p.NAME,p.UNIT_NAME HAVING SUM(b.QUANTITY)=0 ORDER BY p.ID'
  return run(sql)
 if calc in {'inventory.value_at_purchase_cost','inventory.estimated_sale_value','inventory.near_expiry_stock_value'}:
  price='SALE_PRICE' if calc=='inventory.estimated_sale_value' else 'PURCHASE_PRICE';where.append('COALESCE(p.SERVICE_ITEM,0)=0')
  if calc=='inventory.near_expiry_stock_value':window('b.EXPIRY_DATE');where.append('b.QUANTITY>0')
  formula=f'b.QUANTITY*b.{price}+b.SUB_ITEMS*(b.{price}/p.ITEMS_PER_UNIT)'
  ref=total(f'{i}.tbl_10 b JOIN {i}.tbl_3 p ON p.ID=b.PRODUCT_ID',formula);ref['value']={'total':ref['value'],'basis':price};return ref
 if calc=='purchases.last_received_unit_price':
  sql=f"SELECT p.ID AS product_id,p.NAME AS product_name,l.UNIT_PRICE AS unit_price,date(h.DELIVERY_DATE) AS date,'DELIVERY_DATE' AS date_field,h.ID AS purchase_order_id FROM {i}.tbl_15 l JOIN {i}.tbl_14 h ON h.ID=l.PORDER_ID JOIN {i}.tbl_3 p ON p.ID=l.PRODUCT_ID WHERE p.NAME=? AND l.RECEIVED_QUANTITY>0 AND date(h.DELIVERY_DATE)=(SELECT MAX(date(h2.DELIVERY_DATE)) FROM {i}.tbl_15 l2 JOIN {i}.tbl_14 h2 ON h2.ID=l2.PORDER_ID JOIN {i}.tbl_3 p2 ON p2.ID=l2.PRODUCT_ID WHERE p2.NAME=? AND l2.RECEIVED_QUANTITY>0) ORDER BY h.ID"
  return run(sql,[product,product])
 if calc=='sales.compare_periods':
  values=[];statements=[]
  for period in [p['period'],p['comparison_period']]:
   b=bounds(period);params=[x.isoformat() for x in b];sql=f'SELECT COALESCE(SUM(GRAND_TOTAL),0) FROM {s}.tbl_21 WHERE date(TIME_STAMP) BETWEEN ? AND ?';values.append(conn.execute(sql,params).fetchone()[0]);statements.append({'sql':sql,'parameters':params})
  a,b=values;return {'statements':statements,'value':dict(current_total=a,comparison_total=b,difference=a-b,percent_change=None if b==0 else (a-b)/b*100)}
 if calc.startswith('inventory.'):
  if 'reorder' in calc:where.append('b.QUANTITY '+('<=' if 'at_or_below' in calc else '<')+' b.REORDER_LEVEL')
  elif 'expired' in calc:where.append('date(b.EXPIRY_DATE)<?');args.append(AS_OF.isoformat())
  elif 'near_expiry' in calc:window('b.EXPIRY_DATE')
  else:raise ValueError('Missing independent SQL formula: '+calc)
  if any(f.get('field')=='QUANTITY' for f in p['filters']):where.append('b.QUANTITY>0')
  tail=f' FROM {i}.tbl_10 b JOIN {i}.tbl_3 p ON p.ID=b.PRODUCT_ID WHERE '+' AND '.join(where)
  if calc.endswith('_count'):return run('SELECT COUNT(DISTINCT b.ID) AS value'+tail,scalar=True)
  extra='b.REORDER_LEVEL AS reorder_level,' if 'reorder' in calc else 'date(b.EXPIRY_DATE) AS expiry_date,'
  return run('SELECT b.ID AS batch_id,b.PRODUCT_ID AS product_id,p.NAME AS product_name,b.BATCH_NUMBER AS batch_number,b.QUANTITY AS quantity,'+extra+'p.UNIT_NAME AS unit'+tail+' ORDER BY b.ID')
 raise ValueError('No reference formula '+calc)

def project(calc,value):
 if calc in {'inventory.value_at_purchase_cost','inventory.estimated_sale_value','inventory.near_expiry_stock_value'} and isinstance(value,dict):return {k:value[k] for k in ('total','basis')}
 if isinstance(value,list):return sorted(value,key=lambda r:json.dumps(r,sort_keys=True,default=str))
 return value
