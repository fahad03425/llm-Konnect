"""Suite 04: Roman Urdu Support & Out-of-Scope Abstention Safety (Module 6.5)."""
from app.rag.models import ChatRequest


def test_roman_urdu_revenue_query_routes_to_exact_kpi(isolated_rag_env):
    chat = isolated_rag_env["chat"]
    resp = chat.ask(ChatRequest(
        question="Total sale revenue kitni hai?",
        session_id="s-ru-1",
        domain="pharmacy",
        file_ids=[isolated_rag_env["ph_fid"]],
    ))
    assert "2,950" in resp.answer or "2950" in str(resp.computed_values)


def test_missing_invoice_abstains_without_hallucination(isolated_rag_env):
    chat = isolated_rag_env["chat"]
    resp = chat.ask(ChatRequest(
        question="Show invoice details for INV-99999.",
        session_id="s-abs-1",
        domain="pharmacy",
        file_ids=[isolated_rag_env["ph_fid"]],
    ))
    low = resp.answer.lower()
    assert any(tok in low for tok in ("not found", "no ", "could not", "unavailable"))
