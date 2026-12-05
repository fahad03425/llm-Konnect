"""Suite 02: Grounded Retrieval & Exact Source Row Citations (Module 6.5)."""
from app.rag.models import ChatRequest


def test_exact_invoice_lookup_returns_grounded_row_citation(isolated_rag_env):
    chat = isolated_rag_env["chat"]
    resp = chat.ask(ChatRequest(
        question="Show invoice details for INV-702.",
        session_id="s-cite-1",
        domain="pharmacy",
        file_ids=[isolated_rag_env["ph_fid"]],
    ))
    assert "2,100" in resp.answer or "2100" in resp.answer or "2100" in str(resp.computed_values)
    assert len(resp.sources) >= 1
    assert any(s.source_row in (2, 3) for s in resp.sources)


def test_finance_ebitda_query_returns_exact_figure(isolated_rag_env):
    chat = isolated_rag_env["chat"]
    resp = chat.ask(ChatRequest(
        question="What is our EBITDA?",
        session_id="s-cite-fn",
        domain="finance",
        file_ids=[isolated_rag_env["fn_fid"]],
    ))
    assert "45,000" in resp.answer or "45000" in str(resp.computed_values)
