"""Freeze new wordings with reviewed catalog plans for final confirmation.

Reference plans preserve meaning; question texts are newly authored. This
file is never imported by the training builder and is not a training source.
"""
import copy
import hashlib
import json
from pathlib import Path
ROOT=Path(__file__).parent
READY={
1:"Is mahine sales invoice GRAND_TOTAL ka recorded jama nikaal dein.",
2:"Kal guzishta din distinct sales bills kitnay record huay thay?",
3:"Category wise current month mein product line subtotal jor dein.",
4:"Ciproxin ki current month sold packs quantity apnay stored UNIT_NAME ke saath batao.",
5:"Is mahine ka invoice total last calendar month se compare kar ke farq aur percent change do.",
6:"Har medicine ka mojooda stock product ke naam ke hisaab se alag report karo.",
7:"Physical medicines jin ke batch quantities ka total zero ho, unki list chahiye.",
8:"Reorder level se strictly kam quantity walay batch rows ki list bana dein.",
9:"Batch reorder level ke barabar ya below stock walay batch names dikhao.",
10:"Below reorder level walay batch IDs count kar dein.",
11:"Batch stock apni reorder setting ke barabar ya kam ho, un batch IDs ki ginti do.",
12:"Agley 15 din mein expire honay walay batches ki list report karo.",
13:"Agley 40 din ke near expiry batch records ki total ginti do.",
14:"Agley 30 din ki near expiry stock quantity product aur UNIT_NAME wise report karo.",
15:"Agley 60 din ke positive expiry-risk stock ki purchase price se cost value do.",
16:"Expiry guzar chuki medicines ke batch numbers aur product names batao.",
17:"Already expired batch IDs gin kar ek total count batao.",
18:"Current inventory ki khareed cost value se lowest 8 medicines sort karo.",
19:"Current stock ki estimated retail sale value se top 4 medicines report karo.",
20:"Current month SENT_DATE wale purchase order TOTAL jor dein, all statuses included.",
21:"Cetirizine ke last received order line ka unit rate delivery date ke mutabiq do.",
22:"Sab customer balances mila kar total recorded raqam kya banti hai?",
23:"All vendor balances ka recorded total jor kar batao.",
24:"Current month expense amounts har category ke hisaab se alag jama karo.",
26:"Diclofenac ka stock batch quantities mila kar batao.",
28:"Last 14 days line SUB_TOTAL rupee amount ke top 4 products batao.",
29:"Is mahine kis category ka expense amount sab se zyada record hua?",
}
CLARIFY=[
"Aaj pharmacy ka munafa ka total do.","Product wise munafay ki report chahiye.",
"Mojooda inventory ki total worth report karo.","Stock ki kul monetary value do.",
"Sab medicines ki quantities ek number mein jor do.","Sab sold products ki kul raw quantity batao.",
"Near expiry stock ke units sab medicines mila kar do.","Stock ki raw quantity se sab medicines rank kar dein.",
"Top products by overall recorded quantity sold chahiye.","Critical low-stock medicines report karo.",
"Zero ya critically kam quantity stock batao.","Product wise reorder se low stock chahiye.",
"Kin dawaon ka stock apne product reorder se kam hai?","Kul tablets stock mein kitni hain?",
"Recorded main packs ko tablets maan kar total do.","Current month total purchase spending do.",
"Mujhe latest khareed price report karo.","Product wise last purchase cost report karo.",
"Sirf sent purchase-order status ke amounts nikaal dein.","Is dawa ka available stock dikha dein.",
]
UNSUPPORTED=[
"Current month prescription sales ki raqam report karo.","Rx sales aur normal sales ke amounts compare karo.",
"INVOICE_MODE se prescriptions ki raqam nikaal dein.","Aaj Rx billing ka total chahiye.",
"Cash aur card split tender ke exact rupees alag report karo.","Mixed payments mein bank transfer ka exact share do.",
"Payment-method wise exact collected sales amount report karo.","Split cash tender ki received amount kitni thi?",
"Operating costs allocate karke medicine net profit do.","Product wise net income after expenses report karo.",
"Aaj ka net munafa calculate kar dein.","Allocated rent ke baad har dawa ka net margin chahiye.",
"Next month medicine demand forecast report karo.","Agley week kis product ka stockout hoga predict karo.",
"Expiry se pehle kitna stock order hoga forecast batao.","Next week sold quantity ki prediction do.",
"Medicine unavailable hoti to kitni expected revenue loss hoti?","Price kam karne se future sale predict karo.",
"Discount dene par next month profit predict karo.","Stockout counterfactual sales loss calculate karo.",
]
def main():
    path=ROOT/"data/cpu_confirmation_test.jsonl"
    if path.exists():raise SystemExit("Confirmation already frozen; refusing replacement")
    reference=[json.loads(x) for x in (ROOT/"data/cpu_audit_test.jsonl").read_text(encoding="utf-8").splitlines()]
    rows=[]
    def add(q,ref):
        row=copy.deepcopy(reference[ref-1]);row.update(id=f"confirmation-{len(rows)+1:03d}",question=q,review_note="New confirmation wording checked against the referenced catalog plan; never supplied as a training question.");rows.append(row)
    for index,q in READY.items():add(q,index)
    for i,q in enumerate(CLARIFY,31):add(q,i)
    for i,q in enumerate(UNSUPPORTED,61):add(q,i)
    assert len(rows)==67
    path.write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in rows),encoding="utf-8")
    meta={"sha256":hashlib.sha256(path.read_bytes()).hexdigest(),"support":{"ready":27,"clarification":20,"unsupported":20},"role":"fresh final confirmation; not used for training or error-driven tuning"}
    (ROOT/"artifacts/cpu_confirmation_frozen.json").write_text(json.dumps(meta,indent=2),encoding="utf-8")
    print("Frozen confirmation: 67 new questions")
if __name__=="__main__":main()
