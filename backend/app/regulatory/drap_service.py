"""High-level DRAP regulatory Q&A, deterministic recall/MRP lookup, and POS inventory cross-check."""
import re
from typing import Any, Dict, List, Optional, Tuple

from app.regulatory.drap_store import (
    DRAP_DB_PATH,
    find_recalls_by_batches,
    get_drap_status,
    search_documents,
    search_mrp,
    search_recalls_by_text,
)
from app.regulatory.normalization import extract_batches_from_text, normalize_batch


def detect_drap_intent(question: str) -> Optional[str]:
    """
    Zero-latency intent classifier for DRAP regulatory, recall, and MRP questions.
    Returns a recall, MRP lookup, price comparison, or regulatory intent.
    """
    q = (question or "").casefold().strip()
    if not q:
        return None
    if re.search(r"\b(recall(?:ed)?|spurious|falsified|substandard|adulterated|unregistered|rapid alert|banned\s+(?:drug|medicine|batch))\b", q):
        return "recall"
    if re.search(r"\b(drap)\b", q) and re.search(r"\b(batch|lot|safe|alert|warning|recall)\b", q) and not re.search(r"\b(guideline|guidelines|lot release|rule|rules|directive|policy)\b", q):
        return "recall"
    if re.search(r"\b(overpric(?:ed|ing)|overcharg(?:e|ed|ing))\b", q) or (
        re.search(r"\b(mrp|maximum retail price|price cap|drap)\b", q)
        and re.search(r"\b(compare|exceed(?:s|ed|ing)?|above|higher than|more than|over the)\b", q)
    ):
        return "mrp_comparison"
    if re.search(r"\b(mrp|maximum retail price|official price|drap price|price notification|sro)\b", q):
        return "mrp"
    if re.search(r"\b(drap|pharmacovigilance|med[- ]?vigilance|national pharmacovigilance|regulatory guideline|therapeutic goods)\b", q):
        return "regulatory"
    return None


def _extract_inventory_batches(records: Any) -> List[str]:
    """Extract unique batch/lot strings from a pharmacy inventory DataFrame."""
    if records is None:
        return []
    try:
        if hasattr(records, "columns"):
            batch_cols = [c for c in records.columns if any(k in str(c).lower() for k in ("batch", "lot"))]
            seen = set()
            out: List[str] = []
            for col in batch_cols:
                for val in records[col].dropna().astype(str).tolist():
                    cleaned = val.strip()
                    norm = normalize_batch(cleaned)
                    if norm and norm not in seen:
                        seen.add(norm)
                        out.append(cleaned)
            return out
    except Exception:
        pass
    return []


def _format_disclaimer(last_synced_at: Optional[str]) -> str:
    synced_str = last_synced_at or "Not yet synced"
    return (
        f"\n\n---\n*Source: DRAP (`dra.gov.pk`) · Last synced: {synced_str}. "
        "Official DRAP notifications remain the final regulatory authority.*"
    )


def answer_drap_question(
    question: str,
    *,
    records: Any = None,
    file_ids=None,
    source_files=None,
) -> Optional[Tuple[str, List[Dict[str, Any]], Dict[str, Any]]]:
    """
    Answer a DRAP recall, MRP, or regulatory question deterministically from the
    local DRAP SQLite/FTS5 cache, cross-checking active inventory when available.
    Returns (answer_text, sources_list, computed_values) or None if DRAP cache is empty.
    """
    intent = detect_drap_intent(question)
    if not intent:
        return None

    status = get_drap_status(DRAP_DB_PATH)
    if not status.get("available"):
        return (
            "The local DRAP regulatory cache (`dra.gov.pk`) has not been synced yet. "
            "Please click **Check DRAP Updates** (or call `/api/regulatory/drap/sync`) while online to download the latest recalls, MRP prices, and safety alerts.",
            [],
            {"drap_intent": intent, "available": False},
        )

    sources: List[Dict[str, Any]] = []
    footer = _format_disclaimer(status.get("last_synced_at"))

    if intent == "mrp_comparison":
        from app.regulatory.mrp_comparison import compare_prices

        if not status.get("mrp_count"):
            return "There are no cached DRAP MRP records to compare against." + footer, [], {"drap_intent": intent, "status": "unavailable"}
        if not (file_ids or source_files):
            return "Select the sales data you want to compare with the DRAP price cache.", [], {"drap_intent": intent, "status": "needs_clarification"}
        if re.search(r"\b(?:today|yesterday|(?:last|this|previous|current)\s+(?:\d+\s+)?(?:days?|weeks?|months?|years?)|20\d{2})\b", question, re.I):
            return "This check uses the sale dates in the selected records. Select records for the period you want audited so I don't compare rows outside that period.", [], {"drap_intent": intent, "status": "needs_clarification"}
        answer, references, values = compare_prices(file_ids, source_files, DRAP_DB_PATH)
        return answer + footer, references, values

    if intent == "recall":
        explicit_batches = extract_batches_from_text(question)
        inv_batches = _extract_inventory_batches(records)
        matched_explicit = find_recalls_by_batches(explicit_batches) if explicit_batches else []
        matched_inv = find_recalls_by_batches(inv_batches) if inv_batches else []

        lines: List[str] = []
        if explicit_batches:
            if matched_explicit:
                lines.append(f"**DRAP Recall Match Found** for batch `{', '.join(explicit_batches)}`:")
                for r in matched_explicit:
                    lines.append(
                        f"- **{r['product_name']}** (Batch `{r['batch_no']}` · {r['recall_class']} · {r['alert_date']})\n"
                        f"  {r['title']} — [DRAP Notice]({r['source_url']})"
                    )
                    sources.append({"title": r["title"], "url": r["source_url"], "date": r["alert_date"], "type": "drap_recall"})
            else:
                lines.append(
                    f"No DRAP recall alert was found in the local cache for batch `{', '.join(explicit_batches)}` "
                    f"(checked against {status['recall_count']} cached recall batch entries)."
                )
        if inv_batches:
            if matched_inv:
                lines.append(f"**Inventory Cross-Check Warning:** {len(matched_inv)} batch(es) in your active stock match DRAP recall alerts:")
                for r in matched_inv:
                    lines.append(
                        f"- **{r['product_name']}** — Batch `{r['batch_no']}` ({r['recall_class']}, {r['alert_date']}) — [DRAP Notice]({r['source_url']})"
                    )
                    sources.append({"title": r["title"], "url": r["source_url"], "date": r["alert_date"], "type": "drap_recall"})
            else:
                lines.append(
                    f"**Inventory Cross-Check:** Checked {len(inv_batches)} unique batch numbers from your active stock against "
                    f"{status['recall_count']} DRAP recall alerts — **0 matches found**."
                )

        if not explicit_batches and not matched_inv:
            recent = search_recalls_by_text(question, limit=6)
            if recent:
                lines.append("**Matching / Recent DRAP Recall & Rapid Alerts:**")
                for r in recent:
                    lines.append(
                        f"- **{r['product_name']}** · Batch `{r['batch_no']}` ({r['recall_class']}, {r['alert_date']}) — [Notice]({r['source_url']})"
                    )
                    sources.append({"title": r["title"], "url": r["source_url"], "date": r["alert_date"], "type": "drap_recall"})
            else:
                lines.append("No matching DRAP recall alerts found in the local cache.")

        return (
            "\n".join(lines) + footer,
            sources,
            {"drap_intent": "recall", "recall_count": status["recall_count"], "inventory_batches_checked": len(inv_batches), "inventory_matches": len(matched_inv)},
        )

    if intent == "mrp":
        mrp_rows = search_mrp(question, limit=8)
        if not mrp_rows:
            return (
                f"No matching product was found in the cached DRAP MRP index ({status['mrp_count']} entries)." + footer,
                [],
                {"drap_intent": "mrp", "mrp_count": status["mrp_count"]},
            )
        lines = [f"**DRAP Official Maximum Retail Price (MRP) Records** (from `{status['mrp_count']}` cached entries):"]
        for m in mrp_rows:
            price_str = f"Rs {m['mrp_pkr']:,.2f}" if m.get("mrp_pkr") is not None else (m.get("mrp_raw") or "N/A")
            lines.append(
                f"- **{m['product_name']}** ({m.get('pack_size') or 'Standard pack'}) — **{price_str}** "
                f"· Reg# `{m.get('reg_no') or 'N/A'}` · {m.get('manufacturer') or 'Unknown'} · Effective: {m.get('effective_from') or 'N/A'}"
            )
            sources.append({"title": m["product_name"], "url": m["source_url"], "date": m.get("effective_from", ""), "type": "drap_mrp"})
        return (
            "\n".join(lines) + footer,
            sources,
            {"drap_intent": "mrp", "matches": len(mrp_rows)},
        )

    # General regulatory / pharmacovigilance / guidelines Q&A
    docs = search_documents(question, limit=5)
    if not docs:
        return (
            f"No matching DRAP regulatory notice was found in the {status['document_count']} cached documents." + footer,
            [],
            {"drap_intent": "regulatory", "document_count": status["document_count"]},
        )
    lines = ["**DRAP Regulatory & Safety Notices:**"]
    for d in docs:
        snippet = (d.get("content_text") or "").replace("\n", " ").strip()[:240]
        lines.append(
            f"- **{d['title']}** ({d.get('published_date') or 'N/A'} · `{d['category']}`)\n"
            f"  {snippet}... — [Read on dra.gov.pk]({d['url']})"
        )
        sources.append({"title": d["title"], "url": d["url"], "date": d.get("published_date", ""), "type": "drap_document"})
    return (
        "\n".join(lines) + footer,
        sources,
        {"drap_intent": "regulatory", "matches": len(docs)},
    )
