"""Suite 03: Session History & Multi-Turn Persistence (Module 6.5)."""
from app.rag.history import SessionManager
from app.rag.models import ChatRequest
from app.security.crypto import is_encrypted_file


def test_session_history_persists_encrypted_and_isolates_domains(tmp_path):
    sm = SessionManager(storage_dir=str(tmp_path))
    sm.append_turn("sess-alpha", "user", "What is total revenue?", domain="pharmacy")
    sm.append_turn("sess-alpha", "assistant", "Total revenue is PKR 2,950.00.", domain="pharmacy")
    sm.append_turn("sess-beta", "user", "What is EBITDA?", domain="finance")
    sm.append_turn("sess-beta", "assistant", "EBITDA is PKR 45,000.00.", domain="finance")

    ph_hist = sm.get_history("sess-alpha")
    assert len(ph_hist) == 2
    assert ph_hist[0]["content"] == "What is total revenue?"
    assert is_encrypted_file(str(tmp_path / "sessions" / "sess-alpha.json"))

    ph_sessions = sm.list_sessions(domain="pharmacy")
    fn_sessions = sm.list_sessions(domain="finance")
    assert any(s["id"] == "sess-alpha" for s in ph_sessions)
    assert all(s["id"] != "sess-beta" for s in ph_sessions)
    assert any(s["id"] == "sess-beta" for s in fn_sessions)


def test_multi_turn_chat_maintains_session_context(isolated_rag_env):
    chat = isolated_rag_env["chat"]
    r1 = chat.ask(ChatRequest(
        question="Show details for INV-701.",
        session_id="sess-mt-1",
        domain="pharmacy",
        file_ids=[isolated_rag_env["ph_fid"]],
    ))
    r2 = chat.ask(ChatRequest(
        question="What are our total expenses?",
        session_id="sess-mt-1",
        domain="pharmacy",
        file_ids=[isolated_rag_env["ph_fid"]],
    ))
    assert "850" in r1.answer or "850" in str(r1.computed_values)
    assert "500" in r2.answer or "500" in str(r2.computed_values)
