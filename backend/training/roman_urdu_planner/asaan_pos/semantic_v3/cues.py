"""Analytical primitives used for grounded decoding; no question IDs or answers."""
import re
from .planner import READY
from .literals import time_mentions

def extract(q,context):
 q=' '.join(q.casefold().split());groups=[]
 count=bool(re.search(r'\b(?:count|ginti|gin|gino|tadaad|tadad|number)\b|\b(?:kitne|kitnay)\s+(?:bills?|invoices?|batch)|\b(?:bills?|invoices?|batches|batch ids)\b.*\b(?:kitne|kitnay)\b',q))
 money=bool(re.search(r'\b(?:amount|money|raqam|raqm|raqat|paisa|rupay|revenue|worth|value|valuation|cost|billing)\b',q))
 sold=bool(re.search(r'\b(?:sold|biki|bikay|bika|bike|bikti|sale|sales|revenue|billing|bills?|invoices?)\b',q))
 expiry=bool(re.search(r'\b(?:expiry|expire|expired|expiring)\b',q))
 reorder=bool(re.search(r'\b(?:reorder|threshold)\b',q))
 stock=bool(re.search(r'\b(?:stock|inventory|on.hand|mojooda|mojood|para|pari|available|baqi|bachi|reh gayi|reh gaye)\b',q))
 supplier=bool(re.search(r'\b(?:suppliers?|vendors?|supplieron|vendoron)\b',q));customer=bool(re.search(r'\b(?:customers?|customeron|customerons)\b',q))
 balance=bool(re.search(r'\b(?:balance|balances|udhaar|udhar|outstanding|remaining amount|baqi raqam)\b',q))
 expense=bool(re.search(r'\b(?:expense|expenses|kharch|kharchon|kharcha)\b',q))
 quantity=bool(re.search(r'\b(?:quantity|units?|packs?|strips?|pattiyan|items niklay)\b',q))
 rank=bool(re.search(r'\b(?:top|sab se zyada|sab se kam|highest|lowest|largest|smallest)\b',q))
 if re.search(r'\b(?:day wise|day-wise|daily|rozana|har din|har roz)\b',q):groups.append('day')
 if re.search(r'\b(?:category wise|category-wise|har category|category ke|category ka|category se)\b',q):groups.append('category')
 if re.search(r'\b(?:product wise|medicine wise|dawa wise|har product|har medicine|har dawa|har dawai|har dawa ki|dawaon.*alag)\b',q):groups.append('product')
 if customer and (rank or re.search(r'\b(?:har|each|per|wise|alag)\b',q)):groups.append('customer')
 if supplier and (rank or re.search(r'\b(?:har|each|per|wise|alag)\b',q)):groups.append('supplier')
 if (quantity and sold and ('product' in groups)) or (stock and not sold and 'category' in groups):groups.append('unit')
 candidates=set(READY)
 if reorder:
  inclusive=bool(re.search(r'\b(?:barabar|equal|at.or.below|trigger|par ya)\b|<=',q))
  if re.search(r'\b(?:barabar|equal)\b.{0,18}\b(?:nahi|nahin|exclude|excluded|mat)\b|\b(?:excluding|except|without|not)\s+(?:the\s+)?(?:equal|barabar)\b',q):inclusive=False
  chosen=('inventory.at_or_below_reorder_batch_count' if inclusive else 'inventory.below_reorder_batch_count') if count else ('inventory.batch_at_or_below_reorder' if inclusive else 'inventory.batch_below_reorder')
  candidates={chosen}
 elif expiry:
  future=any(period in {'next_n_days','next_calendar_month'} for period,_ in time_mentions(q))
  if future:
   if count:candidates={'inventory.near_expiry_batch_count'}
   elif quantity and not money:candidates={'inventory.near_expiry_quantity'}
   elif money and re.search(r'\b(?:cost|purchase|kharid|laagat)\b',q):candidates={'inventory.near_expiry_stock_value'}
   else:candidates={'inventory.near_expiry_batches','inventory.near_expiry_stock_value','inventory.near_expiry_quantity'} if money else {'inventory.near_expiry_batches'}
  elif re.search(r'\b(?:expired|guzar|before today|pehle)\b',q):candidates={'inventory.expired_batch_count' if count else 'inventory.expired_batches'}
 elif balance and (supplier or customer):candidates={'balances.supplier' if supplier else 'balances.customer'}
 elif expense:candidates={'expenses.total'}
 elif stock and (not sold or re.search(r'\b(?:sale price|retail|estimated sale)\b',q)):
  if money:candidates={'inventory.value_at_purchase_cost','inventory.estimated_sale_value'}
  elif re.search(r'\bzero\b',q):candidates={'inventory.zero_stock_products'}
  else:candidates={'inventory.on_hand_quantity'}
 elif sold:
  if re.search(r'\b(?:compare|comparison|difference|muqabla)\b',q):candidates={'sales.compare_periods'}
  elif count and not money:candidates={'sales.invoice_count'}
  elif quantity and not money:candidates={'sales.units_recorded'}
  elif money or re.search(r'\bsale|sales\b',q):
   detailed=bool(context.get('products_matching_question') or context.get('categories') or 'product' in groups or 'category' in groups)
   candidates={'sales.line_subtotal' if detailed else 'sales.invoice_total'}
 if count:candidates={c for c in candidates if c.endswith('_count') or c=='sales.invoice_count'}
 elif money:candidates={c for c in candidates if c not in {'sales.invoice_count','sales.units_recorded','inventory.on_hand_quantity'} and not c.endswith('_count') and not c.endswith('_batches') and 'reorder' not in c and c!='inventory.zero_stock_products'}
 return {'count_requested':count,'amount_requested':money,'quantity_requested':quantity,'sold_context':sold,'stock_context':stock,'expiry_context':expiry,'requested_groups':groups,'calculation_candidates':sorted(candidates)}
