import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.ingestion.website import fetch_page, normalize_url


@pytest.mark.parametrize("url", ["file:///x", "http://user@example.com/", "https://example.com:8080/"])
def test_invalid_website_url(url):
    with pytest.raises(ValueError):
        normalize_url(url)


def test_website_can_be_used_after_offline_switch(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from app.api import kb
    from app.ingestion import website
    from app.ingestion.models import RetrievedChunk
    from app.main import app
    from app.rag import chat

    url = "https://example.com/acceptance-website"
    publish = Mock(return_value=SimpleNamespace(total_chunks=1))
    monkeypatch.setattr(kb._kb, "add_text_documents", publish)
    monkeypatch.setattr(settings, "strict_offline", False)
    monkeypatch.setattr(website, "fetch_page", lambda _: ("Fixture Handbook", ["Returns expire after 30 days."]))
    client = TestClient(app)
    request = {"url": url, "domain": "pharmacy"}
    response = client.post("/api/kb/websites", json=request)
    assert response.status_code == 200, response.text
    file_id = response.json()["file_id"]
    duplicate = client.post("/api/kb/websites", json=request)
    assert duplicate.json()["unchanged"]
    publish.assert_called_once()
    refreshed = client.post("/api/kb/websites", json={**request, "refresh": True})
    assert refreshed.json()["file_id"] == file_id
    assert publish.call_count == 2

    def failed_fetch(_):
        raise OSError("Synthetic connection failure")

    monkeypatch.setattr(website, "fetch_page", failed_fetch)
    assert client.post("/api/kb/websites", json={**request, "refresh": True}).status_code == 422
    assert client.post("/api/kb/websites", json=request).json()["file_id"] == file_id
    assert publish.call_count == 2

    monkeypatch.setattr(settings, "strict_offline", True)
    monkeypatch.setattr(website, "fetch_page", fetch_page)
    assert client.post("/api/kb/websites", json={**request, "refresh": True}).status_code == 403
    evidence = publish.call_args.kwargs["source_meta"]["locations"][0]
    search = Mock(return_value=[RetrievedChunk(
        text="Returns expire after 30 days.", score=0.9,
        metadata={"source_file": url, "file_id": file_id, **evidence},
    )])
    monkeypatch.setattr("app.ingestion.store.KnowledgeBase.search", search)
    monkeypatch.setattr(chat.RAGChat, "_resolve_request_chat_model", lambda *args: "test-local")
    import json

    def model_reply(*, messages, **kwargs):
        if "supported is true if answer is not missing" in messages[0]["content"]:
            question = json.loads(messages[1]["content"])["question"]
            answer = {
                "What does it cost to return an item?": "missing",
                "Does the delivery service deliver to post office boxes?": "no",
                "What is the correct number to provide to the driver for pickup confirmation?": "Collection code",
                "What are the actual digits of my pickup code?": "missing",
            }.get(question, search.return_value[0].text)
            return json.dumps({"answer": answer, "supported": True})
        return json.dumps({"quote": search.return_value[0].text})

    monkeypatch.setattr(chat.llm, "chat", model_reply)
    answer = client.post("/api/chat", json={
        "question": "How long do returns last?", "domain": "pharmacy",
        "session_id": "website-offline", "file_ids": [file_id],
    })
    assert answer.status_code == 200, answer.text
    assert answer.json()["answer"] == "Returns expire after 30 days."
    citation, = answer.json()["sources"]
    assert (citation["source_url"], citation["source_section"]) == (url, 1)

    unrelated = client.post("/api/chat", json={
        "question": "What is my full credit card number?", "domain": "pharmacy",
        "session_id": "website-unsupported", "file_ids": [file_id],
    })
    assert unrelated.status_code == 200, unrelated.text
    assert unrelated.json()["answer"] == "No supported answer was found in the selected documents."
    assert unrelated.json()["sources"] == []

    for question, quote, expected in [
        ("Can you give me the support team's direct telephone number?", "Phone support closes at 6 PM.", None),
        ("What time did customer Chen collect order 920?", "Orders are held for collection for seven days.", None),
        ("What does it cost to return an item?", "Returns expire after 30 days.", None),
        ("Does the delivery service deliver to post office boxes?", "Drivers cannot deliver to PO boxes.", "Drivers cannot deliver to PO boxes."),
        ("What is the correct number to provide to the driver for pickup confirmation?", "Provide the collection code from your receipt at pickup.", "Provide the collection code from your receipt at pickup."),
        ("What are the actual digits of my pickup code?", "Provide the collection code from your receipt at pickup.", None),
        ("How can I mark a parcel as damaged?", "Choose Report Damage in the shipment details.", "Choose Report Damage in the shipment details."),
    ]:
        search.return_value = [RetrievedChunk(
            text=quote, score=0.9, metadata={"source_file": url, "file_id": file_id, **evidence},
        )]
        result = client.post("/api/chat", json={
            "question": question, "domain": "pharmacy",
            "session_id": "website-answer-grounding", "file_ids": [file_id],
        })
        assert result.status_code == 200, result.text
        assert result.json()["answer"] == (expected or "No supported answer was found in the selected documents.")
        assert bool(result.json()["sources"]) == bool(expected)

    def unavailable(**kwargs):
        raise RuntimeError("Model unavailable")

    monkeypatch.setattr(chat.llm, "chat", unavailable)
    fallback = client.post("/api/chat", json={
        "question": "How long do returns last?", "domain": "pharmacy",
        "session_id": "website-model-unavailable", "file_ids": [file_id],
    })
    assert fallback.status_code == 200, fallback.text
    assert "answer could not be verified" in fallback.json()["answer"]
    assert fallback.json()["sources"] == []





def test_wordpress_article_extracts_visible_content():
    from app.ingestion.website import extract_page

    title, paragraphs = extract_page("""
        <html><head><title>Returns - North Star Store</title></head>
        <body class="wp-singular"><nav>Shop menu</nav>
        <main><article class="wp-block-post">
        <h1>Returns</h1><p>Return unopened orders within 30 days.</p>
        <script>window.hiddenMessage = "not article content";</script>
        </article></main><footer>Store footer</footer></body></html>
    """, "text/html", "example.com")
    assert title == "Returns - North Star Store"
    assert paragraphs == ["Returns", "Return unopened orders within 30 days."]

@pytest.mark.parametrize("address", ["127.0.0.1", "169.254.169.254", "224.0.0.1"])
def test_website_rejects_non_public_dns_results(monkeypatch, address):
    import socket

    monkeypatch.setattr(settings, "strict_offline", False)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443)),
    ])

    def unexpected_socket(*args, **kwargs):
        pytest.fail("Unapproved address reached socket creation")

    monkeypatch.setattr(socket, "socket", unexpected_socket)
    with pytest.raises(ValueError, match="public addresses"):
        fetch_page("https://example.com/")
