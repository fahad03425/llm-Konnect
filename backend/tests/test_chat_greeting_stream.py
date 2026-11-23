import json
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.rag.chat import rag_chat


@pytest.mark.parametrize(("question", "direction"), [
    ("Which vendor cost us the most?", "highest"),
    ("which supplier cost us the least?", "lowest"),
])
def test_supplier_spend_preserves_requested_sort_direction(question, direction, monkeypatch):
    monkeypatch.setattr("app.rag.chat.session_manager", Mock())
    rank = Mock(return_value=("Verified supplier ranking", [], "answer"))
    monkeypatch.setattr("app.analytics.capability_service.rank_suppliers_by_spend", rank)
    response = TestClient(app).post("/api/chat/stream", json={
        "question": question, "session_id": "supplier-direction", "domain": "pharmacy",
    })
    assert json.loads(response.text)["chunk"] == "Verified supplier ranking"
    assert rank.call_args.args[-2:] == (1, direction)


@pytest.mark.parametrize("path", ["/api/chat", "/api/chat/stream"])
@pytest.mark.parametrize("question", ["which is my biggest supplier?", "Who's our largest vendor?", "show top 3 suppliers"])
def test_supplier_ranking_without_basis_asks_before_planning(path, question, monkeypatch):
    monkeypatch.setattr("app.rag.chat.session_manager", Mock())
    planner = Mock(side_effect=AssertionError("Ambiguous ranking must not run the planner"))
    monkeypatch.setattr(rag_chat, "_asaan_semantic_pilot", planner)

    response = TestClient(app).post(path, json={"question": question, "session_id": "supplier-rank-test", "domain": "pharmacy"})

    assert response.status_code == 200
    frame = response.json() if path == "/api/chat" else json.loads(response.text)
    assert "rank suppliers by total purchase spend" in frame.get("answer", frame.get("chunk"))
    assert frame["computed_values"]["status"] == "needs_clarification"
    planner.assert_not_called()


@pytest.mark.parametrize("path", ["/api/chat", "/api/chat/stream"])
def test_workbook_overview_reads_real_headers_without_retrieval(path, tmp_path, monkeypatch):
    from openpyxl import Workbook

    workbook = Workbook()
    workbook.active.title = "Transactions"
    workbook.active.append(["Transaction ID", "Date", "Amount"])
    workbook.create_sheet("Products").append(["Product ID", "Category"])
    file = tmp_path / "sample.xlsx"
    workbook.save(file)
    record = SimpleNamespace(file_id="overview-file", filename=file.name, file_path=str(file))
    monkeypatch.setattr("app.ingestion.registry.file_registry.list_files", lambda **_: [record])
    monkeypatch.setattr("app.api.chat.validate_chat_scope", lambda _: None)
    monkeypatch.setattr("app.rag.chat.session_manager", Mock())
    planner = Mock(side_effect=AssertionError("Workbook overview should not run the planner"))
    monkeypatch.setattr(rag_chat, "_asaan_semantic_pilot", planner)

    response = TestClient(app).post(path, json={
        "question": "what types of data is in this dataset?",
        "session_id": "overview-test",
        "domain": "pharmacy",
        "file_ids": [record.file_id],
    })

    assert response.status_code == 200
    payload = response.json() if path == "/api/chat" else json.loads(response.text)
    assert "**Transactions** — 3 columns · Transaction ID, Date, Amount" in payload.get("answer", payload.get("chunk"))
    assert "**Products** — 2 columns · Product ID, Category" in payload.get("answer", payload.get("chunk"))
    assert payload["sources"][0]["source_file"] == file.name
    planner.assert_not_called()


@pytest.mark.parametrize("path", ["/api/chat", "/api/chat/stream"])
@pytest.mark.parametrize("status", ["prerequisites_present", "missing_prerequisites"])
def test_calculation_capability_returns_prose_without_running_planner(path, status, monkeypatch):
    history = Mock()
    monkeypatch.setattr("app.rag.chat.session_manager", history)
    monkeypatch.setattr("app.analytics.generic_source.resolve_data_sources", lambda *_: ("test", None))
    dataset = Mock()
    dataset.evidence = {"source_readiness": {"metrics": {"invoice_amount": {"status": status}}}}
    monkeypatch.setattr("app.analytics.capability_service.load_dataset", lambda *_: dataset)
    planner = Mock(side_effect=AssertionError("Capability inquiries should not run the planner"))
    monkeypatch.setattr(rag_chat, "_asaan_semantic_pilot", planner)

    response = TestClient(app).post(path, json={
        "question": "Can you calculate my revenue?",
        "session_id": "capability-test",
        "domain": "pharmacy",
    })

    assert response.status_code == 200
    answer = response.json()["answer"] if path == "/api/chat" else json.loads(response.text)["chunk"]
    assert answer.startswith("Yes, I can calculate" if status == "prerequisites_present" else "I cannot")
    assert "recorded invoice totals" in answer
    planner.assert_not_called()


def test_slow_chat_stream_sends_keepalive_before_answer(monkeypatch):
    answer = {"chunk": "Finished", "route": "analytics"}

    def slow_answer(_request):
        time.sleep(0.06)
        yield json.dumps(answer) + "\n"

    monkeypatch.setattr("app.api.chat.CHAT_KEEPALIVE_SECONDS", 0.01)
    monkeypatch.setattr(rag_chat, "ask_stream", slow_answer)
    client = TestClient(app)
    response = client.post("/api/chat/stream", json={
        "question": "Show sales",
        "session_id": "slow-chat-regression",
        "domain": "pharmacy",
    })

    assert response.status_code == 200
    frames = [json.loads(line) for line in response.text.splitlines()]
    assert frames[:-1]
    assert all(frame == {"type": "keepalive"} for frame in frames[:-1])
    assert frames[-1] == answer


@pytest.mark.parametrize("question", ["hi", "hello", "thanks", "who are you"])
def test_fast_reply_stream_matches_nonstream(question, monkeypatch):
    history = Mock()
    history.get_last_assistant_turn.return_value = None
    monkeypatch.setattr("app.rag.chat.session_manager", history)
    monkeypatch.setattr(rag_chat, "_rewrite_follow_up", lambda question, session_id: question)
    client = TestClient(app)
    payload = {"question": question, "session_id": "greeting-regression", "domain": "pharmacy"}
    response = client.post("/api/chat/stream", json=payload)
    assert response.status_code == 200
    chunks = [json.loads(line) for line in response.text.splitlines() if line.strip()]
    assert chunks
    assert chunks[0]["route"] == "chit-chat"
    answer = "".join(chunk["chunk"] for chunk in chunks)
    assert answer.strip()
    regular = client.post("/api/chat", json=payload)
    assert regular.status_code == 200
    assert answer == regular.json()["answer"]
