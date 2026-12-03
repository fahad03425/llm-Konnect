"""Independent authored policy audit; never included in training generation."""
import copy
import hashlib
import json
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent))
from build_cpu_training import blank, groups_for
from compact_planner import expand_compact
from cpu_planner import grouped_schema
ROOT=Path(__file__).parent

def main():
    path=ROOT/"data/cpu_audit_test.jsonl"
    if path.exists(): raise SystemExit("Audit already frozen; refusing to replace it")
    rows=[]; scope=grouped_schema()
    positive={"table":"inventory.tbl_10","field":"QUANTITY","op":"gt","value":0}
    def add(q,c):
        rows.append({"id":f"independent-audit-{len(rows)+1:03d}","schema_id":"asaan_pos_group_v1","question":q,"schema":scope,"target":expand_compact(c),"label_status":"reviewed","split":"test","review_note":"Independent authored wording reviewed against catalog policy. Not derived from model predictions or included in training."})
    def ready(q,calc,period="unspecified",days=None,grain="none",filters=None,sort=None,limit=None,comparison=None):
        c=blank(calculation=calc);c.update(period=period,days=days,group_by=groups_for(calc,grain),filters=filters or [],sort=sort,limit=limit,comparison_period=comparison);add(q,c)
    def entity(table,field): return {"table":table,"field":field,"op":"eq","value":{"from_question":"product"}}
    ready("Iss month ke sale bills mein darj grand-total raqam jama kar do.","sales.invoice_total","current_month")
    ready("Guzishta din banay huay sale bill IDs ki tadaad nikaal dein.","sales.invoice_count","yesterday")
    ready("Is month line subtotal ko categories ke alag columns mein report karo.","sales.line_subtotal","current_month",grain="category")
    c=blank(calculation="sales.units_recorded");c.update(period="current_month",group_by=[{"table":"sales.tbl_22","field":"UNIT_NAME"}],filters=[entity("sales.tbl_22","PRODUCT_NAME")]);add("Ciproxin ke is month bikay main-unit packs ka recorded hisaab chahiye.",c)
    ready("Current month billing aur last calendar month billing ka absolute aur percent difference do.","sales.compare_periods","current_month",comparison="previous_calendar_month")
    ready("Dawa ke naam ke saath har product ka available stock alag dikha dein.","inventory.on_hand_quantity",grain="product")
    ready("Kaun kaun se non-service products ka tamam batches mila kar stock 0 reh gaya hai?","inventory.zero_stock_products")
    ready("Batch apne reorder mark se strictly neeche ho to uski listing chahiye.","inventory.batch_below_reorder",grain="batch")
    ready("Batch quantity apni reorder limit ko touch karay ya kam ho to woh batches dikha dein.","inventory.batch_at_or_below_reorder",grain="batch")
    ready("Strictly less than own REORDER_LEVEL walay batch IDs ki ginti kar do.","inventory.below_reorder_batch_count")
    ready("Batch quantity reorder setting ke equal ya lower ho to kitne batch records hain?","inventory.at_or_below_reorder_batch_count")
    ready("Aglay 15 din ki expiry date rakhne walay batches ke naam aur numbers do.","inventory.near_expiry_batches","next_n_days",15,grain="batch")
    ready("Next 40 days ki expiry walay lot records ka count nikaal dein.","inventory.near_expiry_batch_count","next_n_days",40)
    ready("Agley 30 din mein expiry wale available stock ko product aur main unit wise quantity mein report karo.","inventory.near_expiry_quantity","next_n_days",30,grain="product",filters=[positive])
    ready("Next 60 days mein expire hone wale available stock ka purchase-cost worth nikaal dein.","inventory.near_expiry_stock_value","next_n_days",60,filters=[positive])
    ready("Expiry guzar chuki ho to batch names aur batch numbers ki listing do.","inventory.expired_batches","all_available",grain="batch")
    ready("Expiry already guzar chuki batch IDs ki total tadaad chahiye.","inventory.expired_batch_count","all_available")
    ready("Stock purchase-cost value ke lowest 8 products bata dein.","inventory.value_at_purchase_cost",grain="product",sort={"field":"inventory_value","direction":"asc"},limit=8)
    ready("Top 4 products by current stock ki estimated selling price value chahiye.","inventory.estimated_sale_value",grain="product",sort={"field":"inventory_value","direction":"desc"},limit=4)
    ready("Is month SENT_DATE par tamam statuses samait purchase-order header TOTAL jama karo.","purchases.order_total","current_month")
    ready("Cetirizine ki last actually received delivery ka unit purchase rate bata dein.","purchases.last_received_unit_price","all_available",filters=[entity("inventory.tbl_3","NAME")],sort={"field":"DELIVERY_DATE","direction":"desc"},limit=1)
    ready("Tamam customer account balances ko jama kar ke ek raqam do.","balances.customer")
    ready("Vendor accounts ke stored balances ka combined sum chahiye.","balances.supplier")
    ready("Is month expense amount har expense category mein alag do.","expenses.total","current_month",grain="category")
    c=blank(calculation="sales.invoice_count");c["group_by"]=[{"table":"sales.tbl_21","field":"TIME_STAMP"}];add("Sales invoice IDs ka count date wise report kar dein.",c)
    ready("Diclofenac ka abhi on-hand stock kitna pada hai?","inventory.on_hand_quantity",filters=[entity("inventory.tbl_3","NAME")])
    ready("Already expired batch list chahiye, lekin sirf stock positive rehne walay records.","inventory.expired_batches","all_available",grain="batch",filters=[positive])
    ready("Pichlay 14 din ki line-sales rupee amount ke top 4 medicines sort karo.","sales.line_subtotal","last_n_days",14,grain="product",sort={"field":"SUB_TOTAL","direction":"desc"},limit=4)
    ready("Iss month kis expense category mein sab se bara expense amount tha?","expenses.total","current_month",grain="category",sort={"field":"AMOUNT","direction":"desc"},limit=1)
    ready("Iss mahine aur guzishta calendar month ke invoice grand totals compare kar ke percentage farq do.","sales.compare_periods","current_month",comparison="previous_calendar_month")
    clarify=[
      ("Munafay ki total raqam bata dein.","clarify_profit_basis:gross_or_net"),
      ("Har dawa se kitna profit mil raha hai?","clarify_profit_basis:gross_or_net"),
      ("Stock ki overall money value chahiye.","clarify_inventory_value_basis:purchase_cost_or_sale_price"),
      ("Inventory ki worth ki ek final raqam do.","clarify_inventory_value_basis:purchase_cost_or_sale_price"),
      ("Saari dawaon ke packs, bottles aur strips mila kar ek total quantity batao.","clarify_unit_basis:cross_product_quantity"),
      ("Kul sold units sab medicines ka ek jama total chahiye.","clarify_unit_basis:cross_product_quantity"),
      ("Near expiry maal ki saari quantity mila kar aik number do.","clarify_unit_basis:cross_product_quantity"),
      ("Available stock ki raw quantity par top medicines ki ranking bana do.","clarify_unit_basis:cross_product_quantity_ranking"),
      ("Sab se zyada recorded sold units kis dawa ki hain?","clarify_unit_basis:cross_product_quantity_ranking"),
      ("Critical stock wali products ki list bana do.","clarify_threshold:critical_stock"),
      ("Zero stock ya bohat kam inventory walay products do.","clarify_threshold:critical_stock"),
      ("Product wise low stock reorder report chahiye.","clarify_reorder_scope:batch_or_product"),
      ("Kaun si medicines reorder mark se kam stock mein hain?","clarify_reorder_scope:batch_or_product"),
      ("Poora stock kitni tablets ka hai?","clarify_unit_basis:pack_or_sub_item"),
      ("Recorded packs ko tablets samajh kar total quantity do.","clarify_unit_basis:pack_or_sub_item"),
      ("Is month ki total purchase spending kitni hai?","clarify_purchase_basis:sent_or_received"),
      ("Aakhri khareed ka price chahiye.","clarify_purchase_basis:sent_or_received"),
      ("Har medicine ki most recent purchase cost batao.","clarify_purchase_basis_and_status"),
      ("Sent status wale purchase orders ki raqam jor do.","clarify_purchase_status:sent_status_code_unmapped"),
      ("Is product ka available stock batao.","clarify_referent:product"),
      ("Us medicine ka last received unit rate do.","clarify_referent:product"),
      ("Since last year pharmacy ke expenses ka total do.","clarify_time_range:since_last_year"),
      ("Pichlay saal se expenses ka poora jama chahiye.","clarify_time_range:since_last_year"),
      ("Sab medicines ki quantity ki ek descending ranking do.","clarify_unit_basis:cross_product_quantity_ranking"),
      ("Aaj ki recorded sold quantity overall kitni hai?","clarify_unit_basis:cross_product_quantity"),
      ("Product-wise recent purchase line qeemat chahiye.","clarify_purchase_basis_and_status"),
      ("Har vendor se khareed ke totals do.","clarify_purchase_basis_and_status"),
      ("Stock ki critical threshold wali kami dikhao.","clarify_threshold:critical_stock"),
      ("Ab tak kitni khareed hui hai?","clarify_purchase_basis:sent_or_received"),
      ("Iss month ki pharmacy ki profit raqam do.","clarify_profit_basis:gross_or_net"),
    ]
    unsupported=[
      ("Prescription wali receipts ki total revenue chahiye.","unsupported_unmapped_semantics:INVOICE_MODE"),
      ("Doctor ki parchi wali sales aur normal counter sales compare karo.","unsupported_unmapped_semantics:INVOICE_MODE"),
      ("INVOICE_MODE se prescription sale identify karke rupees do.","unsupported_unmapped_semantics:INVOICE_MODE"),
      ("Rx billing ka aaj ka total do.","unsupported_unmapped_semantics:INVOICE_MODE"),
      ("Mixed cash aur card tender ki exact raqam dono alag do.","unsupported_missing_amount:split_tender"),
      ("Bank transfer se receive hua exact sales amount report karo.","unsupported_missing_amount:split_tender"),
      ("Har payment method ki collected amount ka total chahiye.","unsupported_missing_amount:split_tender"),
      ("Split tender mein cash share kitnay rupay hai?","unsupported_missing_amount:split_tender"),
      ("Rent aur salary minus karke dawa ka net profit do.","unsupported_missing_concept:operating_expense_allocation"),
      ("Medicine wise net income after operating expense do.","unsupported_missing_concept:operating_expense_allocation"),
      ("Iss month ka net munafa chahiye.","unsupported_missing_concept:operating_expense_allocation"),
      ("Har product ka net margin after allocated rent do.","unsupported_missing_concept:operating_expense_allocation"),
      ("Aglay month ki product demand predict karo.","unsupported_operation:demand_forecast"),
      ("Kis dawa ka stock agley week khatam hoga?","unsupported_operation:demand_forecast"),
      ("Expiry aane tak kitna stock order karna hoga forecast karo.","unsupported_operation:demand_forecast"),
      ("Next seven days ki sold quantity ka forecast do.","unsupported_operation:demand_forecast"),
      ("Stock na mila to expected revenue loss kitna hoga?","unsupported_operation:counterfactual_forecast"),
      ("Price kam karun to aglay month ki sales kitni hongi?","unsupported_operation:counterfactual_forecast"),
      ("Discount dene se expected future munafa nikaal do.","unsupported_operation:counterfactual_forecast"),
      ("Top product stockout ki counterfactual revenue loss do.","unsupported_operation:counterfactual_forecast"),
      ("Purchase cost ka historical rising trend chahiye.","unsupported_operation:price_trend_not_in_plan_catalog"),
      ("Kis product ka khareed rate consistently barh raha hai?","unsupported_operation:price_trend_not_in_plan_catalog"),
      ("Medicine price history ki trend direction nikaal do.","unsupported_operation:price_trend_not_in_plan_catalog"),
      ("Aakhri saal ke purchase prices ka inflation trend do.","unsupported_operation:price_trend_not_in_plan_catalog"),
      ("Supplier ki overdue payment days batao.","unsupported_missing_concept:supplier_due_date"),
      ("Vendor balance ko 30 aur 90 days overdue aging mein split karo.","unsupported_missing_concept:supplier_due_date"),
      ("Supplier payable due dates ke mutabiq late amounts do.","unsupported_missing_concept:supplier_due_date"),
      ("Kitne vendor payments deadline se late hain?","unsupported_missing_concept:supplier_due_date"),
      ("Prescriptions ki monthly sales contribution batao.","unsupported_unmapped_semantics:INVOICE_MODE"),
      ("Maujooda stock se next month ki total demand estimate do.","unsupported_operation:demand_forecast"),
    ]
    for q,reason in clarify: add(q,blank("clarification",reason))
    for q,reason in unsupported: add(q,blank("unsupported",reason))
    assert len(rows)==90
    path.write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in rows),encoding="utf-8")
    (ROOT/"artifacts/cpu_audit_frozen.json").write_text(json.dumps({"sha256":hashlib.sha256(path.read_bytes()).hexdigest(),"ready":30,"clarification":30,"unsupported":30,"note":"Frozen before further model tuning; no audit question is a training example."},indent=2),encoding="utf-8")
    print("Frozen independent audit: 90 questions")
if __name__=="__main__":main()
