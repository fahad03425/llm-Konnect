import sys
from pathlib import Path
ROOT=Path(__file__).parents[1]/"training/roman_urdu_planner/asaan_pos"
sys.path.insert(0,str(ROOT))
from cpu_planner import CPUPlanner,feature_text,grouped_schema,encoding,expand_properties
from build_cpu_training import blank
from executor import execute
from datetime import date

class FixedHead:
    def __init__(self,value):self.value=value
    def predict(self,text,*args):return self.value

def invoice_planner(period="unspecified"):
    p=CPUPlanner.__new__(CPUPlanner)
    p.route=FixedHead("ready|sales.invoice_total")
    target=blank(calculation="sales.invoice_total");target["period"]=period
    p.heads={slot:FixedHead(encoding(target[slot])) for slot in ("period","comparison_period","group_by","filters","sort","limit")}
    return p

def test_topic_specific_table_scopes_cannot_be_used_as_language_hints():
    assert feature_text("sale batao",schema={"sales.tbl_21":[]})==feature_text("sale batao",schema={"inventory.tbl_10":[]})

def test_missing_invoice_amount_refuses_instead_of_substituting_an_expense_calculation():
    scope=grouped_schema();scope["sales.tbl_21"].remove("GRAND_TOTAL")
    result=invoice_planner().predict("Recorded bill total",scope)
    assert result["status"]=="unsupported"
    assert result["calculation"] is None
    assert result["reason"]=="unsupported_scope:required_column_missing"

def test_date_column_is_required_for_a_date_filtered_answer():
    scope=grouped_schema();scope["sales.tbl_21"].remove("TIME_STAMP")
    assert invoice_planner("today").predict("Aaj invoice total",scope)["status"]=="unsupported"
    assert invoice_planner().predict("Recorded grand total",scope)["status"]=="ready"

def test_refusal_never_carries_calculation_or_filter_fields():
    result=CPUPlanner.abstain("clarification","clarify_referent:product")
    assert result==blank("clarification","clarify_referent:product")

def test_date_wise_invoice_count_groups_by_day_instead_of_individual_timestamp():
    tables={"sales.tbl_21":[{"ID":1,"TIME_STAMP":"2026-10-06 09:00:00"},{"ID":2,"TIME_STAMP":"2026-10-06 17:00:00"},{"ID":3,"TIME_STAMP":"2026-10-07 12:00:00"}]}
    result=execute("sales.invoice_count",tables,today=date(2026,10,8),group_by=[{"table":"sales.tbl_21","field":"TIME_STAMP"}])
    assert result==[{"TIME_STAMP":"2026-10-06","count":2},{"TIME_STAMP":"2026-10-07","count":1}]

def test_named_sold_quantity_keeps_its_unit_and_maps_entity_to_sales_column():
    groups,filters=expand_properties("sales.units_recorded","product|unit","product")
    assert groups==[{"table":"sales.tbl_22","field":"UNIT_NAME"}]
    assert filters==[{"table":"sales.tbl_22","field":"PRODUCT_NAME","op":"eq","value":{"from_question":"product"}}]

def test_unfiltered_sold_quantity_keeps_products_and_units_separate():
    groups,filters=expand_properties("sales.units_recorded","","")
    assert groups==[{"table":"sales.tbl_22","field":"PRODUCT_NAME"},{"table":"sales.tbl_22","field":"UNIT_NAME"}]
    assert filters==[]

def test_ranked_line_revenue_cannot_rank_an_ungrouped_grand_total():
    p=invoice_planner();p.route=FixedHead("ready|sales.line_subtotal")
    p.heads["sort"]=FixedHead(encoding({"field":"SUB_TOTAL","direction":"desc"}))
    p.heads["limit"]=FixedHead(encoding(5))
    result=p.predict("Top 5 products by rupee sales",grouped_schema())
    assert result["group_by"]==[{"table":"sales.tbl_22","field":"PRODUCT_NAME"}]
