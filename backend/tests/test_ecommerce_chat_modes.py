import json
from unittest.mock import Mock

import pandas as pd
import pytest

from app.rag.chat import RAGChat
from app.rag.models import ChatRequest


@pytest.fixture
def commerce_chat(monkeypatch):
    common = dict(
        store_id="audit-shop", currency="USD", payment_status="paid",
        discount_amount=0, source_file="commerce-fixture.csv", file_id="selected",
    )
    records = pd.DataFrame([
        dict(common, record_grain="order_line", order_id="0001", line_id="L1",
             date="2026-02-15", product_sku="007", product_name="Coat",
             quantity=1, gross_amount=200, sale_amount=200, source_row=1),
        dict(common, record_grain="order_line", order_id="0002", line_id="L2",
             date="2026-03-10", product_sku="008", product_name="Shirt",
             quantity=3, gross_amount=120, sale_amount=120, source_row=2),
        dict(common, record_grain="refund_event", order_id="0001", refund_id="REF-001",
             date="2026-03-05", refund_date="2026-03-05", refund_amount=60,
             merchandise_refund_amount=50, unallocated_order_refund_amount=10, source_row=3),
        dict(common, record_grain="order_line", order_id="0003", line_id="L3",
             date="2026-02-19", product_sku="009", product_name="Hat",
             quantity=1, gross_amount=30, sale_amount=30, source_row=4),
        dict(common, record_grain="refund_event", order_id="0003", refund_id="REF-002",
             date="2026-02-21", refund_date="2026-02-21", refund_amount=20,
             merchandise_refund_amount=20, source_row=5),
    ])
    history = []

    def save_turn(session_id, role, content, **metadata):
        history.append({"role": role, "content": content, **metadata})

    session = Mock()
    session.get_history.side_effect = lambda _: list(history)
    session.get_last_assistant_turn.side_effect = lambda _: next(
        (turn for turn in reversed(history) if turn["role"] == "assistant"), None,
    )
    session.append_turn.side_effect = save_turn
    monkeypatch.setattr("app.rag.chat.session_manager", session)
    model = Mock(model="pharmacy-planner-v13:latest")
    model.resolve_chat_model.side_effect = RuntimeError("Ollama is offline")
    monkeypatch.setattr("app.rag.chat.llm", model)
    planner = Mock(side_effect=AssertionError("Commerce must not invoke the pharmacy planner"))
    monkeypatch.setattr("app.analytics.fine_tuned_chat.answer", planner)
    monkeypatch.setattr("app.rag.chat.KnowledgeBase", lambda: Mock(search=Mock(return_value=[])))
    chat = RAGChat()

    def load_selected(request, filters):
        assert request.domain == "ecommerce"
        assert request.file_ids == ["selected"]
        return records, []

    monkeypatch.setattr(chat, "_get_records_for_analytics", load_selected)
    return chat, history, planner


def ask_commerce(chat, question, streaming):
    request = ChatRequest(
        question=question, domain="ecommerce", session_id="commerce-audit", file_ids=["selected"],
    )
    if streaming:
        return [json.loads(event) for event in chat.ask_stream(request)]
    result = chat.ask(request).model_dump()
    return [dict(result, chunk=result["answer"])]


@pytest.mark.parametrize(("english", "roman_urdu", "metric", "value", "unit", "cited"), [
    ("What were total net sales in March 2026?", "March 2026 mein net sales kitni thi?",
     "ecommerce_net_sales", 70, "USD", {2, 3}),
    ("What was the total refund by refund date in March 2026?",
     "March 2026 mein refund date ke hisaab se total refund kitna tha?",
     "total_refunds_ecom", 60, "USD", {3}),
    ("What was the total refund by order cohort in February 2026?",
     "February 2026 mein order date ke hisaab se total refund kitna tha?",
     "total_refunds_ecom", 80, "USD", {3, 5}),
    ("What was the refund for order #0001?", "Order #0001 ka total refund kitna tha?",
     "ecommerce_order_lookup", 60, "USD", {1, 3}),
    ("Which SKU had the most units sold?", "Kis SKU ke sab se zyada units bike?",
     "units_sold_by_sku", 3, "count", {1, 2, 4}),
    ("What was our gross profit?", "Humara gross profit kitna tha?",
     "ecom_gross_profit", None, "USD", set()),
    ("Compare returns in March 2026 and February 2026",
     "March 2026 aur February 2026 ke refunds compare karo",
     "total_refunds_ecom_comparison", 40, "USD", {3, 5}),
])
def test_commerce_evaluation(commerce_chat, english, roman_urdu, metric, value, unit, cited):
    chat, history, planner = commerce_chat
    for question in (english, roman_urdu):
        answers = []
        for streaming in (False, True):
            history.clear()
            events = ask_commerce(chat, question, streaming)
            result, = events
            assert result["route"] == "analytics"
            assert result["chunk"]
            computed = result["computed_values"]
            entry = computed[metric]
            assert entry["value"] == value
            if value is None:
                assert entry["status"] == "unavailable"
                assert "historical cost" in entry["reason"]
            else:
                assert entry["status"] == "ok"
                assert entry["unit"] == unit
            assert cited <= {source["source_row"] for source in result["sources"]}
            assert all(source["source_file"] == "commerce-fixture.csv" for source in result["sources"])
            assert [turn["role"] for turn in history] == ["user", "assistant"]
            answers.append((result["chunk"], computed, result["sources"]))
        assert answers[0] == answers[1]
    planner.assert_not_called()


@pytest.mark.parametrize(("first", "follow_up"), [
    ("What was the total refund by refund date in March 2026?", "What about February 2026?"),
    ("March 2026 mein refund date ke hisaab se total refund kitna tha?", "Aur February 2026 mein?"),
])
@pytest.mark.parametrize("streaming", [False, True])
def test_period_follow_up_preserves_refund_basis(commerce_chat, first, follow_up, streaming):
    chat, history, planner = commerce_chat
    first_answer, = ask_commerce(chat, first, streaming)
    assert first_answer["computed_values"]["total_refunds_ecom"]["value"] == 60

    follow_up_answer, = ask_commerce(chat, follow_up, streaming)
    refund = follow_up_answer["computed_values"]["total_refunds_ecom"]
    assert refund["value"] == 20
    assert "by refund date" in refund["name"]
    assert [source["source_row"] for source in follow_up_answer["sources"]] == [5]
    assert history[-2]["content"] == follow_up
    planner.assert_not_called()


def test_commerce_records_deduplicate_selected_exports(commerce_chat, monkeypatch, tmp_path):
    from types import SimpleNamespace

    chat, _, _ = commerce_chat
    request = ChatRequest(question="Net sales", domain="ecommerce", session_id="commerce-audit",
                          file_ids=["selected"])
    records, _ = chat._get_records_for_analytics(request, {})
    files = {}
    for source_id, domain in (("selected", "ecommerce"), ("copy", "ecommerce"), ("other", "pharmacy")):
        path = tmp_path / f"{source_id}.csv"
        path.touch()
        files[source_id] = SimpleNamespace(file_path=str(path), domain=domain, filename=path.name)
    loader = Mock(return_value=(records, {}))
    monkeypatch.setattr("app.ingestion.registry.file_registry.get_file_by_id", files.get)
    monkeypatch.setattr("app.api.analytics._load_canonical", loader)
    chat.kb.search = lambda *args, **kwargs: pytest.fail("Structured totals must not use top-k retrieval")
    request.file_ids = list(files)

    result, _ = RAGChat._get_records_for_analytics(chat, request, {})

    assert len(result) == len(records)
    assert {call.args[0].file_path for call in loader.call_args_list} == {
        files["selected"].file_path, files["copy"].file_path,
    }


def test_refund_event_basis_requires_event_dates():
    from app.analytics.domains.ecommerce import total_refunds_ecom
    from app.analytics.filters import KPIFilters

    source = pd.DataFrame([{"date": "2026-03-01", "refund_amount": 40, "currency": "USD"}])
    result = total_refunds_ecom(source, KPIFilters(options={"date_basis": "refund_date"}))

    assert result.status == "unavailable"
    assert "event dates are missing" in result.reason


@pytest.mark.parametrize("streaming", [False, True])
def test_refund_citations_use_file_identity_when_row_numbers_overlap(commerce_chat, monkeypatch, streaming):
    chat, _, _ = commerce_chat
    request = ChatRequest(question="Refunds", domain="ecommerce", session_id="citations", file_ids=["selected"])
    records, _ = chat._get_records_for_analytics(request, {})
    event = records["record_grain"].eq("refund_event")
    records["file_id"] = "orders-id"
    records["source_file"] = "orders.csv"
    records.loc[event, "file_id"] = "refunds-id"
    records.loc[event, "source_file"] = "refunds.csv"
    records.loc[event, "source_row"] = [1, 2]
    monkeypatch.setattr(chat, "_get_records_for_analytics", lambda *_: (records, []))
    result, = ask_commerce(chat, "What was the total refund by refund date in March 2026?", streaming)
    entry = result["computed_values"]["total_refunds_ecom"]
    assert entry["value"] == 60
    assert [tuple(ref) for ref in entry["provenance"]["source_row_refs"]] == [("refunds-id", 1)]
    assert [(source["source_file"], source["source_row"]) for source in result["sources"]] == [("refunds.csv", 1)]


@pytest.mark.parametrize("streaming", [False, True])
def test_item_code_inventory_uses_latest_mapped_date(commerce_chat, monkeypatch, streaming):
    chat, _, _ = commerce_chat
    records = pd.DataFrame([
        {"date": "2026-03-01", "stock_qty": 9, "source_row": 2},
        {"date": "2026-03-20", "stock_qty": 6, "source_row": 3},
    ]).assign(record_grain="inventory_observation", product_sku="009", variant_id="V-009",
              location_id="bay", store_id="audit-shop", source_file="stock.csv", file_id="selected")
    monkeypatch.setattr(chat, "_get_records_for_analytics", lambda *_: (records, []))
    result, = ask_commerce(chat, "How many units are on hand for item code 009?", streaming)
    values = result["computed_values"]
    entry = values.get("ecommerce_sku_lookup") or values["record_lookup"]["value"]
    assert entry["value"] == 6
    assert [source["source_row"] for source in result["sources"]] == [3]
