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
    if re.search(r"\b(recalls?|recalled|spurious|falsified|substandard|adulterated|unregistered|rapid alerts?|banned\s+(?:drugs?|medicines?|batches?))\b", q):
        return "recall"
    if re.search(r"\b(drap)\b", q) and re.search(r"\b(batch(?:es)?|lots?|safe|alerts?|warnings?|recalls?)\b", q) and not re.search(r"\b(guideline|guidelines|lot release|rule|rules|directive|policy)\b", q):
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


def _is_batch_number_col(col_name: str) -> bool:
    cl = re.sub(r"^_extra\.", "", str(col_name or ""), flags=re.I).strip().casefold()
    if not any(k in cl for k in ("batch", "lot")):
        return False
    # Never treat surrogate primary/foreign keys (BatchID, batch_id, LotID) as pharmaceutical batch numbers
    if re.search(r"(?:^|_)(?:batch|lot)_?id$", cl) or cl.endswith("_id"):
        return False
    return True


def _extract_inventory_batches(records: Any) -> List[str]:
    """Extract unique batch/lot strings from a pharmacy inventory DataFrame."""
    if records is None:
        return []
    try:
        if hasattr(records, "columns"):
            batch_cols = [c for c in records.columns if _is_batch_number_col(c)]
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
        if values.get("status") == "unsupported":
            # POS tables without DRAPRegistrationNumber cannot pass exact legal
            # registration-number matching, so provide a transparent product-name
            # cross-check against the cached DRAP MRP index.
            is_broad_catalog_compare = bool(re.search(
                r"\b(our|my|all|store|inventory|pos|selling)\s+(?:prices?|products?|medicines?|drugs?|items?|catalog)\b",
                question,
                re.I,
            ))
            mrp_hits = [] if is_broad_catalog_compare else search_mrp(question, limit=6)
            fallback_lines: List[str] = []
            if mrp_hits:
                fallback_lines.append(f"**Official DRAP MRP Reference** (from `{status['mrp_count']}` cached entries):")
                for m in mrp_hits:
                    price_str = f"PKR {m['mrp_pkr']:,.2f}" if m.get("mrp_pkr") is not None else (m.get("mrp_raw") or "N/A")
                    fallback_lines.append(
                        f"- **{m['product_name']}** ({m.get('pack_size') or 'Standard pack'}) — **{price_str}** "
                        f"· Reg# `{m.get('reg_no') or 'N/A'}` · Effective: {m.get('effective_from') or 'N/A'}"
                    )
                    references.append({"title": m["product_name"], "url": m.get("source_url", ""), "date": m.get("effective_from", ""), "type": "drap_mrp"})
            pos_by_prod: Dict[str, float] = {}
            if records is not None and hasattr(records, "columns") and not records.empty:
                norm_cols = {re.sub(r"^_extra\.", "", str(c), flags=re.I).casefold(): c for c in records.columns}
                prod_col = next(
                    (norm_cols[k] for k in ("product_name", "productname", "product", "medicine_name", "item_name", "name", "product_id") if k in norm_cols),
                    None,
                )
                price_col = next(
                    (norm_cols[k] for k in ("unit_price", "unitprice", "sale_price", "saleprice", "selling_price", "mrp", "price", "rate") if k in norm_cols),
                    None,
                )
                if prod_col and price_col:
                    import pandas as _pd
                    tmp = records[[prod_col, price_col]].copy()
                    tmp["_p"] = tmp[prod_col].astype(str).str.strip()
                    tmp["_v"] = _pd.to_numeric(tmp[price_col], errors="coerce")
                    tmp = tmp[tmp["_v"].notna() & (tmp["_v"] > 0) & (tmp["_p"] != "") & (tmp["_p"].str.lower() != "nan")]
                    if not tmp.empty:
                        pos_by_prod = tmp.groupby("_p")["_v"].max().to_dict()
            # Fallback to direct SQLite/tabular tables when canonical frame lacked product/price pairs
            if not pos_by_prod and (file_ids or source_files):
                try:
                    from app.rag.dynamic_sql_analyst import _resolve_db_tables, _execute_readonly_sql
                    db_paths, db_tables = _resolve_db_tables(file_ids, source_files, domain="pharmacy")
                    for db_n, tbls in db_tables.items():
                        for tbl in tbls:
                            cols_r, _ = _execute_readonly_sql(db_paths, f'SELECT * FROM "{db_n}"."{tbl}" LIMIT 1')
                            nc = {str(c).casefold(): str(c) for c in cols_r}
                            pc = next((nc[k] for k in ("productname", "product_name", "name", "drugname", "item_name", "medicine_name") if k in nc), None)
                            prc = next((nc[k] for k in ("mrp", "unitprice", "unit_price", "saleprice", "sale_price", "selling_price", "price") if k in nc), None)
                            if pc and prc:
                                _, r_rows = _execute_readonly_sql(
                                    db_paths,
                                    f'SELECT "{pc}", MAX(CAST("{prc}" AS REAL)) FROM "{db_n}"."{tbl}" WHERE "{pc}" IS NOT NULL AND CAST("{prc}" AS REAL) > 0 GROUP BY "{pc}" LIMIT 150',
                                )
                                for pn, pv in r_rows:
                                    if pn and pv and float(pv) > 0:
                                        pos_by_prod[str(pn).strip()] = max(pos_by_prod.get(str(pn).strip(), 0.0), float(pv))
                except Exception:
                    pass
            if pos_by_prod:
                compared_rows = []
                if mrp_hits:
                    for m in mrp_hits:
                        if m.get("mrp_pkr") is None:
                            continue
                        m_tok = re.split(r"[\s(\[]+", str(m["product_name"]).strip())[0].casefold()
                        if len(m_tok) < 3:
                            continue
                        for p_name, p_val in pos_by_prod.items():
                            if m_tok in p_name.casefold():
                                diff = p_val - float(m["mrp_pkr"])
                                compared_rows.append((p_name, p_val, m["product_name"], float(m["mrp_pkr"]), diff))
                                break
                else:
                    for p_name, p_val in list(pos_by_prod.items())[:100]:
                        first_tok = re.split(r"[\s(\[]+", p_name.strip())[0]
                        if len(first_tok) < 4:
                            continue
                        hits = search_mrp(first_tok, limit=5)
                        tok_re = re.compile(rf"\b{re.escape(first_tok.casefold())}\b")
                        matched_hit = next(
                            (
                                h for h in (hits or [])
                                if h.get("mrp_pkr") is not None
                                and tok_re.search(str(h.get("product_name") or "").casefold())
                            ),
                            None,
                        )
                        if matched_hit is not None:
                            mrp_v = float(matched_hit["mrp_pkr"])
                            compared_rows.append((p_name, p_val, matched_hit["product_name"], mrp_v, p_val - mrp_v))
                if compared_rows:
                    overpriced = [r for r in compared_rows if r[4] > 0.01]
                    if fallback_lines:
                        fallback_lines.append("")
                    fallback_lines.append(
                        f"**POS Selling Price vs. DRAP MRP (Name-Based Check):** "
                        f"Checked {len(pos_by_prod)} POS product(s); matched **{len(compared_rows)}** against cached DRAP MRP records — "
                        f"**{len(overpriced)}** priced above cached DRAP MRP."
                    )
                    fallback_lines.append("")
                    fallback_lines.append("| POS Product | POS Price | DRAP Reference | DRAP MRP | Difference |")
                    fallback_lines.append("| --- | ---: | --- | ---: | ---: |")
                    for p_name, p_val, d_name, mrp_v, diff in sorted(compared_rows, key=lambda x: -x[4])[:12]:
                        status_tag = f"+PKR {diff:,.2f} (Above MRP)" if diff > 0.01 else f"PKR {diff:,.2f} (Within MRP)"
                        fallback_lines.append(f"| {p_name} | PKR {p_val:,.2f} | {d_name} | PKR {mrp_v:,.2f} | {status_tag} |")
                    values["name_matched_count"] = len(compared_rows)
                    values["name_matched_overpriced"] = len(overpriced)
                elif is_broad_catalog_compare:
                    fallback_lines.append(
                        f"Checked **{len(pos_by_prod)}** product(s) from your selected POS data against `{status['mrp_count']}` cached DRAP MRP records — no direct brand-name matches were found."
                    )
            if fallback_lines:
                fallback_lines.append("")
                fallback_lines.append(
                    f"*Audit note: {answer} Name-based comparisons above are informational until DRAP registration numbers and pack units are recorded on sales rows.*"
                )
                return "\n".join(fallback_lines) + footer, references, values
        return answer + footer, references, values

    if intent == "recall":
        explicit_batches = extract_batches_from_text(question)
        inv_batches = _extract_inventory_batches(records)
        if not inv_batches and (file_ids or source_files):
            try:
                from app.rag.dynamic_sql_analyst import _resolve_db_tables, _execute_readonly_sql
                db_paths, db_tables = _resolve_db_tables(file_ids, source_files, domain="pharmacy")
                seen_b = set()
                for db_n, tbls in db_tables.items():
                    for tbl in tbls:
                        cols_r, _ = _execute_readonly_sql(db_paths, f'SELECT * FROM "{db_n}"."{tbl}" LIMIT 1')
                        b_cols = [str(c) for c in cols_r if _is_batch_number_col(c)]
                        for bc in b_cols:
                            _, b_rows = _execute_readonly_sql(db_paths, f'SELECT DISTINCT "{bc}" FROM "{db_n}"."{tbl}" WHERE "{bc}" IS NOT NULL LIMIT 2000')
                            for (val,) in b_rows:
                                cleaned = str(val).strip()
                                norm = normalize_batch(cleaned)
                                if norm and norm not in seen_b:
                                    seen_b.add(norm)
                                    inv_batches.append(cleaned)
            except Exception:
                pass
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
