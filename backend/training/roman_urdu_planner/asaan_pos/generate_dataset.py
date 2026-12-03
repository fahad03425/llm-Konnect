"""Build draft Roman Urdu question-to-plan examples for Asaan POS."""
from __future__ import annotations

import copy
import json
from pathlib import Path

ROOT = Path(__file__).parent
DATA = ROOT / "data"
SCHEMA_ID = "asaan_pos_group_v1"

# Only fields needed by these calculations are sent to the planner. Do not add
# customer, employee, role, password, or activity-log records to model context.
SCHEMAS = {
    "sales_header": {"sales.tbl_21": ["ID", "TIME_STAMP", "GRAND_TOTAL", "STATUS", "INVOICE_MODE"]},
    "sales_lines": {
        "sales.tbl_21": ["ID", "TIME_STAMP", "STATUS"],
        "sales.tbl_22": ["TRANSACTION_ID", "PRODUCT_NAME", "QUANTITY", "SUB_ITEMS", "ITEMS_PER_UNIT", "UNIT_NAME", "SUB_UNIT_NAME", "SUB_TOTAL", "PURCHASE_SUB_TOTAL", "RETURNED", "CATEGORY"],
    },
    "stock": {
        "inventory.tbl_3": ["ID", "NAME", "CATEGORY_ID", "UNIT_NAME", "SUB_UNIT_NAME", "ITEMS_PER_UNIT", "SERVICE_ITEM"],
        "inventory.tbl_2": ["ID", "NAME"],
        "inventory.tbl_10": ["ID", "PRODUCT_ID", "BATCH_NUMBER", "QUANTITY", "SUB_ITEMS", "EXPIRY_DATE", "PURCHASE_PRICE", "SALE_PRICE", "REORDER_LEVEL"],
    },
    "purchases": {
        "inventory.tbl_14": ["ID", "VENDOR_ID", "STATUS", "SENT_DATE", "DELIVERY_DATE", "TOTAL"],
        "inventory.tbl_15": ["PORDER_ID", "PRODUCT_ID", "QUANTITY", "RECEIVED_QUANTITY", "UNIT_PRICE", "LINE_TOTAL"],
        "inventory.tbl_3": ["ID", "NAME"],
        "inventory.tbl_4": ["ID", "NAME"],
    },
    "customer_balance": {"inventory.tbl_8": ["CUSTOMER_ID", "BALANCE"], "inventory.tbl_7": ["ID", "NAME"]},
    "supplier_balance": {"inventory.tbl_5": ["VENDOR_ID", "BALANCE"], "inventory.tbl_4": ["ID", "NAME"]},
    "expenses": {"inventory.tbl_17": ["DATED", "AMOUNT", "CATEGORY_ID"], "inventory.tbl_16": ["ID", "NAME"]},
}

def ready(intent: str, calculation: str, tables: list[str], measure: dict,
          *, date: dict | None = None, groups: list[dict] | None = None,
          filters: list[dict] | None = None, sort: dict | None = None,
          limit: int | None = None) -> dict:
    return {
        "status": "ready", "reason": "", "intent": intent,
        "calculation": calculation, "source_tables": tables,
        "measure": measure,
        "time": date or {"period": "unspecified", "field": None, "days": None},
        "comparison": None, "group_by": groups or [], "filters": filters or [],
        "sort": sort, "limit": limit,
    }

def decline(status: str, reason: str) -> dict:
    return {
        "status": status, "reason": reason, "intent": None,
        "calculation": None, "source_tables": [], "measure": None,
        "time": {"period": "unspecified", "field": None, "days": None},
        "comparison": None, "group_by": [], "filters": [], "sort": None, "limit": None,
    }

def time(period: str, field: str, days: int | None = None) -> dict:
    return {"period": period, "field": field, "days": days}

def group(table: str, field: str) -> dict:
    return {"table": table, "field": field}

def entity_filter(table: str, field: str, entity: str) -> dict:
    return {"table": table, "field": field, "op": "eq", "value": {"from_question": entity}}

def family(intent: str, calculation: str, tables: list[str], measure: dict,
           questions: list[str], schema_key: str, *, date: dict | None = None,
           groups: list[dict] | None = None, filters: list[dict] | None = None,
           sort: dict | None = None, limit: int | None = None,
           target: dict | None = None) -> list[dict]:
    plan = target or ready(intent, calculation, tables, measure, date=date,
                           groups=groups, filters=filters, sort=sort, limit=limit)
    rows = []
    for i, question in enumerate(questions):
        split = "train" if i < 6 else "validation" if i < 8 else "test"
        rows.append({
            "id": f"asaan-{intent}-{i+1:02d}", "schema_id": SCHEMA_ID,
            "question": question, "schema": SCHEMAS[schema_key],
            "target": plan, "split": split,
            "label_status": "draft_unreviewed",
            "review_note": "Confirm business-policy assumptions in calculation_catalog.json before training or scoring.",
        })
    return rows

ROWS: list[dict] = []
sales_date = "sales.tbl_21.TIME_STAMP"
expiry_date = "inventory.tbl_10.EXPIRY_DATE"

# Ten separately worded utterances per intent. The final four per family are
# held out as complete wording patterns rather than random duplicate variants.
ROWS += family("sales_invoice_total", "sales.invoice_total", ["sales.tbl_21"],
    {"op": "sum", "field": "GRAND_TOTAL"}, [
        "Aaj ki total sale kitni hui?", "Kal guzishta din ka bill total batao.",
        "Is mahine tamam invoices ka grand total jor do.", "Pichlay mahinay total billing kitni thi?",
        "Pichlay 7 din ki invoice total raqam bata dein.", "Ab tak bills ki total amount kya bani?",
        "Aaj ke invoices ka jama total dikhao.", "Is mahinay pharmacy ne bills mein kitni raqam banai?",
        "Pichlay mahine ke grand totals kitne thay?", "Pichlay 30 roz ke tamam bills ka total nikal do."
    ], "sales_header", date=time("today",sales_date))
# Override the per-example period for examples whose wording is deliberately
# date-specific; this prevents a template from carrying the wrong date slot.
for row,period,days in zip(ROWS[-10:], ["today","yesterday","current_month","previous_calendar_month","last_n_days","all_available","today","current_month","previous_calendar_month","last_n_days"], [None,None,None,None,7,None,None,None,None,30]):
    row["target"] = ready("sales_invoice_total","sales.invoice_total",["sales.tbl_21"],{"op":"sum","field":"GRAND_TOTAL"},date=time(period,sales_date,days))

ROWS += family("sales_line_revenue", "sales.line_subtotal", ["sales.tbl_22","sales.tbl_21"],
    {"op":"sum","field":"SUB_TOTAL"}, [
        "Is mahine product sales ki raqam kitni bani?", "Pichlay mahinay item-wise sale ka total batao.",
        "Panadol ki is mahine total sale kitnay rupay ki hui?", "Har dawa ka sales amount alag dikhao.",
        "Sab se zyada line sales wali 10 medicines kaun si hain?", "Category wise is mahine sales subtotal batao.",
        "Pichlay 30 din ki product revenue list karo.", "Top 5 medicines ko sale amount ke mutabiq sort karo.",
        "Medicine ke hisaab se bikri ki raqam nikal do.", "Is mahine kis product ka line subtotal sab se zyada tha?"
    ], "sales_lines", date=time("current_month",sales_date), groups=[group("sales.tbl_22","PRODUCT_NAME")])
for i,row in enumerate(ROWS[-10:]):
    period=["current_month","previous_calendar_month","current_month","unspecified","unspecified","current_month","last_n_days","unspecified","unspecified","current_month"][i]
    grouping="CATEGORY" if i==5 else "PRODUCT_NAME"
    row["target"] = ready("sales_line_revenue","sales.line_subtotal",["sales.tbl_22","sales.tbl_21"],{"op":"sum","field":"SUB_TOTAL"},date=time(period,sales_date,30 if i==6 else None),groups=[] if i==0 else [group("sales.tbl_22",grouping)],filters=[entity_filter("sales.tbl_22","PRODUCT_NAME","product")] if i==2 else [],sort={"field":"SUB_TOTAL","direction":"desc"} if i in (4,7,9) else None,limit=10 if i==4 else 5 if i==7 else 1 if i==9 else None)

ROWS += family("units_sold", "sales.units_recorded", ["sales.tbl_22","sales.tbl_21"],
    {"op":"sum","field":"QUANTITY"}, [
        "Is mahine kitni quantity biki?", "Pichlay 7 din mein kul kitnay items sell huay?",
        "Product wise sold quantity batao.", "Sab se zyada bikne wali 10 dawaon ki quantity dikhao.",
        "Panadol ke kitnay packs is mahine bikay?", "Category ke mutabiq total quantity sold nikal do.",
        "Ab tak recorded sold quantity kitni hai?", "Top 5 products ko quantity sold ke hisaab se dikhao.",
        "Pichlay mahinay dawaon ki kitni miktar biki?", "Kaun si medicine ki sold quantity sab se zyada rahi?"
    ], "sales_lines", date=time("current_month",sales_date), groups=[group("sales.tbl_22","PRODUCT_NAME")])
for i,row in enumerate(ROWS[-10:]):
    period=["current_month","last_n_days","unspecified","unspecified","current_month","unspecified","all_available","unspecified","previous_calendar_month","unspecified"][i]
    grouping="CATEGORY" if i==5 else "PRODUCT_NAME"
    row["target"] = ready("units_sold","sales.units_recorded",["sales.tbl_22","sales.tbl_21"],{"op":"sum","field":"QUANTITY"},date=time(period,sales_date,7 if i==1 else None),filters=[entity_filter("sales.tbl_22","PRODUCT_NAME","product")] if i==4 else [],groups=[group("sales.tbl_22",grouping)] if i in (2,3,5,7,9) else [],sort={"field":"QUANTITY","direction":"desc"} if i in (3,7,9) else None,limit=10 if i==3 else 5 if i==7 else 1 if i==9 else None)
    if i in (0,1,3,5,6,7,8,9):
        row["target"]=decline("clarification","clarify_unit_basis:cross_product_quantity")
        row["label_status"]="reviewed_rule_based"
        row["review_note"]="QUANTITY is a product-specific main unit; totals/rankings across medicines with different units are not comparable."
    elif i in (2,4):
        row["target"]["group_by"].append(group("sales.tbl_22","UNIT_NAME"))
        row["label_status"]="reviewed_rule_based"
        row["review_note"]="Product-filtered/grouped recorded quantity is returned with its stored UNIT_NAME; no cross-product addition is made."
ROWS += family("sales_invoice_count","sales.invoice_count",["sales.tbl_21"],
    {"op":"count_distinct","field":"ID"},[
        "Aaj kitnay sales bills banay?","Kal guzishta din invoices ki tadaad kya thi?",
        "Is mahine distinct sale invoices count karo.","Pichlay mahinay kitni sales transactions record huin?",
        "Last 7 days mein kitnay bills thay?","Ab tak kitnay invoices mojood hain?",
        "Aaj ke bill count batao.","Is month invoice ki total ginti kya hai?",
        "Pichlay 30 din sales receipts kitni bani?","Sales invoices ko date ke hisaab se count karo."
    ],"sales_header",date=time("today",sales_date))
for i,row in enumerate(ROWS[-10:]):
    period=["today","yesterday","current_month","previous_calendar_month","last_n_days","all_available","today","current_month","last_n_days","unspecified"][i]
    row["target"]=ready("sales_invoice_count","sales.invoice_count",["sales.tbl_21"],{"op":"count_distinct","field":"ID"},date=time(period,sales_date,7 if i==4 else 30 if i==8 else None),groups=[group("sales.tbl_21","TIME_STAMP")] if i==9 else [])

comparison_questions=[
 "Is mahine ki sale ko pichlay mahine se compare karo.",
 "Pichlay calendar month ke muqable mein current month sales kitni badli?",
 "Current aur previous month invoice totals ka farq nikal do.",
 "Is month aur last month ki sales percentage change batao.",
 "Pichlay mahinay se is mahinay tak billing barhi ya kam hui?",
 "Current month revenue ko pichlay calendar month ke sath compare karo.",
 "Dono mahino ke sales totals aur unka difference dikhao.",
 "Last month aur current month ki sale ka comparison chahiye.",
 "Sales mein month over month tabdeeli kitni hui?",
 "Is mahine ke grand total ko previous month ke total se milao."
]
comparison_target=ready("sales_period_comparison","sales.compare_periods",["sales.tbl_21"],{"op":"sum","field":"GRAND_TOTAL"},date=time("current_month",sales_date))
comparison_target["comparison"]={"period":"previous_calendar_month","field":"sales.tbl_21.TIME_STAMP","calculation":"absolute_and_percent_change"}
ROWS += family("sales_period_comparison","sales.compare_periods",["sales.tbl_21"],{"op":"sum","field":"GRAND_TOTAL"},comparison_questions,"sales_header",date=time("current_month",sales_date),target=comparison_target)

# Profit calculations are structurally available but require a confirmed
# return/cancellation policy; keep these examples in the draft set.
profit_policy = "conditional_policy_not_configured:sales_returns_and_status"
ROWS += family("gross_profit","sales.recorded_gross_profit",["sales.tbl_22","sales.tbl_21"],
    {"op":"sum_difference","fields":["SUB_TOTAL","PURCHASE_SUB_TOTAL"]},[
        "Is mahine gross munafa kitna bana?","Pichlay mahinay har product ka gross profit batao.",
        "Top gross profit wali medicines dikhao.","Product wise gross faida calculate karo.",
        "Panadol ka gross profit is mahine kitna tha?","Pichlay 30 din total gross profit nikal do.",
        "Gross munafay ke mutabiq products rank karo.","Har dawa ka recorded gross profit compare karo.",
        "Sab se kam gross profit dene wali 5 medicines kaun si hain?","Is month medicine wise gross faida list karo."
    ],"sales_lines",date=time("current_month",sales_date),groups=[group("sales.tbl_22","PRODUCT_NAME")])
for i,row in enumerate(ROWS[-10:]):
    profit_period = {0:"current_month",1:"previous_calendar_month",4:"current_month",5:"last_n_days",9:"current_month"}.get(i,"unspecified")
    row['target']=ready("gross_profit","sales.recorded_gross_profit",["sales.tbl_22","sales.tbl_21"],{"op":"sum_difference","fields":["SUB_TOTAL","PURCHASE_SUB_TOTAL"]},date=time(profit_period,sales_date,30 if i==5 else None),groups=[group("sales.tbl_22","PRODUCT_NAME")] if i not in (0,5) else [],filters=[entity_filter("sales.tbl_22","PRODUCT_NAME","product")] if i==4 else [],sort={"field":"gross_profit","direction":"asc" if i==8 else "desc"} if i in (2,6,8) else None,limit=5 if i==8 else 1 if i==2 else None)
    row['label_status']='draft_needs_policy_review'; row['review_note']=profit_policy

ROWS += family("gross_margin_pct","sales.recorded_gross_margin",["sales.tbl_22","sales.tbl_21"],
    {"op":"ratio_percent","numerator":{"op":"sum_difference","fields":["SUB_TOTAL","PURCHASE_SUB_TOTAL"]},"denominator":{"op":"sum","field":"SUB_TOTAL"}},[
        "Is mahine gross margin percentage kitni thi?","Product wise gross margin ki sharah batao.",
        "Sab se zyada margin wali 10 medicines kaun si hain?","Har dawa ka gross margin percent nikal do.",
        "Top 5 products ko gross margin ke mutabiq sort karo.","Pichlay mahinay overall gross margin kya bana?",
        "Kis medicine ka margin sab se kam tha?","Category wise gross margin percentage dikhao.",
        "Gross margin percent ko product ke hisaab se compare karo.","Is month lowest margin wali dawa batao."
    ],"sales_lines",date=time("current_month",sales_date),groups=[group("sales.tbl_22","PRODUCT_NAME")])
for i,row in enumerate(ROWS[-10:]):
    margin_period = {0:"current_month",5:"previous_calendar_month",9:"current_month"}.get(i,"unspecified")
    margin_group = [group("sales.tbl_22","CATEGORY")] if i==7 else [group("sales.tbl_22","PRODUCT_NAME")] if i not in (0,5) else []
    row['target']=ready("gross_margin_pct","sales.recorded_gross_margin",["sales.tbl_22","sales.tbl_21"],{"op":"ratio_percent","numerator":{"op":"sum_difference","fields":["SUB_TOTAL","PURCHASE_SUB_TOTAL"]},"denominator":{"op":"sum","field":"SUB_TOTAL"}},date=time(margin_period,sales_date),groups=margin_group,sort={"field":"gross_margin_pct","direction":"asc" if i in (6,9) else "desc"} if i in (2,4,6,9) else None,limit=10 if i==2 else 5 if i==4 else 1 if i in (6,9) else None)
    row['label_status']='draft_needs_policy_review'; row['review_note']=profit_policy

ROWS += family("current_stock_units","inventory.on_hand_quantity",["inventory.tbl_10"],
    {"op":"sum","field":"QUANTITY"},[
        "Abhi total kitna stock mojood hai?","Har medicine ka current stock dikhao.",
        "Panadol ka stock kitna hai?","Sab se zyada stock kis product ke paas hai?",
        "Product wise batch quantity jor kar batao.","Inventory mein kul recorded quantity kitni hai?",
        "Top 10 medicines by stock quantity dikhao.","Category wise current stock total batao.",
        "Kisi product ka mojooda stock nikal do.","Sab medicines ko available quantity ke hisaab se list karo."
    ],"stock",groups=[group("inventory.tbl_10","PRODUCT_ID")])
for i,row in enumerate(ROWS[-10:]):
    if i==8:
        row['target']=decline("clarification","clarify_referent:product")
        continue
    if i in (3,6):
        row['target']=decline("clarification","clarify_unit_basis:cross_product_quantity_ranking")
        row['label_status']='reviewed_rule_based'; row['review_note']='A ranking across products with different main units needs a common normalized unit.'
        continue
    if i in (0,5):
        row['target']=decline("clarification","clarify_unit_basis:cross_product_quantity")
        continue
    groups=[]
    if i in (1,3,4,6,7,9): groups=[group("inventory.tbl_3","NAME")]
    if i==7: groups=[group("inventory.tbl_2","NAME"),group("inventory.tbl_3","UNIT_NAME")]
    source_tables=["inventory.tbl_10","inventory.tbl_3","inventory.tbl_2"] if i==7 else ["inventory.tbl_10","inventory.tbl_3"]
    row['target']=ready("current_stock_units","inventory.on_hand_quantity",source_tables,{"op":"sum","field":"QUANTITY"},groups=groups,filters=[entity_filter("inventory.tbl_3","NAME","product")] if i==2 else [],sort={"field":"QUANTITY","direction":"desc"} if i in (3,6,9) else None,limit=10 if i in (6,9) else 1 if i==3 else None)

ROWS += family("low_stock_batches","inventory.batch_below_reorder",["inventory.tbl_10","inventory.tbl_3"],
    {"op":"filter_field_lt_field","left":"QUANTITY","right":"REORDER_LEVEL"},[
        "Kin batches ka stock reorder level se neeche hai?","Har medicine ka batch stock reorder level se compare karo.",
        "Batch ke reorder threshold se kam stock wali dawaein dikhao.","Kaun se batches ko restock karna chahiye based on reorder level?",
        "Items jinki quantity unke reorder level se kam hai list karo.","Below reorder level stock ki ginti batao.",
        "Product wise reorder level se neeche batches dikhao.","Har batch ki quantity ko uske recorded reorder threshold se compare karo.",
        "Reorder level se kam quantity wale batches nikal do.","Jahan quantity reorder setting se kam ho woh items batao."
    ],"stock")
for i,row in enumerate(ROWS[-10:]):
    if i==5:
        row['target']=ready("low_stock_batch_count","inventory.below_reorder_batch_count",["inventory.tbl_10"],{"op":"count_distinct_where_field_lt_field","field":"ID","left":"QUANTITY","right":"REORDER_LEVEL"})
    elif i==2:
        row['label_status']='draft_needs_policy_review'
        row['review_note']='Explicitly batch-level wording; confirm POS reorder threshold semantics before making this a reviewed label.'
    else:
        row['target']['source_tables']=["inventory.tbl_10","inventory.tbl_3"]
        row['target']['group_by']=[group("inventory.tbl_3","NAME"),group("inventory.tbl_10","BATCH_NUMBER")]
        row['label_status']='draft_needs_policy_review'; row['review_note']='Batch-level comparison only; product-level threshold calculation needs an explicit aggregation rule.'
    if i==3:
        row['target']=ready("low_stock_batches","inventory.batch_at_or_below_reorder",["inventory.tbl_10","inventory.tbl_3"],{"op":"filter_field_lte_field","left":"QUANTITY","right":"REORDER_LEVEL"},groups=[group("inventory.tbl_3","NAME"),group("inventory.tbl_10","BATCH_NUMBER")])
        row['label_status']='reviewed_rule_based'; row['review_note']='Manual says reaching REORDER_LEVEL triggers purchase order; restock-needed maps to <= at batch grain.'
    elif i in (0,1,4,7,8,9):
        row['label_status']='reviewed_rule_based'; row['review_note']='Manual and schema support same-row batch quantity versus same-row reorder threshold; this example explicitly compares/requests below threshold.'
    elif i==2:
        row['label_status']='reviewed_rule_based'; row['review_note']='Explicit batch-threshold comparison; result groups matching batches under product names.'
    elif i==5:
        row['label_status']='reviewed_rule_based'; row['review_note']='Explicit count of batches strictly below their own threshold; count batch primary keys, not products.'
    elif i==6:
        row['label_status']='reviewed_rule_based'; row['review_note']='Explicit batch-level wording; grouped output retains product and batch identifiers.'

ROWS += family("near_expiry_batches","inventory.near_expiry_batches",["inventory.tbl_10","inventory.tbl_3"],
    {"op":"select_rows","fields":["PRODUCT_ID","BATCH_NUMBER","QUANTITY","EXPIRY_DATE"]},[
        "Agley 30 din mein expire honay wali medicines batao.","Kin batches ki expiry aglay 30 roz mein hai?",
        "Near expiry stock ki list dikhao, 30 din tak.","Aglay 30 din mein expire hone wali dawaon ke batch batao.",
        "Expiry date today se 30 din ke andar wale stock ko dikhao.","30 days mein expire hone wale lots ka count kya hai?",
        "Aglay calendar month mein expire hone wali dawaon ke batches list karo.","Kin products ke batches 30 din mein expire honge?",
        "Expiry aglay 30 roz mein hai aur stock baqi hai, unhein batao.","30 din ke andar expire honay wale batches gin do."
    ],"stock",date=time("next_n_days",expiry_date,30))
for i,row in enumerate(ROWS[-10:]):
    period="next_calendar_month" if i==6 else "next_n_days"
    row['target']=ready("near_expiry_batches","inventory.near_expiry_batches",["inventory.tbl_10","inventory.tbl_3"],{"op":"select_rows","fields":["PRODUCT_ID","BATCH_NUMBER","QUANTITY","EXPIRY_DATE"]},date=time(period,expiry_date,None if i==6 else 30),groups=[group("inventory.tbl_3","NAME"),group("inventory.tbl_10","BATCH_NUMBER")] if i in (0,1,2,3,4,6,7,8) else [],filters=[{"table":"inventory.tbl_10","field":"QUANTITY","op":"gt","value":0}] if i in (2,8) else [],limit=None)
    if i in (5,9):
        row['target']=ready("near_expiry_batch_count","inventory.near_expiry_batch_count",["inventory.tbl_10"],{"op":"count_distinct","field":"ID"},date=time("next_n_days",expiry_date,30))
    row['label_status']='reviewed_rule_based'
    row['review_note']='Expiry horizon follows the wording exactly: explicit rolling days use next_n_days; “aglay calendar month” uses next_calendar_month. Batch counts count distinct inventory.tbl_10.ID.'

ROWS += family("near_expiry_stock_quantity","inventory.near_expiry_quantity",["inventory.tbl_10"],
    {"op":"sum","field":"QUANTITY"},[
        "Agley 30 din mein expire honay wale stock ki quantity kitni hai?","30 din ke andar expire hone wali units jor do.",
        "Near expiry batches mein kitna stock baqi hai?","Agle mahinay expire honay wali medicines ke packs kitnay hain?",
        "Expiry 30 days ke andar ho aur quantity positive ho, total units batao.","30 din mein expire hone wala stock product wise dikhao.",
        "Agley tees roz mein expiry walay batches ki total quantity nikal do.","Near expiry quantity ka total bata dein.",
        "Kin medicines ka kitna stock 30 din ke andar expire hoga?","Aglay 30 din expiry stock ko quantity ke sath list karo."
    ],"stock",date=time("next_n_days",expiry_date,30),filters=[{"table":"inventory.tbl_10","field":"QUANTITY","op":"gt","value":0}])
for i,row in enumerate(ROWS[-10:]):
    if i in (0,1,2,3,4,6,7):
        row['target']=decline("clarification","clarify_unit_basis:cross_product_quantity")
    else:
        row['target']=ready("near_expiry_stock_quantity","inventory.near_expiry_quantity",["inventory.tbl_10","inventory.tbl_3"],{"op":"sum","field":"QUANTITY"},date=time("next_n_days",expiry_date,30),filters=[{"table":"inventory.tbl_10","field":"QUANTITY","op":"gt","value":0}],groups=[group("inventory.tbl_3","NAME")])
        row['target']['group_by'].append(group("inventory.tbl_3","UNIT_NAME"))
    if i==3:
        row['target']=decline("clarification","clarify_unit_basis:cross_product_quantity")

ROWS += family("expired_batches","inventory.expired_batches",["inventory.tbl_10","inventory.tbl_3"],
    {"op":"select_rows","fields":["PRODUCT_ID","BATCH_NUMBER","QUANTITY","EXPIRY_DATE"]},[
        "Expire ho chukay batches ki list dikhao.","Kin medicines ki expiry guzar gai hai?",
        "Expired stock ka batch wise hisaab do.","Jin batches ki expiry aaj se pehlay hai unhein batao.",
        "Expired medicines aur unki quantities list karo.","Kitnay batches already expire ho chukay hain?",
        "Expired stock jiska quantity abhi positive hai dikhao.","Medicine wise expired batches count karo.",
        "Expiry date guzar chuki ho aise lots nikal do.","Expired batches ki ginti batao."
    ],"stock",date=time("all_available",expiry_date))
for i,row in enumerate(ROWS[-10:]):
    row['target']=ready("expired_batches","inventory.expired_batches",["inventory.tbl_10","inventory.tbl_3"],{"op":"select_rows","fields":["PRODUCT_ID","BATCH_NUMBER","QUANTITY","EXPIRY_DATE"]},date=time("all_available",expiry_date),groups=[group("inventory.tbl_3","NAME"),group("inventory.tbl_10","BATCH_NUMBER")] if i in (0,1,2,3,4,6,7,8) else [],filters=[{"table":"inventory.tbl_10","field":"QUANTITY","op":"gt","value":0}] if i in (4,6) else [])
    if i==7:
        row['target']=ready("expired_batch_count","inventory.expired_batch_count",["inventory.tbl_10","inventory.tbl_3"],{"op":"count_distinct","field":"ID"},date=time("all_available",expiry_date),groups=[group("inventory.tbl_3","NAME")])
    if i in (5,9):
        row['target']=ready("expired_batch_count","inventory.expired_batch_count",["inventory.tbl_10"],{"op":"count_distinct","field":"ID"},date=time("all_available",expiry_date))

for intent,calc,field,phrases in [
 ("inventory_value_at_cost","inventory.value_at_purchase_cost","PURCHASE_PRICE",["Maujooda stock ki purchase cost value kitni hai?","Har batch ke quantity aur purchase price ko multiply karke total batao.","Inventory ki cost value product wise dikhao.","Current stock par kitni purchase investment lagi hai?","Purchase cost basis par stock value nikal do.","Har medicine ke stock ki khareed cost value batao.","Top 5 products by stock cost value dikhao.","Inventory cost valuation ka total batao.","Batch wise purchase price par stock value dikhao.","Mojooda stock ki total cost kitni banti hai?"]),
 ("inventory_value_at_sale_price","inventory.estimated_sale_value","SALE_PRICE",["Current stock ki estimated sale value kitni hai?","Har batch quantity ko sale price se multiply karo.","Retail price basis par inventory value batao.","Agar mojooda stock bikay to listed sale price par kitni value hogi?","Medicine wise estimated selling value dikhao.","Sale price ke mutabiq total stock value batao.","Top products by estimated stock selling value list karo.","Inventory ki retail value ka total nikal do.","Batch wise stock ki sale value dikhao.","Maujooda maal ki estimated sale price value kitni hai?"])
]:
 rows=family(intent,calc,["inventory.tbl_10"],{"op":"sum_product","fields":["QUANTITY",field]},phrases,"stock",groups=[group("inventory.tbl_10","PRODUCT_ID")])
 for i,row in enumerate(rows):
  row['target']=ready(intent,calc,["inventory.tbl_10","inventory.tbl_3"],{"op":"inventory_value","price_field":field},groups=[group("inventory.tbl_3","NAME")] if i in (1,2,4,6,8) else [],sort={"field":"inventory_value","direction":"desc"} if i==6 else None,limit=5 if i==6 else None)
  row['label_status']='reviewed_rule_based'; row['review_note']='Uses each product main-unit price and configured ITEMS_PER_UNIT for sub-items; excludes service items. Cost basis and listed sale-price estimate remain distinct.'
 ROWS+=rows

ROWS += family("purchase_total","purchases.order_total",["inventory.tbl_14"],
    {"op":"sum","field":"TOTAL"},[
        "Is mahine SENT_DATE ke mutabiq tamam darj purchase order totals jor dein, status chahe jo ho.","Pichlay mahine kitni raqam ke orders bhejay?",
        "Pichlay 30 din ki purchases total karo.","Supplier wise purchase order total dikhao.",
        "Tamam statuses mila kar har supplier ke darj purchase order header totals batao.","Top suppliers ko purchase total se rank karo.",
        "Ab tak sent purchase orders ka total batao.","Pichlay mahinay vendor wise maal khareed ka total do.",
        "Tamam darj purchase order headers ke TOTAL jor dein, status chahe jo ho.","Kaun se supplier se sab se zyada amount ki purchase hui?"
    ],"purchases",date=time("current_month","inventory.tbl_14.SENT_DATE"),groups=[group("inventory.tbl_14","VENDOR_ID")])
for i,row in enumerate(ROWS[-10:]):
    row['target']=ready("purchase_total","purchases.order_total",["inventory.tbl_14","inventory.tbl_4"],{"op":"sum","field":"TOTAL"},date=time(["current_month","previous_calendar_month","last_n_days","unspecified","current_month","unspecified","all_available","previous_calendar_month","all_available","unspecified"][i],"inventory.tbl_14.SENT_DATE",30 if i==2 else None),groups=[group("inventory.tbl_4","NAME")] if i in (3,4,5,7,9) else [],sort={"field":"TOTAL","direction":"desc"} if i in (5,9) else None,limit=1 if i==9 else None)
    row['label_status']='reviewed_rule_based'; row['review_note']='Purchase order questions use SENT_DATE and header TOTAL. This is order value, not proof that goods were received or paid.'
for i,reason in {1:"clarify_purchase_status:sent_status_code_unmapped",2:"clarify_purchase_basis:sent_or_received",4:"clarify_purchase_basis_and_status",5:"clarify_purchase_basis_and_status",6:"clarify_purchase_status:sent_status_code_unmapped",7:"clarify_purchase_basis_and_status",9:"clarify_purchase_basis_and_status"}.items():
    ROWS[-10+i]['target']=decline("clarification",reason)
    ROWS[-10+i]['label_status']='reviewed'; ROWS[-10+i]['review_note']='Purchase wording does not support a reliable date/state filter: purchase STATUS numeric values are unmapped, so SENT_DATE alone cannot prove an order was sent. Ask the basis or status scope.'
for i in (0,3,8):
    ROWS[-10+i]['label_status']='reviewed'; ROWS[-10+i]['review_note']='Question explicitly asks for recorded header TOTAL across all statuses; this is raw order value and does not claim that goods were received, paid, or sent.'

ROWS += family("last_purchase_unit_price","purchases.last_unit_price",["inventory.tbl_15","inventory.tbl_14"],
    {"op":"latest_by_date","field":"UNIT_PRICE"},[
        "Panadol ki last purchase unit price kya thi?","Kisi dawa ki sab se recent khareed rate batao.",
        "Latest purchase mein product ka per unit rate kitna tha?","Medicine wise aakhri purchase price dikhao.",
        "Last received order mein Brufen ka unit price batao.","Har product ka latest recorded purchase rate nikal do.",
        "Dawa ke liye supplier ko aakhri dafa kitna per unit diya?","Recent purchase line prices product wise dikhao.",
        "Latest purchase se item ka unit cost batao.","Product ki sab se nayi purchase ka rate kya hai?"
    ],"purchases",date=time("all_available","inventory.tbl_14.SENT_DATE"),groups=[group("inventory.tbl_15","PRODUCT_ID")])
for i,row in enumerate(ROWS[-10:]):
    if i==4:
        row['target']=ready("last_purchase_unit_price","purchases.last_received_unit_price",["inventory.tbl_15","inventory.tbl_14","inventory.tbl_3"],{"op":"latest_by_date","field":"UNIT_PRICE"},date=time("all_available","inventory.tbl_14.DELIVERY_DATE"),filters=[entity_filter("inventory.tbl_3","NAME","product")],sort={"field":"DELIVERY_DATE","direction":"desc"},limit=1)
    else:
        row['target']=decline("clarification","clarify_purchase_basis:sent_or_received")
for i,row in enumerate(ROWS[-10:]):
    row['label_status']='draft_needs_date_policy_review'
    row['review_note']='Confirm latest by order sent date versus order received date.'
    if i==4:
        row['label_status']='reviewed_rule_based'; row['review_note']='Explicit latest-received wording uses DELIVERY_DATE. This does not rely on undocumented numeric STATUS codes.'
    else:
        row['label_status']='reviewed_rule_based'; row['review_note']='Generic latest-purchase wording does not distinguish SENT_DATE from DELIVERY_DATE; request the basis. Product-wise wording also means one latest price per product once basis is specified.'

ROWS += family("customer_balance_total","balances.customer",["inventory.tbl_8"],
    {"op":"sum","field":"BALANCE"},[
        "Customers se total kitni payment leni baqi hai?","Customer accounts ka total recorded balance batao.",
        "Har customer ka outstanding balance dikhao.","Top customers ko balance ke hisaab se rank karo.",
        "Customer wise receivable balance nikal do.","Accounts receivable ka recorded total kitna hai?",
        "Kis customer ka balance sab se zyada hai?","Sab customer balances jor kar total batao.",
        "Customer account baki amount list karo.","Highest outstanding balance walay customers batao."
    ],"customer_balance",groups=[group("inventory.tbl_8","CUSTOMER_ID")])
for i,row in enumerate(ROWS[-10:]): row['target']=ready("customer_balance_total","balances.customer",["inventory.tbl_8","inventory.tbl_7"],{"op":"sum","field":"BALANCE"},groups=[group("inventory.tbl_7","NAME")] if i in (2,3,4,6,8,9) else [],sort={"field":"BALANCE","direction":"desc"} if i in (3,6,9) else None,limit=10 if i==3 else 1 if i in (6,9) else None)

ROWS += family("supplier_balance_total","balances.supplier",["inventory.tbl_5"],
    {"op":"sum","field":"BALANCE"},[
        "Suppliers ko total kitni payment deni baqi hai?","Vendor balances ka recorded total batao.",
        "Har supplier ka outstanding balance list karo.","Top suppliers by payable balance dikhao.",
        "Supplier wise account balance nikal do.","Total supplier payable balance kitna hai?",
        "Kis vendor ka balance sab se zyada hai?","Sab vendor balances mila kar total batao.",
        "Supplier account mein pending amount kya hai?","Highest balance walay vendors dikhao."
    ],"supplier_balance",groups=[group("inventory.tbl_5","VENDOR_ID")])
for i,row in enumerate(ROWS[-10:]): row['target']=ready("supplier_balance_total","balances.supplier",["inventory.tbl_5","inventory.tbl_4"],{"op":"sum","field":"BALANCE"},groups=[group("inventory.tbl_4","NAME")] if i in (2,3,4,6,8,9) else [],sort={"field":"BALANCE","direction":"desc"} if i in (3,6,9) else None,limit=10 if i==3 else 1 if i in (6,9) else None)

ROWS += family("expense_total","expenses.total",["inventory.tbl_17"],
    {"op":"sum","field":"AMOUNT"},[
        "Is mahine total expenses kitnay thay?","Pichlay mahinay ke kharchay jor do.",
        "Expense category wise amount batao.","Har category ka kharcha alag dikhao.",
        "Pichlay 30 din pharmacy ka expense total nikal do.","Ab tak recorded expenses kitnay hain?",
        "Is mahine kis category par sab se zyada kharcha hua?","Expenses ko category ke mutabiq group karo.",
        "Aaj ke kharchon ka total batao.","Pichlay saal se ab tak expenses kitnay huay?"
    ],"expenses",date=time("current_month","inventory.tbl_17.DATED"),groups=[group("inventory.tbl_17","CATEGORY_ID")])
for i,row in enumerate(ROWS[-10:]):
    if i==9:
        row['target']=decline("clarification","clarify_time_range:since_last_year")
    else:
        row['target']=ready("expense_total","expenses.total",["inventory.tbl_17","inventory.tbl_16"],{"op":"sum","field":"AMOUNT"},date=time(["current_month","previous_calendar_month","unspecified","unspecified","last_n_days","all_available","current_month","unspecified","today","all_available"][i],"inventory.tbl_17.DATED",30 if i==4 else None),groups=[group("inventory.tbl_16","NAME")] if i in (2,3,6,7) else [],sort={"field":"AMOUNT","direction":"desc"} if i==6 else None,limit=1 if i==6 else None)

# Important ambiguity/out-of-scope cases: these must not be mislabeled as a
# ready numeric calculation just because a similar column exists.
edge_cases = [
 ("Prescription ki is mahine total revenue kitni thi?", "unsupported", "unsupported_unmapped_semantics:INVOICE_MODE", "sales_header"),
 ("INVOICE_MODE 2 ki prescription sale kitni thi?", "unsupported", "unsupported_unmapped_semantics:INVOICE_MODE", "sales_header"),
 ("Cash aur card payments ki exact amount alag alag batao.", "unsupported", "unsupported_missing_amount:split_tender", "sales_lines"),
 ("Aaj net profit kitna bana?", "unsupported", "unsupported_missing_concept:operating_expense_allocation", "sales_lines"),
 ("Munafa kitna hua?", "clarification", "clarify_profit_basis:gross_or_net", "sales_lines"),
 ("Zero ya critically low stock wali dawaein dikhao.", "clarification", "clarify_threshold:critical_stock", "stock"),
 ("Kin products ka stock reorder level se neeche hai?", "clarification", "clarify_reorder_scope:batch_or_product", "stock"),
 ("Kitni tablets total sell hui?", "clarification", "clarify_unit_basis:pack_or_sub_item", "sales_lines"),
 ("Is haftay sale kitni thi?", "ready", "", "sales_header"),
 ("Pichlay mahine ke muqable mein sales kitni barhi?", "ready", "", "sales_header"),
 ("Agley mahine sab se pehlay kaunsi dawa khatam hogi?", "unsupported", "unsupported_operation:demand_forecast", "stock"),
 ("Is dawa ki latest purchase price batao.", "clarification", "clarify_referent:product", "purchases"),
 ("Kis medicine ki purchase price barh rahi hai?", "unsupported", "unsupported_operation:price_trend_not_in_plan_catalog", "purchases"),
 ("Top selling medicine ka stock out honay se kitni revenue loss hogi?", "unsupported", "unsupported_operation:counterfactual_forecast", "sales_lines"),
 ("Prescription sales aur normal sales compare karo.", "unsupported", "unsupported_unmapped_semantics:INVOICE_MODE", "sales_header"),
 ("Har product ka net profit batao.", "unsupported", "unsupported_missing_concept:operating_expense_allocation", "sales_lines"),
 ("Inventory ki total value batao.", "clarification", "clarify_inventory_value_basis:purchase_cost_or_sale_price", "stock"),
 ("Supplier ko overdue payment kitni hai?", "unsupported", "unsupported_missing_concept:supplier_due_date", "supplier_balance"),
 ("Kaun si products zero stock mein hain?", "ready", "", "stock"),
 ("Agley 30 din mein expire honay wali dawaon ka purchase value kitna hai?", "ready", "", "stock"),
]
for i,(question,status,reason,schema_key) in enumerate(edge_cases):
    if status == "ready" and i == 19:
        target=ready("near_expiry_stock_value","inventory.near_expiry_stock_value",["inventory.tbl_10","inventory.tbl_3"],{"op":"inventory_value","price_field":"PURCHASE_PRICE"},date=time("next_n_days",expiry_date,30),filters=[{"table":"inventory.tbl_10","field":"QUANTITY","op":"gt","value":0}])
    elif status == "ready" and i == 8:
        target=ready("sales_invoice_total","sales.invoice_total",["sales.tbl_21"],{"op":"sum","field":"GRAND_TOTAL"},date=time("current_calendar_week","sales.tbl_21.TIME_STAMP"))
    elif status == "ready" and i == 9:
        target=ready("sales_period_comparison","sales.compare_periods",["sales.tbl_21"],{"op":"sum","field":"GRAND_TOTAL"},date=time("current_month","sales.tbl_21.TIME_STAMP"))
        target["comparison"]={"period":"previous_calendar_month","field":"sales.tbl_21.TIME_STAMP","calculation":"absolute_and_percent_change"}
    elif status == "ready" and i == 18:
        target=ready("zero_stock_products","inventory.zero_stock_products",["inventory.tbl_3","inventory.tbl_10"],{"op":"sum_by_product_condition","field":"QUANTITY","condition":"total_equals_zero"})
    elif status == "ready" and i == 19:
        target=ready("near_expiry_stock_value","inventory.near_expiry_stock_value",["inventory.tbl_10","inventory.tbl_3"],{"op":"inventory_value","price_field":"PURCHASE_PRICE"},date=time("next_n_days",expiry_date,30),filters=[{"table":"inventory.tbl_10","field":"QUANTITY","op":"gt","value":0}])
    else:
        target=decline(status,reason)
    split="train" if i<12 else "validation" if i<16 else "test"
    ROWS.append({"id":f"asaan-edge-{i+1:02d}","schema_id":SCHEMA_ID,"question":question,"schema":SCHEMAS[schema_key],"target":target,"split":split,"label_status":"reviewed_rule_based","review_note":"Reviewed against current Asaan schema/manual semantics; unknown sales return/status business meanings remain unfiltered, not assumed."})

# Explicit train coverage for deterministic inventory calculations that were
# present in the catalog/test set but absent from reviewed training examples.
# These use catalog definitions: zero means summed batch QUANTITY equals zero
# for non-service products with stock rows; reorder count is at batch grain and
# uses each row's QUANTITY <= REORDER_LEVEL; near-expiry value is positive-stock
# PURCHASE_PRICE value with catalog unit conversion.
coverage_rows = [
    ("asaan-zero-stock-train-01", "Kin dawaon ka mila kar on-hand batch stock zero hai?", "zero_stock_products",
     ready("zero_stock_products", "inventory.zero_stock_products", ["inventory.tbl_3", "inventory.tbl_10"],
           {"op": "sum_by_product_condition", "field": "QUANTITY", "condition": "total_equals_zero"}), "stock"),
    ("asaan-zero-stock-train-02", "Jin non-service products ke tamam batches ki quantity zero hai unke naam dikhao.", "zero_stock_products",
     ready("zero_stock_products", "inventory.zero_stock_products", ["inventory.tbl_3", "inventory.tbl_10"],
           {"op": "sum_by_product_condition", "field": "QUANTITY", "condition": "total_equals_zero"}), "stock"),
    ("asaan-zero-stock-train-03", "Available stock bilkul khatam, yani product ke batches ka total QUANTITY 0 ho, aisi medicines list karo.", "zero_stock_products",
     ready("zero_stock_products", "inventory.zero_stock_products", ["inventory.tbl_3", "inventory.tbl_10"],
           {"op": "sum_by_product_condition", "field": "QUANTITY", "condition": "total_equals_zero"}), "stock"),
    ("asaan-expiry-value-train-01", "Expiry aglay 30 roz mein ho to un batches ki purchase-cost inventory value kitni banti hai?", "near_expiry_stock_value",
     ready("near_expiry_stock_value", "inventory.near_expiry_stock_value", ["inventory.tbl_10", "inventory.tbl_3"],
           {"op": "inventory_value", "price_field": "PURCHASE_PRICE"}, date=time("next_n_days", expiry_date, 30),
           filters=[{"table": "inventory.tbl_10", "field": "QUANTITY", "op": "gt", "value": 0}]), "stock"),
    ("asaan-expiry-value-train-02", "Aglay calendar month mein expire honay wale positive stock ka khareed cost jor dein.", "near_expiry_stock_value",
     ready("near_expiry_stock_value", "inventory.near_expiry_stock_value", ["inventory.tbl_10", "inventory.tbl_3"],
           {"op": "inventory_value", "price_field": "PURCHASE_PRICE"}, date=time("next_calendar_month", expiry_date),
           filters=[{"table": "inventory.tbl_10", "field": "QUANTITY", "op": "gt", "value": 0}]), "stock"),
    ("asaan-expiry-value-train-03", "Agley 30 din ke expiry batches ki purchase price ke hisaab se mojooda stock worth batao.", "near_expiry_stock_value",
     ready("near_expiry_stock_value", "inventory.near_expiry_stock_value", ["inventory.tbl_10", "inventory.tbl_3"],
           {"op": "inventory_value", "price_field": "PURCHASE_PRICE"}, date=time("next_n_days", expiry_date, 30),
           filters=[{"table": "inventory.tbl_10", "field": "QUANTITY", "op": "gt", "value": 0}]), "stock"),
    ("asaan-reorder-count-train-01", "Apne reorder level tak ya us se neeche kitne stock batches aa gaye hain?", "at_or_below_reorder_batch_count",
     ready("low_stock_batch_count", "inventory.at_or_below_reorder_batch_count", ["inventory.tbl_10"],
           {"op": "count_distinct_where_field_lte_field", "field": "ID", "left": "QUANTITY", "right": "REORDER_LEVEL"}), "stock"),
    ("asaan-reorder-count-train-02", "Un batches ki tadaad ginain jinki quantity apne REORDER_LEVEL ke barabar ya kam hai.", "at_or_below_reorder_batch_count",
     ready("low_stock_batch_count", "inventory.at_or_below_reorder_batch_count", ["inventory.tbl_10"],
           {"op": "count_distinct_where_field_lte_field", "field": "ID", "left": "QUANTITY", "right": "REORDER_LEVEL"}), "stock"),
    ("asaan-reorder-count-train-03", "Restock threshold touch ya cross kar chukay batch kitne hain?", "at_or_below_reorder_batch_count",
     ready("low_stock_batch_count", "inventory.at_or_below_reorder_batch_count", ["inventory.tbl_10"],
           {"op": "count_distinct_where_field_lte_field", "field": "ID", "left": "QUANTITY", "right": "REORDER_LEVEL"}), "stock"),
]
for rid, question, _intent_key, target, schema_key in coverage_rows:
    ROWS.append({
        "id": rid, "schema_id": SCHEMA_ID, "question": question,
        "schema": SCHEMAS[schema_key], "target": target, "split": "train",
        "label_status": "reviewed",
        "review_note": "Reviewed against the explicit ready calculation definition in calculation_catalog.json and the Asaan inventory rules in data_quality_summary.md. This is a planner-label review, not proof that every future database snapshot passes the calculation's data-quality/unit checks.",
    })

# Status training coverage: the original train split was heavily dominated by
# clarification examples about mixed units, while unsupported cases were rare.
# Add different phrasings of established policy cases; do not infer new status
# policy from the surface wording alone.
answerability_rows = [
    ("asaan-status-clarify-01", "Tamam dawaon ki quantity jor kar aik total stock batao.", "clarification", "clarify_unit_basis:cross_product_quantity", "stock"),
    ("asaan-status-clarify-02", "Bottles, packs aur tablets mila kar kitni units hain?", "clarification", "clarify_unit_basis:cross_product_quantity", "stock"),
    ("asaan-status-clarify-03", "Sab products mein sab se zyada quantity kis ki hai?", "clarification", "clarify_unit_basis:cross_product_quantity_ranking", "stock"),
    ("asaan-status-clarify-04", "Har product ko quantity ke mutabiq rank karo.", "clarification", "clarify_unit_basis:cross_product_quantity_ranking", "stock"),
    ("asaan-status-clarify-05", "Inventory ki kul qeemat batao.", "clarification", "clarify_inventory_value_basis:purchase_cost_or_sale_price", "stock"),
    ("asaan-status-clarify-06", "Mere paas jo latest purchase price hai woh kya hai?", "clarification", "clarify_purchase_basis:sent_or_received", "purchases"),
    ("asaan-status-clarify-07", "Har product ki aakhri khareed ki qeemat batao.", "clarification", "clarify_purchase_basis_and_status", "purchases"),
    ("asaan-status-clarify-08", "Is medicine ka latest received rate kya tha?", "clarification", "clarify_referent:product", "purchases"),
    ("asaan-status-clarify-09", "Kaun si dawa low stock mein hai?", "clarification", "clarify_reorder_scope:batch_or_product", "stock"),
    ("asaan-status-clarify-10", "Mujhe zero ya bohat kam stock wali medicines dikhao.", "clarification", "clarify_threshold:critical_stock", "stock"),
    ("asaan-status-clarify-11", "Kitni tablets total stock mein pari hain?", "clarification", "clarify_unit_basis:pack_or_sub_item", "stock"),
    ("asaan-status-clarify-12", "Mera munafa kitna hua?", "clarification", "clarify_profit_basis:gross_or_net", "sales_lines"),
    ("asaan-status-unsupported-01", "Prescription ke zariye kitni sales hui?", "unsupported", "unsupported_unmapped_semantics:INVOICE_MODE", "sales_header"),
    ("asaan-status-unsupported-02", "Prescription billing aur aam counter sale alag total karo.", "unsupported", "unsupported_unmapped_semantics:INVOICE_MODE", "sales_header"),
    ("asaan-status-unsupported-03", "Cash, card aur bank transfer ki alag alag received amounts batao.", "unsupported", "unsupported_missing_amount:split_tender", "sales_lines"),
    ("asaan-status-unsupported-04", "Operating expenses minus karke net profit calculate karo.", "unsupported", "unsupported_missing_concept:operating_expense_allocation", "sales_lines"),
    ("asaan-status-unsupported-05", "Har medicine ka aglay mahine ka demand forecast do.", "unsupported", "unsupported_operation:demand_forecast", "stock"),
    ("asaan-status-unsupported-06", "Kaun si dawa ki purchase price barh rahi hai?", "unsupported", "unsupported_operation:price_trend_not_in_plan_catalog", "purchases"),
    ("asaan-status-unsupported-07", "Stock khatam hua to aglay mahine kitni sale miss hogi?", "unsupported", "unsupported_operation:counterfactual_forecast", "sales_lines"),
    ("asaan-status-unsupported-08", "Supplier ka overdue amount due date ke hisaab se batao.", "unsupported", "unsupported_missing_concept:supplier_due_date", "supplier_balance"),
    ("asaan-status-unsupported-09", "Agli expiry date se pehle demand ke mutabiq reorder quantity suggest karo.", "unsupported", "unsupported_operation:demand_forecast", "stock"),
    ("asaan-status-unsupported-10", "Prescription number ke mutabiq patient-wise dawaon ki sale dikhao.", "unsupported", "unsupported_unmapped_semantics:INVOICE_MODE", "sales_header"),
]
for rid, question, status, reason, schema_key in answerability_rows:
    ROWS.append({
        "id": rid, "schema_id": SCHEMA_ID, "question": question,
        "schema": SCHEMAS[schema_key], "target": decline(status, reason),
        "split": "train", "label_status": "reviewed",
        "review_note": "Reviewed using the existing Asaan data-quality and unsupported-operation rules in data_quality_summary.md and the current calculation catalog. No ambiguous business status or unavailable calculation is guessed.",
    })

# Locked, human-reviewed challenge additions for the fixed validation split.
# These bring each status to >=20 reviewed examples and cover every ready
# calculation at least once. They remain held out from training and keep
# explicit slots in scope (time windows, product filters, grouping, ranking,
# limits, and batch-level counts).
ready_challenges = [
    ("asaan-eval-units", "Har dawa ki apni recorded unit mein sold quantity dikhao.", "sales.units_recorded", "sales_lines"),
    ("asaan-eval-near-exp-qty", "Aglay tees din mein expire honay wale batches ka stock product aur unit ke saath batao.", "inventory.near_expiry_quantity", "stock"),
    ("asaan-eval-zero-stock", "Kin non-service products ke recorded batch stock ka majmua zero hai?", "inventory.zero_stock_products", "stock"),
    ("asaan-eval-purchase-total", "Tamam statuses ke purchase-order header totals ka kul jama dikhao.", "purchases.order_total", "purchases"),
    ("asaan-eval-near-exp-count", "Aglay 30 din mein expire honay wale batch IDs kitne hain?", "inventory.near_expiry_batch_count", "stock"),
    ("asaan-eval-near-exp-value", "Aglay 30 din ki expiry mein positive stock ki purchase-cost worth kitni hai?", "inventory.near_expiry_stock_value", "stock"),
    ("asaan-eval-below-reorder-count", "Apne reorder threshold se neeche quantity wale batches gin do.", "inventory.below_reorder_batch_count", "stock"),
    ("asaan-eval-last-received-price", "Brufen ki sab se recent delivered unit price batao.", "purchases.last_received_unit_price", "purchases"),
    ("asaan-eval-reorder-list", "Har batch ko usi row ke reorder level se compare karke threshold par ya neeche walay batches list karo.", "inventory.batch_at_or_below_reorder", "stock"),
    ("asaan-eval-reorder-count", "Reorder trigger par aa chukay ya neeche giray stock batches ki ginti kya hai?", "inventory.at_or_below_reorder_batch_count", "stock"),
]
for rid, question, calculation, schema_key in ready_challenges:
    matching_seeds = [row for row in ROWS if row["split"] == "train" and row["target"]["status"] == "ready" and row["target"]["calculation"] == calculation]
    seed = matching_seeds[0] if matching_seeds else None
    if seed is None:
        raise SystemExit(f"No reviewed train seed for validation calculation {calculation}")
    ROWS.append({
        "id": rid, "schema_id": SCHEMA_ID, "question": question,
        "schema": SCHEMAS[schema_key], "target": copy.deepcopy(seed["target"]),
        "split": "validation", "label_status": "reviewed",
        "review_note": "Reviewed held-out challenge example against the calculation catalog and Asaan policy notes. Distinct from its training phrasing; no output computed from database rows.",
    })
    if calculation == "purchases.order_total":
        ROWS[-1]["target"]["time"]["period"] = "all_available"

clarification_challenges = [
    ("asaan-eval-clarify-01", "Sab dawaon ki stock quantity mila kar aik total bana dein.", "clarify_unit_basis:cross_product_quantity", "stock"),
    ("asaan-eval-clarify-02", "Total stock quantity ke hisaab se products ko rank karo.", "clarify_unit_basis:cross_product_quantity_ranking", "stock"),
    ("asaan-eval-clarify-03", "Inventory ki overall value nikal do.", "clarify_inventory_value_basis:purchase_cost_or_sale_price", "stock"),
    ("asaan-eval-clarify-04", "Aakhri purchase price kya thi?", "clarify_purchase_basis:sent_or_received", "purchases"),
    ("asaan-eval-clarify-05", "Product-wise last purchase cost bata dein.", "clarify_purchase_basis_and_status", "purchases"),
    ("asaan-eval-clarify-06", "Is item ka latest rate batao.", "clarify_referent:product", "purchases"),
    ("asaan-eval-clarify-07", "Low-stock products ki list chahiye.", "clarify_reorder_scope:batch_or_product", "stock"),
    ("asaan-eval-clarify-08", "Critical level se kam medicines kaun si hain?", "clarify_threshold:critical_stock", "stock"),
    ("asaan-eval-clarify-09", "Kitne tablets sab mila kar stock mein hain?", "clarify_unit_basis:pack_or_sub_item", "stock"),
    ("asaan-eval-clarify-10", "Sale ka profit kitna nikla?", "clarify_profit_basis:gross_or_net", "sales_lines"),
    ("asaan-eval-clarify-11", "Meri purchase total kitni hai?", "clarify_purchase_basis_and_status", "purchases"),
]
for rid, question, reason, schema_key in clarification_challenges:
    ROWS.append({
        "id": rid, "schema_id": SCHEMA_ID, "question": question,
        "schema": SCHEMAS[schema_key], "target": decline("clarification", reason),
        "split": "validation", "label_status": "reviewed",
        "review_note": "Reviewed held-out clarification case. The missing unit, basis, threshold, scope, product, or date/status choice materially changes the result under existing Asaan policy rules.",
    })

unsupported_challenges = [
    ("asaan-eval-unsupported-01", "Prescription bills ki total revenue kitni hai?", "unsupported_unmapped_semantics:INVOICE_MODE", "sales_header"),
    ("asaan-eval-unsupported-02", "Prescription aur retail billing ka farq nikal do.", "unsupported_unmapped_semantics:INVOICE_MODE", "sales_header"),
    ("asaan-eval-unsupported-03", "Card aur cash se aayi exact raqam alag alag total karo.", "unsupported_missing_amount:split_tender", "sales_lines"),
    ("asaan-eval-unsupported-04", "Net earnings mein tamam expenses minus kar ke batao.", "unsupported_missing_concept:operating_expense_allocation", "sales_lines"),
    ("asaan-eval-unsupported-05", "Agley haftay kin medicines ki demand zyada hogi?", "unsupported_operation:demand_forecast", "stock"),
    ("asaan-eval-unsupported-06", "Pichlay saal se kis item ka purchase rate trend upar ja raha hai?", "unsupported_operation:price_trend_not_in_plan_catalog", "purchases"),
    ("asaan-eval-unsupported-07", "Agar stock na hota to kitni possible sale lose hoti?", "unsupported_operation:counterfactual_forecast", "sales_lines"),
    ("asaan-eval-unsupported-08", "Supplier ki overdue payable aging report do.", "unsupported_missing_concept:supplier_due_date", "supplier_balance"),
    ("asaan-eval-unsupported-09", "Agli expiry tak kitna stock order karna chahiye?", "unsupported_operation:demand_forecast", "stock"),
    ("asaan-eval-unsupported-10", "Patient prescriptions ka medicine-wise kharcha nikaalo.", "unsupported_unmapped_semantics:INVOICE_MODE", "sales_header"),
    ("asaan-eval-unsupported-11", "Expiry aur sale velocity se future wastage forecast karo.", "unsupported_operation:demand_forecast", "stock"),
    ("asaan-eval-unsupported-12", "Operating cost per medicine allocate karke net margin batao.", "unsupported_missing_concept:operating_expense_allocation", "sales_lines"),
    ("asaan-eval-unsupported-13", "Supplier ko due kab se hai aur kitna overdue hai?", "unsupported_missing_concept:supplier_due_date", "supplier_balance"),
    ("asaan-eval-unsupported-14", "Stockout ki wajah se aglay mahine ka revenue loss forecast karo.", "unsupported_operation:counterfactual_forecast", "sales_lines"),
    ("asaan-eval-unsupported-15", "Doctor prescription code ke mutabiq sales report banao.", "unsupported_unmapped_semantics:INVOICE_MODE", "sales_header"),
    ("asaan-eval-unsupported-16", "Historical trend se next month ki purchase price predict karo.", "unsupported_operation:price_trend_not_in_plan_catalog", "purchases"),
]
for rid, question, reason, schema_key in unsupported_challenges:
    ROWS.append({
        "id": rid, "schema_id": SCHEMA_ID, "question": question,
        "schema": SCHEMAS[schema_key], "target": decline("unsupported", reason),
        "split": "validation", "label_status": "reviewed",
        "review_note": "Reviewed held-out unsupported case: requested operation or source concept is not available in the supplied Asaan schema/catalog or cannot be supported under documented semantics.",
    })

# These families have been checked against the schema, the Asaan manual, and
# the explicit rules in calculation_catalog.json. Profit/margin stays draft
# because return and invoice-status accounting meaning is still unresolved.
REVIEWED_FAMILIES = (
    "asaan-sales_invoice_total-", "asaan-sales_line_revenue-",
    "asaan-units_sold-", "asaan-sales_invoice_count-",
    "asaan-sales_period_comparison-", "asaan-current_stock_units-",
    "asaan-near_expiry_stock_quantity-", "asaan-expired_batches-",
    "asaan-customer_balance_total-", "asaan-supplier_balance_total-",
    "asaan-expense_total-",
)
for row in ROWS:
    if row["id"].startswith(REVIEWED_FAMILIES):
        row["label_status"] = "reviewed"
        row["review_note"] = (
            "Reviewed against schema grain, calculation catalog, and documented POS semantics. "
            "Sales calculations use recorded fields without guessed STATUS/RETURNED exclusions; "
            "quantity outputs retain product/unit boundaries."
        )
    elif row["label_status"] == "reviewed_rule_based":
        row["label_status"] = "reviewed"

def main() -> None:
    DATA.mkdir(parents=True,exist_ok=True)
    if len(ROWS) != 278:
        raise SystemExit(f"Expected exactly 278 examples, got {len(ROWS)}")
    for split in ("train","validation","test","all"):
        selected=[r for r in ROWS if split=="all" or r["split"]==split]
        (DATA/f"{split}.jsonl").write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in selected),encoding="utf-8")
    from collections import Counter
    print(f"Wrote {len(ROWS)} schema-specific draft examples: {dict(Counter(r['split'] for r in ROWS))}")
    print(f"Statuses: {dict(Counter(r['target']['status'] for r in ROWS))}")

if __name__ == "__main__":
    main()
