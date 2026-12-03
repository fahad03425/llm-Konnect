"""Independent fixture and chat endpoint baseline for commerce intent."""

from datetime import date
import json
from unittest.mock import Mock

import pandas as pd
import pytest

from app.analytics import commerce_queries
from app.api import chat as chat_api
from app.rag.chat import RAGChat
from app.rag.models import ChatRequest
from training.commerce_intent import Analysis, convert


@pytest.fixture
def ledger():
    return pd.DataFrame([
        ("001", "L1", "2024-04-01", "Chile", 45, 2, True),
        ("001", "L2", "2024-04-01", "Chile", 15, 1, True),
        ("002", "L3", "2024-06-30", "Chile", 90, 5, False),
        ("003", "L4", "2024-07-01", "Peru", 80, 4, False),
    ], columns=["order_id", "line_id", "date", "customer_country", "sale_amount",
                "quantity", "is_returned"]).assign(
        store_id="synthetic", payment_status="paid", currency="USD", record_grain="order_line",
        source_file="synthetic-ledger.csv", source_row=[2, 3, 4, 5],
    )


def test_return_label_migration_counts_orders(ledger):
    row = {
        "source_set": "shopify",
        "question": "What percentage of orders were returned in each country?",
        "expected_json": json.dumps({
            "version": "commerce-plan/1", "source": "shopify", "result": "rate", "unresolved": [],
            "steps": [{"id": "rate", "op": "conditional_rate", "input": "dataset",
                       "numerator": {"field": "is_returned", "op": "eq", "value": 1},
                       "denominator": "all_rows", "group_by": ["customer_country"]}],
        }),
    }
    label = convert(row)
    result = label.execute(ledger, as_of=date(2024, 8, 1))
    assert result.value == 33.33
    assert [(entry["group"], entry["value"]) for entry in result.breakdown] == [
        ("Chile", 50), ("Peru", 0),
    ]


def test_plan_preserves_quarter_and_rejects_model_selected_scope(ledger):
    target = dict(metric="revenue", period={"year": 2024, "quarter": 2})
    assert Analysis.model_validate(target).execute(ledger, as_of=date(2024, 8, 1)).value == 150
    with pytest.raises(ValueError, match="Extra inputs"):
        Analysis.model_validate(dict(target, source="different-store"))


CASES = [
    ("en", "Show the share of orders returned by country.", "return_rate", "customer_country",
     None, 33.33, {"Chile": 50, "Peru": 0}),
    ("ur-Latn", "Har mulk ka return rate bata dein.", "return_rate", "customer_country",
     None, 33.33, {"Chile": 50, "Peru": 0}),
    ("en", 'For country "Chile", give me the revenue.', "revenue", None,
     ("customer_country", "chile"), 150, {}),
    ("ur-Latn", 'Country "Chile" ki aamdani kitni bani?', "revenue", None,
     ("customer_country", "chile"), 150, {}),
    ("en", "How much profit did we record?", "reported_profit", None, None, None, {}),
    ("ur-Latn", "Hamari dukaan ka munafa kitna bana?", "reported_profit", None, None, None, {}),
    ("en", "Give me the number of distinct orders.", "orders", None, None, 3, {}),
    ("ur-Latn", "Kitne alag orders aaye thay?", "orders", None, None, 3, {}),
]
QUARTER_CASES = [
    ("en", "Which country had the highest revenue in Q2 2024?"),
    ("ur-Latn", "Q2 2024 mein kis mulk ki aamdani sab se zyada thi?"),
]


@pytest.fixture
def endpoint(ledger, monkeypatch):
    monkeypatch.setattr("app.rag.chat.KnowledgeBase", Mock())
    chat = RAGChat()
    history = Mock()
    history.get_history.return_value = []
    history.get_last_assistant_turn.return_value = None
    monkeypatch.setattr("app.rag.chat.session_manager", history)
    monkeypatch.setattr("app.rag.chat.llm", Mock(
        resolve_chat_model=Mock(side_effect=RuntimeError("Local model offline")),
    ))
    monkeypatch.setattr(chat, "kb", Mock(search=Mock(return_value=[])))

    def selected(request, filters):
        assert request.domain == "ecommerce"
        if request.file_ids == ["no-costs"]:
            return ledger.drop_duplicates("order_id").assign(record_grain="order_header"), []
        assert request.file_ids == ["fixture-only"]
        return ledger, []

    monkeypatch.setattr(chat, "_get_records_for_analytics", selected)
    monkeypatch.setattr(chat_api, "rag_chat", chat)
    executor = Mock(wraps=commerce_queries.execute_commerce_intent)
    monkeypatch.setattr(commerce_queries, "execute_commerce_intent", executor)
    response_factory = Mock(wraps=chat_api.StreamingResponse)
    monkeypatch.setattr(chat_api, "StreamingResponse", response_factory)
    return response_factory, executor, selected


@pytest.mark.parametrize("path", ["/api/chat", "/api/chat/stream"])
@pytest.mark.parametrize("language,question,metric,dimension,selector,value,groups", CASES)
def test_fresh_endpoint_questions(endpoint, path, language, question, metric, dimension, selector, value, groups):
    score(endpoint, path, language, question, metric, dimension, selector, value, groups)


@pytest.mark.parametrize("path", ["/api/chat", "/api/chat/stream"])
@pytest.mark.parametrize("language,question", QUARTER_CASES)
def test_quarter_ranking(endpoint, path, language, question):
    score(endpoint, path, language, question, "revenue", "customer_country", None, 150,
          {"Chile": 150}, period={"year": 2024, "quarter": 2}, rank="desc")


def score(endpoint, path, language, question, metric, dimension, selector, value, groups, *,
          period=None, rank=None):
    response_factory, executor, selected = endpoint
    scope = ["no-costs"] if value is None else ["fixture-only"]
    request = ChatRequest(question=question, domain="ecommerce", session_id="fresh-eval", file_ids=scope)
    records, _ = selected(request, {})
    gold = Analysis(metric=metric, group_by=dimension, period=period, rank=rank, limit=1 if rank else None,
                    selectors=[dict(field=selector[0], value=selector[1])] if selector else [])
    expected_result = gold.execute(records, as_of=date(2024, 8, 1))
    executor.reset_mock()
    if path.endswith("stream"):
        response = chat_api.chat_stream(request)
        assert response.media_type == "application/x-ndjson"
        events = [json.loads(line) for line in response_factory.call_args.args[0]]
    else:
        events = [chat_api.chat(request).model_dump()]
    entry = next((event.get("computed_values", {}).get(f"commerce_{metric}") for event in events
                  if event.get("computed_values")), None)
    observed = executor.call_args.args[0] if executor.called else None
    intent_ok = bool(observed and (observed.metric, observed.dimension, observed.selectors, observed.rank) ==
                     (metric, dimension, (selector,) if selector else (), rank))
    if period and observed:
        observed_filters = executor.call_args.args[2]
        intent_ok = intent_ok and observed.limit == 1 and observed_filters == gold.period.filters(date(2024, 8, 1))
    evidence_ok = bool(entry and (entry.get("status") == "ok" if value is not None else
                       entry.get("status") == "unavailable" and "reported profit" in entry.get("reason", "").lower()))
    calculation_ok = None if value is None else bool(expected_result.value == value
        and {item["group"]: item["value"] for item in (expected_result.breakdown or [])} == groups)
    answer_ok = evidence_ok if value is None else bool(
        entry and entry.get("value") == pytest.approx(value, abs=0.001)
        and {item["group"]: item["value"] for item in (entry.get("breakdown") or [])} == groups
    )
    print("SCORE", json.dumps(dict(path=path, language=language, question=question,
                                  intent=intent_ok, evidence=evidence_ok, calculation=calculation_ok,
                                  answer=answer_ok)))
    assert intent_ok and evidence_ok and calculation_ok is not False and answer_ok, (observed, entry, events)
