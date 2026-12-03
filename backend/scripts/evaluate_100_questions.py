"""Comprehensive 100 Questions Benchmark on PharmacyPOS and Excel Dataset."""

import json
import os
import sys
import time
from datetime import date
from types import SimpleNamespace
from typing import Any, Dict, List

# Ensure backend root is in sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from app.analytics.fine_tuned_chat import answer

QUESTIONS = [
    # Totals aur Hisab Kitab (1-15)
    (1, "Totals aur Hisab Kitab", "Aaj total kitne rupay ki billing hui?"),
    (2, "Totals aur Hisab Kitab", "Subah se ab tak kitna cash aya?"),
    (3, "Totals aur Hisab Kitab", "Kal kitne items niklay thay?"),
    (4, "Totals aur Hisab Kitab", "Is haftay kitni strips bechi hain?"),
    (5, "Totals aur Hisab Kitab", "Mahine bhar mein total kitni dawaiyan sale hui hain?"),
    (6, "Totals aur Hisab Kitab", "Aaj ke tamam bills ka total batao."),
    (7, "Totals aur Hisab Kitab", "Pichlay 15 din mein kitni purchase hui?"),
    (8, "Totals aur Hisab Kitab", "Aaj kitni entries bani hain?"),
    (9, "Totals aur Hisab Kitab", "Is mahine kitne alag products bike?"),
    (10, "Totals aur Hisab Kitab", "Kitna paisa abhi customers ke zimay hai?"),
    (11, "Totals aur Hisab Kitab", "Is quarter mein total kitne bills katay?"),
    (12, "Totals aur Hisab Kitab", "Aaj return wali sale minus karke kitna bana?"),
    (13, "Totals aur Hisab Kitab", "Pichlay haftay se ab tak total kitni sale hai?"),
    (14, "Totals aur Hisab Kitab", "Cash aur udhaar mila kar kitna bana?"),
    (15, "Totals aur Hisab Kitab", "Is saal ab tak kitni stock value purchase ki?"),

    # Tareekh aur Time Range (16-30)
    (16, "Tareekh aur Time Range", "Pehli tareekh se aaj tak ki sale nikaalo."),
    (17, "Tareekh aur Time Range", "5 October ko kitna kaam hua tha?"),
    (18, "Tareekh aur Time Range", "Eid se pehle walay haftay ki sale dikhao."),
    (19, "Tareekh aur Time Range", "Pichlay jumay ka record kholo."),
    (20, "Tareekh aur Time Range", "Kal shaam wali billing kitni thi?"),
    (21, "Tareekh aur Time Range", "Is mahine ki pehli 10 tareekhon ka hisaab do."),
    (22, "Tareekh aur Time Range", "1 se 7 October tak Panadol kitni biki?"),
    (23, "Tareekh aur Time Range", "Pichlay teen din ki purchase batao."),
    (24, "Tareekh aur Time Range", "September ke aakhri haftay mein kya sale hui?"),
    (25, "Tareekh aur Time Range", "Aaj dopahar 12 se 4 baje tak kitne bills bane?"),
    (26, "Tareekh aur Time Range", "Pichlay 90 din mein Augmentin ka record do."),
    (27, "Tareekh aur Time Range", "Is saal January aur February ki sale compare karo."),
    (28, "Tareekh aur Time Range", "Pichlay mahine ki 15 tareekh ko kya bika tha?"),
    (29, "Tareekh aur Time Range", "Is Monday se abhi tak kitni sale hui?"),
    (30, "Tareekh aur Time Range", "Do mahine pehle isi tareekh ki sale kya thi?"),

    # Grouping aur Breakdown (31-50)
    (31, "Grouping aur Breakdown", "Har din ki sale alag alag batao."),
    (32, "Grouping aur Breakdown", "Company wise is mahine ka total do."),
    (33, "Grouping aur Breakdown", "Har supplier ka baqi balance alag dikhao."),
    (34, "Grouping aur Breakdown", "Category ke hisaab se stock kitna hai?"),
    (35, "Grouping aur Breakdown", "Har cashier ne kitni billing ki?"),
    (36, "Grouping aur Breakdown", "Payment method wise collection dikhao."),
    (37, "Grouping aur Breakdown", "Medicine wise pichlay haftay ki sale chahiye."),
    (38, "Grouping aur Breakdown", "Mahine ke hisaab se purchase ka breakdown do."),
    (39, "Grouping aur Breakdown", "Brand wise sab se zyada bikne wali items batao."),
    (40, "Grouping aur Breakdown", "Har batch ki expiry aur quantity alag batao."),
    (41, "Grouping aur Breakdown", "Din aur shift dono ke hisaab se sale dikhao."),
    (42, "Grouping aur Breakdown", "Har customer ki udhaar wali amount dikhao."),
    (43, "Grouping aur Breakdown", "Supplier aur medicine ke hisaab se purchase report do."),
    (44, "Grouping aur Breakdown", "Week wise profit kitna nikla?"),
    (45, "Grouping aur Breakdown", "Har company ki expired stock value batao."),
    (46, "Grouping aur Breakdown", "Price range ke hisaab se products group kar do."),
    (47, "Grouping aur Breakdown", "Har month kitne returns aye?"),
    (48, "Grouping aur Breakdown", "Har medicine ki average selling price batao."),
    (49, "Grouping aur Breakdown", "Doctor ya prescription reference wise sale dikhao, agar record hai."),
    (50, "Grouping aur Breakdown", "Cash aur online payments ka rozana breakdown do."),

    # Medicine Names aur Spelling Variations (51-70)
    (51, "Medicine Names aur Spelling Variations", "Panadol 500 ka kitna stock para hai?"),
    (52, "Medicine Names aur Spelling Variations", "Panadol Extra ki kitni strips nikli hain?"),
    (53, "Medicine Names aur Spelling Variations", "Augmentin 625 ki last purchase kab hui?"),
    (54, "Medicine Names aur Spelling Variations", "Augmentin 1 gram ki expiry check karo."),
    (55, "Medicine Names aur Spelling Variations", "Brufen 400 ki sale batao."),
    (56, "Medicine Names aur Spelling Variations", "Disprin ka rate aur quantity batao."),
    (57, "Medicine Names aur Spelling Variations", "Flagyl 400 kitni biki?"),
    (58, "Medicine Names aur Spelling Variations", "Calpol syrup ki bottles kitni hain?"),
    (59, "Medicine Names aur Spelling Variations", "Risek 20mg available hai?"),
    (60, "Medicine Names aur Spelling Variations", "Risek 40 ki sale ka record dikhao."),
    (61, "Medicine Names aur Spelling Variations", "Ponstan Forte ka stock check karna."),
    (62, "Medicine Names aur Spelling Variations", "Nuberol Forte ka rate kitna laga hua hai?"),
    (63, "Medicine Names aur Spelling Variations", "Arinac Forte ka koi batch expire to nahi ho raha?"),
    (64, "Medicine Names aur Spelling Variations", "Glucophage 500 ki pichlay mahine sale kitni thi?"),
    (65, "Medicine Names aur Spelling Variations", "Concor 5mg ki kitni tablets baqi hain?"),
    (66, "Medicine Names aur Spelling Variations", "Panadol aur Panadol Extra ki sale alag alag batao."),
    (67, "Medicine Names aur Spelling Variations", "Augmenten naam se koi item hai ya Augmentin?"),
    (68, "Medicine Names aur Spelling Variations", "Brufan likha hua ho to Brufen ka record milta hai?"),
    (69, "Medicine Names aur Spelling Variations", "Paracetamol naam wali tamam items dikhao."),
    (70, "Medicine Names aur Spelling Variations", "Omeprazole ki mukhtalif brands ki quantity batao."),

    # Adhooray aur Ambiguous Sawal (71-90)
    (71, "Adhooray aur Ambiguous Sawal", "Aaj ka hisaab?"),
    (72, "Adhooray aur Ambiguous Sawal", "Kitna bana?"),
    (73, "Adhooray aur Ambiguous Sawal", "Kal wala record dikhao."),
    (74, "Adhooray aur Ambiguous Sawal", "Woh bukhar wali goli kitni hai?"),
    (75, "Adhooray aur Ambiguous Sawal", "Pichli dafa jo dawa mangwai thi us ka kya scene hai?"),
    (76, "Adhooray aur Ambiguous Sawal", "Is ka rate batao."),
    (77, "Adhooray aur Ambiguous Sawal", "Woh 500mg wali kitni biki?"),
    (78, "Adhooray aur Ambiguous Sawal", "Pichlay mahine se zyada hai ya kam?"),
    (79, "Adhooray aur Ambiguous Sawal", "Stock ka kya haal hai?"),
    (80, "Adhooray aur Ambiguous Sawal", "Kaun si dawa chal rahi hai?"),
    (81, "Adhooray aur Ambiguous Sawal", "Woh supplier ka kitna baqi hai?"),
    (82, "Adhooray aur Ambiguous Sawal", "Sab se zyada kis ka hai?"),
    (83, "Adhooray aur Ambiguous Sawal", "Us brand ka report nikaal do."),
    (84, "Adhooray aur Ambiguous Sawal", "Kitni bach gayi hain?"),
    (85, "Adhooray aur Ambiguous Sawal", "Woh kal wali entry kahan hai?"),
    (86, "Adhooray aur Ambiguous Sawal", "Profit batao, lekin sirf asli wala."),
    (87, "Adhooray aur Ambiguous Sawal", "Jo jaldi khatam ho rahi hai woh batao."),
    (88, "Adhooray aur Ambiguous Sawal", "Is haftay wala compare kar do."),
    (89, "Adhooray aur Ambiguous Sawal", "Woh neeli packing wali tablet available hai?"),
    (90, "Adhooray aur Ambiguous Sawal", "Mujhe sirf important cheezen bata do."),

    # Mixed aur Follow-up Style (91-100)
    (91, "Mixed aur Follow-up Style", "Pehle Panadol ki sale batao, phir usi ka stock."),
    (92, "Mixed aur Follow-up Style", "Kal ki sale mein se returns hata kar total do."),
    (93, "Mixed aur Follow-up Style", "Is mahine top five dawaiyan aur unki quantities batao."),
    (94, "Mixed aur Follow-up Style", "Pichlay haftay ki purchase supplier wise dikhao, sab se bari pehle."),
    (95, "Mixed aur Follow-up Style", "Jo medicines 30 din mein expire hongi unki total value bhi batao."),
    (96, "Mixed aur Follow-up Style", "Panadol ki sirf cash wali sale dikhao."),
    (97, "Mixed aur Follow-up Style", "Is month antibiotics ki sale daily breakdown mein do."),
    (98, "Mixed aur Follow-up Style", "Aaj ke bills mein sab se bara bill kitne ka tha?"),
    (99, "Mixed aur Follow-up Style", "September mein jo dawa sab se zyada biki uska October stock batao."),
    (100, "Mixed aur Follow-up Style", "Kam stock wali dawaiyan dikhao, lekin sirf jo roz bikti hain."),
]


def evaluate_target(target_name: str, file_ids: List[str]) -> List[Dict[str, Any]]:
    results = []
    print(f"\n==================================================")
    print(f"RUNNING 100 QUESTIONS ON TARGET: {target_name}")
    print(f"==================================================")

    for qid, category, qtext in QUESTIONS:
        req = SimpleNamespace(
            file_ids=file_ids,
            source_files=[],
            session_id=f"bench_{target_name}_{qid}",
            domain="pharmacy"
        )
        t0 = time.time()
        try:
            res = answer(qtext, req)
            duration = round(time.time() - t0, 3)
            status = res.get('values', {}).get('status', 'unknown')
            answer_text = res.get('answer', '')
            reasons = res.get('values', {}).get('execution', {}).get('reasons', [])

            if status == 'answer':
                behavior = 'ANSWER_CALCULATED'
            elif status == 'clarify':
                behavior = 'CLARIFICATION_REQUESTED'
            elif status in {'unsupported', 'unavailable', 'blocked'}:
                behavior = 'DATA_MISSING_OR_UNSUPPORTED'
            else:
                behavior = status.upper()

            turn2_text = None
            turn2_status = None
            # Follow-up on multi-choice clarification (Option 1)
            if status == 'clarify' and any(r in reasons for r in ['sales_definition', 'purchase_definition', 'product_sales_definition']):
                try:
                    res2 = answer('1', req)
                    turn2_status = res2.get('values', {}).get('status')
                    if turn2_status == 'answer':
                        turn2_text = res2.get('answer', '')
                        behavior = 'CLARIFIED_THEN_CALCULATED'
                except Exception:
                    pass

            print(f"[{qid:03d}] [{category[:12]}] {behavior:26} ({duration:.2f}s) -> {qtext[:45]}...")

            results.append({
                'id': qid,
                'category': category,
                'question': qtext,
                'status': status,
                'behavior': behavior,
                'reasons': reasons,
                'duration': duration,
                'answer_preview': answer_text[:200].replace('\n', ' '),
                'turn2_answer': turn2_text
            })
        except Exception as exc:
            duration = round(time.time() - t0, 3)
            print(f"[{qid:03d}] [{category[:12]}] ERROR ({duration:.2f}s): {exc}")
            results.append({
                'id': qid,
                'category': category,
                'question': qtext,
                'status': 'error',
                'behavior': 'EXCEPTION',
                'error': str(exc),
                'duration': duration
            })

    return results


def main():
    # 1. Evaluate PharmacyPOS (Connected MSSQL DB)
    pos_results = evaluate_target("PharmacyPOS (MSSQL)", ["PharmacyPOS"])

    # 2. Evaluate pharmacy_sales.xlsx (Uploaded Excel File)
    excel_results = evaluate_target("pharmacy_sales.xlsx (Excel)", ["file_219449bf6349"])

    # Save summary report
    output_path = os.path.join(os.path.dirname(__file__), '100_questions_benchmark_results.json')
    with open(output_path, 'w', encoding='utf-8') as f:
        json.dump({'pos': pos_results, 'excel': excel_results}, f, ensure_ascii=False, indent=2)

    print(f"\nBenchmark completed! Full output saved to {output_path}")


if __name__ == '__main__':
    main()
