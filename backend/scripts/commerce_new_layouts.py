"""Independent mapped export fixtures and hand-calculated commerce expectations."""

import pandas as pd

from scripts.benchmark_commerce_router import Case


def new_sources():
    def mapped(name, mapping, rows, grain, store="north-harbour", currency="EUR"):
        return pd.DataFrame(rows, columns=list(mapping)).rename(columns=mapping).assign(
            store_id=store, currency=currency, record_grain=grain, file_id=name,
            source_file=f"{name}.csv", source_row=range(2, len(rows) + 2),
        )

    sales = mapped("dispatch-ledger", {
        "ReceiptToken": "order_id", "EntryOrdinal": "line_id", "AcceptedDay": "date",
        "MarketISO": "customer_country", "MerchClass": "category", "RetailCode": "product_sku",
        "MerchKey": "variant_id", "ShippedPieces": "quantity", "MerchValue": "sale_amount",
        "CardState": "payment_status",
    }, [
        ("0101", "a", "2025-01-31", "Ireland", "Bags", "009", "MV-801", 2, 60, "paid"),
        ("0101", "b", "2025-01-31", "Ireland", "Straps", "031", "MV-803", 1, 30, "paid"),
        ("0102", "a", "2025-02-01", "Netherlands", "Bags", "009", "MV-802", 3, 150, "paid"),
        ("0103", "a", "2025-02-12", "Ireland", "Straps", "031", "MV-803", 2, 40, "paid"),
        ("0104", "a", "2025-02-28", "Ireland", "Bags", "009", "MV-801", 1, 70, "paid"),
        ("0105", "a", "2025-03-01", "Netherlands", "Straps", "031", "MV-803", 5, 100, "paid"),
        ("0106", "a", "2025-03-20", "Netherlands", "Bags", "009", "MV-802", 2, 130, "paid"),
        ("0107", "a", "2025-03-25", "Ireland", "Bags", "009", "MV-801", 4, 200, "cancelled"),
        ("0108", "a", "2025-04-01", "Ireland", "Bags", "009", "MV-801", 8, 500, "paid"),
    ], "order_line")
    refunds = mapped("settlement-adjustments", {
        "CheckoutRef": "order_id", "CreditToken": "refund_id", "BookedOn": "refund_date",
        "PaidOut": "refund_amount", "GoodsPortion": "merchandise_refund_amount",
    }, [
        ("0101", "CR-701", "2025-02-04", 25, 20), ("0103", "CR-702", "2025-02-23", 10, 10),
        ("0102", "CR-703", "2025-03-02", 40, 35),
    ], "refund_event")
    other_refunds = mapped("terminal-reversals", {
        "OriginalReceipt": "order_id", "ReversalKey": "refund_id", "TransferDay": "refund_date",
        "CashCredit": "refund_amount", "InventoryCredit": "merchandise_refund_amount",
    }, [("0104", "CR-704", "2025-03-19", 15, 15), ("0106", "CR-705", "2025-04-02", 30, 30)], "refund_event")
    for frame in (refunds, other_refunds):
        frame["date"] = frame["refund_date"]
        frame["unallocated_order_refund_amount"] = frame["refund_amount"] - frame["merchandise_refund_amount"]
    stock = mapped("cycle-check", {
        "ShelfBarcode": "product_sku", "OptionToken": "variant_id", "DepotBay": "location_id",
        "Inspected": "date", "FreePieces": "stock_qty",
    }, [
        ("009", "MV-801", "A", "2025-03-15", 9), ("009", "MV-801", "A", "2025-03-31", 6),
        ("009", "MV-802", "A", "2025-03-31", 14), ("031", "MV-803", "B", "2025-03-31", 7),
    ], "inventory_observation")
    outlet = mapped("popup-tender", {
        "TillKey": "order_id", "Cleared": "date", "DeliveryMarket": "customer_country",
        "TicketAmount": "sale_amount", "SettlementFlag": "payment_status",
    }, [("0101", "2025-02-06", "Ireland", 500, "paid"), ("0120", "2025-03-02", "Ireland", 20, "paid")],
        "order_header", store="south-popup", currency="GBP")
    return {frame["file_id"].iloc[0]: frame for frame in (sales, refunds, other_refunds, stock, outlet)}


def new_cases():
    sales = ("dispatch-ledger",)
    all_cash = (*sales, "settlement-adjustments", "terminal-reversals")
    stock = ("cycle-check",)
    popup = ("popup-tender",)
    feb = {"year": 2025, "month": 2}
    mar = {"year": 2025, "month": 3}
    q1 = {"date_from": "2025-01-01", "date_to": "2025-03-31"}
    ie = (("customer_country", "ireland"),)
    nl = (("customer_country", "netherlands"),)
    bags = (("category", "bags"),)
    context = ('What revenue was recorded for country "Ireland" in February 2025?',
               'February 2025 mein country "Ireland" ki aamdani kitni thi?')
    cash_context = ("Report the February 2025 cash refunds by refund date.",
                    "February 2025 mein refund date ke hisaab se cash refunds batao.")
    return [
        Case("L01", "refund basis", "What cash went back to buyers by refund date in February 2025?",
             "February 2025 mein refund date ke mutabiq buyers ko kitni raqam wapas hui?",
             "total_refunds_ecom", 35, all_cash, dict(feb, options={"date_basis": "refund_date"}), unit="EUR"),
        Case("L02", "refund basis", "What did we refund on orders placed in February 2025, by order date?",
             "February 2025 ke orders par order date ke mutabiq refund kitna bana?",
             "total_refunds_ecom", 65, all_cash, dict(feb, options={"date_basis": "order_cohort"}), unit="EUR"),
        Case("L03", "refund basis", "By effective refund date, total the March 2025 refunds.",
             "March 2025 mein effective refund date ke hisaab se refund jor kar batao.",
             "total_refunds_ecom", 55, all_cash, dict(mar, options={"date_basis": "refund_date"}), unit="EUR"),
        Case("L04", "refund basis", "How much did we reimburse for the orders booked in March 2025?",
             "March 2025 mein jo orders book hue thay un ki kitni raqam wapas ki?",
             "total_refunds_ecom", 30, all_cash, dict(mar, options={"date_basis": "order_cohort"}), unit="EUR"),
        Case("L05", "follow-up", "And for the Netherlands?", "Aur Netherlands ke liye?",
             "commerce_revenue", 150, sales, feb, selectors=nl, context=context, unit="EUR"),
        Case("L06", "follow-up", "How about Q1 2025?", "Aur Q1 2025 mein?",
             "commerce_revenue", 200, sales, q1, selectors=ie, context=context, unit="EUR"),
        Case("L07", "follow-up", "Same month, use order date instead.", "Ussi mahinay ke liye order date use karo.",
             "total_refunds_ecom", 65, all_cash, dict(feb, options={"date_basis": "order_cohort"}),
             context=cash_context, unit="EUR"),
        Case("L08", "follow-up", "And for March 2025?", "Aur March 2025 mein?",
             "total_refunds_ecom", 55, all_cash, dict(mar, options={"date_basis": "refund_date"}),
             context=cash_context, unit="EUR"),
        Case("L09", "scope change", "How about March 2025?", "March 2025 ka kya?",
             "total_refunds_ecom", None, popup, dict(mar, options={"date_basis": "refund_date"}),
             context=cash_context, prior_scope=all_cash, reason=r"event date|refund evidence"),
        Case("L10", "ranking", 'For country "Netherlands", which category led by revenue in Q1 2025?',
             'Q1 2025 mein country "Netherlands" ki kis category ki aamdani sab se zyada thi?',
             "commerce_revenue", 280, sales, q1, group="category", rank="desc", limit=1,
             selectors=nl, breakdown=(("Bags", 280),), unit="EUR"),
        Case("L11", "ranking", 'For category "Bags", rank the top 2 countries by units sold in Q1 2025.',
             'Q1 2025 mein category "Bags" ke top 2 mulk units sold ke mutabiq batao.',
             "commerce_units", 5, sales, q1, group="customer_country", rank="desc", limit=2,
             selectors=bags, breakdown=(("Netherlands", 5), ("Ireland", 3)), unit="units"),
        Case("L12", "ranking", "Which country recorded the least revenue in February 2025?",
             "February 2025 mein kis mulk ki aamdani sab se kam thi?",
             "commerce_revenue", 110, sales, feb, group="customer_country", rank="asc", limit=1,
             breakdown=(("Ireland", 110),), unit="EUR"),
        Case("L13", "ranking", 'Show the lowest-revenue category for country "Ireland" in February 2025.',
             'February 2025 mein country "Ireland" ki kis category ki aamdani sab se kam rahi?',
             "commerce_revenue", 40, sales, feb, group="category", rank="asc", limit=1,
             selectors=ie, breakdown=(("Straps", 40),), unit="EUR"),
        Case("L14", "ranking", "Rank February 2025 categories from most to fewest units sold.",
             "February 2025 ki categories units sold ke hisaab se zyada se kam rank karo.",
             "commerce_units", 4, sales, feb, group="category", rank="desc", limit=20,
             breakdown=(("Bags", 4), ("Straps", 2)), unit="units"),
        Case("L15", "identity", "How many units are on hand for item code 009?",
             "Item code 009 ka stock kitna hai?",
             "ecommerce_sku_lookup", None, stock, reason=r"multiple variants", lookup="SKU 009"),
        Case("L16", "identity", "How much on-hand stock is recorded for variant MV-801?",
             "Variant MV-801 ka latest stock kitna hai?",
             "ecommerce_sku_lookup", 6, stock, lookup="variant MV-801"),
        Case("L17", "identity", "What on-hand inventory is recorded under product code 9?",
             "Product code 9 ka inventory stock kitna hai?",
             "ecommerce_sku_lookup", None, stock, reason=r"not found", lookup="SKU 9"),
        Case("L18", "identity", "What was the refund on order #0101?",
             "Order #0101 par refund kitna mila?",
             "ecommerce_order_lookup", 25, all_cash, lookup="order #0101", unit="EUR"),
        Case("L19", "identity", "How much money went back on order #0101?",
             "Order #0101 ka total refund kitna tha?",
             "ecommerce_order_lookup", None, (*all_cash, *popup), lookup="order #0101",
             reason=r"multiple stores"),
        Case("L20", "missing evidence", "Give me the reported profit in February 2025 for country Ireland.",
             'February 2025 mein country "Ireland" ka reported munafa kitna hai?',
             "commerce_reported_profit", None, popup, feb, selectors=ie, reason=r"reported profit"),
        Case("L21", "missing evidence", "What cash was refunded by refund date in February 2025?",
             "February 2025 mein refund date ke mutabiq cash refund kitna tha?",
             "total_refunds_ecom", None, popup, dict(feb, options={"date_basis": "refund_date"}),
             reason=r"event date|refund evidence"),
        Case("L22", "missing evidence", "How much revenue was recorded across the selected stores in February 2025?",
             "February 2025 mein selected stores ki total revenue kitni thi?",
             "commerce_revenue", None, (*sales, *popup), feb, reason=r"mixed currencies"),
        Case("L23", "AOV contract", "What was the average order value in February 2025?",
             "February 2025 mein AOV kitna tha?",
             "average_order_value_ecom", 86.67, sales, feb, unit="EUR"),
        Case("L24", "AOV contract", 'Show the AOV for country "Ireland" in Q1 2025.',
             'Q1 2025 mein country "Ireland" ka AOV kitna tha?',
             "average_order_value_ecom", 66.67, sales, q1, selectors=ie, unit="EUR"),
    ]
