"""Frozen bilingual scenarios for deciding whether commerce intent needs an adapter."""

import argparse
import csv
from dataclasses import asdict
import hashlib
import json
from pathlib import Path

import pandas as pd

from scripts.benchmark_commerce_router import Case, cases, fresh_cases, run
from scripts.commerce_new_layouts import new_cases


def fixtures():
    def mapped(name, columns, rows, grain, store="cedar-web", currency="USD"):
        return pd.DataFrame(rows, columns=list(columns)).rename(columns=columns).assign(
            file_id=name, source_file=f"{name}.csv", source_row=range(2, len(rows) + 2),
            record_grain=grain, store_id=store, currency=currency,
        )

    lines = mapped("fulfilment-items", {
        "BasketRef": "order_id", "ItemSeq": "line_id", "Accepted": "date", "ShipNation": "customer_country",
        "Collection": "category", "Acquisition": "traffic_source", "Pieces": "quantity",
        "MerchSubtotal": "sale_amount", "ClearingState": "payment_status",
    }, [
        ("00061", "1", "2025-06-30", "Kenya", "Lighting", "Email", 2, 70, "paid"),
        ("00061", "2", "2025-06-30", "Kenya", "Decor", "Email", 1, 30, "paid"),
        ("00062", "1", "2025-07-02", "Kenya", "Lighting", "Email", 3, 90, "paid"),
        ("00063", "1", "2025-07-12", "Kenya", "Decor", "Affiliate", 5, 120, "paid"),
        ("00064", "1", "2025-07-23", "Ghana", "Lighting", "Email", 4, 150, "paid"),
        ("00065", "1", "2025-08-04", "Kenya", "Lighting", "Affiliate", 2, 110, "paid"),
        ("00066", "1", "2025-08-28", "Ghana", "Decor", "Email", 1, 60, "paid"),
        ("00067", "1", "2025-09-30", "Kenya", "Decor", "Email", 2, 40, "paid"),
        ("00068", "1", "2025-10-01", "Ghana", "Lighting", "Email", 20, 900, "paid"),
        ("00069", "1", "2025-08-29", "Kenya", "Lighting", "Email", 99, 999, "cancelled"),
    ], "order_line")
    credits = mapped("merchant-credits", {
        "BasketLink": "order_id", "VoucherKey": "refund_id", "ClearedAt": "refund_date",
        "ReturnedMoney": "refund_amount", "ItemCredit": "merchandise_refund_amount",
    }, [
        ("00061", "KX-51", "2025-07-03", 25, 20),
        ("00062", "KX-52", "2025-08-02", 40, 40),
        ("00063", "KX-53", "2025-08-15", 30, 25),
        ("00065", "KX-54", "2025-09-20", 15, 15),
    ], "refund_event")
    credits["date"] = credits["refund_date"]
    credits["unallocated_order_refund_amount"] = credits["refund_amount"] - credits["merchandise_refund_amount"]
    stock = mapped("depot-audit", {
        "TagText": "product_sku", "OptionRef": "variant_id", "Depot": "location_id",
        "MeasuredAt": "observed_at", "Counted": "stock_qty",
    }, [
        ("006", "OP-61", "A", "2025-08-14", 20),
        ("006", "OP-61", "A", "2025-08-20", 12),
        ("006", "OP-61", "B", "2025-08-21", 4),
        ("006", "OP-62", "A", "2025-08-21", 5),
    ], "inventory_observation")
    kiosk = mapped("kiosk-shifts", {
        "SlipToken": "order_id", "BusinessDay": "date", "Market": "customer_country",
        "RecordedTotal": "sale_amount", "Settlement": "payment_status",
    }, [("00061", "2025-08-08", "Kenya", 500, "paid"), ("00071", "2025-08-09", "Ghana", 100, "paid")],
        "order_header", store="cedar-kiosk", currency="GBP")
    return {frame.file_id.iloc[0]: frame for frame in (lines, credits, stock, kiosk)}


def holdout():
    orders = ("fulfilment-items",)
    cash = (*orders, "merchant-credits")
    inventory = ("depot-audit",)
    kiosk = ("kiosk-shifts",)
    july, august = {"year": 2025, "month": 7}, {"year": 2025, "month": 8}
    q3 = {"date_from": "2025-07-01", "date_to": "2025-09-30"}
    kenya = (("customer_country", "kenya"),)
    ghana = (("customer_country", "ghana"),)
    email = (("traffic_source", "email"),)
    rev = "commerce_revenue"
    refund = "total_refunds_ecom"
    units = "commerce_units"
    base = ('Report July 2025 revenue for country "Kenya".', 'July 2025 ki country "Kenya" wali aamdani batao.')
    refund_base = ("In August 2025, show the total by refund date.", "August 2025 mein refund date ke mutabiq total bata dein.")
    return [
        Case("H01", "refund basis", "How much money left us in August 2025 for refunds, using the actual refund date?",
             "August 2025 mein refund date ke hisaab se kitni cash wapas gayi?", refund, 70, cash,
             dict(august, options={"date_basis": "refund_date"}), unit="USD"),
        Case("H02", "refund basis", "Count the refund dollars against the July 2025 order cohort.",
             "July 2025 ki order cohort se judi refund raqam kitni hai?", refund, 70, cash,
             dict(july, options={"date_basis": "order_cohort"}), unit="USD"),
        Case("H03", "refund basis", "For purchases made in August 2025, how much money did we send back to shoppers?",
             "August 2025 mein khareedi gayi cheezon par buyers ko kul kitne paise lautaye?", refund, 15, cash,
             dict(august, options={"date_basis": "order_cohort"}), unit="USD"),
        Case("H04", "follow-up", "Use the order date basis for those same August orders.",
             "Ussi August ka order date basis laga dein.", refund, 15, cash,
             dict(august, options={"date_basis": "order_cohort"}), context=refund_base, unit="USD"),
        Case("H05", "follow-up", "What about August 2025?", "August 2025 wala bhi bata dein?",
             rev, 110, orders, august, selectors=kenya, context=base, unit="USD"),
        Case("H06", "follow-up", 'And for country "Ghana"?', 'Aur country "Ghana" ke liye?',
             rev, 150, orders, july, selectors=ghana, context=base, unit="USD"),
        Case("H07", "follow-up", 'Keep July, but swap the country to "Ghana".',
             'July rehne do, mulk "Ghana" kar dein.', rev, 150, orders, july, selectors=ghana, context=base, unit="USD"),
        Case("H08", "scope and evidence", "How about July 2025?", "Aur July 2025 mein?",
             refund, None, kiosk, dict(july, options={"date_basis": "refund_date"}),
             context=refund_base, prior_scope=cash, reason=r"event date|refund evidence"),
        Case("H09", "ranking and filters", 'Rank the top 2 categories by units in Q3 2025 for country "Kenya".',
             'Q3 2025 mein country "Kenya" ki categories units ke mutabiq top 2 dikhao.',
             units, 7, orders, q3, group="category", rank="desc", limit=2, selectors=kenya,
             breakdown=(("Decor", 7), ("Lighting", 5)), unit="units"),
        Case("H10", "ranking and filters", 'For Q3 2025, which category earned least through channel "Email"?',
             'Q3 2025 mein channel "Email" ki sab se kam aamdani wali category kaunsi thi?',
             rev, 100, orders, q3, group="category", rank="asc", limit=1, selectors=email,
             breakdown=(("Decor", 100),), unit="USD"),
        Case("H11", "ranking and filters", 'In Q3 2025, rank categories by units for country "Kenya" and channel "Email", highest to lowest.',
             'Q3 2025 mein country "Kenya" aur channel "Email" ki categories units par zyada se kam rank karo.',
             units, 3, orders, q3, group="category", rank="desc", limit=20, selectors=(*kenya, *email),
             breakdown=(("Lighting", 3), ("Decor", 2)), unit="units"),
        Case("H12", "ranking and filters", 'Which category led by revenue in August 2025 for country "Kenya"?',
             'August 2025 mein country "Kenya" ki aamdani mein kaunsi category pehle number par thi?',
             rev, 110, orders, august, group="category", rank="desc", limit=1, selectors=kenya,
             breakdown=(("Lighting", 110),), unit="USD"),
        Case("H13", "exact identity", "How many pieces are still in the depot for product code 006?",
             "Product code 006 ka depot mein stock kitna bacha hai?",
             "ecommerce_sku_lookup", None, inventory, lookup="SKU 006", reason=r"multiple variants"),
        Case("H14", "exact identity", "What is the latest stock for variant OP-61 across its depots?",
             "Variant OP-61 ke tamam depots ka latest stock kitna hai?",
             "ecommerce_sku_lookup", 16, inventory, lookup="variant OP-61", unit="units"),
        Case("H15", "exact identity", "What money was refunded on order #00061 in the selected ledger?",
             "Selected ledger mein order #00061 par kitna refund mila?",
             "ecommerce_order_lookup", 25, cash, lookup="order #00061", unit="USD"),
        Case("H16", "exact identity", "Look up stock for item code 6.",
             "Item code 6 ka stock dekh kar batao.", "ecommerce_sku_lookup", None, inventory,
             lookup="SKU 6", reason=r"not found"),
        Case("H17", "scope and evidence", "What was the recorded revenue across the selected sources in August 2025?",
             "August 2025 mein selected sources ki recorded aamdani kitni thi?", rev, None,
             (*orders, *kiosk), august, reason=r"mixed currencies"),
        Case("H18", "scope and evidence", 'For country "Kenya", report recorded profit in August 2025.',
             'August 2025 mein country "Kenya" ka recorded munafa bata dein.',
             "commerce_reported_profit", None, kiosk, august, selectors=kenya, reason=r"reported profit"),
        Case("H19", "sales controls", "Give the August 2025 average order value.",
             "August 2025 mein order ki average value kya thi?", "average_order_value_ecom", 85,
             orders, august, unit="USD"),
        Case("H20", "sales controls", 'How many units sold through channel "Email" in Q3 2025?',
             'Q3 2025 mein channel "Email" se kitne units bike?', units, 10,
             orders, q3, selectors=email, unit="units"),
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("training_csv", type=Path)
    parser.add_argument("--freeze-only", action="store_true")
    args = parser.parse_args()
    scenarios, frames = holdout(), fixtures()
    normalize = lambda text: " ".join(text.casefold().split()).rstrip("?.!")
    utterances = lambda suite: {normalize(q) for case in suite for q in (case.en, case.ur, *case.context)}
    with args.training_csv.open(encoding="utf-8-sig", newline="") as source:
        excluded = {normalize(row["question"]) for row in csv.DictReader(source)}
    excluded |= utterances([*cases(), *fresh_cases(), *new_cases()])
    held_out = utterances(scenarios)
    if duplicates := held_out & excluded:
        parser.error(f"Exact overlap: {sorted(duplicates)}")
    manifest = json.dumps({"cases": [asdict(case) for case in scenarios],
                           "fixtures": {name: frame.to_dict("records") for name, frame in frames.items()}},
                          ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8")
    manifest_path = args.output.with_name("adapter_holdout_frozen.json")
    if args.freeze_only:
        with manifest_path.open("xb") as output:
            output.write(manifest)
    elif manifest != manifest_path.read_bytes():
        parser.error("Fixture or question changes since freeze")
    print(f"Frozen SHA256 {hashlib.sha256(manifest).hexdigest()}; zero exact overlaps among {len(held_out)} utterances",
          flush=True)
    if not args.freeze_only:
        outcomes = run(scenarios, frames)
        args.output.write_text(json.dumps(outcomes, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        for key in ("intent", "evidence_handling", "calculation", "reference_abstention", "end_to_end", "scope_isolation"):
            applicable = [row[key] for row in outcomes if row[key] is not None]
            print(f"{key}: {sum(applicable)}/{len(applicable)}")


if __name__ == "__main__":
    main()
