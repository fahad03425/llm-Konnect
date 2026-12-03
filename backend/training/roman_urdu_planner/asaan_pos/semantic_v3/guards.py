"""Validate that a catalog operation is licensed by the requested metric.

These are compositional capability checks, never question IDs or answer lookups.
They run after inference and never replace one metric with another.
"""
import re

def metric_issue(question,plan):
 q=' '.join(question.casefold().split());calc=plan.get('calculation') or ''
 def has(pattern):return bool(re.search(pattern,q))
 sales=has(r'\b(?:sale|sales|sold|biki|bike|bikay|bika|bechi|billing|revenue)\b')
 money=has(r'\b(?:amount|raqam|raqm|paisa|rupay|revenue|billing|value|cost)\b')
 if has(r'\b(?:amount nahi|amount not|not amount)\b'):money=False
 invoice=has(r'\b(?:bill|bills|invoice|invoices)\b')
 stock=has(r'\b(?:stock|inventory|available|mojood|mojooda|para|pari|baqi|bachi|reh gayi|reh gaye)\b')
 quantity=has(r'\b(?:quantity|units?|packs?|strips?|pattiyan|items|dawaiyan)\b')
 if has(r'\b(?:payment method|payment type|cashier|shift|price range|prescription|OTC|doctor|tablets aur syrups|tablets, injections|brand wise|brand-wise)\b'):return 'clarification','unimplemented_dimension'
 if has(r'\b(?:recovery|advance|clear|drawer|stock movement|stock movements|nahi hila|expiry date.*missing|missing expiry|expiry date record hi nahi|expiry.*record.*nahi|double payment|duplicate payment)\b'):return 'unsupported','unimplemented_operation'
 if has(r'\b(?:eid|holiday|year|saal|tareekh|tareekhon|mahine pehle|months ago)\b') and not has(r'\b(?:pehli tareekh|pehli.*tareekh)\b'):return 'clarification','unsupported_date_basis'
 if has(r'\b(?:\d+|teen|do|three|two)\s+(?:mahino|mahine|months)\b'):return 'unsupported','multi_month_range'
 if has(r'\b(?:pichlay|pichle|previous|last)\s+(?:haftay|hafte|week)\s+se\s+(?:ab|aaj)\b'):return 'clarification','compound_date_range'
 if has(r'\b(?:purchase|kharid)\b'):
  cost=stock and has(r'\b(?:cost|purchase price|laagat)\b')
  latest_price=has(r'\b(?:latest|last|akhri|aakhri)\b') and has(r'\b(?:received|receive|delivered)\b') and has(r'\b(?:price|rate)\b')
  all_orders=has(r'all.?status|tamam statuses|har status|sab statuses') and has(r'\b(?:order|orders)\b')
  if not (cost or latest_price or all_orders):return 'clarification','purchase_basis'
 if has(r'\b(?:sale|sales)\b.*\b(?:phir|then)\b.*\bstock\b'):return 'clarification','multiple_operations'
 if money and not has(r'\b(?:amount nahi|amount not|not amount)\b') and (calc.endswith('_batches') or calc.endswith('_count') or calc in {'inventory.on_hand_quantity','inventory.near_expiry_quantity','inventory.zero_stock_products','sales.units_recorded','inventory.batch_below_reorder','inventory.batch_at_or_below_reorder'}):return 'clarification','money_metric_not_executed'
 if has(r'\b(?:count|ginti|tadaad|tadad)\b') and (calc.endswith('_batches') or calc in {'inventory.batch_below_reorder','inventory.batch_at_or_below_reorder'}):return 'clarification','count_metric_not_executed'
 if calc=='sales.invoice_count' and not invoice:return 'clarification','invoice_count_metric_not_requested'
 if calc in {'sales.invoice_total','sales.line_subtotal'}:
  if not (sales or money or (invoice and has(r'\b(?:total|jama|kul)\b')) or has(r'\b(?:daily|rozana|day wise|day-wise|har din)\b.*\b(?:hisaab|hisab)\b')):return 'clarification','sales_amount_metric_not_requested'
  if quantity and not money:return 'clarification','quantity_is_not_money'
 if calc=='sales.units_recorded' and not (sales and (quantity or has(r'\b(?:kitni|kitne|kitnay)\b'))):return 'clarification','sold_quantity_not_requested'
 if calc.startswith('balances.'):
  party=has(r'\b(?:customers?|customeron|suppliers?|vendors?|supplieron|vendoron)\b')
  balance=has(r'\b(?:balance|balances|udhaar|udhar|outstanding|zimay|dena|baqi|remaining)\b')
  if not (party and balance):return 'clarification','balance_metric_not_requested'
 if calc=='expenses.total' and not has(r'\b(?:expense|expenses|kharch|kharcha|kharchon)\b'):return 'clarification','expense_metric_not_requested'
 if calc=='purchases.last_received_unit_price' and not (has(r'\b(?:latest|last|akhri|aakhri)\b') and has(r'\b(?:received|receive|delivered)\b') and has(r'\b(?:price|rate)\b')):return 'clarification','received_price_not_requested'
 if calc=='purchases.order_total' and not has(r'all.?status|tamam statuses|har status|sab statuses'):return 'clarification','purchase_status_basis'
 if calc.startswith('inventory.') and 'reorder' in calc and not has(r'\b(?:reorder|threshold)\b'):return 'clarification','reorder_predicate_not_requested'
 if calc in {'inventory.expired_batches','inventory.expired_batch_count'} and not has(r'\b(?:expired|guzar|before today|pehle)\b'):return 'clarification','expired_predicate_not_requested'
 if calc=='inventory.zero_stock_products' and not (stock and has(r'\bzero\b')):return 'clarification','zero_stock_not_requested'
 if calc in {'inventory.value_at_purchase_cost','inventory.estimated_sale_value'} and not (stock and has(r'\b(?:cost|value|valuation|price|laagat)\b')):return 'clarification','inventory_valuation_not_requested'
 if calc=='inventory.near_expiry_quantity' and not any(g.get('field')=='UNIT_NAME' for g in plan.get('group_by',[])) and not any(f.get('field')=='NAME' for f in plan.get('filters',[])):return 'clarification','expiry_quantity_unit_basis'
 if calc=='inventory.on_hand_quantity' and not (stock or (quantity and not sales and any(f.get('field')=='NAME' for f in plan.get('filters',[])))):return 'clarification','current_stock_not_requested'
 if has(r'\b(?:rate|price)\b') and calc not in {'purchases.last_received_unit_price','inventory.value_at_purchase_cost','inventory.estimated_sale_value'}:return 'clarification','price_operation_not_implemented'
 return None
