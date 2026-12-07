from pathlib import Path

from app.analytics.commerce_queries import parse_commerce_intent
from app.analytics.domains.ecommerce import analyze_ecommerce_question
from app.analytics.filters import KPIFilters
from app.analytics.pharmacy_flat_ledger import answer_flat_pharmacy_ledger
from app.analytics.pharmacy_intelligence import answer_pharmacy_business_question
from app.connectors.csv_excel import CSVConnector
from app.schema.domain import get_domain_pack
from app.schema.mapper import apply_mapping, map_headers


SAMPLES = Path(__file__).resolve().parents[2] / "data" / "samples"


def load_sample(filename, domain):
    raw = CSVConnector(str(SAMPLES / filename)).fetch()
    headers = [column for column in raw if column not in ("source_row", "source_connector")]
    return apply_mapping(raw, map_headers(headers, get_domain_pack(domain)), domain=domain)


def test_pharmacy_sales_and_expired_stock_use_correct_quantities():
    records = load_sample("sample_pharmacy_pos.csv", "pharmacy")
    sales = answer_flat_pharmacy_ledger("What is our total revenue from sales?", records)
    expiry = answer_pharmacy_business_question(
        "What is the value of already expired stock as of 2026-12-04?",
        records,
        {"as_of": "2026-12-04"},
    )
    assert sales["values"]["total_sales"] == 25_500
    assert expiry["values"]["expired_units"] == 14
    assert expiry["values"]["expired_purchase_value"] == 1_890
    assert expiry["source_rows"]


def test_ecommerce_net_sales_and_missing_order_preempt_generic_metrics():
    records = load_sample("sample_ecommerce_orders.csv", "ecommerce")
    questions = ("What is our net sales revenue?", "Show order details for ORD-99999.")
    assert all(parse_commerce_intent(question) is None for question in questions)
    net_sales, lookup = (
        analyze_ecommerce_question(question, records, KPIFilters()) for question in questions
    )
    assert (net_sales.key, net_sales.value) == ("ecommerce_net_sales", 1604)
    assert (lookup.key, lookup.status) == ("ecommerce_order_lookup", "unavailable")
    assert "ORD-99999" in lookup.reason
