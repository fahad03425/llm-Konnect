"""Isolated Single-Pass Online Cloud Router & Local SQL Orchestrator for E-Commerce.

Mirrors the single-pass JSON architecture of online_router.py while staying 100%
isolated from pharmacy:
- Zero pharmacy imports, prompts, tables, or adapters.
- Operates strictly on the already-validated, revision-pinned canonical e-commerce
  DataFrame (`records`) loaded from authorized e-commerce sources.
- Sends ONLY the sanitized schema summary (no raw rows, no PII) + scoped history
  + question to the configured Online LLM (e.g., Groq).
- Executes read-only SQLite locally against an ephemeral `:memory:` table
  (`commerce_records`), auto-repairs once on SQLite error, formats verified results
  as Markdown, and optionally appends grounded Key Insights & Recommendations.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import time
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from app.rag.ecommerce_planner import _PII_COLUMNS, _is_safe_readonly_sql
from app.speech.transliterate import contains_urdu_or_devanagari, transliterate_to_roman_urdu

logger = logging.getLogger(__name__)


def _ensure_roman_urdu_output(text: str, *, allow_urdu_script: bool = False) -> str:
    """Convert accidental Urdu/Arabic script to Roman Urdu unless user wrote in Urdu script."""
    if allow_urdu_script:
        return text
    if text and contains_urdu_or_devanagari(text):
        return transliterate_to_roman_urdu(text).strip() or text
    return text


def _parse_json_decision(raw: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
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


def _build_ecommerce_schema_prompt(records: pd.DataFrame) -> str:
    """Build a compact, PII-free schema description of the scoped e-commerce DataFrame."""
    safe_cols = [c for c in records.columns if not str(c).startswith("_") and c not in _PII_COLUMNS]
    col_specs: List[str] = []
    for c in safe_cols[:45]:
        dtype = str(records[c].dtype)
        kind = "REAL" if ("float" in dtype or "int" in dtype) else "TEXT"
        col_specs.append(f"{c} ({kind})")

    lines = [
        f"Table: commerce_records ({len(records):,} rows)",
        "Columns: " + ", ".join(col_specs),
    ]

    # Observed date range
    for dc in ("date", "order_date", "refund_date", "review_date", "observed_at"):
        if dc in records.columns and records[dc].notna().any():
            dts = pd.to_datetime(records[dc], errors="coerce").dropna()
            if not dts.empty:
                lines.append(f"Date range ({dc}): {dts.min().strftime('%Y-%m-%d')} to {dts.max().strftime('%Y-%m-%d')}")
                break

    # Currency & timezone context
    curr_vals: List[str] = []
    for cc in ("currency", "order_currency"):
        if cc in records.columns:
            curr_vals.extend(str(v).strip().upper() for v in records[cc].dropna().unique()[:5] if str(v).strip())
    if curr_vals:
        lines.append("Currencies: " + ", ".join(sorted(set(curr_vals))))
    elif records.attrs.get("source_currency") or records.attrs.get("store_currency"):
        lines.append(f"Currency: {records.attrs.get('source_currency') or records.attrs.get('store_currency')}")

    # Sample categorical values (low-cardinality only, never PII)
    for cat_col in (
        "record_grain", "category", "vendor", "traffic_source", "payment_gateway",
        "payment_method", "payment_status", "fulfillment_status", "customer_country",
        "shipping_city", "store_id", "variant_title",
    ):
        if cat_col in records.columns:
            vals = [str(v).strip() for v in records[cat_col].dropna().unique()[:8] if str(v).strip()]
            if vals:
                lines.append(f"  {cat_col} values: {', '.join(vals)}")

    has_reviews = "review_text" in records.columns and records["review_text"].astype("string").str.strip().ne("").fillna(False).any()
    lines.append(f"Customer review text available: {'YES' if has_reviews else 'NO'}")
    return "\n".join(lines)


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


def _execute_inmemory_sql(
    records: pd.DataFrame,
    sql: str,
    timeout_sec: float = 5.0,
) -> Tuple[Optional[List[str]], Optional[List[Tuple[Any, ...]]], Optional[str]]:
    """Run validated read-only SQLite SELECT over an ephemeral in-memory table of scoped records."""
    cleaned = re.sub(r"--[^\n]*", "", str(sql or "")).strip().rstrip(";")
    if not _is_safe_readonly_sql(cleaned):
        return None, None, "Query rejected: only single read-only SELECT statements over commerce_records are allowed."
    if not re.search(r"\bLIMIT\s+\d+\s*$", cleaned, re.I):
        cleaned = f"{cleaned} LIMIT 50"

    safe_cols = [c for c in records.columns if not str(c).startswith("_") and c not in _PII_COLUMNS]
    frame = records[safe_cols].copy()
    for col in frame.columns:
        if pd.api.types.is_datetime64_any_dtype(frame[col]):
            frame[col] = frame[col].dt.strftime("%Y-%m-%d %H:%M:%S")
        elif frame[col].dtype == object:
            frame[col] = frame[col].map(lambda v: v.isoformat() if isinstance(v, pd.Timestamp) else v)

    conn = sqlite3.connect(":memory:")
    try:
        frame.to_sql("commerce_records", conn, index=False, if_exists="replace")
        deadline = time.monotonic() + timeout_sec
        conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10000)
        cur = conn.execute(cleaned)
        cols = [d[0] for d in (cur.description or [])]
        rows = cur.fetchmany(50)
        return cols, rows, None
    except Exception as exc:
        return None, None, str(exc)
    finally:
        conn.close()


def _format_sql_table(cols: List[str], rows: List[Tuple[Any, ...]]) -> str:
    from app.rag.ecommerce_chat import sanitize_untrusted_text
    if not rows:
        return "No matching records were found in the selected e-commerce data."
    if len(cols) == 1 and len(rows) == 1:
        val = rows[0][0]
        label = str(cols[0]).replace("_", " ").title()
        if isinstance(val, float):
            return f"**{label}**: {val:,.2f}"
        if isinstance(val, int):
            return f"**{label}**: {val:,}"
        return f"**{label}**: {sanitize_untrusted_text(str(val))}"

    headers = [str(c).replace("_", " ").title() for c in cols]
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows[:30]:
        cells: List[str] = []
        for v in row:
            if v is None:
                cells.append("—")
            elif isinstance(v, float):
                cells.append(f"{v:,.2f}")
            elif isinstance(v, int):
                cells.append(f"{v:,}")
            else:
                cells.append(sanitize_untrusted_text(str(v)).replace("|", "&#124;").replace("\n", " "))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def _synthesize_ecommerce_insight(active_llm, question: str, verified_table: str) -> Optional[str]:
    """Generate concise, strictly grounded Key Insights & Recommendations from verified SQL output."""
    try:
        from app.core.online_llm import redact_pii_text
        from app.rag.ecommerce_chat import sanitize_untrusted_text
        user_wants_urdu_script = contains_urdu_or_devanagari(question or "")
        snippet = redact_pii_text(sanitize_untrusted_text(verified_table[:1800]))
        lang_rule = (
            "- Match the user's language: reply in clear Urdu script (اردو). Do NOT repeat the full table."
            if user_wants_urdu_script
            else "- Match the user's language: reply in English for English, and ALWAYS in Roman Urdu (Latin alphabet, NEVER Urdu/Arabic script) for Roman Urdu. Do NOT repeat the full table."
        )
        raw = active_llm.chat(
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a senior e-commerce retail analyst. Based STRICTLY on the verified data table below, "
                        "write a concise **Key Insights & Recommendations** section (3 short bullet points, 1–2 sentences each).\n"
                        "Rules:\n"
                        "- Reference exact numbers/categories/periods from the table (never invent figures or external causes).\n"
                        "- Give concrete, read-only merchant actions directly tied to the observed rankings, peaks, or dips.\n"
                        f"{lang_rule}"
                    ),
                },
                {
                    "role": "user",
                    "content": f"Merchant Question: {redact_pii_text(question)}\n\nVerified Data:\n{snippet}",
                },
            ],
            options={"temperature": 0.2, "num_predict": 320},
        )
        cleaned = _ensure_roman_urdu_output((raw or "").strip() if isinstance(raw, str) else "", allow_urdu_script=user_wants_urdu_script)
        if cleaned and not cleaned.startswith("**Key Insights"):
            cleaned = f"**Key Insights & Recommendations**\n{cleaned}"
        return cleaned or None
    except Exception as exc:
        logger.warning("ecommerce_online_router insight synthesis skipped: %s", exc)
        return None


def route_and_answer_ecommerce_online(
    question: str,
    *,
    records: pd.DataFrame,
    history: Optional[List[Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    """Isolated single-pass Online Cloud router for domain='ecommerce'.

    Returns:
      - None when online mode is inactive, LLM call fails, or action == 'rag'
        (caller handles local deterministic fallback or scoped review retrieval).
      - Dict {"action", "route", "answer", "values"} for sql / clarify / chat / unsupported.
    """
    from app.rag.chat import llm as active_llm

    if not (hasattr(active_llm, "is_online_mode") and active_llm.is_online_mode() is True):
        return None
    if records is None or records.empty:
        return None

    from app.core.online_llm import redact_pii_text
    user_wants_urdu_script = contains_urdu_or_devanagari(question or "")
    schema_prompt = _build_ecommerce_schema_prompt(records)
    history_block = _build_history_block(history or [])
    lang_rule = (
        "- Match the user's language in `answer`: reply in clear Urdu script (اردو)."
        if user_wants_urdu_script
        else "- Match the user's language in `answer`: reply in English for English, and ALWAYS in Roman Urdu (Latin alphabet, NEVER Urdu/Arabic script) for Roman Urdu."
    )

    system_prompt = (
        "You are the intelligent router and SQL analyst for LLM-Konnect E-Commerce & Retail Analytics.\n"
        "Respond with ONLY a valid JSON object with keys: `action`, `sql`, `answer`, `needs_insight`.\n\n"
        "Choose ONE `action`:\n"
        "1. `sql` — Any question asking for numbers, totals, rankings, counts, averages, comparisons, trends, lookups, or filters over `commerce_records` (including casual phrasing, spelling mistakes, Roman Urdu, Urdu script, or follow-ups like '1', 'aur February ka?', 'only the blue variant'). Put ONE read-only SQLite SELECT/WITH query over `commerce_records` in `sql` (leave `answer` empty). Set `needs_insight` to `true` ONLY when the user asks for trends, patterns, advice, recommendations, or 'why'/strategic insights alongside numbers; otherwise `false`.\n"
        "2. `clarify` — ONLY when the user asks a bare subjective ranking ('best', 'worst', 'biggest') with NO metric implied AND did not just answer a clarification in History. Put a concise 1-line question + Markdown table (`| # | Metric | Description |`) of 2-4 options in `answer`.\n"
        "3. `chat` — Greetings, capability questions, or general advice needing no SQL. Write a concise Markdown response in `answer` grounded only in the visible schema (never invent numbers).\n"
        "4. `rag` — Qualitative questions about customer review text, complaints, or feedback themes (leave `sql` and `answer` empty so scoped review retrieval runs).\n"
        "5. `unsupported` — External real-world facts or metrics whose required columns do not exist in Schema (e.g., conversion rate without traffic/sessions, profit without cost). Explain concisely in `answer`.\n\n"
        "SQL Rules (when action == 'sql'):\n"
        "- Query ONLY table `commerce_records` using exact column names from Schema.\n"
        "- Exclude test/cancelled/void orders when `is_test`, `cancelled_at`, or `payment_status` exists (e.g., `LOWER(COALESCE(payment_status,'')) NOT IN ('cancelled','canceled','void','voided','pending','draft')`).\n"
        "- For distinct order counts, use `COUNT(DISTINCT order_id)` (or `COUNT(*)` if `order_id` is absent).\n"
        "- For months, use `strftime('%Y-%m', date)` (or `order_date`).\n"
        "- Preserve leading zeros in SKUs/order IDs by comparing as strings (`CAST(product_sku AS TEXT) = '001'`).\n"
        "- Never invent columns or mix multiple currencies without grouping by currency.\n"
        f"{lang_rule}"
    )

    user_prompt = (
        f"Schema:\n{schema_prompt}\n\n"
        f"Conversation History:\n{history_block}\n\n"
        f"Latest Merchant Question: {redact_pii_text(question)}\n\n"
        "Return JSON only:"
    )

    try:
        raw = active_llm.chat(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            options={"temperature": 0, "num_predict": 380},
            format="json",
        )
    except TypeError:
        try:
            raw = active_llm.chat(
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                options={"temperature": 0, "num_predict": 380},
            )
        except Exception as exc:
            logger.warning("ecommerce_online_router call failed: %s", exc)
            return None
    except Exception as exc:
        logger.warning("ecommerce_online_router call failed: %s", exc)
        return None

    decision = _parse_json_decision(raw)
    if not decision:
        return None

    action = str(decision.get("action") or "").strip().lower()
    if action == "rag":
        return None

    if action in ("chat", "clarify", "unsupported"):
        ans = _ensure_roman_urdu_output(str(decision.get("answer") or "").strip(), allow_urdu_script=user_wants_urdu_script)
        if not ans:
            return None
        return {
            "action": action,
            "route": "chit-chat" if action == "chat" else "analytics",
            "answer": ans,
            "values": {"engine": "ecommerce_online_router", "status": "ok" if action == "chat" else action},
        }

    if action == "sql":
        sql = str(decision.get("sql") or "").strip()
        cols, rows, err = _execute_inmemory_sql(records, sql)
        # Auto-repair once on SQLite error
        if err and sql:
            try:
                repair_raw = active_llm.chat(
                    messages=[
                        {"role": "system", "content": "Fix the SQLite SELECT query over `commerce_records`. Return ONLY JSON: {\"sql\": \"SELECT ...\"}."},
                        {"role": "user", "content": f"Schema:\n{schema_prompt}\n\nFailed SQL:\n{sql}\n\nSQLite Error:\n{err}"},
                    ],
                    options={"temperature": 0, "num_predict": 240},
                    format="json",
                )
                repair_dec = _parse_json_decision(repair_raw)
                repaired_sql = str((repair_dec or {}).get("sql") or "").strip()
                if repaired_sql:
                    cols, rows, err = _execute_inmemory_sql(records, repaired_sql)
                    if not err:
                        sql = repaired_sql
            except Exception:
                pass

        if err or cols is None or rows is None:
            return None

        table_md = _format_sql_table(cols, rows)
        answer = table_md
        if bool(decision.get("needs_insight")) and rows:
            insight = _synthesize_ecommerce_insight(active_llm, question, table_md)
            if insight:
                answer = f"{table_md}\n\n{insight}"

        return {
            "action": "sql",
            "route": "analytics",
            "answer": answer,
            "values": {
                "engine": "ecommerce_online_router",
                "status": "ok",
                "sql": sql,
                "columns": cols,
                "row_count": len(rows),
                "rows": [list(r) for r in rows[:30]],
            },
        }

    return None
