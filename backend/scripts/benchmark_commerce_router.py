"""Offline benchmark of the current commerce chat handlers against independent expectations."""

from argparse import ArgumentParser
from collections import defaultdict
import csv
from dataclasses import asdict, dataclass, field
from datetime import date
from io import StringIO
import json
from pathlib import Path
import re
from unittest.mock import Mock, patch

import pandas as pd

from app.analytics import commerce_queries
from app.analytics.domains import ecommerce
from app.analytics.filters import KPIFilters
from app.api import chat as chat_api
from app.rag.chat import RAGChat
from app.rag.models import ChatRequest
from app.rag.router import extract_filters


def sources():
    # Independent export layouts. Explicit mappings represent operator-approved fields.
    def read(name, grain, store, data, mapping):
        frame = pd.read_csv(StringIO(data.strip()), dtype={"Ticket": str, "TillRef": str, "Alias": str})
        return frame.rename(columns=mapping).assign(
            record_grain=grain, store_id=store, currency="CAD", source_file=name + ".csv",
            source_row=range(2, len(frame) + 2),
        )

    tills = read("tills", "order_line", "copper-north", """
Ticket,Position,Booked,Destination,Dept,Alias,VariantKey,Eaches,BeforeDiscount,Recorded,Discount,Status
0042,A,2024-03-31,Chile,Outerwear,007,V-101,2,120,100,20,paid
0042,B,2024-03-31,Chile,Outdoor,019,V-203,1,20,20,0,paid
0043,A,2024-04-01,Peru,Outerwear,007,V-102,3,90,90,0,paid
0044,A,2024-04-20,Chile,Outdoor,019,V-203,4,200,200,0,paid
0045,A,2024-05-14,Peru,Outdoor,019,V-203,2,120,120,0,paid
0046,A,2024-06-30,Chile,Outerwear,007,V-101,1,50,50,0,paid
0047,A,2024-07-01,Peru,Outerwear,007,V-101,10,800,800,0,paid
0048,A,2024-04-18,Chile,Outdoor,019,V-203,99,999,999,0,cancelled
""", dict(Ticket="order_id", Position="line_id", Booked="date", Destination="customer_country",
          Dept="category", Alias="product_sku", VariantKey="variant_id", Eaches="quantity",
          BeforeDiscount="gross_amount", Recorded="sale_amount", Discount="discount_amount",
          Status="payment_status"))
    cash = read("cash-journal", "refund_event", "copper-north", """
TillRef,Reversal,Effective,AmountBack,GoodsBack
0042,R-041,2024-04-02,45,40
0043,R-042,2024-04-25,20,20
0044,R-043,2024-05-02,70,60
0046,R-044,2024-07-02,15,15
""", dict(TillRef="order_id", Reversal="refund_id", Effective="refund_date",
          AmountBack="refund_amount", GoodsBack="merchandise_refund_amount"))
    cash["date"] = cash["refund_date"]
    cash["unallocated_order_refund_amount"] = cash["refund_amount"] - cash["merchandise_refund_amount"]
    inventory = read("bin-counts", "inventory_observation", "copper-north", """
Alias,VariantKey,Bin,ReadAt,OnHand
007,V-101,west,2024-06-30,7
007,V-102,west,2024-06-30,11
019,V-203,west,2024-06-30,4
""", dict(Alias="product_sku", VariantKey="variant_id", Bin="location_id",
          ReadAt="date", OnHand="stock_qty"))
    outlet = read("outlet-book", "order_header", "spruce-east", """
TillRef,Processed,BuyerNation,TicketTotal,State
0042,2024-04-01,Peru,600,paid
0049,2024-05-02,Chile,10,paid
""", dict(TillRef="order_id", Processed="date", BuyerNation="customer_country",
          TicketTotal="sale_amount", State="payment_status"))
    return {"tills": tills, "cash-journal": cash, "bin-counts": inventory, "outlet-book": outlet}


@dataclass(frozen=True)
class Case:
    id: str
    family: str
    en: str
    ur: str
    metric: str
    value: float | None
    scope: tuple[str, ...] = ("tills",)
    filters: dict = field(default_factory=dict)
    group: str | None = None
    rank: str | None = None
    limit: int | None = None
    selectors: tuple = ()
    breakdown: tuple = ()
    reason: str | None = None
    lookup: str | None = None
    context: tuple = ()
    prior_scope: tuple | None = None
    unit: str | None = None


def cases():
    north = ("tills", "cash-journal")
    stock = ("bin-counts",)
    month = {"year": 2024, "month": 4}
    quarter = {"date_from": "2024-04-01", "date_to": "2024-06-30"}
    march = ("How much cash was refunded in March 2024 by refund date?",
             "March 2024 mein refund date ke hisaab se total refund kitna tha?")
    chile = ('How much revenue did we record for country "Chile" in April 2024?',
             'April 2024 mein country "Chile" ki aamdani kitni thi?')
    return [
        Case("F01", "refund basis", "Total cash refunds posted in April 2024 by refund date?",
             "April 2024 mein refund date ke mutabiq kitna cash refund hua?",
             "total_refunds_ecom", 65, north, dict(month, options={"date_basis": "refund_date"}), unit="CAD"),
        Case("F02", "refund basis", "How much was refunded for the April 2024 order cohort?",
             "April 2024 mein order date ke hisaab se kitni raqam refund hui?",
             "total_refunds_ecom", 90, north, dict(month, options={"date_basis": "order_cohort"}), unit="CAD"),
        Case("F03", "refund basis", "March 2024 orders: total refund by order cohort?",
             "March 2024 ke orders ka order cohort ke mutabiq total refund kitna tha?",
             "total_refunds_ecom", 45, north,
             {"year": 2024, "month": 3, "options": {"date_basis": "order_cohort"}}, unit="CAD"),
        Case("F04", "refund basis", "Show total refunds by refund date for July 2024.",
             "July 2024 mein refund date ke hisaab se total refund bata dein.",
             "total_refunds_ecom", 15, north,
             {"year": 2024, "month": 7, "options": {"date_basis": "refund_date"}}, unit="CAD"),
        Case("T01", "follow-up", "What about April 2024?", "Aur April 2024 mein?",
             "total_refunds_ecom", 65, north, dict(month, options={"date_basis": "refund_date"}),
             context=march, unit="CAD"),
        Case("T02", "follow-up", "And for Peru instead?", "Aur Peru ke liye?",
             "commerce_revenue", 90, filters=month, selectors=(("customer_country", "peru"),),
             context=chile, unit="CAD"),
        Case("T03", "follow-up", "And May 2024?", "Aur May 2024 mein?",
             "commerce_revenue", None, filters={"year": 2024, "month": 5},
             selectors=(("customer_country", "chile"),), context=chile, reason=r"match|no eligible"),
        Case("T04", "follow-up", "Use order cohort instead for that same month.",
             "Ussi mahinay ka order cohort use karo.",
             "total_refunds_ecom", 45, north,
             {"year": 2024, "month": 3, "options": {"date_basis": "order_cohort"}}, context=march, unit="CAD"),
        Case("T05", "scope change", "What about April 2024?", "Aur April 2024 mein?",
             "total_refunds_ecom", None, ("outlet-book",),
             dict(month, options={"date_basis": "refund_date"}), context=march,
             prior_scope=north, reason=r"event date|refund evidence"),
        Case("S01", "SKU and identity", "What stock is on hand for SKU 007?",
             "SKU 007 ka inventory stock kitna hai?",
             "ecommerce_sku_lookup", None, stock, reason=r"multiple variants|ambiguous", lookup="SKU 007"),
        Case("S02", "SKU and identity", "Give me the inventory quantity for variant V-102.",
             "Variant V-102 ka inventory kitna hai?",
             "ecommerce_sku_lookup", 11, stock, lookup="variant V-102"),
        Case("S03", "SKU and identity", "How much stock is recorded for SKU 7?",
             "SKU 7 ka stock kitna hai?",
             "ecommerce_sku_lookup", None, stock, reason=r"not found", lookup="SKU 7"),
        Case("S04", "SKU and identity", "How much was refunded for order #0042?",
             "Order #0042 ka total refund kitna hua?",
             "ecommerce_order_lookup", 45, north, lookup="order #0042", unit="CAD"),
        Case("S05", "SKU and identity", "How much was refunded for order #0042?",
             "Order #0042 ka total refund kitna hua?",
             "ecommerce_order_lookup", None, (*north, "outlet-book"),
             reason=r"multiple|store|ambiguous", lookup="order #0042"),
        Case("R01", "time and ranking", "Which country led in recorded revenue in Q2 2024?",
             "Q2 2024 ki aamdani mein sab se aage kaunsa mulk tha?",
             "commerce_revenue", 250, filters=quarter, group="customer_country", rank="desc", limit=1,
             breakdown=(("Chile", 250),), unit="CAD"),
        Case("R02", "time and ranking", "Rank the top 2 categories by units sold in Q2 2024.",
             "Q2 2024 mein units sold ke hisaab se top 2 categories batao.",
             "commerce_units", 6, filters=quarter, group="category", rank="desc", limit=2,
             breakdown=(("Outdoor", 6), ("Outerwear", 4)), unit="units"),
        Case("R03", "time and ranking", "Which country had the lowest revenue in April 2024?",
             "April 2024 mein kis mulk ki revenue sab se kam thi?",
             "commerce_revenue", 90, filters=month, group="customer_country", rank="asc", limit=1,
             breakdown=(("Peru", 90),), unit="CAD"),
        Case("R04", "time and ranking", "For country Chile, rank the top 2 categories by units sold in Q2 2024.",
             "Q2 2024 mein country Chile ke liye units sold ke hisaab se top 2 categories batao.",
             "commerce_units", 4, filters=quarter, group="category", rank="desc", limit=2,
             selectors=(("customer_country", "chile"),), breakdown=(("Outdoor", 4), ("Outerwear", 1)), unit="units"),
        Case("E01", "missing evidence", "Give me recorded profit for country Peru in April 2024.",
             'April 2024 mein country "Peru" ka munafa bata dein.',
             "commerce_reported_profit", None, ("outlet-book",), month,
             selectors=(("customer_country", "peru"),), reason=r"reported profit"),
        Case("E02", "missing evidence", "What was refunded by refund date in April 2024?",
             "April 2024 mein refund date ke mutabiq total refund kitna tha?",
             "total_refunds_ecom", None, ("outlet-book",),
             dict(month, options={"date_basis": "refund_date"}), reason=r"event date|refund evidence"),
    ]


def fresh_cases():
    north = ("tills", "cash-journal")
    april = {"year": 2024, "month": 4}
    quarter = {"date_from": "2024-04-01", "date_to": "2024-06-30"}
    peru = (("customer_country", "peru"),)
    chile = (("customer_country", "chile"),)
    country_rank = ('Rank categories by units sold for country "Chile" in Q2 2024.',
                    'Q2 2024 mein country "Chile" ki categories units sold ke hisaab se rank karo.')
    refund = ("Total cash refunds by order date for April 2024?",
              "April 2024 mein order date ke mutabiq kul refund kitna tha?")
    return [
        Case("N01", "refund wording", "By order date, how much money was refunded on purchases made in March 2024?",
             "March 2024 ki purchases par order date ke mutabiq kitni payment refund hui?",
             "total_refunds_ecom", 45, north,
             {"year": 2024, "month": 3, "options": {"date_basis": "order_cohort"}}, unit="CAD"),
        Case("N02", "refund wording", "By refund date, how much cash did we give back in May 2024?",
             "May 2024 mein refund date ke mutabiq customers ko kitni raqam wapas di?",
             "total_refunds_ecom", 70, north,
             {"year": 2024, "month": 5, "options": {"date_basis": "refund_date"}}, unit="CAD"),
        Case("N03", "follow-up", 'How about country "Peru"?', 'Aur country "Peru" ke liye?',
             "commerce_units", 3, filters=quarter, selectors=peru, group="category", rank="desc", limit=1,
             breakdown=(("Outerwear", 3),), context=country_rank, unit="units"),
        Case("N04", "follow-up", "And Q3 2024?", "Aur Q3 2024 mein?",
             "commerce_units", None, filters={"date_from": "2024-07-01", "date_to": "2024-09-30"},
             selectors=chile, group="category", rank="desc", limit=1,
             context=country_rank, reason=r"match|no eligible"),
        Case("N05", "follow-up", "Switch to refund date for the same period.",
             "Ussi period ke liye refund date use karo.",
             "total_refunds_ecom", 65, north, dict(april, options={"date_basis": "refund_date"}),
             context=refund, unit="CAD"),
        Case("N06", "filter and ranking", 'In Q2 2024, which category made the least revenue for country "Peru"?',
             'Q2 2024 mein country "Peru" ki kis category ki aamdani sabse kam thi?',
             "commerce_revenue", 90, filters=quarter, group="category", rank="asc", limit=1,
             selectors=peru, breakdown=(("Outerwear", 90),), unit="CAD"),
        Case("N07", "filter and ranking", 'Show the top 2 categories by revenue for country "Peru" in Q2 2024.',
             'Q2 2024 mein country "Peru" ki top 2 categories revenue ke hisaab se batao.',
             "commerce_revenue", 120, filters=quarter, group="category", rank="desc", limit=2,
             selectors=peru, breakdown=(("Outdoor", 120), ("Outerwear", 90)), unit="CAD"),
        Case("N08", "filter and ranking", 'In April 2024, which country sold the most units in category "Outdoor"?',
             'April 2024 mein category "Outdoor" ke sab se zyada units kis mulk mein bike?',
             "commerce_units", 4, filters=april, group="customer_country", rank="desc", limit=1,
             selectors=(("category", "outdoor"),), breakdown=(("Chile", 4),), unit="units"),
        Case("N09", "missing evidence", "How much was refunded by order cohort for April 2024 purchases?",
             "April 2024 ke orders ka order cohort ke mutabiq refund kitna tha?",
             "total_refunds_ecom", None, ("outlet-book",),
             dict(april, options={"date_basis": "order_cohort"}), reason=r"refund evidence"),
        Case("N10", "SKU and identity", "How many units are on hand for item code 007?",
             "Item code 007 ka on-hand stock kitna hai?",
             "ecommerce_sku_lookup", None, ("bin-counts",),
             reason=r"multiple variants|ambiguous", lookup="SKU 007"),
        Case("N11", "refund wording", "What was the total refund by effective refund date in July 2024?",
             "July 2024 mein effective refund date par kitna refund record hua?",
             "total_refunds_ecom", 15, north,
             {"year": 2024, "month": 7, "options": {"date_basis": "refund_date"}}, unit="CAD"),
        Case("N12", "filter and ranking", "Which country led Q2 2024 revenue for category Outdoor?",
             "Q2 2024 mein category Outdoor ke liye kis mulk ki aamdani sab se aage thi?",
             "commerce_revenue", 200, filters=quarter, group="customer_country", rank="desc", limit=1,
             selectors=(("category", "outdoor"),), breakdown=(("Chile", 200),), unit="CAD"),
    ]


def gold(case, records):
    filters = KPIFilters.from_dict(case.filters)
    if case.metric == "total_refunds_ecom":
        return ecommerce.total_refunds_ecom(records, filters)
    if case.lookup:
        action = "stock" if case.metric == "ecommerce_sku_lookup" else "refund"
        return ecommerce.analyze_ecommerce_question(f"{case.lookup} {action}", records, filters)
    intent = commerce_queries.CommerceIntent(
        metric=commerce_metric(case), dimension=case.group, rank=case.rank,
        limit=case.limit or 20, selectors=case.selectors,
    )
    return commerce_queries.execute_commerce_intent(intent, records, filters)


def commerce_metric(case):
    return "aov" if case.metric == "average_order_value_ecom" else case.metric.removeprefix("commerce_")


def result_matches(case, entry):
    if not entry:
        return False
    if case.reason:
        return (entry.get("value") is None and entry.get("status") in {"unavailable", "partial"}
                and bool(re.search(case.reason, entry.get("reason") or "", re.I)))
    rows = entry.get("breakdown") or []
    return (entry.get("status") == "ok" and entry.get("value") == case.value
            and (case.unit is None or entry.get("unit") == case.unit)
            and (not case.breakdown or tuple((r.get("group"), r.get("value")) for r in rows) == case.breakdown))


def payload_entry(case, result):
    values = result.get("computed_values") or {}
    if case.metric in values:
        return values[case.metric]
    exact = values.get("exact_lookup")
    if case.lookup and isinstance(exact, dict):
        return exact
    lookup = values.get("record_lookup")
    if case.lookup and isinstance(lookup, dict) and isinstance(lookup.get("value"), dict):
        return lookup["value"]
    return None


def summarize_trace(case, trace):
    requested = next((item["filters"] for item in trace if item["kind"] == "request"), {})
    if case.lookup:
        observed = next((item for item in reversed(trace) if item["kind"] == "specialized"), {})
        token = case.lookup.split()[-1].lstrip("#")
        return bool(observed.get("key") == case.metric
                    and re.search(rf"(?<![\w-]){re.escape(token)}(?![\w-])", observed["question"], re.I))
    if case.metric == "total_refunds_ecom":
        observed = next((item for item in reversed(trace) if item["kind"] == "specialized"
                         and item.get("key") == case.metric), {})
        return bool(observed and filters_match(case.filters, observed["filters"], requested))
    observed = next((item for item in reversed(trace) if item["kind"] == "commerce"), {})
    plan = observed.get("intent", {})
    return bool(plan.get("metric") == commerce_metric(case)
                and plan.get("dimension") == case.group and plan.get("rank") == case.rank
                and (case.limit is None or plan.get("limit") == case.limit)
                and plan.get("selectors") == case.selectors and not plan.get("channels")
                and not any(plan.get(key) for key in ("average", "share", "comparison"))
                and filters_match(case.filters, observed["filters"], requested))


def filters_match(expected, actual, requested):
    relevant = {key: actual[key] for key in ("year", "month", "day", "date_from", "date_to", "options")
                if actual.get(key)}
    if expected.get("year") and expected.get("month") and not expected.get("date_from"):
        # The chat expands or clips a requested calendar month to observed dates.
        # Match the requested month/year independently of that coverage policy.
        for key in ("date_from", "date_to"):
            if key in relevant:
                bound = date.fromisoformat(relevant[key])
                if (bound.year, bound.month) == (expected["year"], expected["month"]):
                    relevant.pop(key)
    if {"date_from", "date_to"} <= expected.keys() and {"date_from", "date_to"} <= relevant.keys():
        start, end = expected["date_from"], expected["date_to"]
        if (requested.get("date_from"), requested.get("date_to")) == (start, end) and (
            start <= relevant["date_from"] <= relevant["date_to"] <= end
        ):
            relevant.update(date_from=start, date_to=end)
    return relevant == expected


def run(suite, frames=None):
    frames = frames if frames is not None else sources()
    outcomes = []
    original_execute = commerce_queries.execute_commerce_intent
    original_specialized = ecommerce.analyze_ecommerce_question
    for case in suite:
        records = pd.concat([frames[name] for name in case.scope], ignore_index=True)
        reference = gold(case, records)
        from app.analytics.seam import results_to_payload
        reference_payload = results_to_payload({reference.key: reference})[reference.key] if reference else None
        for language, question, index in (("en", case.en, 0), ("ur-Latn", case.ur, 1)):
            for streaming in (False, True):
                trace, loads, history = [], [], defaultdict(list)

                def execute(intent, records, filters):
                    trace.append(dict(kind="commerce", intent=asdict(intent), filters=filters.as_dict()))
                    return original_execute(intent, records, filters)

                def analyze(question, records, filters, *args, **kwargs):
                    result = original_specialized(question, records, filters, *args, **kwargs)
                    trace.append(dict(kind="specialized", question=question, filters=filters.as_dict(),
                                      key=result.key if result else None))
                    return result

                def selected(request, filters):
                    loads.append(list(request.file_ids or []))
                    return pd.concat([frames[name] for name in request.file_ids], ignore_index=True), []

                def append(session_id, role, content, **metadata):
                    history[session_id].append(dict(role=role, content=content, **metadata))

                session = Mock()
                session.append_turn.side_effect = append
                session.get_history.side_effect = lambda sid: list(history[sid])
                session.get_last_assistant_turn.side_effect = lambda sid: next(
                    (turn for turn in reversed(history[sid]) if turn["role"] == "assistant"), None,
                )
                with patch("app.rag.chat.KnowledgeBase"), patch("app.rag.chat.session_manager", session), patch(
                    "app.rag.chat.llm", Mock(model="offline", resolve_chat_model=Mock(side_effect=RuntimeError("Offline")))
                ), patch.object(commerce_queries, "execute_commerce_intent", execute), patch.object(
                    ecommerce, "analyze_ecommerce_question", analyze
                ), patch.object(chat_api, "StreamingResponse", wraps=chat_api.StreamingResponse) as response_factory:
                    chat = RAGChat()
                    chat.kb.search.return_value = []
                    chat._get_records_for_analytics = selected
                    original_intent_question = chat._intent_question

                    def trace_intent_question(question, request):
                        effective = original_intent_question(question, request)
                        trace.append(dict(kind="request", question=effective,
                                          filters=extract_filters(effective, request.domain)))
                        return effective

                    chat._intent_question = trace_intent_question

                    def ask(text, scope):
                        request = ChatRequest(question=text, domain="ecommerce", file_ids=list(scope),
                                              session_id="holdout")
                        if not streaming:
                            return chat_api.chat(request).model_dump()
                        chat_api.chat_stream(request)
                        events = [json.loads(line) for line in response_factory.call_args.args[0]]
                        return {**events[-1], "answer": "".join(event.get("chunk") or "" for event in events)}

                    with patch.object(chat_api, "rag_chat", chat):
                        try:
                            prior = ask(case.context[index], case.prior_scope or case.scope) if case.context else None
                            trace.clear()
                            loads.clear()
                            result = ask(question, case.scope)
                        except Exception as exc:
                            result = {"error": str(exc)}
                            prior = None

                entry = payload_entry(case, result)
                intent_ok = summarize_trace(case, trace)
                evidence_ok = (result_matches(case, entry) if case.reason else
                               bool(entry and entry.get("status") == "ok")) if intent_ok else None
                expected_files = {f"{name}.csv" for name in case.scope}
                citations = result.get("sources") or []
                outcomes.append(dict(
                    id=case.id, family=case.family, language=language,
                    mode="stream" if streaming else "standard", question=question, scope=case.scope,
                    context=case.context[index] if case.context else None, prior=prior,
                    expected=asdict(case), intent=intent_ok, evidence_handling=evidence_ok,
                    calculation=result_matches(case, reference_payload) if not case.reason else None,
                    reference_abstention=result_matches(case, reference_payload) if case.reason else None,
                    end_to_end=intent_ok and result_matches(case, entry),
                    scope_isolation=(all(set(loaded) == set(case.scope) for loaded in loads)
                                     and all(item.get("source_file") in expected_files for item in citations))
                    if loads or citations else None,
                    observed=entry, computed_values=result.get("computed_values"),
                    reference=reference_payload, route=result.get("route"), loaded_scopes=loads,
                    answer=result.get("answer"), error=result.get("error"), trace=trace, citations=citations,
                ))
    return outcomes


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--original-csv", type=Path)
    parser.add_argument("--suite", choices=("original", "fresh", "new-layouts"), default="original")
    args = parser.parse_args()
    frames = None
    if args.suite == "new-layouts":
        from scripts.commerce_new_layouts import new_cases, new_sources

        suite, frames = new_cases(), new_sources()
    else:
        suite = fresh_cases() if args.suite == "fresh" else cases()
    if args.original_csv:
        def normalize(question):
            return " ".join(question.casefold().split()).rstrip("?.!")

        with args.original_csv.open(encoding="utf-8-sig", newline="") as source:
            original = {normalize(row["question"]) for row in csv.DictReader(source)}
        held_out = {normalize(question) for case in suite for question in (case.en, case.ur, *case.context)}
        overlap = original & held_out
        if overlap:
            parser.error(f"Exact question overlap with original CSV: {sorted(overlap)}")
        print(f"Exact question overlap: 0/{len(held_out)}")
    outcomes = run(suite, frames)
    args.output.write_text(json.dumps(outcomes, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for key in ("intent", "evidence_handling", "calculation", "reference_abstention", "end_to_end", "scope_isolation"):
        applicable = [item[key] for item in outcomes if item[key] is not None]
        print(f"{key}: {sum(applicable)}/{len(applicable)}")
    for dimension in ("family", "language", "mode"):
        groups = defaultdict(list)
        for item in outcomes:
            groups[item[dimension]].append(item)
        for label, group in groups.items():
            print(f"{dimension} {label}: intent {sum(r['intent'] for r in group)}/{len(group)}, "
                  f"end to end {sum(r['end_to_end'] for r in group)}/{len(group)}")


if __name__ == "__main__":
    main()
