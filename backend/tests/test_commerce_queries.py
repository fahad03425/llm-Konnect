"""Held-out phrasing and source-grain regressions for commerce chat."""
import json
from unittest.mock import Mock

import pandas as pd
import pytest

from app.analytics.commerce_queries import execute_commerce_intent, parse_commerce_intent
from app.analytics.domains.ecommerce import total_refunds_ecom
from app.analytics.filters import KPIFilters
from app.language.roman_urdu import normalize_roman_urdu_intent
from app.rag.chat import RAGChat
from app.rag.models import ChatRequest
from app.rag.router import extract_filters


@pytest.fixture
def ledger():
    return pd.DataFrame({
        "order_id": ["0001", "0002", "0003", "0004"],
        "customer_id": ["buyer-a", "buyer-b", "buyer-a", "buyer-c"],
        "date": pd.to_datetime(["2025-12-14", "2026-01-03", "2026-01-20", "2026-02-01"]),
        "customer_country": ["New Zealand", "Japan", "New Zealand", "Japan"],
        "traffic_source": ["Affiliate", "Email", "Affiliate", "Email"],
        "payment_method": ["Bank Transfer", "Card", "Bank Transfer", "Bank Transfer"],
        "category": ["Outdoor", "Kitchen", "Outdoor", "Kitchen"],
        "product_id": ["0007", "0014", "0007", "0014"],
        "sale_amount": [100.0, 180.0, 50.0, 40.0],
        "reported_profit": [15.0, 40.0, 3.0, 2.0],
        "shipping_cost": [9.0, 4.0, 3.0, 2.0],
        "discount_pct": [5, 0, 30, 25],
        "quantity": [2, 1, 3, 1],
        "rating": [4.0, 5.0, 2.0, 3.0],
        "is_returned": [False, False, True, False],
        "currency": ["NZD"] * 4,
        "source_file": ["held-out.csv"] * 4,
        "source_row": [2, 3, 4, 5],
        "record_grain": ["order_header"] * 4,
    })


def execute(question, ledger):
    intent = parse_commerce_intent(normalize_roman_urdu_intent(question))
    assert intent is not None
    return execute_commerce_intent(intent, ledger, KPIFilters())


@pytest.mark.parametrize(("question", "metric", "value", "group"), [
    ("Rank countries by turnover, highest first", "revenue", 220, "Japan"),
    ("Kis mulk ki bikri sab se zyada thi?", "revenue", 220, "Japan"),
    ("Show revenue from channel \"Affiliate\"", "revenue", 150, None),
    ("Channel \"Affiliate\" se kitni bikri hui?", "revenue", 150, None),
    ("Which calendar month led by revenue?", "revenue", 230, "2026-01"),
    ("Delivery kharcha kitna hua?", "shipping_cost", 18, None),
    ("Sum the recorded profit", "reported_profit", 60, None),
    ("Total munafa kitna bana?", "reported_profit", 60, None),
    ("Rank countries by returned-order rate", "return_rate", 50, "New Zealand"),
    ("Kitne orders return huay?", "returned_orders", 1, None),
    ("Which payment method was most popular?", "orders", 3, "Bank Transfer"),
    ("Which traffic source has the most repeat buyers?", "repeat_customers", 1, "Affiliate"),
])
def test_unseen_phrasings(ledger, question, metric, value, group):
    result = execute(question, ledger)
    assert result.key == f"commerce_{metric}"
    assert result.is_available, result.reason
    assert result.value == value
    if group:
        assert result.breakdown[0]["group"] == group


def test_counts_orders_once_and_requires_consistent_return_flags(ledger):
    duplicate = ledger.iloc[[2]].copy()
    lines = pd.concat([ledger, duplicate], ignore_index=True)
    lines["record_grain"] = "order_line"
    assert execute("Count orders", lines).value == 4
    assert execute("What was the percentage of orders returned?", lines).value == 25
    lines.loc[4, "is_returned"] = False
    assert not execute("What was the percentage of orders returned?", lines).is_available
    assert not execute("What was our recorded shipping cost?", lines).is_available


def test_currency_and_refund_evidence(ledger):
    unknown = ledger.drop(columns="currency")
    assert execute("How much revenue did we record?", unknown).unit == "amount (currency unspecified)"
    ledger.loc[0, "currency"] = "EUR"
    assert not execute("How much revenue did we record?", ledger).is_available
    assert not total_refunds_ecom(ledger, KPIFilters()).is_available
    unknown["refund_amount"] = 0
    assert total_refunds_ecom(unknown, KPIFilters()).value == 0


def test_named_filters_fail_closed(ledger):
    result = execute('Show revenue from channel "Podcast"', ledger)
    assert not result.is_available
    assert "No selected records match" in result.reason


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize(("question", "group", "value"), [
    ("Which buyers spent the most money?", "buyer-b", 180),
    ("Kis mulk ki bikri sab se zyada thi?", "Japan", 220),
])
def test_commerce_chat_bypasses_legacy_purchase_lookup(ledger, monkeypatch, streaming, question, group, value):
    history = Mock()
    history.get_history.return_value = []
    monkeypatch.setattr("app.rag.chat.session_manager", history)
    chat = RAGChat()
    monkeypatch.setattr(chat, "_customer_purchase_rag", Mock(side_effect=AssertionError("Legacy purchase route")))
    records = Mock(return_value=(ledger, []))
    monkeypatch.setattr(chat, "_get_records_for_analytics", records)
    request = ChatRequest(
        question=question, domain="ecommerce",
        session_id="commerce-intent-test", file_ids=["selected"],
    )

    if streaming:
        result, = [json.loads(event) for event in chat.ask_stream(request)]
    else:
        result = chat.ask(request).model_dump()

    assert result["route"] == "analytics"
    entry = result["computed_values"]["commerce_revenue"]
    assert entry["breakdown"][0]["group"] == group
    assert entry["breakdown"][0]["value"] == value
    assert result["sources"]
    assert all(citation["source_file"] == "held-out.csv" for citation in result["sources"])
    assert 3 in {citation["source_row"] for citation in result["sources"]}
    assert records.call_args.args[0].file_ids == ["selected"]


def test_product_sold_survives_chat_normalization(ledger):
    chat = RAGChat()
    question = chat._normalize_question("What is the total number of products sold?")
    assert execute(question, ledger).value == 7

@pytest.mark.parametrize(("question", "key"), [
    ("Mulk ke mutabiq return rate dikhao.", "commerce_return_rate"),
    ("Kitne alag customers ne order diya?", "commerce_customers"),
])
def test_bilingual_intent_survives_shared_normalization(ledger, question, key):
    chat = RAGChat()
    request = ChatRequest(question=question, domain="ecommerce", session_id="normalize", file_ids=["selected"])
    normalized = chat._intent_question(chat._normalize_question(question), request)
    result = execute(normalized, ledger)
    assert result.key == key
    if key == "commerce_return_rate":
        assert {row["group"] for row in result.breakdown} == {"New Zealand", "Japan"}
    else:
        assert result.value == 3


def test_commerce_follow_up_applies_successive_edits(monkeypatch):
    history = Mock()
    history.get_session.return_value = {"domain": "ecommerce"}
    history.get_history.return_value = [
        {"role": "user", "content": 'Rank the top 2 categories by units for country "Chile" in April 2024.'},
        {"role": "user", "content": 'Aur country "Peru" ke liye?'},
    ]
    monkeypatch.setattr("app.rag.chat.session_manager", history)
    chat = RAGChat()
    request = ChatRequest(question="And Q2 2024?", domain="ecommerce", session_id="follow-up", file_ids=["new-scope"])
    resolved = chat._intent_question(request.question, request)
    intent = parse_commerce_intent(resolved)
    assert (intent.metric, intent.dimension, intent.rank, intent.limit) == ("units", "category", "desc", 2)
    assert intent.selectors == (("customer_country", "peru"),)
    assert extract_filters(resolved, "ecommerce") == {"date_from": "2024-04-01", "date_to": "2024-06-30"}

    history.get_session.return_value = {"domain": "pharmacy"}
    assert chat._intent_question(request.question, request) == request.question


@pytest.mark.parametrize(("question", "metric"), [
    ("How many delivered orders?", "orders"),
    ("What was the average delivered order value?", "aov"),
])
def test_fulfillment_terms_survive_normalization(question, metric):
    from app.rag.ecommerce_chat import normalize_ecommerce_question

    intent = parse_commerce_intent(normalize_ecommerce_question(question))
    assert intent is not None
    assert intent.metric == metric
    assert intent.selectors == (("fulfillment_status", "delivered"),)
