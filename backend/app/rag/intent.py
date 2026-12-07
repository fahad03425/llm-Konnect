"""Operation-aware guards shared by regular and streaming chat."""
import re


_DOCUMENT_ID = re.compile(
    r"\b(?:invoice|receipt|bill|transaction|txn|drug|patient|prescription|order)\s+(?:(?:number|no\.?|id)\b\.?\s*)?[:#]?\s*"
    r"(?P<label>[a-z0-9_/-]*\d[a-z0-9_/-]*)\b"
    r"|\b(?P<code>(?:inv|invoice|rec|receipt|bill|txn|drg|pat|med|rx|po)[-_/]?[a-z0-9_/-]*\d{2,}[a-z0-9_/-]*)\b",
    re.I,
)


def document_ids(question: str) -> set[str]:
    """Extract explicit invoice, receipt, and bill identifiers from a request."""
    return {
        (match["label"] or match["code"]).casefold().replace("_", "-")
        for match in _DOCUMENT_ID.finditer(question)
    }


def supplier_ranking_request(question: str) -> tuple[str, int, str] | None:
    """Recognize supplier rankings with only a rank limit and optional spend basis."""
    q = " ".join(question.casefold().strip(" ?.! ").split())
    q = re.sub(r"^(who|what)['’]s\b", r"\1 is", q)
    cost_rank = re.fullmatch(
        r"which (?:supplier|vendor|wholesaler) cost (?:us|me) the (most|least)"
        r"(?: (?:across|for) all (?:selected )?records)?",
        q,
    )
    if cost_rank:
        return "spend", 1, "lowest" if cost_rank[1] == "least" else "highest"
    if re.fullmatch(
        r"(?:which supplier (?:did (?:i|we) spend the most with|received the most purchase spend)|"
        r"(?:which|what|who) (?:is|was) (?:my |our |the )?(?:biggest|largest|top) (?:supplier|vendor) by (?:total )?(?:purchase spend|purchase amount|spend))"
        r"(?: (?:across|for) all (?:selected )?records)?",
        q,
    ):
        return "spend", 1, "highest"
    match = re.fullmatch(
        r"(?:(?:which|what|who) (?:is|are|was) |(?:show|list|rank)(?: me)? )?"
        r"(?:my |our |the )?(biggest|largest|top|leading|smallest|lowest|bottom)(?: (\d{1,2}))? (?:suppliers?|vendors?)"
        r"(?: by (?:total )?(purchase spend|purchase amount|spend))?"
        r"(?: (?:across|for) all (?:selected )?records)?",
        q,
    )
    if match:
        rank, count, basis = match.groups()
        direction = "lowest" if rank in {"smallest", "lowest", "bottom"} else "highest"
        return ("spend" if basis else "ambiguous"), max(1, int(count or 1)), direction
    return None


def is_dataset_question_suggestion_request(question: str) -> bool:
    """Recognize requests for example questions grounded in the active scope."""
    q = (question or "").casefold().strip()
    return bool(
        re.search(r"\bwhat\s+(?:(?:other|more|else)\s+)?(?:(?:type|kind|kinds)(?:\s+of)?\s+)?questions?\s+can\s+you\s+answer\b", q)
        or re.search(r"\bwhat\s+can\s+you\s+help\s+(?:me\s+|us\s+)?with\b", q)
        or re.search(
            r"\b(?:give|suggest|list|show)\s+(?:me\s+)?(?:\d{1,2}\s+)?(?:some\s+|a\s+few\s+|example\s+|sample\s+)?questions?\b"
            r".{0,100}\b(?:specific|relevant|related|based|about|from|for|to)\b.{0,50}\b(?:data|dataset|database|file|table|scope|records?)\b",
            q,
        )
        or re.search(r"\bquestions?\s+(?:i|we)\s+can\s+ask\b.{0,60}\b(?:data|dataset|database|file|table|scope)\b", q)
    )


def is_dataset_overview_question(question: str) -> bool:
    """Recognize general requests asking what the active dataset/file is about."""
    q = (question or "").casefold().strip()
    if re.search(r"\b(calculate|compute|quantify|how much|how many|total|sum(?:med)?|aggregate|average|compare|percentage|percent|trend|rank|top \d+|margin|profit|revenue|count)\b", q):
        return False
    return bool(
        re.search(
            r"\bwhat\s+(?:is\s+)?(?:this|the)\s+(?:data|dataset|file|table|database|source|csv|excel)\s+(?:is\s+)?about\b"
            r"|\bwhat\s+(?:kinds?|types?)\s+of\s+(?:data|datasets?|files?|information|records?)\s+"
            r"(?:(?:is|are)\s+)?(?:this|(?:in|inside)\s+(?:this|the|my|our|your))\b"
            r"|\bwhat\s+(?:kinds?|types?)\s+of\s+(?:data|information|records?)\s+(?:does|do)\s+(?:this|the|my|our)\s+(?:dataset|file|workbook|database|table)\s+(?:have|contain|include|hold)\b"
            r"|\b(?:i\s+asked|asking|tell\s+me|what\s+is|explain|describe)\b.{0,30}\b(?:the\s+)?(?:types?|kinds?)\s+of\s+(?:data|dataset|database|file|records?)\b"
            r"|\b(?:describe|summari[sz]e|overview|explain|tell me about)\s+(?:this|the|my|our)\s+(?:data|dataset|file|table|database|source)\b"
            r"|\bwhat\s+(?:is|are)\s+in\s+(?:this|the)\s+(?:data|dataset|file|table|database|source)\b"
            r"|\bye\s+(?:data|file|dataset|database)\s+kis\s+(?:baray|baare|bare|cheez|qism|kism)\s+(?:mein|ka|ki)\b"
            r"|\bis\s+(?:data|file|dataset|database)\s+(?:mein|me)\s+kya\s+(?:hai|hy)\b",
            q,
        )
    )


def is_knowledge_question(question: str) -> bool:
    q = (question or "").casefold()
    # Explicit measurements take precedence over explanatory phrasing.
    if re.search(r"\b(calculate|compute|quantify|how much|how many|total|sum(?:med)?|aggregate|average|compare|percentage|percent|trend|rank|top \d+)\b", q):
        return False
    if (re.search(r"\b(tables?|columns?|fields?|schema)\b", q)
            and re.search(r"\b(describe|explain|what|which|available|exist|contain|mean)\b", q)):
        return True
    if re.search(r"\b(my|our|actual|measured|in (?:this|the|my|our) (?:data|dataset|database|store)|based on (?:the |my |our )?(?:data|records))\b", q):
        return False
    return bool(
        re.search(r"\b(define|definition|meaning|explain|what does .{0,60} mean|what is .{0,30} turnover|how (?:does|do) .{0,100}(?:affect|influence|work)|how .{0,60} calculated)\b", q)
        or (re.search(r"\b(tables?|columns?|fields?|schema)\b", q)
            and re.search(r"\b(describe|explain|what|which|available|exist|contain|mean)\b", q))
    )


def is_procedural_how_to_question(question: str) -> bool:
    """Recognize requests for application steps, distinct from data metrics."""
    q = (question or "").casefold()
    asks_how = re.search(r"\b(?:how\s+(?:do|can|should)\s+(?:i|we|you)|how\s+to|steps?\s+to|procedure|workflow|instructions?\s+for)\b", q)
    asks_action = re.search(
        r"\b(void|cancel|reverse|edit|change|create|configure|set\s+up|log\s+in|unlock|reprint|"
        r"record|sync|synchroni[sz]e|back\s*up|restore|export|import|delete|refund|close|reopen|"
        r"troubleshoot|fix|install|use)\b",
        q,
    )
    reports_symptom = re.search(
        r"\b(not working|stopped working|isn't working|is not working|won't|doesn't work|does not work|"
        r"error|issue|problem|trouble|failed|failure|keeps? (?:crashing|freezing|disconnecting))\b",
        q,
    )
    asks_troubleshooting = re.search(
        r"\b(what should (?:i|we) check|what can (?:i|we) do|how can (?:i|we) fix|how to fix|"
        r"how should (?:i|we) troubleshoot|what is wrong|how do (?:i|we) resolve)\b",
        q,
    )
    return bool((asks_how and asks_action) or (reports_symptom and asks_troubleshooting))


def analytics_request_guard(question: str):
    """Decline ambiguous or compound analyses before a generic KPI claims them."""
    q = (question or "").casefold()
    reason = None
    status = "needs_clarification"
    if re.search(r"\b(?:specific|particular) products?\b", q):
        reason = "Which product or products should I analyse, and over what date range? Please provide their names or IDs."
    elif re.search(r"\b(purchase|purchasing|buying) patterns?\b", q) and re.search(r"\b(high[- ]value|valuable) items?\b", q):
        reason = "Should I rank products by sales revenue, unit price, or purchase frequency, and for which period? Customer purchase patterns and product rankings require separate measures."
    elif re.search(r"\b(?:impact|effect|influence)\b", q) and re.search(r"\bpayment methods?\b", q):
        reason = "I can compare average transaction amounts by payment method, but that comparison does not establish cause and effect. Which date range should I compare?"
    elif re.search(r"\binventory turnover\b", q) and not is_knowledge_question(q):
        reason = "Inventory turnover requires cost of goods sold and average inventory value for the same period. Specify the period and select records containing those measures; sales totals alone cannot answer this."
        status = "unavailable"
    elif (
        re.search(r"\bperformance\b", q)
        and not re.search(r"\b(sales?|revenue|units?|quantity|stock|inventory|profit|margin|receipts?|transactions?|collections?|balance|unpaid)\b", q)
        and not re.search(r"\b(improve|grow|boost|increase|optimi[sz]e|suggest\w*|recommend\w*|advice|tips?|strategy|strategies|how\s+(?:can|could|do)\s+(?:i|we))\b", q)
    ):
        reason = "Which performance measure would you like to review: sales/revenue, units sold, profit/margin, or stock levels?"
    if reason is None:
        return None
    return {"answer": reason, "values": {"status": status}, "source_rows": []}
