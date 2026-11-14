import sys
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from training.roman_urdu_planner.asaan_pos.semantic_v3.guards import metric_issue

@pytest.mark.parametrize('question,calculation',[
 ('Kal items kitne niklay?', 'sales.invoice_count'),
 ('Is month dawaiyan kitni sale hui?', 'sales.invoice_total'),
 ('Vendors ki purchase kitni hui?', 'purchases.last_received_unit_price'),
 ('Invoice ki average amount?', 'balances.customer'),
 ('Cashier wise revenue amount?', 'sales.invoice_total'),
 ('Missing expiry date products list?', 'inventory.expired_batches'),
 ('Reorder nahi, har batch ki quantity chahiye.', 'balances.customer'),
 ('Har item ki stock quantity batao.', 'inventory.batch_below_reorder'),
 ('Eid ke pehle ka invoice total?', 'sales.invoice_total'),
 ('Pichlay teen mahino ki sale?', 'sales.invoice_total'),
 ('Panadol ki sale phir usi ka stock.', 'sales.line_subtotal'),
 ('Vendor ko recovery payment kitni di?', 'balances.supplier'),
])
def test_unrequested_metric_or_unsupported_dimension_is_declined(question,calculation):
 assert metric_issue(question,{'calculation':calculation}) is not None

@pytest.mark.parametrize('question,calculation',[
 ('Aaj ke bills ka total.', 'sales.invoice_total'),
 ('Kal invoices kitne thay?', 'sales.invoice_count'),
 ('Customeron ka udhaar kitna hai?', 'balances.customer'),
 ('Supplieron ka baqi balance?', 'balances.supplier'),
 ('Category wise inventory purchase cost value.', 'inventory.value_at_purchase_cost'),
 ('All statuses ke purchase orders total.', 'purchases.order_total'),
 ('Augmentin ki latest received purchase unit price?', 'purchases.last_received_unit_price'),
 ('Medicine wise recorded sold packs kitne?', 'sales.units_recorded'),
])
def test_catalog_metrics_keep_their_explicit_meaning(question,calculation):
 assert metric_issue(question,{'calculation':calculation}) is None


def test_month_start_is_one_period_and_not_a_comparison():
 from training.roman_urdu_planner.asaan_pos.semantic_v3.literals import time_mentions
 assert time_mentions('Is mahine ke start se aaj tak invoice amount')==[('current_month',None)]

def test_clear_plural_metrics_are_not_vague_record_requests():
 from training.roman_urdu_planner.asaan_pos.semantic_v3.execution import policy_issue
 assert policy_issue('Last month invoices record huay kitne?',{'calculation':'sales.invoice_count'}) is None
 assert policy_issue('Har product sold units recorded unit ke hisaab se',{'calculation':'sales.units_recorded'}) is None

@pytest.mark.parametrize('question,expected',[
 ('Reorder se neeche, equal walay nahi','inventory.batch_below_reorder'),
 ('Below reorder excluding equal','inventory.batch_below_reorder'),
 ('Reorder se kam ya barabar','inventory.batch_at_or_below_reorder'),
])
def test_negated_equality_does_not_enable_inclusive_reorder(question,expected):
 from training.roman_urdu_planner.asaan_pos.semantic_v3.cues import extract
 assert extract(question,{})['calculation_candidates']==[expected]
