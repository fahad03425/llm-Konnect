"""Single-Pass Unified LLM Router & SQL Orchestrator for Online Cloud Mode.

Replaces brittle offline regex routing when Online Mode is active:
- Runs ONE fast structured JSON call to classify intent, resolve multi-turn
  follow-ups (including numbered clarification replies like "1"), and emit
  either a verified read-only SQLite query, a tabular clarification, a direct
  schema-aware chat/advice answer, an unsupported refusal, or a handoff to
  vector RAG for unstructured documents.
- Offline Mode never calls this module.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Sequence

from app.core.llm import llm
from app.speech.transliterate import contains_urdu_or_devanagari, transliterate_to_roman_urdu

logger = logging.getLogger(__name__)


def _ensure_roman_urdu_output(text: str, *, allow_urdu_script: bool = False) -> str:
    """Convert accidental Urdu/Arabic script to Roman Urdu unless the user wrote in Urdu script."""
    if allow_urdu_script:
        return text
    if text and contains_urdu_or_devanagari(text):
        return transliterate_to_roman_urdu(text).strip() or text
    return text


def _synthesize_sql_insight(question: str, verified_table: str, *, domain: str) -> Optional[str]:
    """Generate concise, strictly grounded trend analysis & actionable recommendations from verified SQL output."""
    try:
        from app.core.online_llm import redact_pii_text
        user_wants_urdu_script = contains_urdu_or_devanagari(question or "")
        snippet = redact_pii_text(verified_table[:1800])
        lang_rule = (
            "- Match the user's language: reply in clear Urdu script (اردو)."
            if user_wants_urdu_script
            else "- Match the user's language: reply in English for English, and ALWAYS in Roman Urdu (Latin alphabet, NEVER Urdu/Arabic script) for Roman Urdu. Do NOT repeat the full table."
        )
        raw = llm.chat(
            messages=[
                {
                    "role": "system",
                    "content": (
                        f"You are a senior {domain} business analyst. Based STRICTLY on the verified data table below, "
                        "write a concise **Key Insights & Recommendations** section (3 short bullet points, 1–2 sentences each, complete every sentence).\n"
                        "Rules:\n"
                        "- Reference exact numbers/periods from the table (never invent figures or external causes).\n"
                        "- Note partial periods if the Period range ends early in a month (e.g. only a few days recorded).\n"
                        "- Give concrete, practical adjustments directly tied to the observed peaks, dips, or rankings.\n"
                        f"{lang_rule}"
                    ),
                },
                {
                    "role": "user",
                    "content": f"User Request: {redact_pii_text(question)}\n\nVerified Data:\n{snippet}",
                },
            ],
            options={"temperature": 0.2, "num_predict": 340},
        )
        cleaned = _ensure_roman_urdu_output((raw or "").strip(), allow_urdu_script=user_wants_urdu_script)
        if cleaned and not cleaned.startswith("**Key Insights"):
            cleaned = f"**Key Insights & Recommendations**\n{cleaned}"
        return cleaned or None
    except Exception as exc:
        logger.warning("online_router insight synthesis skipped: %s", exc)
        return None


def _parse_json_decision(raw: str) -> Optional[Dict[str, Any]]:
    """Extract a JSON decision object from raw LLM output (handles code fences)."""
    text = (raw or "").strip()
    if not text:
        return None
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL | re.IGNORECASE)
    if m:
        text = m.group(1).strip()
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            text = text[start : end + 1]
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except ValueError:
        return None


def _build_history_block(history: List[Dict[str, Any]], max_turns: int = 4) -> str:
    from app.core.online_llm import redact_pii_text
    recent = [m for m in (history or []) if m.get("role") in ("user", "assistant")][-max_turns:]
    if not recent:
        return "(none)"
    lines = []
    for m in recent:
        role = "User" if m.get("role") == "user" else "Assistant"
        content = redact_pii_text(str(m.get("content", "")).strip())
        if len(content) > 500:
            content = content[:500] + "..."
        lines.append(f"{role}: {content}")
    return "\n".join(lines)


def _has_unstructured_files(
    file_ids: Optional[Sequence[str]],
    source_files: Optional[Sequence[str]],
) -> bool:
    from pathlib import Path
    from app.ingestion.registry import file_registry

    structured_exts = {".csv", ".xlsx", ".xls", ".db", ".sqlite", ".sqlite3"}
    recs = []
    if file_ids:
        for fid in file_ids:
            r = file_registry.get_file_by_id(fid)
            if r:
                recs.append(r)
    elif source_files:
        by_path = {f.file_path: f for f in file_registry.list_files()}
        for sp in source_files:
            if sp in by_path:
                recs.append(by_path[sp])
    for r in recs:
        fp = str(getattr(r, "file_path", "") or "")
        if fp.startswith("sql://"):
            continue
        if Path(fp).suffix.lower() not in structured_exts:
            return True
    return False


def _strip_redundant_customer_join(sql: str, schema_meta: Dict[str, Any]) -> str:
    """Strip redundant JOINs to `inventory.tbl_8` when `sales.tbl_21.CUSTOMER` already holds customer names
    and no `tbl_8`-only columns (like BALANCE, CREDIT_LIMIT, PHONE, ADDRESS) are referenced.
    """
    if not sql or not re.search(r"\bsales\.tbl_21\b", sql, re.IGNORECASE) or not re.search(r"\binventory\.tbl_8\b", sql, re.IGNORECASE):
        return sql

    tables_meta = (schema_meta or {}).get("tables") or {}
    t21_cols = {str(c).upper() for c in (tables_meta.get("sales.tbl_21", {}).get("columns") or [])}
    if t21_cols and "CUSTOMER" not in t21_cols:
        return sql

    join_pat = re.compile(
        r"\b(?:INNER\s+|LEFT\s+(?:OUTER\s+)?)?JOIN\s+inventory\.tbl_8(?:\s+(?:AS\s+)?([A-Za-z_][A-Za-z0-9_]*))?\s+ON\s+"
        r"([^\n;]+?)(?=\s+(?:WHERE|GROUP\s+BY|ORDER\s+BY|HAVING|LIMIT|(?:INNER\s+|LEFT\s+|CROSS\s+)?JOIN)\b|\s*$)",
        re.IGNORECASE,
    )
    m = join_pat.search(sql)
    if not m:
        return sql

    c_alias = m.group(1) or "inventory.tbl_8"
    from_m = re.search(
        r"\bFROM\s+sales\.tbl_21(?:\s+(?:AS\s+)?([A-Za-z_][A-Za-z0-9_]*))?\b",
        sql,
        re.IGNORECASE,
    )
    s_ref = "sales.tbl_21"
    if from_m and from_m.group(1):
        cand = from_m.group(1)
        if cand.upper() not in {"INNER", "LEFT", "JOIN", "WHERE", "GROUP", "ORDER", "LIMIT", "ON"}:
            s_ref = cand

    without_join = sql[: m.start()] + sql[m.end() :]
    ref_prefix = re.escape(c_alias)
    other_refs = re.findall(rf"\b{ref_prefix}\.([A-Za-z_][A-Za-z0-9_]*)\b", without_join, flags=re.IGNORECASE)
    allowed_name_cols = {"NAME", "CUSTOMER", "CUSTOMER_NAME", "TITLE", "FULL_NAME"}
    if any(col.upper() not in allowed_name_cols for col in other_refs):
        return sql

    rewritten = re.sub(
        rf"\b{ref_prefix}\.(?:NAME|CUSTOMER|CUSTOMER_NAME|TITLE|FULL_NAME)\b",
        f"{s_ref}.CUSTOMER",
        without_join,
        flags=re.IGNORECASE,
    )
    return re.sub(r"\s{2,}", " ", rewritten).strip()


def route_and_answer_online(
    question: str,
    *,
    domain: str,
    file_ids: Optional[Sequence[str]],
    source_files: Optional[Sequence[str]],
    history: Optional[List[Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    """Single-pass online LLM router.

    Returns:
      - None when action == "rag" (caller should run vector RAG over ChromaDB)
        or when online mode is inactive.
      - Dict with {"action", "route", "answer", "values", "sources"} for
        sql / clarify / chat / unsupported.
    """
    if not (hasattr(llm, "is_online_mode") and llm.is_online_mode()):
        return None

    from app.analytics.forecast import is_sales_forecast_question, answer_dynamic_sales_forecast
    if is_sales_forecast_question(question):
        fc_res = answer_dynamic_sales_forecast(question, file_ids, source_files, domain=domain)
        if fc_res and fc_res.get("answer"):
            ans_md = fc_res["answer"]
            if (fc_res.get("values") or {}).get("status") == "ok":
                plain_for_insight = re.sub(r"```forecast-chart[\s\S]*?```", "", ans_md, flags=re.IGNORECASE).strip()
                insight = _synthesize_sql_insight(question, plain_for_insight, domain=domain)
                if insight:
                    ans_md = f"{ans_md}\n\n{insight}"
            return {
                "action": "sql",
                "route": "analytics",
                "answer": ans_md,
                "values": {**(fc_res.get("values") or {}), "engine": "online_forecast"},
                "sources": fc_res.get("sources") or [],
            }

    from app.rag.dynamic_sql_analyst import (
        _build_schema_context,
        _execute_readonly_sql,
        _extract_sql,
        _prune_schema_for_question,
        _resolve_db_tables,
    )
    from app.analytics.sql_reasoning import (
        build_source_citations,
        format_verified_sql_answer,
        inspect_schema_metadata,
        sanitize_sqlite_syntax,
    )

    db_paths, db_tables = _resolve_db_tables(file_ids, source_files, domain=domain)
    has_structured = bool(db_paths)
    has_unstructured = _has_unstructured_files(file_ids, source_files)

    schema_meta: Dict[str, Any] = {}
    pruned_schema = "(No structured SQL/CSV/Excel tables selected)"
    if has_structured:
        schema_meta = inspect_schema_metadata(db_paths, db_tables)
        full_schema = _build_schema_context(db_paths, db_tables)
        # Include history text when pruning so short follow-ups like "1" or "what about August?"
        # keep the tables relevant to the prior turn!
        recent_user = " ".join(
            str(m.get("content", ""))
            for m in (history or [])[-4:]
            if m.get("role") == "user"
        )
        prune_q = f"{recent_user} {question}".strip() if len(question.strip().split()) <= 6 else question
        pruned_schema = _prune_schema_for_question(prune_q, full_schema, schema_meta, max_tables=12)

    history_block = _build_history_block(history or [])
    scope_desc = (
        f"Structured SQLite/tabular tables available: {'YES' if has_structured else 'NO'}. "
        f"Unstructured documents (PDF/text/policies) available: {'YES' if has_unstructured else 'NO'}."
    )

    _today = date.today()
    _today_iso = _today.isoformat()
    _yesterday_iso = (_today - timedelta(days=1)).isoformat()
    _last7_start = (_today - timedelta(days=6)).isoformat()
    _last10_start = (_today - timedelta(days=9)).isoformat()
    _last30_start = (_today - timedelta(days=29)).isoformat()

    user_wants_urdu_script = contains_urdu_or_devanagari(question or "")
    pharmacy_pos_hint = (
        "- For sales/purchase totals, use the `(amount)` column on `[role: headers ...]` / `[role: purchase_headers ...]`. For suppliers, query `inventory.tbl_14` (purchase orders, `VENDOR_ID`, `TOTAL`) and join `[role: suppliers ...]` (`inventory.tbl_5` on `VENDOR_ID = ID`) if present to show supplier names.\n"
        "- Customer single-table rule: NEVER join `inventory.tbl_8` (or any customer lookup table) when `sales.tbl_21` (or `[role: headers ...]`) already has a `CUSTOMER` name column — select/group/filter `sales.tbl_21.CUSTOMER` directly unless credit/khata balance fields exclusive to `inventory.tbl_8` are requested.\n"
        if str(domain or "").casefold() == "pharmacy" and any("tbl_" in t for tbls in db_tables.values() for t in tbls)
        else "- For totals, use the exact amount/revenue/expense columns shown in Schema.\n"
    )
    lang_answer_rule = (
        "- Match the user's language for `answer`: reply in clear Urdu script (اردو)."
        if user_wants_urdu_script
        else "- Match the user's language for `answer`: reply in English for English, and ALWAYS in Roman Urdu (Latin alphabet, NEVER Urdu/Arabic script) for Roman Urdu."
    )

    system_prompt = (
        f"You are the intelligent router and SQL analyst for LLM-Konnect ({domain} business intelligence).\n"
        "Respond with ONLY a valid JSON object with keys: `action`, `sql`, `answer`, `needs_insight`.\n\n"
        "Choose ONE `action`:\n"
        "1. `sql` — Any question asking for numbers, totals, comparisons, rankings, trends, counts, lookups, filters, OR **business advice, growth ideas, suggestions, or recommendations** over the structured tables in Schema (including casual phrasing, Roman Urdu, and voice/phonetic typos such as 'bezans' = business, 'ketagri' = category, 'sapsi' = sabse, 'barha/behtar kaise kar sakta hoon' = how can I grow/improve). Put ONE compact read-only SQLite SELECT/WITH query in `sql` (leave `answer` empty). For open-ended growth/improvement/advice questions when structured tables exist, query a high-level summary (e.g., top/bottom categories or products by sales, order count, profit/discount/returns, LIMIT 10) and ALWAYS set `needs_insight` to `true` so recommendations are grounded in actual data instead of refusing. Set `needs_insight` to `true` whenever the user asks for trends, patterns, interpretation, strategy, advice, suggestions, growth, or actionable next steps; set `needs_insight` to `false` for simple factual lookups/totals/rankings.\n"
        "2. `clarify` — ONLY when the user asks a bare subjective ranking ('best', 'worst', 'biggest', 'busiest') with NO metric specified at all AND did not just answer a clarification in History. Put a 1-line plain-English question + Markdown table (`| # | Metric | Description |`) of 2-4 business options in `answer` (NO raw SQL, table names like tbl_14, or column names).\n"
        "3. `chat` — Greetings, capability/meta questions ('what can you do?', 'what other analytical questions can you answer?', 'what does this data contain?'), or general business advice/recommendations ONLY when no structured tables exist in Schema. Write a concise (max 4-5 short bullets), grounded Markdown response in `answer` (never invent numbers; never refuse a business-growth/advice question as 'cannot add data').\n"
        "4. `rag` — Questions about unstructured documents, policies, SOPs, or free-text notes (only when unstructured documents are available, or specific text passages are requested). Leave `sql` and `answer` empty.\n"
        "5. `unsupported` — External real-world facts (weather, news, stock market) or concrete fields/entities that genuinely do not exist anywhere in Schema. Do NOT use `unsupported` for business advice/growth questions when structured sales/inventory/order tables exist. Explain concisely in `answer`.\n\n"
        "SQL Rules (when action == 'sql'):\n"
        "- Use ONLY exact `<db>.<table>` and column names from Schema (never backticks or invented columns).\n"
        "- Resolve multi-turn follow-ups using History (e.g. if Assistant showed a numbered table and User replied '1', execute the SQL for option 1 immediately; NEVER ask to clarify again!).\n"
        "- Filter `COALESCE(RETURNED, 0) = 0` or `COALESCE(IsCancelled, 0) = 0` when that column exists.\n"
        f"{pharmacy_pos_hint}"
        f"- Relative date rules (current local date is '{_today_iso}', yesterday is '{_yesterday_iso}'): ALWAYS use explicit bounded ISO date literals (`BETWEEN 'YYYY-MM-DD' AND 'YYYY-MM-DD'`) and NEVER use an unbounded `>= DATE('now', '-N days')` (datasets can include future dates). Specifically, when '{_today_iso}' falls within the table's date range: 'today'/'aaj' => `DATE(<date_col>) = '{_today_iso}'`; 'yesterday'/'kal' => `DATE(<date_col>) = '{_yesterday_iso}'`; 'last 7 days' => `DATE(<date_col>) BETWEEN '{_last7_start}' AND '{_today_iso}'`; 'last 10 days' => `DATE(<date_col>) BETWEEN '{_last10_start}' AND '{_today_iso}'`; 'last 30 days' => `DATE(<date_col>) BETWEEN '{_last30_start}' AND '{_today_iso}'`; for any 'last N days' => `DATE(<date_col>) BETWEEN DATE('{_today_iso}', '-(N-1) days') AND '{_today_iso}'`. If the table's max date is earlier than '{_today_iso}' (historical dataset), anchor 'last N days' to `MAX(DATE(<date_col>))` instead (`WITH latest AS (SELECT MAX(DATE(<date_col>)) AS d FROM <tbl>) ... WHERE DATE(<date_col>) BETWEEN DATE(latest.d, '-(N-1) days') AND latest.d`).\n"
        "- Use `strftime('%Y-%m', <date_col>)` for months ('8th month' = '08', '9th month' = '09' in the schema's year range). For comparisons, return one row per group (`GROUP BY`).\n"
        "- Use `LOWER(<col>) LIKE '%<term>%'` for product/entity name filters and `ORDER BY ... DESC/ASC LIMIT N` for top/bottom N.\n"
        f"{lang_answer_rule}"
    )

    user_prompt = (
        f"Current Local Date: {_today_iso} (yesterday: {_yesterday_iso})\n"
        f"Scope: {scope_desc}\n\n"
        f"Schema:\n{pruned_schema}\n\n"
        f"Conversation History:\n{history_block}\n\n"
        f"Latest User Message: {question}\n\n"
        "Return JSON only:"
    )

    try:
        from contextlib import nullcontext
        ctx = llm.online_only_scope() if hasattr(llm, "online_only_scope") else nullcontext()
        with ctx:
            raw = llm.chat(
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                options={"temperature": 0, "num_predict": 380},
                format="json",
            )
    except Exception as exc:
        logger.warning("online_router call failed across online fallback chain (Groq -> Gemini): %s", exc)
        return {
            "action": "online_unavailable",
            "route": "analytics",
            "answer": "",
            "values": {"status": "unavailable", "reason": "online_llm_error", "engine": "online_router"},
            "sources": [],
        }

    decision = _parse_json_decision(raw)
    if not decision:
        # If the model returned raw SQL despite json format, treat as sql
        if re.match(r"^\s*(?:SELECT|WITH)\b", raw or "", re.IGNORECASE) and has_structured:
            decision = {"action": "sql", "sql": raw, "answer": ""}
        else:
            logger.warning("online_router returned non-JSON; falling back to RAG")
            return None

    action = str(decision.get("action") or "").strip().lower()
    ans_text = _ensure_roman_urdu_output(str(decision.get("answer") or "").strip(), allow_urdu_script=user_wants_urdu_script)

    if action == "rag":
        return None

    if action == "chat":
        if not ans_text:
            return None
        return {
            "action": "chat",
            "route": "rag",
            "answer": ans_text,
            "values": {"status": "ok", "engine": "online_router"},
            "sources": [],
        }

    if action == "clarify":
        if not ans_text:
            return None
        return {
            "action": "clarify",
            "route": "analytics",
            "answer": ans_text,
            "values": {"status": "needs_clarification", "reason": "ambiguous_request", "engine": "online_router"},
            "sources": [],
        }

    if action == "unsupported":
        return {
            "action": "unsupported",
            "route": "analytics",
            "answer": ans_text or "The selected data cannot answer this request because the required fields are not present.",
            "values": {"status": "unsupported", "engine": "online_router"},
            "sources": [],
        }

    if action == "sql":
        if not has_structured:
            return None
        sql = sanitize_sqlite_syntax(_extract_sql(str(decision.get("sql") or "")))
        if not sql:
            return None

        _cite = lambda q_sql: build_source_citations(q_sql, db_paths, db_tables, file_ids, source_files, period_hint=None)
        last_err: Optional[str] = None
        for attempt in range(2):
            try:
                sql = re.sub(
                    r"\b([A-Za-z_][A-Za-z0-9_]*\.)?(IsCancelled|RETURNED|SERVICE_ITEM)\s*=\s*(?:'false'|false\b)",
                    r"COALESCE(\1\2, 0) = 0",
                    sql,
                    flags=re.IGNORECASE,
                )
                sql = _strip_redundant_customer_join(sql, schema_meta)
                cols, rows = _execute_readonly_sql(db_paths, sql, selected_tables=db_tables)
                citations = _cite(sql)
                formatted = format_verified_sql_answer(question, cols, rows, sql, schema_meta, citations)
                from app.rag.router import is_advice_question
                needs_insight = bool(decision.get("needs_insight")) or is_advice_question(question)
                if needs_insight and rows:
                    insight = _synthesize_sql_insight(question, formatted, domain=domain)
                    if insight:
                        formatted = f"{formatted}\n\n{insight}"
                return {
                    "action": "sql",
                    "route": "analytics",
                    "answer": formatted,
                    "values": {
                        "status": "ok",
                        "engine": "online_sql",
                        "sql": sql,
                        "row_count": len(rows),
                        "has_insight": bool(needs_insight and rows),
                    },
                    "sources": citations,
                }
            except Exception as exc:
                last_err = str(exc)
                if attempt == 0:
                    repair_schema = (full_schema[:6000] if has_structured and full_schema else pruned_schema)
                    repair_prompt = (
                        f"Schema:\n{repair_schema}\n\n"
                        f"Question: {question}\n"
                        f"Broken SQL:\n{sql}\n"
                        f"SQLite error: {last_err}\n\n"
                        "Fix the SQLite error using ONLY exact table and column names from Schema. "
                        "Output ONLY the corrected SQLite SELECT/WITH query:"
                    )
                    try:
                        raw_fix = llm.generate(repair_prompt, options={"temperature": 0, "num_predict": 420})
                        fixed_sql = sanitize_sqlite_syntax(_extract_sql(raw_fix))
                        if fixed_sql and fixed_sql != sql:
                            sql = fixed_sql
                            continue
                    except Exception:
                        break
        logger.warning("online_router SQL execution failed after retry: %s | sql=%r", last_err, sql)
        return {
            "action": "unsupported",
            "route": "analytics",
            "answer": f"I couldn't run a verified query for that request against the selected tables ({last_err}).",
            "values": {"status": "unavailable", "reason": "sql_execution_failed", "engine": "online_sql"},
            "sources": [],
        }

    return None
