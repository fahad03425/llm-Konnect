import pandas as pd
import pytest
from app.schema.domain import registry, get_domain_pack
from app.schema.mapper import suggest_mapping
from app.schema.normalize import apply_mapping
from app.schema.ecommerce import EcommerceDomainPack


def test_ecommerce_pack_registered():
    pack = get_domain_pack("ecommerce")
    assert pack is not None
    assert pack.name == "ecommerce"
    assert "sale_amount" in pack.extra_fields
    assert "product_sku" in pack.extra_fields
    assert "refund_amount" in pack.extra_fields
    assert "rating" in pack.extra_fields


def test_ecommerce_schema_mapping_shopify_headers():
    pack = get_domain_pack("ecommerce")
    
    # Real Shopify export style column names
    raw_df = pd.DataFrame({
        "Order ID": ["#1001", "#1002"],
        "Lineitem sku": ["SKU-001", "SKU-002"],
        "Lineitem name": ["Wireless Earbuds", "Phone Case"],
        "Lineitem quantity": [1, 2],
        "Lineitem price": [49.99, 15.00],
        "Customer Email": ["john@example.com", "jane@example.com"],
        "Shipping City": ["Seattle", "Austin"],
        "Financial Status": ["paid", "paid"]
    })
    
    proposal = suggest_mapping(
        columns=list(raw_df.columns),
        sample_rows=raw_df.to_dict(orient="records"),
        domain_pack=pack
    )
    mapping = {
        s.source_column: s.canonical_field
        for s in proposal.suggestions
        if s.canonical_field is not None
    }
    
    mapped_df = apply_mapping(raw_df, mapping, domain="ecommerce")
    
    assert "order_id" in mapped_df.columns
    assert "product_sku" in mapped_df.columns
    assert "product_name" in mapped_df.columns
    assert "quantity" in mapped_df.columns
    assert "customer_email" in mapped_df.columns
    assert "shipping_city" in mapped_df.columns
    assert "payment_status" in mapped_df.columns


def test_ecommerce_row_to_text_generation():
    pack = get_domain_pack("ecommerce")
    row = {
        "order_id": "1055",
        "order_date": "2026-04-10",
        "product_name": "Premium Leather Wallet",
        "product_sku": "WAL-LTH-BLK",
        "category": "Accessories",
        "quantity": 1,
        "sale_amount": 75.0,
        "customer_name": "Alex Smith",
        "rating": 5,
        "review_text": "Top quality leather, fast shipping!"
    }
    
    text = pack.row_to_text(row)
    assert "Order: #1055" in text
    assert "Product: Premium Leather Wallet" in text
    assert "SKU: WAL-LTH-BLK" in text
    assert "Total: $75.0" in text
    assert "Customer: Alex Smith" in text
    assert "Rating: ★5" in text
    assert "Review: Top quality leather, fast shipping!" in text


@pytest.mark.parametrize("headers", [
    ["product_price", "discount_percent", "discounted_price", "shipping_cost", "shipping_fee",
     "revenue", "profit", "gross_profit", "net_profit", "customer_country", "traffic_source", "is_returned"],
    ["Price Per Unit", "Discount (%)", "Price After Discount", "Carrier Cost", "Delivery Fee",
     "Line Revenue", "Profit Amount", "Gross Profit Amount", "Net Profit Amount", "Buyer Country", "UTM Source", "Return Flag"],
    ["ProductPrice", "Percent-Off", "NetUnitPrice", "Freight-Cost", "Freight-Charge",
     "SalesRevenue", "LineProfit", "GrossEarnings", "NetEarnings", "CustomerCountryCode", "ReferralSource", "ItemReturned"],
])
def test_commerce_header_variants_preserve_financial_meanings(headers):
    roles = [
        "unit_price", "discount_pct", "discounted_unit_price", "shipping_cost", "shipping_amount",
        "sale_amount", "reported_profit", "reported_gross_profit", "reported_net_profit",
        "customer_country", "traffic_source", "is_returned",
    ]
    values = ["125.00", "20%", "100.00", "7.50", "9.00", "200.00", "-3.25",
              "25.00", "18.00", "GB", "Organic Search", "no"]
    rows = [dict(zip(headers, values))]
    proposal = suggest_mapping(headers, rows, get_domain_pack("ecommerce"))
    mapping = {s.source_column: s.canonical_field for s in proposal.suggestions if s.canonical_field}
    assert mapping == dict(zip(headers, roles))

    frame = apply_mapping(pd.DataFrame(rows), mapping, domain="ecommerce")
    assert frame[roles[:9]].iloc[0].tolist() == [125, 20, 100, 7.5, 9, 200, -3.25, 25, 18]
    assert frame[["customer_country", "traffic_source", "is_returned"]].iloc[0].tolist() == [
        "GB", "Organic Search", False,
    ]
    assert {"discount_amount", "refund_amount", "cost_per_item", "shipping_country"}.isdisjoint(frame)


@pytest.mark.parametrize(("values", "expected"), [
    (["10%", "20%"], "discount_pct"),
    (["10.00", "20.00"], "discount"),
    (["10%", "20.00"], None),
])
def test_commerce_generic_discount_requires_consistent_units(values, expected):
    proposal = suggest_mapping(
        ["Discount"], [{"Discount": value} for value in values], get_domain_pack("ecommerce"),
    )
    assert proposal.suggestions[0].canonical_field == expected


def test_commerce_ambiguous_financial_headers_remain_unmapped():
    columns = ["Forecast Profit", "Carrier Profit", "Shipping Markup", "Unknown Margin %", "Cost Allocation"]
    proposal = suggest_mapping(columns, [], get_domain_pack("ecommerce"))
    assert all(s.canonical_field is None for s in proposal.suggestions)
