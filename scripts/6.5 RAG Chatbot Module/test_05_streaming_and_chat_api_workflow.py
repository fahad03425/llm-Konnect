"""Suite 05: NDJSON Streaming & FastAPI Chat Endpoints (Module 6.5)."""
import json
from fastapi.testclient import TestClient
from app.main import app
from app.rag.models import ChatRequest


def test_ndjson_streaming_emits_grounded_chunks(isolated_rag_env):
    chat = isolated_rag_env["chat"]
    req = ChatRequest(
        question="What is our gross profit?",
        session_id="s-stream-1",
        domain="pharmacy",
        file_ids=[isolated_rag_env["ph_fid"]],
    )
    events = [json.loads(line) for line in chat.ask_stream(req) if line.strip()]
    assert len(events) >= 1
    combined = "".join(e.get("chunk", "") for e in events)
    assert "750" in combined or any("750" in json.dumps(e) for e in events)


def test_chat_sessions_api_endpoint():
    client = TestClient(app)
    res = client.get("/api/chat/sessions?domain=pharmacy")
    assert res.status_code == 200
    assert "sessions" in res.json()
