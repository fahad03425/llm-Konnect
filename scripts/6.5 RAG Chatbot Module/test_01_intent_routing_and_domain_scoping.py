"""Suite 01: Intent Routing & Strict Domain Isolation (Module 6.5)."""
from app.rag.models import ChatRequest
from app.rag.router import RouteType


def test_deterministic_numeric_route_for_revenue(isolated_rag_env):
    chat = isolated_rag_env["chat"]
    resp = chat.ask(ChatRequest(
        question="What is our total revenue?",
        session_id="s-route-1",
        domain="pharmacy",
        file_ids=[isolated_rag_env["ph_fid"]],
    ))
    assert resp.route == RouteType.ANALYTICS
    assert "2,950" in resp.answer or "2950" in str(resp.computed_values)


def test_finance_domain_isolation_cannot_leak_into_pharmacy(isolated_rag_env):
    kb = isolated_rag_env["kb"]
    ph_hits = kb.search("INV-9001 Consulting", top_k=5, domain="pharmacy")
    assert all("INV-9001" not in h.text for h in ph_hits)

    fn_hits = kb.search("INV-9001", top_k=5, domain="finance")
    assert len(fn_hits) >= 1
    assert "INV-9001" in fn_hits[0].text
