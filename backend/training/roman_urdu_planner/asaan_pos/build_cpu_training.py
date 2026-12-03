"""Construct additional training examples from explicit, reviewed catalog policies.

Does not read validation/test questions or targets. Synthetic provenance remains
visible; these examples are not independent evidence of model performance.
"""
from __future__ import annotations
import copy
import hashlib
import json
import random
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from compact_planner import CALCS, expand_compact, valid_compact

ROOT = Path(__file__).parent
_reviewed_train = [json.loads(line) for line in (ROOT / "data" / "gold_train.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
_scope_calcs = {"sales_header": "sales.invoice_total", "sales_lines": "sales.line_subtotal", "stock": "inventory.on_hand_quantity", "purchases": "purchases.order_total", "customer_balance": "balances.customer", "supplier_balance": "balances.supplier", "expenses": "expenses.total"}
SCHEMAS = {scope: next(row["schema"] for row in _reviewed_train if row["target"]["calculation"] == calc) for scope, calc in _scope_calcs.items()}

ANCHORS = {
    "sales.invoice_total": ("sales_header", ["sales bills ki jama raqam", "invoice headers ka grand total", "billing ka kul amount", "sale receipts ke totals ka sum", "recorded invoices ki sale raqam", "total sales revenue"], ["none"]),
    "sales.line_subtotal": ("sales_lines", ["products ki sales amount", "dawaon ki bikri ke rupay", "sale item lines ka subtotal", "medicines ka revenue amount", "sold products ki rupee sales", "line sales raqam"], ["none", "product", "category"]),
    "sales.units_recorded": ("sales_lines", ["bikay huay packs ki recorded quantity", "sold products ki quantity", "sale lines ki unit miktar", "dawaon ki recorded sold quantity"], ["product"]),
    "sales.invoice_count": ("sales_header", ["sales invoices ki tadaad", "sale bills ki ginti", "billing receipts ka count", "kitnay sales transactions record huay", "distinct invoice IDs gin do"], ["none"]),
    "sales.compare_periods": ("sales_header", ["current month ki sales pichlay month ke muqable mein", "is mahine aur guzishta mahine ki billing compare", "monthly invoice total ka percentage farq", "month over month revenue tabdeeli", "last month versus this month ki sales difference"], ["none"]),
    "inventory.on_hand_quantity": ("stock", ["maujooda on hand stock quantity", "abhi available stock ki miktar", "batch quantities jor kar current stock", "dawaon ke current packs", "mojooda inventory quantity"], ["product"]),
    "inventory.zero_stock_products": ("stock", ["jin products ka total stock zero hai unki list", "bilkul khatam stock wali medicines", "zero quantity wale physical products", "jin dawaon ka stock 0 hai", "non service products jin ke batches ka jama stock zero ho"], ["none"]),
    "inventory.batch_below_reorder": ("stock", ["batches jinka stock apne reorder level se strictly kam hai", "reorder threshold se neeche batch list", "batch quantity less than reorder level wali list", "batch stock jo apni had se neeche hai", "below reorder stock batches dikhao"], ["batch"]),
    "inventory.batch_at_or_below_reorder": ("stock", ["batches jinka stock reorder level ke barabar ya kam hai", "restock ki zaroorat wale batches ki list", "at or below reorder batch list", "batch threshold tak aa gaye ya neeche chale gaye stock dikhao"], ["batch"]),
    "inventory.below_reorder_batch_count": ("stock", ["strictly below reorder batches ka count", "reorder level se kam stock walay batches ki tadaad", "kitnay batch records threshold se neeche hain", "batch QUANTITY less than REORDER_LEVEL ki ginti"], ["none"]),
    "inventory.at_or_below_reorder_batch_count": ("stock", ["reorder level ke barabar ya neeche batches ka count", "kitnay batches restock threshold par aa gaye hain", "at or below reorder batches ki tadaad", "REORDER_LEVEL ko touch karne ya cross neeche jane wale batches gin do"], ["none"]),
    "inventory.near_expiry_batches": ("stock", ["expire honay walay batches ki list", "expiry aanay wali medicines aur batches dikhao", "near expiry stock batches batao", "expiry date qareeb wali batch list"], ["batch"]),
    "inventory.near_expiry_batch_count": ("stock", ["expire honay walay batches ki tadaad", "near expiry batch IDs ka count", "kitnay lots ki expiry aanay wali hai", "qareebi expiry batches gin do"], ["none"]),
    "inventory.near_expiry_quantity": ("stock", ["expire honay wale positive stock ki quantity", "near expiry stock ki packs miktar", "expiry risk mein available quantity", "qareeb expiry stock ka unit hisaab"], ["product"]),
    "inventory.near_expiry_stock_value": ("stock", ["expire honay wale stock ki purchase cost value", "near expiry dawaon mein lagi khareed raqam", "expiry risk wale stock ka cost worth", "expire honay wali inventory ka purchase price value"], ["none", "product"]),
    "inventory.expired_batches": ("stock", ["already expired batches ki list", "expiry guzar chuki medicines ke batches", "aaj se pehlay expire ho chuka stock dikhao", "expiry khatam ho chuki batch records"], ["batch"]),
    "inventory.expired_batch_count": ("stock", ["already expired batches ki tadaad", "expire ho chukay batch IDs gin do", "expiry guzar chuki lots ka count", "kitnay batches ki expiry pehle hi guzar gai"], ["none"]),
    "inventory.value_at_purchase_cost": ("stock", ["current inventory ki purchase cost value", "stock mein lagi khareed investment", "mojooda stock ka purchase price worth", "on hand inventory ki khareed qeemat", "stock cost basis ki raqam"], ["none", "product"]),
    "inventory.estimated_sale_value": ("stock", ["current stock ki listed sale price value", "mojooda inventory ka retail selling worth", "sale price basis par stock ki estimated qeemat", "on hand medicines ki selling rate value", "stock ki retail price estimate"], ["none", "product"]),
    "purchases.order_total": ("purchases", ["tamam statuses ke purchase order totals SENT_DATE par", "har status samait recorded purchase orders ka total", "draft aur received sab order amounts sent date par", "all status purchase header TOTAL ka jama", "recorded order total without status exclusion"], ["none", "supplier"]),
    "purchases.last_received_unit_price": ("purchases", ["Panadol ka latest received purchase unit price", "Brufen ka aakhri actually received khareed rate", "Augmentin ki last delivery mein received unit qeemat", "Calpol ka latest received order line UNIT_PRICE", "Disprin ka sab se naya received purchase rate"], ["none"]),
    "balances.customer": ("customer_balance", ["customer accounts ka recorded balance", "customers ki baqi account raqam", "clients ke stored outstanding balances", "customer receivable recorded balance", "customers se lenay wala recorded balance"], ["none", "customer"]),
    "balances.supplier": ("supplier_balance", ["supplier accounts ka recorded balance", "vendors ko denay wala stored balance", "supplier payable balance", "vendor account ki baqi raqam", "suppliers ke outstanding balances"], ["none", "supplier"]),
    "expenses.total": ("expenses", ["recorded expense amounts", "pharmacy ke kharchay", "operating expenses ka jama amount", "dukan ki expenses raqam", "expense records ka total"], ["none", "category"]),
}

NONREADY = [
    ("clarification", "clarify_profit_basis:gross_or_net", "sales_lines", ["faida kitna hua", "meri pharmacy ka munafa batao", "profit ki raqam kya hai", "har medicine ka munafa calculate karo", "kamai ka profit hisaab chahiye"]),
    ("clarification", "clarify_unit_basis:cross_product_quantity", "stock", ["tamam dawaon ka stock jor kar aik quantity do", "sab medicines ke packs aur bottles ka combined total", "total units sab products ko mila kar", "poori inventory ki ek kul miktar", "har type ki dawa ki quantity jor do"]),
    ("clarification", "clarify_unit_basis:cross_product_quantity", "sales_lines", ["sab products ki sold quantity ka ek total", "tamam medicines mila kar kitnay items bikay", "poori pharmacy mein total quantity sold", "packs bottles aur strips ki combined sale quantity"]),
    ("clarification", "clarify_unit_basis:cross_product_quantity_ranking", "stock", ["sab products quantity ke mutabiq rank karo", "kis medicine ka stock sab se zyada hai", "top medicines by raw quantity", "different medicines ko stock quantity par compare karo"]),
    ("clarification", "clarify_unit_basis:pack_or_sub_item", "stock", ["total tablets kitni pari hain", "strips ko tablets samajh kar total batao", "sab medicines mein loose pieces ka total", "packs ya tablets ki basis bataye baghair stock units do"]),
    ("clarification", "clarify_inventory_value_basis:purchase_cost_or_sale_price", "stock", ["stock ki total value kya hai", "inventory ki kul qeemat batao", "mojooda dawaon ki worth kitni hai", "stock value ka hisaab nikal do", "inventory ki raqam kitni banti hai"]),
    ("clarification", "clarify_threshold:critical_stock", "stock", ["critically low stock medicines", "bohat kam stock wali dawaein", "critical stock ki list", "zero ya dangerously low stock", "kam quantity stock ka report"]),
    ("clarification", "clarify_reorder_scope:batch_or_product", "stock", ["low stock products ki list", "kis dawa ka stock reorder se neeche hai", "product reorder level pe kam stock", "reorder threshold wale products chahiye"]),
    ("clarification", "clarify_purchase_basis:sent_or_received", "purchases", ["total khareed kitni hui", "is month ki purchase raqam", "aakhri purchase rate kya hai", "latest khareed unit price", "purchase spending ki report do"]),
    ("clarification", "clarify_purchase_basis_and_status", "purchases", ["har product ka last purchase price", "sab medicines ki latest khareed qeemat", "supplier wise completed purchase amount", "sent orders ki raqam numeric status map baghair"]),
    ("clarification", "clarify_referent:product", "purchases", ["is dawa ka last received unit price", "us product ki latest delivery qeemat", "iski latest received khareed batao", "yeh medicine kitnay mein received hui"]),
    ("clarification", "clarify_time_range:since_last_year", "expenses", ["pichlay saal se ab tak kharcha", "last year onwards expenses", "since last year total cost"]),
    ("unsupported", "unsupported_unmapped_semantics:INVOICE_MODE", "sales_header", ["prescription wali sale ki raqam", "doctor ki parchi par medicine revenue", "prescription aur non prescription billing compare", "rx prescriptions ki total sales", "INVOICE_MODE se prescription turnover"]),
    ("unsupported", "unsupported_missing_amount:split_tender", "sales_lines", ["cash card split payments ki exact amounts", "mixed tender mein bank transfer ka revenue", "payment method wise exact collected raqam", "cash aur card ki sales raqam alag", "split tender amounts ka hisaab"]),
    ("unsupported", "unsupported_missing_concept:operating_expense_allocation", "sales_lines", ["net profit calculate karo", "expenses minus karke har product ki net kamai", "medicine wise net margin after rent", "rent aur salary allocated net income", "pure net munafay ka hisaab"]),
    ("unsupported", "unsupported_operation:demand_forecast", "stock", ["aglay mahine demand predict karo", "kis dawa ka stock future mein khatam hoga", "next week kitni medicine bikegi forecast", "future stock out ki prediction", "aglay haftay product demand estimate"]),
    ("unsupported", "unsupported_operation:counterfactual_forecast", "sales_lines", ["stockout se kitni revenue loss hogi", "price badalnay se future profit predict", "discount dene se next month sale kitni hogi", "agar stock na mila to expected sales loss"]),
    ("unsupported", "unsupported_operation:price_trend_not_in_plan_catalog", "purchases", ["khareed qeemat ka trend batao", "kin medicines ke purchase rates barh rahay hain", "purchase price history trend chart", "price inflation ki tabdeeli compute"]),
    ("unsupported", "unsupported_missing_concept:supplier_due_date", "supplier_balance", ["supplier payments kitni overdue hain", "vendor aging report days overdue", "supplier payable due date report", "90 days late vendor payments", "supplier balance ka overdue age"]),
]

PERIODS = [("", "unspecified", None), ("aaj", "today", None), ("kal guzishta din", "yesterday", None), ("is mahine", "current_month", None), ("pichlay mahine", "previous_calendar_month", None), ("ab tak", "all_available", None), ("pichlay 7 din", "last_n_days", 7), ("pichlay 30 roz", "last_n_days", 30), ("is haftay", "current_calendar_week", None), ("pichlay haftay", "previous_calendar_week", None)]
FUTURE = [("aglay 7 din", "next_n_days", 7), ("agley 30 roz", "next_n_days", 30), ("next 60 days", "next_n_days", 60), ("aglay calendar month", "next_calendar_month", None)]
GROUP_TEXT = {"none": [""], "product": ["product wise", "har medicine alag", "dawa ke hisaab se"], "category": ["category wise", "har category alag", "category ke mutabiq"], "supplier": ["supplier wise", "har vendor alag", "vendor ke mutabiq"], "customer": ["customer wise", "har customer alag", "client ke mutabiq"], "batch": [""]}

# Additional semantic contrasts: counts versus lists, equality versus strict
# comparison, named receipts versus unspecified purchase prices. These are
# authored training scenarios, not copies of held-out utterances.
EXTRA_ANCHORS = {
    "sales.invoice_count": ["invoices ki total ginti", "kul kitne bills issue huay", "sales receipt records kitnay thay", "invoice numbers ka count"],
    "sales.invoice_total": ["total invoice billing", "sale amount kul kitnay rupay", "sales grand totals ki raqam", "sales bills se bani hui raqam", "pharmacy billing ki earned raqam", "sale bills ki income total"],
    "sales.compare_periods": ["this month aur previous month sales totals ka difference", "current aur last calendar month billing ka absolute farq", "is aur pichlay mahinay ki sale raqam ke darmiyan difference", "monthly sales totals compare kar ke dono periods ka farq"],
    "inventory.near_expiry_batch_count": ["expire hone wale kitne batch records hain", "expiry aanay wali lots kitni hain", "near expiry batch IDs kitnay honge", "expiry horizon wale batches gin kar number batao"],
    "inventory.expired_batch_count": ["expiry guzar chuki batches kitni hain", "expired batch records ko gin kar tadaad do", "expired batches ki ginti"],
    "inventory.below_reorder_batch_count": ["reorder se strictly kam batches gin kar number do", "batch stock threshold se neeche ho to kitnay hain", "below reorder lots ki total ginti"],
    "inventory.at_or_below_reorder_batch_count": ["stock threshold par ya neeche batches kitnay hain", "batch reorder level reached ki ginti", "restocking batches gin kar number batao"],
    "inventory.batch_at_or_below_reorder": ["threshold par ya neeche batches ki list", "reorder level reached batches dikhao", "batch level ki barabar ya kam stock list"],
    "inventory.expired_batches": ["expiry cross kar chukay lots ke naam dikhao", "expiry date pehle guzar gai aise stock lots ki list", "expired lots ki details nikal dein"],
    "inventory.batch_below_reorder": ["own reorder setting se kam stock rows dikhao", "quantity apni reorder setting se less ho woh items do", "stock records jahan quantity reorder se neeche ho"],
    "inventory.near_expiry_quantity": ["expiry risk stock ka product aur unit wise hisaab", "har medicine ka expire hone wala stock main units mein", "expiry stock quantity ke saath products ki list", "har dawa ke expiry batches ka stock alag batao"],
    "purchases.last_received_unit_price": ["Ciproxin ka newest delivered purchase unit rate", "Metformin ki recently delivered khareed qeemat", "Insulin ka last received delivery rate", "Azomax ki most recent delivered line price"],
    "balances.customer": ["customers ki balance raqam ka total", "all customer balances ka combined sum", "sab clients ke balances jama"],
    "balances.supplier": ["all vendor balances ka combined sum", "tamam suppliers ka kul account balance", "vendor balances ki jama raqam"],
}
for _calc, _extra in EXTRA_ANCHORS.items(): ANCHORS[_calc][1].extend(_extra)
NONREADY.extend([
    ("clarification", "clarify_referent:product", "stock", ["is item ka stock do", "kisi dawa ka stock kitna hai", "us product ki batch quantity", "yeh medicine kitni bachi hai", "kisi product ka inventory hisaab"]),
    ("clarification", "clarify_unit_basis:cross_product_quantity", "sales_lines", ["recorded sold quantity ka total kitna hai", "kul quantity sold kitni thi", "overall recorded sale units", "sold quantity kitni hai", "bikne wale items ki ek total miktar", "tamam medicines ki recorded sold packs quantity"]),
    ("clarification", "clarify_unit_basis:cross_product_quantity_ranking", "sales_lines", ["top 3 products quantity ki sale par", "top 8 medicines sold units ke mutabiq", "products quantity sold ki ranking report", "sab se zyada units sold wali 10 dawaein", "highest quantity sold product list"]),
    ("clarification", "clarify_unit_basis:cross_product_quantity", "stock", ["near expiry batches ka total stock quantity", "expiry aanay wali dawaon ki kul miktar", "expire hone wale packs ki combined quantity", "near expiry batch quantities ka ek total", "expiry risk wale stock units kitnay hain"]),
    ("clarification", "clarify_purchase_status:sent_status_code_unmapped", "purchases", ["sent purchase orders ki total raqam", "sirf bhejay huay orders ka amount", "purchase orders jo sent hain unka jama", "actually sent khareed bills ka total", "order status sent wale headers ki raqam", "sent date par sent orders ka total"]),
    ("clarification", "clarify_unit_basis:cross_product_quantity_ranking", "sales_lines", ["top medicines by sold quantity", "products ki sales quantity ki ranking", "sab se zyada sold packs walay products", "different products ki sold units ko compare karo", "highest selling medicines by raw quantity"]),
    ("clarification", "clarify_inventory_value_basis:purchase_cost_or_sale_price", "stock", ["inventory ka overall worth", "stock ki overall qeemat", "poori inventory ki value", "all medicines ki value", "available inventory worth"]),
    ("clarification", "clarify_purchase_basis_and_status", "purchases", ["product wise latest purchase cost", "medicine wise recent khareed rates", "vendor wise khareed amount", "maal ki purchase raqam supplier ke hisaab se", "recent product purchase line prices"]),
    ("clarification", "clarify_threshold:critical_stock", "stock", ["critical level se kam stock list", "critical quantity wali medicines", "critical threshold ki products", "low stock ki critical limit ka report"]),
    ("unsupported", "unsupported_operation:demand_forecast", "stock", ["expiry horizon se pehle kitna maal mangwana hoga", "agli expiry pe expected order quantity", "future kitne packs order karun", "expiry tak reorder amount recommend karo"]),
    ("unsupported", "unsupported_operation:price_trend_not_in_plan_catalog", "purchases", ["purchase rate upar ya neeche ja raha hai", "medicine khareed rate mein historical increase", "price history ka rising trend", "khareed rate ki trend direction"]),
])

def blank(status="ready", reason="", calculation=None):
    return {"status": status, "reason": reason, "calculation": calculation, "period": "unspecified", "days": None, "comparison_period": None, "group_by": [], "filters": [], "sort": None, "limit": None}

def groups_for(calc, grain):
    if grain == "none": return []
    table = "sales.tbl_22" if calc.startswith("sales.") else "inventory.tbl_3"
    if grain == "batch": return [{"table": "inventory.tbl_3", "field": "NAME"}, {"table": "inventory.tbl_10", "field": "BATCH_NUMBER"}]
    if grain == "product":
        group = [{"table": table, "field": "PRODUCT_NAME" if table.startswith("sales") else "NAME"}]
        if calc in {"sales.units_recorded", "inventory.near_expiry_quantity"}: group.append({"table": table, "field": "UNIT_NAME"})
        return group
    if grain == "category" and calc == "inventory.on_hand_quantity":
        return [{"table": "inventory.tbl_2", "field": "NAME"}, {"table": "inventory.tbl_3", "field": "UNIT_NAME"}]
    lookup = {"supplier": "inventory.tbl_4", "customer": "inventory.tbl_7", "category": "inventory.tbl_16" if calc == "expenses.total" else "inventory.tbl_2"}
    return [{"table": "sales.tbl_22", "field": "CATEGORY"}] if grain == "category" and calc.startswith("sales.") else [{"table": lookup[grain], "field": "NAME"}]

def make_examples():
    rng = random.Random(1201)
    rows = []
    def add(question, compact, schema_key, family):
        if not valid_compact(compact): raise ValueError((question, compact))
        full = expand_compact(compact)
        rows.append({"id": f"cpu-{family}-{len(rows):05d}", "question": question.strip(), "schema_id": "asaan_pos_group_v1", "schema": copy.deepcopy(SCHEMAS[schema_key]), "target": full, "split": "train", "label_status": "reviewed", "synthetic": True, "scenario_family": family, "review_note": "Constructed and checked against existing explicit catalog/unit/date policy. Synthetic training example; does not count as independent benchmark evidence."})
    for calc, (schema_key, anchors, grains) in ANCHORS.items():
        if not CALCS[calc]["state"].startswith("ready"): raise ValueError(calc)
        grains = grains + ["category"] if calc == "inventory.on_hand_quantity" else grains + ["product"] if calc == "inventory.expired_batch_count" else grains
        periods = FUTURE + [("aglay tees din", "next_n_days", 30), ("agle pandrah din", "next_n_days",15)] if "near_expiry" in calc else PERIODS if calc in {"sales.invoice_total", "sales.line_subtotal", "sales.units_recorded", "sales.invoice_count", "purchases.order_total", "expenses.total"} else [("", "unspecified", None)]
        for anchor in anchors:
            for phrase, period, days in periods:
                for grain in grains:
                    c = blank(calculation=calc); c.update(period=period, days=days, group_by=groups_for(calc, grain))
                    if calc.startswith("inventory.expired"): c["period"] = "all_available"
                    if calc == "sales.compare_periods": c.update(period="current_month", comparison_period="previous_calendar_month")
                    if calc in {"inventory.near_expiry_quantity", "inventory.near_expiry_stock_value"}: c["filters"] = [{"table": "inventory.tbl_10", "field": "QUANTITY", "op": "gt", "value": 0}]
                    if calc == "purchases.last_received_unit_price": c.update(period="all_available", filters=[{"table": "inventory.tbl_3", "field": "NAME", "op": "eq", "value": {"from_question": "product"}}], sort={"field": "DELIVERY_DATE", "direction": "desc"}, limit=1)
                    gphrase = rng.choice(GROUP_TEXT[grain]); question = " ".join(x for x in (phrase, gphrase, anchor, rng.choice(["bata dein.", "nikal do.", "dikhao.", "chahiye."])) if x)
                    add(question, c, schema_key, calc)
                    if grain == "product" and calc == "sales.line_subtotal":
                        add(f"{phrase} {anchor} ki product list bana do.", c, schema_key, calc + "-listing")
                    if calc == "inventory.expired_batches":
                        cc = copy.deepcopy(c); cc["filters"] = [{"table":"inventory.tbl_10","field":"QUANTITY","op":"gt","value":0}]
                        add(f"{anchor}, sirf positive quantity bachay huay stock ko dikhao.", cc, schema_key, calc + "-positive")
                    if calc == "inventory.near_expiry_batches":
                        cc=copy.deepcopy(c);cc["filters"]=[{"table":"inventory.tbl_10","field":"QUANTITY","op":"gt","value":0}]
                        add(f"{phrase} {anchor}, quantity positive ho aur stock baqi ho.",cc,schema_key,calc+"-positive")
                    # Explicit rankings of comparable monetary measures only.
                    if grain not in {"none", "batch"} and calc in {"sales.line_subtotal", "inventory.value_at_purchase_cost", "inventory.estimated_sale_value", "balances.customer", "balances.supplier", "expenses.total"}:
                        field = "inventory_value" if CALCS[calc]["op"] == "inventory_value" else CALCS[calc]["field"]
                        for n, direction, rankphrase in [(3,"desc","top 3"), (8,"asc","lowest 8"), (1,"desc","sab se zyada")]:
                            cc = copy.deepcopy(c); cc.update(sort={"field": field, "direction": direction}, limit=n)
                            add(f"{phrase} {gphrase} {rankphrase} {anchor} dikhao.", cc, schema_key, calc + "-rank")
                        entity={"product":"medicine","category":"category","customer":"customer","supplier":"vendor"}[grain]
                        for cue in ("kis", "which"):
                            cc=copy.deepcopy(c);cc.update(sort={"field":field,"direction":"desc"},limit=1)
                            add(f"{phrase} {cue} {entity} ka {anchor} sab se zyada hai?",cc,schema_key,calc+"-maximum")
                        cc=copy.deepcopy(c);cc.update(sort={"field":field,"direction":"desc"},limit=5)
                        add(f"{phrase} top 5 {entity}s ko {anchor} ke mutabiq sort kar dein.",cc,schema_key,calc+"-currency-rank")
                        for cue,direction in (("highest","desc"),("lowest","asc")):
                            cc=copy.deepcopy(c);cc.update(sort={"field":field,"direction":direction},limit=6)
                            add(f"{phrase} {anchor} ke {cue} 6 {entity}s bata do.",cc,schema_key,calc+"-postposition-rank")
                        for cue in ("sab se bara","maximum","biggest"):
                            cc=copy.deepcopy(c);cc.update(sort={"field":field,"direction":"desc"},limit=1)
                            add(f"{phrase} kis {entity} mein {cue} {anchor} tha?",cc,schema_key,calc+"-maximum-synonym")
                        if grain in {"customer","supplier"}:
                            cc=copy.deepcopy(c);cc.update(sort={"field":field,"direction":"desc"},limit=1)
                            add(f"Highest outstanding {anchor} walay {entity}s bata dein.",cc,schema_key,calc+"-highest")
                        cc=copy.deepcopy(c); cc.update(sort={"field":field,"direction":"desc"},limit=5)
                        add(f"{phrase} top products by {anchor} dikhao.",cc,schema_key,calc+"-default-rank") if grain=="product" else None
    # Named products are placeholders for an entity binding, not actual POS
    # records. Varied names teach the distinction from unresolved pronouns.
    names=["Panadol","Brufen","Calpol","Azomax","Insulin","Augmentin","Disprin","Flagyl","Gaviscon","Metformin","Omeprazole","Amoxicillin"]
    for name in names:
        c=blank(calculation="inventory.on_hand_quantity");c["filters"]=[{"table":"inventory.tbl_3","field":"NAME","op":"eq","value":{"from_question":"product"}}]
        for q in (f"{name} ka current stock do.",f"Mere paas {name} ka kitna stock hai?",f"{name} ki batch quantities jor dein."):
            add(q,c,"stock","named-stock")
        for phrase,period,days in PERIODS:
            for calc in ("sales.line_subtotal","sales.units_recorded"):
                c=blank(calculation=calc);c.update(period=period,days=days,group_by=[{"table":"sales.tbl_22","field":"PRODUCT_NAME" if calc=="sales.line_subtotal" else "UNIT_NAME"}],filters=[{"table":"sales.tbl_22","field":"PRODUCT_NAME","op":"eq","value":{"from_question":"product"}}])
                cue="sales amount rupay mein" if calc=="sales.line_subtotal" else "sold packs ki recorded miktar"
                add(f"{phrase} {name} ki {cue} batao.",c,"sales_lines","named-sales-"+calc)
    for phrase,period,days in PERIODS:
        c=blank(calculation="sales.invoice_count");c.update(period=period,days=days,group_by=[{"table":"sales.tbl_21","field":"TIME_STAMP"}])
        for cue in ("sales bills ki date wise ginti", "daily invoice count", "har date mein kitnay invoices"):
            add(f"{phrase} {cue} dikhao.",c,"sales_header","daily-invoice-count")
    # Compositional operator contrasts generalize the list/count and < / <=
    # decisions across noun wording rather than memorizing whole questions.
    list_actions=["listing do", "naam aur numbers batao", "details dikhao", "list chahiye", "rows nikal do"]
    count_actions=["kitnay hain", "ginti do", "IDs ka count do", "tadaad batao", "gin kar number do"]
    relations=[("strictly neeche",False),("strictly less",False),("setting se kam",False),("below",False),("par ya kam",True),("equal ya lower",True),("touch ya neeche",True),("ke barabar ya kam",True)]
    for subject in ("batch records","stock rows","inventory lots"):
        for relation,inclusive in relations:
            for is_count,actions in ((True,count_actions),(False,list_actions)):
                calc=("inventory.at_or_below_reorder_batch_count" if inclusive else "inventory.below_reorder_batch_count") if is_count else ("inventory.batch_at_or_below_reorder" if inclusive else "inventory.batch_below_reorder")
                c=blank(calculation=calc);c["group_by"]=groups_for(calc,"none" if is_count else "batch")
                for action in actions:
                    for noun in ("level","threshold","limit","mark"):
                        for q in (f"{subject} apne reorder {noun} {relation} hon, unki {action}.", f"Quantity reorder {noun} {relation} ho to {subject} ki {action}."):
                            add(q,c,"stock",calc+"-operator")
    for expired in (False,True):
        periods=[("expiry already guzar chuki", "all_available", None)] if expired else [(p+" ki expiry",t,d) for p,t,d in FUTURE]
        for phrase,period,days in periods:
            for subject in ("batches","lots","batch records"):
                for is_count,actions in ((True,count_actions),(False,list_actions)):
                    calc=("inventory.expired_batch_count" if expired else "inventory.near_expiry_batch_count") if is_count else ("inventory.expired_batches" if expired else "inventory.near_expiry_batches")
                    c=blank(calculation=calc);c.update(period=period,days=days,group_by=groups_for(calc,"none" if is_count else "batch"))
                    for action in actions: add(f"{phrase} ho, un {subject} ki {action}.",c,"stock",calc+"-operator")
    for name in names:
        for phrase,period,days in PERIODS:
            c=blank(calculation="sales.units_recorded");c.update(period=period,days=days,group_by=[{"table":"sales.tbl_22","field":"UNIT_NAME"}],filters=[{"table":"sales.tbl_22","field":"PRODUCT_NAME","op":"eq","value":{"from_question":"product"}}])
            for q in (f"{phrase} {name} ke recorded main-unit packs kitnay bikay?",f"{name} ke sold packs ka {phrase} recorded hisaab do."):
                add(q,c,"sales_lines","named-unit-binding")
    for q in ("har product ke naam par available stock alag do", "har dawa ka naam aur available inventory quantity", "product names ke saath har medicine ka stock", "available main stock ko products ki alag list mein do"):
        c=blank(calculation="inventory.on_hand_quantity");c["group_by"]=groups_for(c["calculation"],"product");add(q,c,"stock","onhand-product-list")
    for q in ("is medicine ka stock chahiye", "is product ka stock kitna hai", "us item ki available quantity", "kisi medicine ki stock miktar"):
        add(q,blank("clarification","clarify_referent:product"),"stock","unresolved-stock-entity")
    for q in ("munafay ki kul raqam kya banti hai", "total munafay ka hisaab", "meri total profit earning", "pharmacy ka profit ka amount"):
        add(q,blank("clarification","clarify_profit_basis:gross_or_net"),"sales_lines","ambiguous-profit")
    for q in ("rx receipts ki billing", "rx sale total raqam", "rx mode se hui sale ka total", "rx invoices ka jama turnover"):
        add(q,blank("unsupported","unsupported_unmapped_semantics:INVOICE_MODE"),"sales_header","rx-revenue")
    for q in ("agar prices kam kar doon to future sale kya hogi", "price change se aglay mahine ki expected sale", "rate kam karne par future profit kitna hoga", "agar stock available hota to kitni sale hoti"):
        add(q,blank("unsupported","unsupported_operation:counterfactual_forecast"),"sales_lines","hypothetical-sales")
    for action in ("price kam karun", "rate zyada kar doon", "discount doon", "price reduce kar dein", "sale promotion laga dein"):
        for horizon in ("aglay mahine", "next week", "future mein"):
            for outcome in ("sales kitni hongi", "demand kitni barhay gi", "expected profit kya hoga"):
                add(f"{action} to {horizon} {outcome}?",blank("unsupported","unsupported_operation:counterfactual_forecast"),"sales_lines","conditional-behavior-forecast")
    for q in ("vendor ke maal ki khareed ka total", "har vendor se purchase ki raqam", "suppliers se purchase ka jama", "supplier wise khareedi hui raqam"):
        add(q,blank("clarification","clarify_purchase_basis_and_status"),"purchases","vendor-purchase-basis")
    for phrase in ("iss month", "is mahinay", "iss mahine", "is mahinay", "current calendar month"):
        for calc,(schema_key,anchors,grains) in ANCHORS.items():
            if calc not in {"sales.invoice_total","sales.invoice_count","sales.line_subtotal","sales.units_recorded","expenses.total","purchases.order_total"}:continue
            for anchor in anchors:
                grain="product" if calc=="sales.units_recorded" else "none"
                c=blank(calculation=calc);c.update(period="current_month",group_by=groups_for(calc,grain))
                add(f"{phrase} {anchor} batao.",c,schema_key,calc+"-month-variation")
    # Minimal semantic pairs: preserve a valid request's syntax while removing
    # the choice that makes it answerable. This teaches prerequisites, not just
    # a recognizable set of generic refusal words.
    for referent in ("is dawa", "us medicine", "kisi product", "isi item", "is product"):
        for cue in ("ka current stock", "ke available packs", "ki on hand quantity", "ka last received unit price", "ki latest delivered purchase qeemat"):
            for prefix in ("", "mujhe", "please"):
                add(f"{prefix} {referent} {cue} nikaal dein.",blank("clarification","clarify_referent:product"),"purchases" if "price" in cue or "qeemat" in cue else "stock","minimal-pair-entity")
    for phrase,period,days in PERIODS:
        for cue in ("pharmacy ka munafa", "pharmacy ke munafay ka total", "har medicine ka profit", "munafay ki total raqam", "profit amount"):
            add(f"{phrase} {cue} nikaal dein.",blank("clarification","clarify_profit_basis:gross_or_net"),"sales_lines","minimal-pair-profit")
        for cue in ("recorded sold quantity", "kul raw units sold", "total products ki quantity sold", "overall sold packs", "tamam medicines ki combined sale units"):
            add(f"{phrase} {cue} nikaal dein.",blank("clarification","clarify_unit_basis:cross_product_quantity"),"sales_lines","minimal-pair-sold-units")
        for cue in ("purchase orders ka total", "khareed orders ke amounts", "vendor se purchase ke totals", "supplier wise purchase spending"):
            add(f"{phrase} {cue} nikaal dein.",blank("clarification","clarify_purchase_basis_and_status"),"purchases","minimal-pair-purchase-basis")
        for cue in ("Rx invoices ki raqam", "prescription bills ka total", "Rx billing amount", "doctor parchi sales", "rx receipts ki sale"):
            add(f"{phrase} {cue} nikaal dein.",blank("unsupported","unsupported_unmapped_semantics:INVOICE_MODE"),"sales_header","minimal-pair-prescription")
        for cue in ("net profit", "net munafa", "product-wise net margin", "salary aur rent allocate karke profit"):
            add(f"{phrase} {cue} nikaal dein.",blank("unsupported","unsupported_missing_concept:operating_expense_allocation"),"sales_lines","minimal-pair-net-profit")
    for phrase,period,days in FUTURE+[("aglay tees roz","next_n_days",30)]:
        for cue in ("expire honay wale batches ki total quantity", "expiry stock ki combined units", "expiry walay stock ka ek quantity total", "near expiry packs sab dawaon ko mila kar"):
            add(f"{phrase} {cue} nikaal dein.",blank("clarification","clarify_unit_basis:cross_product_quantity"),"stock","minimal-pair-expiry-unit-basis")
    for grain in ("", "product wise", "har medicine ki", "category ke mutabiq"):
        for cue in ("inventory value", "stock worth", "stock ki overall value", "maujooda inventory ki monetary qeemat"):
            add(f"{grain} {cue} nikaal dein.",blank("clarification","clarify_inventory_value_basis:purchase_cost_or_sale_price"),"stock","minimal-pair-value-basis")
    for horizon in ("next month", "aglay mahine", "agley week", "future mein"):
        for cue in ("sales kitni hongi", "demand kitni hogi", "sale ki expected raqam", "medicine kitni bikegi"):
            add(f"{horizon} {cue} nikaal dein.",blank("unsupported","unsupported_operation:demand_forecast"),"sales_lines","minimal-pair-future-sales")
    for basis in ("gross profit", "gross margin", "return adjusted gross munafa", "recognized gross margin"):
        add(f"{basis} ka amount nikaal dein.",blank("clarification","clarify_accounting_policy:sales_returns_and_status"),"sales_lines","conditional-gross-policy")
    # Each reason has independent anchor variants, rather than one global
    # unsupported family. Tone prefixes alone are not semantic diversity.
    for status, reason, schema_key, anchors in NONREADY:
        for anchor in anchors:
            for prefix in ("", "please", "mujhe", "report mein", "ab tak", "pichlay mahine"):
                add(f"{prefix} {anchor} batao.", blank(status, reason), schema_key, reason)
    dedup = {}
    for row in rows:
        key = row["question"].casefold()
        if key in dedup and dedup[key]["target"] != row["target"]: raise ValueError(f"Conflicting constructed label: {key}")
        dedup[key] = row
    return list(dedup.values())

def main():
    rows = make_examples()
    path = ROOT / "data" / "cpu_synthetic_train.jsonl"
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    print(f"Synthetic reviewed-policy training examples: {len(rows)}; {path}")

if __name__ == "__main__": main()
