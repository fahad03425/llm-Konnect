"""Dynamic Local-LLM Intent Router & Grounded Advice Orchestrator for Offline Mode.

Replaces brittle static fallback hijacking when Offline Mode is active:
- Dynamically classifies ambiguous / open-ended questions (including Roman Urdu,
  mixed Urdu/English, and phonetic typos like "bussiness improve krne k liye
  suggestions do") into ONE of:
    * `advice`    — Business improvement, growth strategy, recommendations
                    grounded in deterministic SQL summaries over the selected
                    tables (both SQL databases like Asaan POS and CSV/Excel).
    * `analytics` — Quantitative KPI, aggregation, comparison, ranking, or
                    structured lookup (handed off to deterministic KPI / SQL).
    * `rag`       — Qualitative document / policy / record lookup (handed off
                    directly to Chroma vector RAG, never hijacked to SQL).
    * `chat`      — Greetings, casual conversation, or assistant capability.
- Uses the local Ollama general model (never the 7-slot LoRA adapter) with a
  compact JSON classification prompt and fast deterministic fallbacks when
  Ollama is unavailable (e.g., offline unit tests).
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional, Sequence

from app.core.llm import llm
from app.rag.router import RouteType, is_advice_question
from app.speech.transliterate import contains_urdu_or_devanagari, transliterate_to_roman_urdu

logger = logging.getLogger(__name__)

_VALID_ACTIONS = {"advice", "analytics", "rag", "chat"}


def _pick_local_router_model() -> str:
    """Pick a general-purpose local Ollama model (never a narrow 7-slot LoRA planner)."""
    from app.core.config import settings

    active = str(getattr(llm, "model", "") or settings.llm_model or "qwen2.5:3b")
    low = active.casefold()
    if "pharmacy-planner" in low or "asaan-" in low:
        return "qwen2.5:3b"
    return active


def _ensure_roman_urdu_if_needed(text: str, lang: str) -> str:
    if lang == "roman_urdu" and text and contains_urdu_or_devanagari(text):
        return transliterate_to_roman_urdu(text).strip() or text
    return text


def _parse_json_action(raw: str) -> Optional[Dict[str, Any]]:
    text = (raw or "").strip()
    if not text:
        return None
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL | re.IGNORECASE)
    if m:
        text = m.group(1).strip()
    else:
        s, e = text.find("{"), text.rfind("}")
        if s != -1 and e > s:
            text = text[s : e + 1]
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except ValueError:
        return None


def _build_compact_history(history: Optional[List[Dict[str, Any]]], max_turns: int = 3) -> str:
    if not isinstance(history, (list, tuple)):
        return "(none)"
    recent = [m for m in history if isinstance(m, dict) and m.get("role") in ("user", "assistant")][-max_turns:]
    if not recent:
        return "(none)"
    lines = []
    for m in recent:
        role = "User" if m.get("role") == "user" else "Assistant"
        content = str(m.get("content", "")).strip()
        if len(content) > 220:
            content = content[:220] + "..."
        lines.append(f"{role}: {content}")
    return "\n".join(lines)


def classify_offline_intent_dynamically(
    question: str,
    *,
    domain: str,
    has_structured: bool,
    has_unstructured: bool,
    table_names: Sequence[str] = (),
    history: Optional[List[Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Use local Ollama to dynamically classify intent in Offline Mode.
    Returns `{"action": "advice"|"analytics"|"rag"|"chat", "reply": "..."}` or None.
    """
    if hasattr(llm, "is_online_mode") and llm.is_online_mode():
        return None
    if not (hasattr(llm, "is_ollama_alive") and llm.is_ollama_alive(timeout=0.35)):
        return None

    model = _pick_local_router_model()
    tables_hint = ", ".join(list(table_names)[:12]) if table_names else "(none)"
    history_txt = _build_compact_history(history)

    system_prompt = (
        f"You are the fast intent router for an offline {domain} business assistant.\n"
        "Classify the user's latest message into ONE `action` and return ONLY valid JSON: "
        '{"action": "<advice|analytics|rag|chat>", "reply": "<optional short reply ONLY when action is chat>"}.\n\n'
        "Action rules:\n"
        "- `advice`: The user is asking for business improvement ideas, growth suggestions, recommendations, "
        "tips, action plans, or strategy (in English, Urdu, or Roman Urdu, including spelling typos like "
        "'bussiness improve krne k liye suggestions do', 'sale kaise barhaon', 'behtar kaise karun', 'mashwara do').\n"
        "- `analytics`: The user asks for specific numbers, totals, sums, counts, averages, profit/margin figures, "
        "rankings (top/bottom N), comparisons between months/dates, stock/expiry counts, or exact invoice/order/batch SQL queries.\n"
        "- `rag`: The user asks about uploaded text documents, policies, SOPs, qualitative descriptions, or what questions/data are available.\n"
        "- `chat`: Pure greetings, thank-you messages, or casual small talk needing no data lookup.\n"
        "Return ONLY the JSON object."
    )
    user_prompt = (
        f"Structured tables available: {'YES' if has_structured else 'NO'} ({tables_hint})\n"
        f"Unstructured docs available: {'YES' if has_unstructured else 'NO'}\n"
        f"Recent history:\n{history_txt}\n\n"
        f"Latest message: {question}\nJSON:"
    )

    try:
        raw = llm.chat(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            model=model,
            options={"temperature": 0, "num_predict": 80, "num_ctx": 1536},
            format="json",
        )
    except Exception as exc:
        logger.debug("offline_router classification skipped: %s", exc)
        return None

    decision = _parse_json_action(raw)
    if not decision:
        return None
    action = str(decision.get("action") or "").strip().lower()
    if action not in _VALID_ACTIONS:
        return None
    return {
        "action": action,
        "reply": str(decision.get("reply") or "").strip(),
    }


def build_offline_grounded_advice(
    question: str,
    *,
    domain: str,
    lang: str,
    file_ids: Optional[Sequence[str]],
    source_files: Optional[Sequence[str]],
) -> Optional[Dict[str, Any]]:
    """
    Answer business-improvement / suggestion / recommendation queries in Offline Mode
    using verified deterministic SQL summaries over ANY selected structured scope
    (SQL databases like Asaan POS as well as CSV/Excel workbooks), synthesized by
    the local Ollama model in the user's language.
    """
    from app.rag.dynamic_sql_analyst import summarize_tabular_scope_for_advice, _resolve_db_tables
    from app.analytics.sql_reasoning import build_source_citations

    summary_txt = summarize_tabular_scope_for_advice(file_ids, source_files, domain=domain)
    citations: List[Dict[str, Any]] = []
    if summary_txt:
        try:
            db_paths, db_tables = _resolve_db_tables(file_ids, source_files, domain=domain)
            citations = build_source_citations(None, db_paths, db_tables, file_ids, source_files)
        except Exception:
            citations = []
    model = _pick_local_router_model()

    if lang == "roman_urdu":
        lang_instruction = (
            "Reply in natural Pakistani Roman Urdu using ONLY the English/Latin alphabet "
            "(NEVER use Arabic/Urdu script). Example style: "
            "'- Waseela branch mein pending balance PKR 21,446 sab se zyada hai; credit recovery aur follow-up tez karein.'"
        )
    elif lang == "urdu_script":
        lang_instruction = "Reply clearly and concisely in natural Urdu script (اردو)."
    else:
        lang_instruction = "Reply in clear, concise English."

    if summary_txt:
        prompt = (
            f"You are a practical {domain} business advisor. Using ONLY the verified figures below, "
            "write 4 short, actionable bullet-point suggestions to improve the business.\n"
            "Rules:\n"
            "- Cite exact numbers/branches/categories from the summary; never invent figures.\n"
            "- Keep each bullet to 1–2 concise sentences.\n"
            f"- {lang_instruction}\n\n"
            f"Verified Summary:\n{summary_txt[:1400]}\n\n"
            f"Question: {question}\n"
            "Suggestions:"
        )
    else:
        prompt = (
            f"You are a practical {domain} business advisor. Give 4 short, practical bullet-point "
            "suggestions to improve the business (mentioning that connecting sales/inventory data enables data-backed insights).\n"
            f"- {lang_instruction}\n"
            "- Do NOT invent any financial figures.\n\n"
            f"Question: {question}\n"
            "Suggestions:"
        )

    try:
        raw = llm.generate(
            prompt,
            model=model,
            options={"temperature": 0.2, "num_predict": 240, "num_ctx": 2048},
            domain=domain,
        )
        ans = _ensure_roman_urdu_if_needed((raw or "").strip(), lang)
    except Exception as exc:
        logger.warning("offline_router advice generation failed: %s", exc)
        if summary_txt:
            ans = (
                "Based on the verified summary of your selected data (local LLM unavailable for narration):\n\n"
                + summary_txt[:1500]
            )
        else:
            return None

    if not ans:
        return None

    return {
        "action": "advice",
        "route": RouteType.RAG,
        "answer": ans,
        "values": {
            "status": "ok",
            "engine": "offline_dynamic_advice",
            "grounded_in_data": bool(summary_txt),
        },
        "sources": citations,
    }


def route_offline_dynamically(
    question: str,
    *,
    domain: str,
    lang: str,
    file_ids: Optional[Sequence[str]],
    source_files: Optional[Sequence[str]],
    history: Optional[List[Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    """
    Dynamic offline router entrypoint.

    Returns:
      - `{"action": "advice", "route": "rag", "answer": ..., ...}` for business advice/suggestions
      - `{"action": "chat", "route": "chit-chat", "answer": ..., ...}` for pure greetings/small talk
      - `{"action": "rag", "passthrough_to_rag": True}` when the question should go directly to
        vector RAG (skipping SQL/analytics hijacking)
      - `None` when the question should continue down the deterministic analytics/SQL pipeline.
    """
    if hasattr(llm, "is_online_mode") and llm.is_online_mode():
        return None

    # Fast deterministic recognition for explicit business-advice / suggestion asks
    # (works even if Ollama router classification is skipped or slow).
    if is_advice_question(question):
        advice = build_offline_grounded_advice(
            question,
            domain=domain,
            lang=lang,
            file_ids=file_ids,
            source_files=source_files,
        )
        if advice is not None:
            return advice

    from app.rag.dynamic_sql_analyst import _resolve_db_tables
    from app.core.online_router import _has_unstructured_files

    db_paths, db_tables = _resolve_db_tables(file_ids, source_files, domain=domain)
    has_structured = bool(db_paths)
    has_unstructured = _has_unstructured_files(file_ids, source_files)
    flat_tables = [t for tbls in db_tables.values() for t in tbls]

    decision = classify_offline_intent_dynamically(
        question,
        domain=domain,
        has_structured=has_structured,
        has_unstructured=has_unstructured,
        table_names=flat_tables,
        history=history,
    )
    if not decision:
        return None

    action = decision["action"]
    if action == "advice":
        return build_offline_grounded_advice(
            question,
            domain=domain,
            lang=lang,
            file_ids=file_ids,
            source_files=source_files,
        )

    if action == "chat":
        reply = _ensure_roman_urdu_if_needed(decision.get("reply") or "", lang)
        if reply:
            return {
                "action": "chat",
                "route": RouteType.CHITCHAT,
                "answer": reply,
                "values": {"status": "ok", "engine": "offline_dynamic_router"},
                "sources": [],
            }
        return None

    if action == "rag":
        return {"action": "rag", "passthrough_to_rag": True}

    # action == "analytics" -> let deterministic KPI / planner / dynamic SQL handle it
    return None
