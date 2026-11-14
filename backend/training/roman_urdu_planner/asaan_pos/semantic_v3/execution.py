"""Qualifiers and scope are checked independently before deterministic execution."""
import re
from datetime import date
from app.analytics.asaan_pos import _entity_bindings,_quantity_unit_issue,_nonfinite,_format_result
from training.roman_urdu_planner.asaan_pos.compact_planner import expand_compact
from training.roman_urdu_planner.asaan_pos.executor import execute_plan
from .planner import abstain

POLICY_CHECKS=(
 ('unsupported','external_action',r'\b(?:whatsapp|sms|email|e-mail|telegram|message bhej|order bhej)\b'),
 ('unsupported','forecast',r'\b(?:guarantee|forecast|predict|prediction|aayenge|aayengay|aayega|honge)\b'),
 ('unsupported','external_data',r'\b(?:competitor|live rate|market rate|dollar|bahar.*log|ghar.*dawa|asli.*fake)\b'),
 ('unsupported','clinical',r'\b(?:patient|mareez)\b.*\b(?:antibiotic|bukhar|prescription|dawa|treatment)\b'),
 ('clarification','return_policy',r'\b(?:return|returns|returned|refund|refunds|wapas|wapsi)\b'),
 ('clarification','tax_policy',r'\btax\b.*\b(?:alag|hata|exclude|without|minus|baghair|begair|bagair)\b|\b(?:without|excluding|exclude)\b.*\btax\b'),
 ('clarification','net_policy',r'\b(?:net sale|net sales|net revenue|net profit)\b'),
 ('clarification','credit_policy',r'\b(?:credit|cash|online|split tender|payment type|payment method)\b.*\b(?:sale|sales|amount|paisa|rupay|revenue|kitna|kitni)\b|\b(?:sale|sales)\b.*\b(?:credit|cash|online)\b'),
 ('unsupported','history',r'\b(?:double|duplicate)\b.*\bpayment\b|\b(?:stock|quantity)\b.*\bzero hua|out of stock.*(?:baar baar|repeated)|physical count|physical counting'),
 ('clarification','unmapped_dimension',r'\b(?:company|fridge|shelf|physical|brand wise|brand-wise)\b'),
 ('unsupported','unimplemented_operation',r'\b(?:average|avg|ausat|quarter|quarterly|discount.*(?:dafa|count)|distinct products|alag products)\b'),
 ('unsupported','custom_hour',r'\b(?:subah|shaam|raat|dopahar|baje|morning|evening|afternoon)\b'),
 ('clarification','purchase_basis',r'\b(?:purchase|kharid)\b'),
)
MONTHS=r'january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|aug|sep|oct|nov|dec'
WEEKDAYS=r'monday|tuesday|wednesday|thursday|friday|saturday|sunday|peer|mangal|budh|jumerat|jumay|itwar'

def policy_issue(question,plan):
 q=' '.join(question.casefold().split())
 if re.search(r'\b(?:profit|margin|munafa|munafay)\b',q):return 'clarification','profit_basis'
 if re.search(r'\b(?:kharay|khare|standing|outside|bahar)\b',q) and re.search(r'\b(?:customers?|log|people)\b',q):return 'unsupported','external_data'
 for status,reason,pattern in POLICY_CHECKS:
  if reason=='forecast' and str(plan.get('calculation','')).startswith('inventory.near_expiry'):continue
  if reason=='purchase_basis' and (re.search(r'\b(?:purchase cost|purchase price|cost value)\b',q) or re.search(r'all.?status|tamam statuses|har status|sab statuses',q)):continue
  if reason=='purchase_basis' and plan.get('calculation') in {'purchases.last_received_unit_price','inventory.value_at_purchase_cost','inventory.near_expiry_stock_value'}:continue
  if reason=='purchase_basis' and plan.get('calculation')=='purchases.order_total' and re.search(r'all.?status|tamam statuses|har status|sab statuses',q):continue
  if re.search(pattern,q):return status,reason
 if re.search(r'^(?:woh|wohi|us|uska|uski|iska|iski|is ka|is ki)\b',q):return 'clarification','missing_referent'
 if re.search(r'\b(?:aglay|agley|agle|next)\s+(?:haftay|hafte|week|mahine|month)\b',q) and not re.search(r'\b(?:expiry|expire|expired|expiring)\b',q):return 'unsupported','forecast'
 if re.search(r'\b(?:week|month|year)\s*(?:wise|-wise)|\b(?:pichlay|last|previous)\s+(?:\d+|teen|do|three|two)\s+(?:mahine|months)\b',q):return 'unsupported','custom_date'
 if re.search(r'\b(?:new|old|naya|purana)\b',q) and re.search(r'\b(?:stock|payment|payments)\b',q):return 'clarification','undefined_recency'
 if re.search(rf'\b(?:{MONTHS})\b|\b(?:har|each|every|last|pichlay)\s+(?:{WEEKDAYS})\b|\b\d{{4}}-\d{{2}}-\d{{2}}\b',q):return 'unsupported','custom_date'
 if re.search(r'\b(?:hisaab|hisab|scene|record)\b',q) and not re.search(r'\b(?:daily|rozana|day wise|day-wise|billing|sale|sales|revenue|amount|rupay|balance|quantity|stock|list|bills?|invoices?|count|sold|units?|packs?|expense|expenses)\b',q):return 'clarification','missing_metric'
 if re.search(r'\b(?:sab se bara|largest|maximum)\b.*\b(?:bill|invoice)\b',q):return 'unsupported','maximum_invoice'
 if re.search(r'\b(?:tablets?|injections?|syrups?)\b.*\bcompare|\bcompare\b.*\b(?:tablets?|injections?|syrups?)\b',q):return 'clarification','form_mapping'
 return None

def hints(question,tables):
 q=question.casefold();products=[]
 for p in tables.get('inventory.tbl_3',[]):
  words=re.findall(r'[a-z]+',str(p.get('NAME','')).casefold())
  if words and re.search(r'(?<!\w)'+re.escape(words[0])+r'(?!\w)',q):
   entry={k:p.get(k) for k in ('NAME','UNIT_NAME','SUB_UNIT_NAME','ITEMS_PER_UNIT')}
   entry['RECORDED_SALES_UNITS']=sorted({str(line.get('UNIT_NAME')) for line in tables.get('sales.tbl_22',[]) if line.get('PRODUCT_NAME')==p.get('NAME') and line.get('UNIT_NAME')})
   products.append(entry)
 categories=sorted({str(x.get('CATEGORY')) for x in tables.get('sales.tbl_22',[]) if x.get('CATEGORY') and re.search(r'(?<!\w)'+re.escape(str(x['CATEGORY']).casefold())+r'(?!\w)',q)})
 return {'products_matching_question':products,'categories':categories,'snapshot_stock_has_no_movement_history':True}

def execute(question,prediction,tables,*,today):
 plan=prediction['plan']
 if plan['status']=='ready':
  from .guards import metric_issue
  requested=metric_issue(question,plan)
  if requested:return {'status':requested[0],'reason':requested[1],'plan':abstain(*requested)}
 issue=policy_issue(question,plan)
 if issue:return {'status':issue[0],'reason':issue[1],'plan':abstain(*issue)}
 if plan['status']!='ready':return {'status':plan['status'],'reason':plan['reason'],'plan':plan}
 try:
  full=expand_compact(plan)
  missing=set(full['source_tables'])-set(tables)
  missing.update(g['table'] for g in full['group_by'] if g['table'] not in tables)
  if missing:raise ValueError('Required tables outside selected scope: '+','.join(sorted(missing)))
  calc=plan['calculation'];semantic=prediction.get('semantic') or {}
  from .literals import time_mentions
  mentions=time_mentions(question)
  if calc in {'balances.customer','balances.supplier','inventory.on_hand_quantity','inventory.zero_stock_products','inventory.value_at_purchase_cost','inventory.estimated_sale_value'} and any(period not in {'today'} for period,_ in mentions):raise ValueError('Historical snapshot values are not supported')
  if calc!='sales.compare_periods' and len(mentions)>1:raise ValueError('Multiple or compound time periods need clarification')
  if calc=='sales.compare_periods' and not re.search(r'\b(?:sale|sales|revenue|billing|amount|raqam|rupay)\b',question.casefold()):raise ValueError('Comparison metric is missing')
  if calc=='sales.compare_periods':
   if not plan['comparison_period']:raise ValueError('A second comparison period is required')
   if len(re.findall(r'current_month|previous_calendar_month|today|yesterday',str(semantic)))==0:raise ValueError('Comparison periods not grounded')
  if calc=='sales.units_recorded':
   fields={g['field'] for g in plan['group_by']}
   named=any(f['field']=='PRODUCT_NAME' for f in plan['filters'])
   if 'UNIT_NAME' not in fields or (not named and 'PRODUCT_NAME' not in fields):raise ValueError('Sold quantity requires product and recorded-unit separation')
  if calc=='inventory.on_hand_quantity' and not plan['filters']:
   if not any(g['field']=='UNIT_NAME' for g in plan['group_by']):raise ValueError('Stock quantity needs a named product or unit grouping')
  if calc=='inventory.near_expiry_stock_value' and not re.search(r'\b(?:purchase|cost|kharid|laagat)\b',question.casefold()):raise ValueError('Expiry valuation needs a purchase-cost vs retail basis')
  if calc.startswith('inventory.near_expiry') and plan['period'] not in {'next_n_days','next_calendar_month'}:raise ValueError('Future expiry horizon missing')
  categories={str(r['CATEGORY']).casefold():str(r['CATEGORY']) for r in tables.get('sales.tbl_22',[]) if r.get('CATEGORY')}
  for f in full['filters']:
   if f['field']=='CATEGORY':
    key=str(f['value']).casefold()
    if key not in categories or not re.search(r'(?<!\w)'+re.escape(key)+r'(?!\w)',question.casefold()):raise ValueError('Category not grounded in question and database')
    f['value']=categories[key]
  entity_tables=tables
  requested_product_tables={f['table'] for f in full['filters'] if isinstance(f.get('value'),dict) and f['value'].get('from_question')=='product'}
  if requested_product_tables=={'inventory.tbl_3'}:entity_tables={'inventory.tbl_3':tables.get('inventory.tbl_3',[])}
  elif requested_product_tables=={'sales.tbl_22'}:entity_tables={'sales.tbl_22':tables.get('sales.tbl_22',[])}
  binding=_entity_bindings(question,full,entity_tables)
  # Independently detect omitted product restrictions before aggregating.
  if not binding.get('product'):
   context=hints(question,tables)
   if context['products_matching_question']:raise ValueError('Named medicine omitted from filter')
  if calc in {'inventory.on_hand_quantity','inventory.near_expiry_quantity','sales.units_recorded'} and binding.get('product'):
   requested=re.search(r'\b(?:kitni|kitne|kitnay)\s+(strips?|pattiyan|tablets?|capsules?|packs?|boxes|bottles?)\b',question.casefold())
   if not requested:requested=re.search(r'\b(strips?|pattiyan|tablets?|capsules?|packs?|boxes|bottles?)\s+(?:kitni|kitne|kitnay)\b',question.casefold())
   if requested:
    wanted=requested.group(1).removesuffix('s');wanted={'pattiyan':'strip','boxe':'box'}.get(wanted,wanted)
    units=[str(p.get('UNIT_NAME','')).casefold() for p in tables.get('inventory.tbl_3',[]) if p.get('NAME')==binding['product']] if calc in {'inventory.on_hand_quantity','inventory.near_expiry_quantity'} else [str(p.get('UNIT_NAME','')).casefold() for p in tables.get('sales.tbl_22',[]) if p.get('PRODUCT_NAME')==binding['product']]
    if not units or not all(re.search(r'(?<!\w)'+re.escape(wanted)+r'(?!\w)',unit) for unit in units):raise ValueError('Requested stock unit conversion is unconfirmed')
  unit_issue=_quantity_unit_issue(question,plan,tables,binding)
  if unit_issue:raise ValueError(unit_issue)
  result=execute_plan(full,tables,today=today,entity_bindings=binding)
  if _nonfinite(result):raise ValueError('Non-finite source arithmetic')
  return {'status':'ok','metric':calc,'value':result,'plan':plan,'answer':_format_result(plan,result,today),'entity_bindings':binding,'read_only':True}
 except (ValueError,TypeError,KeyError) as e:return {'status':'clarification','reason':str(e),'plan':abstain('clarification',str(e))}
