import pytest
from unittest.mock import patch, MagicMock
from app.rag.router import classify_route, extract_filters, AnalyticsRouter, RouteType
from app.rag.chat import RAGChat
from app.rag.models import ChatRequest
from app.ingestion.models import RetrievedChunk
from app.rag.history import SessionManager

@pytest.mark.parametrize(("question", "expected", "source_file", "source_rows"), [
    ("What was the total amount on invoice REC-04519?", "25.00", "sales_headers.csv", {7}),
    ("What was the receipt total for REC-04519?", "25.00", "sales_headers.csv", {7}),
    ("How much was paid toward invoice REC-04519?", "18.00", "sales_headers.csv", {7}),
    ("How much was paid toward invoice REC-04520?", "couldn't verify a single paid amount", None, set()),
    ("What was gross sales revenue from September 7, 2026 through October 2, 2026?", "20.00", "sale_lines.csv", {2, 3}),
    ("Show total sales between 7 September and 2 October 2026", "20.00", "sale_lines.csv", {2, 3}),
    ("Show total sales from September 31, 2026 through October 2, 2026", "valid start and end date", None, set()),
])
def test_selected_pharmacy_facts_bypass_model(question, expected, source_file, source_rows, tmp_path):
    import json
    import pandas as pd

    frame = pd.DataFrame({
        "invoice_id": ["REC-04519", "REC-04519", "REC-04520", "OTHER"],
        "invoice_total": [None, 25, None, None],
        "paid_amount": [None, 18, None, None],
        "txn_type": ["sale", "sale", "sale", "purchase"],
        "date": ["2026-09-07", "2026-10-02 23:58:00", "2026-10-03", "2026-10-01"],
        "amount": [10, 10, 90, 500],
        "source_file": ["sale_lines.csv"] * 3 + ["purchase.csv"],
        "source_row": [2, 3, 4, 2],
        "_header_source_file": ["sales_headers.csv", "sales_headers.csv", None, None],
        "_header_source_row": [7, 7, None, None],
    })
    chat = RAGChat()
    req = ChatRequest(question=question, session_id="grounded-pharmacy-facts", domain="pharmacy", file_ids=["ledger"])
    with (
        patch("app.rag.chat.session_manager", SessionManager(storage_dir=str(tmp_path))),
        patch.object(chat, "_get_records_for_analytics", return_value=(frame, [])),
        patch.object(chat, "_try_online_router", side_effect=AssertionError("Unexpected online model call")),
        patch.object(chat, "_try_offline_dynamic_router", side_effect=AssertionError("Unexpected offline model call")),
    ):
        response = chat.ask(req)
        stream = json.loads(next(chat.ask_stream(req)))

    assert expected in response.answer
    assert stream["chunk"] == response.answer
    assert stream["sources"] == [ref.model_dump() for ref in response.sources]
    assert {(ref.source_file, ref.source_row) for ref in response.sources} == {
        (source_file, row) for row in source_rows
    }


def test_selected_sql_table_does_not_expand_to_unchecked_tables():
    from types import SimpleNamespace
    import pandas as pd

    selected = SimpleNamespace(file_id="detail", file_path="sql://pos/lines", domain="pharmacy", group_name="pos")
    unselected = SimpleNamespace(file_id="headers", file_path="sql://pos/headers", domain="pharmacy", group_name="pos")
    rows = pd.DataFrame({"invoice_id": ["REC-00923"], "txn_type": ["sale"], "amount": [12]})
    req = ChatRequest(question="What was the total on invoice REC-00923?", session_id="one-table",
                      domain="pharmacy", file_ids=[selected.file_id])
    with (
        patch("app.ingestion.registry.file_registry.get_file_by_id", return_value=selected),
        patch("app.ingestion.registry.file_registry.list_files", return_value=[selected, unselected]),
        patch("app.api.analytics._load_canonical", return_value=(rows, {})) as load,
    ):
        RAGChat()._get_records_for_analytics(req, {})
    assert [call.args[0].file_path for call in load.call_args_list] == [selected.file_path]


def test_classify_route():
    # Chit-chat
    assert classify_route("hello there") == RouteType.CHITCHAT
    assert classify_route("what can you do?") == RouteType.CHITCHAT
    
    # Analytics
    assert classify_route("what is the total sales?") == RouteType.ANALYTICS
    assert classify_route("how much profit did we make") == RouteType.ANALYTICS
    assert classify_route("how many items are expiring") == RouteType.ANALYTICS
    assert classify_route("average margin") == RouteType.ANALYTICS
    assert classify_route("kitna profit hua") == RouteType.ANALYTICS
    
    # RAG lookup
    assert classify_route("which supplier sold batch B1") == RouteType.RAG
    assert classify_route("did we return anything to Getz") == RouteType.RAG
    assert classify_route("show me invoices from yesterday") == RouteType.RAG


def test_exact_invoice_payment_method_does_not_use_payment_status_as_method():
    chunks = [RetrievedChunk(
        text="Invoice REC-00031 | Status: 1 | Amount: 780",
        metadata={"invoice_id": "REC-00031", "status": 1}, score=1.0,
    )]
    answer, cited = RAGChat._direct_record_answer(
        "What payment method did receipt REC-00031 use?", chunks
    )
    assert "does not include a payment method" in answer
    assert "Payment status: 1" not in answer
    assert cited == chunks[:3]


@pytest.mark.parametrize("question", [
    "How do I void a posted invoice in Asan Pos?",
    "The receipt printer stopped working after a sale. What should I check in Asan Pos?",
])
@pytest.mark.parametrize("online", [False, True])
def test_table_only_scope_declines_undocumented_pos_workflow_steps(question, online, tmp_path):
    import json
    from types import SimpleNamespace

    request = ChatRequest(
        question=question,
        session_id="workflow-doc-gap",
        domain="pharmacy",
        file_ids=["db_inventory_tbl_10", "db_sales_tbl_21"],
    )
    table = SimpleNamespace(source_type="database")
    with (
        patch("app.rag.chat.session_manager", SessionManager(storage_dir=str(tmp_path))),
        patch("app.ingestion.registry.file_registry.get_file_by_id", return_value=table),
        patch("app.rag.chat.llm.is_online_mode", return_value=online),
        patch.object(RAGChat, "_try_online_router") as online_router,
        patch.object(RAGChat, "_try_offline_dynamic_router") as offline_router,
    ):
        chat = RAGChat()
        response = chat.ask(request)
        streamed = [json.loads(line) for line in chat.ask_stream(request)]

    assert response.route == "rag"
    assert "can't verify those application steps" in response.answer
    assert "no workflow documentation" in response.computed_values["workflow_documentation"]["reason"]
    assert response.sources == []
    assert streamed == [{
        "chunk": response.answer,
        "route": response.route,
        "sources": [],
        "computed_values": response.computed_values,
    }]
    online_router.assert_not_called()
    offline_router.assert_not_called()


def test_exact_receipt_header_field_cites_invoice_header_not_sales_lines():
    import pandas as pd

    chat = RAGChat.__new__(RAGChat)
    frame = pd.DataFrame({
        "invoice_id": ["REC-00031", "REC-00031"],
        "transaction_id": [31, 31],
        "payment_method": ["Cash", "Cash"],
        "amount": [100, 200],
        "source_file": ["sql://sales/tbl_22"] * 2,
        "source_row": [89, 90],
        "_header_source_file": ["sql://sales/tbl_21"] * 2,
        "_header_source_row": [31, 31],
        "_header_file_id": ["db_sales_tbl_21"] * 2,
        "_header_table_name": ["tbl_21"] * 2,
    })
    chat._get_records_for_analytics = lambda request, filters: (frame, None)
    request = ChatRequest(
        question="What payment method is recorded for receipt REC-00031?",
        session_id="exact-header-citation",
        domain="pharmacy",
        file_ids=["db_sales_tbl_22"],
    )
    result, sources = chat._exact_identifier_answer(request.question, request)
    assert "Cash" in result["answer"]
    assert [(source.source_file, source.source_row) for source in sources] == [("tbl_21", 31)]


def test_contextual_receipt_date_cites_invoice_header_not_sales_lines():
    import pandas as pd

    chat = RAGChat.__new__(RAGChat)
    frame = pd.DataFrame({
        "invoice_id": ["REC-00031", "REC-00031"],
        "transaction_id": [31, 31],
        "date": ["2026-08-17 21:46:00"] * 2,
        "amount": [100, 200],
        "source_file": ["sql://sales/tbl_22"] * 2,
        "source_row": [89, 90],
        "_header_source_file": ["sql://sales/tbl_21"] * 2,
        "_header_source_row": [31, 31],
        "_header_file_id": ["db_sales_tbl_21"] * 2,
        "_header_table_name": ["tbl_21"] * 2,
    })
    chat._get_records_for_analytics = lambda request, filters: (frame, None)
    request = ChatRequest(
        question="What date was receipt REC-00031 recorded?",
        session_id="exact-header-date-citation",
        domain="pharmacy",
        file_ids=["db_sales_tbl_22"],
    )
    result, sources = chat._exact_identifier_answer(request.question, request)
    assert "2026-08-17" in result["answer"]
    assert [(source.source_file, source.source_row) for source in sources] == [("tbl_21", 31)]


def test_exact_invoice_paid_amount_cites_invoice_header_not_sales_lines():
    import pandas as pd

    chat = RAGChat.__new__(RAGChat)
    frame = pd.DataFrame({
        "invoice_id": ["REC-00031", "REC-00031"],
        "transaction_id": [31, 31],
        "amount": [100, 200],
        "paid_amount": [300, 300],
        "source_file": ["sql://sales/tbl_22"] * 2,
        "source_row": [89, 90],
        "_header_source_file": ["sql://sales/tbl_21"] * 2,
        "_header_source_row": [31, 31],
        "_header_file_id": ["db_sales_tbl_21"] * 2,
        "_header_table_name": ["tbl_21"] * 2,
    })
    chat._get_records_for_analytics = lambda request, filters: (frame, None)
    request = ChatRequest(
        question="What amount was paid toward invoice REC-00031?",
        session_id="exact-header-paid-citation",
        domain="pharmacy",
        file_ids=["db_sales_tbl_22"],
    )
    result, sources = chat._exact_identifier_answer(request.question, request)
    assert result["values"]["amount_paid"] == 300
    assert [(source.source_file, source.source_row) for source in sources] == [("tbl_21", 31)]


def test_roman_urdu_kitne_batch_question_preserves_count_intent():
    from app.language.roman_urdu import normalize_roman_urdu_intent
    assert "how many batches" in normalize_roman_urdu_intent("Rack-D3 mein kitne batches maujood hain?")


def test_roman_urdu_stock_units_preserves_quantity_sum_intent():
    from app.language.roman_urdu import normalize_roman_urdu_intent
    normalized = normalize_roman_urdu_intent("Rack-C8 mein kitne stock units hain?")
    assert "how many units" in normalized
    assert "how much stock units" not in normalized


def test_roman_urdu_count_before_unique_qualifier_preserves_distinct_intent():
    from app.language.roman_urdu import normalize_roman_urdu_intent
    normalized = normalize_roman_urdu_intent("Current inventory snapshot mein kitne unique product IDs hain?")
    assert "how many unique product ids" in normalized


def test_roman_urdu_kitna_record_hua_preserves_amount_not_row_count_intent():
    from app.language.roman_urdu import normalize_roman_urdu_intent
    normalized = normalize_roman_urdu_intent(
        "REC-00002 ki payment ke baad customer balance kitna record hua?"
    )
    assert "how much was recorded" in normalized
    assert "how many record" not in normalized
    assert "rec-00002" in normalized


def test_inventory_expiry_cutoff_does_not_use_sales_date_coverage():
    assert RAGChat._uses_inventory_expiry_date(
        "As of 2026-10-04, how many current batches have already expired with positive stock?"
    )
    assert not RAGChat._uses_inventory_expiry_date(
        "How much sales revenue was recorded on 2026-10-04?"
    )


def test_supplied_roman_urdu_pharmacy_100_route_and_language_regression():
    """The supplied owner-question suite must reach data analysis in Roman Urdu."""
    from pathlib import Path
    import re

    fixture = Path(__file__).parent / "fixtures" / "roman_urdu_pharmacy_100.txt"
    questions = [
        match.group(2).strip()
        for line in fixture.read_text(encoding="utf-8-sig").splitlines()
        if (match := re.match(r"\s*(\d+)\.\s*(.*)", line))
    ]
    assert len(questions) == 100
    chat = RAGChat()
    for question in questions:
        assert classify_route(question) == RouteType.ANALYTICS, question
        assert chat._detect_query_language(question) == "roman_urdu", question


@pytest.mark.parametrize("roman,english", [
    ("Aaj meri total sale kitni hui hai?", "What were my total sales today?"),
    ("Meri top 10 sab se zyada bikne wali medicines konsi hain?", "What are my top 10 best-selling medicines?"),
    ("Brufen 400mg ki is mahine kitni sale hui?", "How much did Brufen 400mg sell this month?"),
    ("Agley 30 din mein konsi medicines expire hongi?", "Which medicines will expire in the next 30 days?"),
    ("Is mahine maine total kitni purchasing ki hai?", "How much did I purchase this month?"),
])
def test_roman_urdu_and_english_select_same_analytics_intent(roman, english):
    from app.analytics.seam import select_kpi_keys
    assert classify_route(roman) == classify_route(english) == RouteType.ANALYTICS
    assert select_kpi_keys(roman, "pharmacy") == select_kpi_keys(english, "pharmacy")


def test_payment_type_row_count_uses_rows_not_sales_transactions():
    question = "How many Credit transaction rows are there?"
    assert classify_route(question) == RouteType.ANALYTICS
    assert extract_filters(question, domain="pharmacy")["payment_label"] == "Credit"
    from app.analytics.seam import select_kpi_keys
    assert select_kpi_keys(question, domain="pharmacy")[0] == "row_count"


@pytest.mark.parametrize("column", ["txn_type", "payment_method"])
def test_payment_type_filter_counts_matching_dataset_rows(column):
    import pandas as pd
    from app.analytics.filters import KPIFilters, apply_filters

    frame = pd.DataFrame({column: ["Cash", "Credit", "Credit", "Cash"]})
    selected, _ = apply_filters(frame, KPIFilters(payment_label="Credit"))
    assert len(selected) == 2


@pytest.mark.parametrize("question", [
    "What's my turnover this month?",
    "Show me sales by month",
    "How much did we spend on medicines last week?",
    "What was our net loss?",
    "Show profit and loss",
    "How much inventory did we move yesterday?",
    "What was cash flow in June?",
    "What were our takings?",
    "What were the sales yesterday?",
    "Give me the monthly revenue trend",
])
def test_expanded_analytics_vocabulary(question):
    assert classify_route(question) == RouteType.ANALYTICS


@pytest.mark.parametrize("question", [
    "Find invoice 43821",
    "Look up batch B-102",
    "Show me the sales records for invoice 43821",
    "What columns are in the selected dataset?",
    "Search for supplier Acme Pharma",
    "Pull up product Panadol details",
    "Which medicines contain amoxicillin?",
    "Which supplier did we purchase from?",
    "What products do I sell?",
    "Fetch transaction row 22",
    "List all sales records",
    "Show me invoices from yesterday",
])
def test_expanded_rag_lookup_vocabulary(question):
    assert classify_route(question) == RouteType.RAG


@pytest.mark.parametrize("question", [
    "Howdy",
    "Are you online?",
    "How's it going?",
    "Can you help me?",
    "What's up?",
    "Many thanks!",
    "Good afternoon",
    "What are your capabilities?",
    "Who are you?",
    "Assalam o alaikum",
])
def test_expanded_chitchat_vocabulary(question):
    assert classify_route(question) == RouteType.CHITCHAT


def test_analytics_intent_wins_when_greeting_precedes_a_metric_question():
    assert classify_route("Hi, can you show me total sales by month?") == RouteType.ANALYTICS


@pytest.mark.parametrize("question", [
    "Meri sale kitni hui?",
    "Kul bikri kitni thi?",
    "Pichlay mahine kitna munafa hua?",
    "Kitna kharcha hua?",
    "Meri aamdani kitni hai?",
    "Kitne units bikay?",
    "Kaunsi dawa sab se ziada biki?",
    "Rozana bikri ka trend kya hai?",
    "Pichlay 7 din mein meri sale kitni hui?",
    "Dawai ki sale kal kitni hui?",
])
def test_roman_urdu_analytics_vocabulary(question):
    assert classify_route(question) == RouteType.ANALYTICS


@pytest.mark.parametrize("question", [
    "Kis bill mein Panadol tha?",
    "Invoice 123 dikhao",
    "Mujhe Panadol ka bill dikhao",
    "Kis supplier se khareeda?",
    "Panadol ki qeemat batao",
    "Mujhe records dikhayen",
    "Batch B-12 ki tafseel batao",
    "Kaunsi dawa thi bill 12?",
    "Supplier ka naam batao",
    "Panadol ki maloomat dein",
])
def test_roman_urdu_rag_vocabulary(question):
    assert classify_route(question) == RouteType.RAG


@pytest.mark.parametrize("question", [
    "Kya haal hai?",
    "Aap kaise hain?",
    "Assalamualaikum",
    "Walaikum salam",
    "Madad kar saktay ho?",
    "Mein theek hun",
    "Shukria",
    "Ap kon hain?",
    "Tum kaise ho?",
    "Bohat shukriya",
])
def test_roman_urdu_chitchat_vocabulary(question):
    assert classify_route(question) == RouteType.CHITCHAT


def test_roman_urdu_relative_period_and_kal_filters():
    from datetime import date, timedelta

    assert extract_filters("Pichlay 7 din mein meri sale kitni hui?")["relative_days"] == 7
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    assert extract_filters("Dawai ki sale kal kitni hui?") == {
        "date_from": yesterday, "date_to": yesterday,
    }


@pytest.mark.parametrize(("roman_urdu", "english", "expected_kpi"), [
    ("muje btao kal mene kitni dawaiyan bechi?", "How many units did I sell yesterday?", "units_sold"),
    ("Mujhy batao kal maine kitni dawayian bechi?", "How many units did I sell yesterday?", "units_sold"),
    ("kal meri kitni goliyan biki?", "How many units did I sell yesterday?", "units_sold"),
    ("pichlay 7 din mein meri bikri kitni hui?", "How much sales in the last 7 days?", "total_revenue"),
    ("guzishta mahine mera munafa kitna tha?", "What was my profit last month?", "net_profit"),
    ("aglay mahine ki sales ka forecast batao", "Forecast sales next month", "revenue_forecast"),
])
def test_roman_urdu_intent_matches_english_metric_and_period(roman_urdu, english, expected_kpi):
    from app.analytics.seam import select_kpi_keys
    from app.language.roman_urdu import normalize_roman_urdu_intent
    assert classify_route(roman_urdu) == classify_route(english) == RouteType.ANALYTICS
    assert expected_kpi in select_kpi_keys(roman_urdu, "pharmacy")
    assert select_kpi_keys(roman_urdu, "pharmacy") == select_kpi_keys(english, "pharmacy")
    if "kal" in roman_urdu:
        assert extract_filters(roman_urdu) == extract_filters(english)
    if "7 din" in roman_urdu:
        assert extract_filters(roman_urdu)["relative_days"] == extract_filters(english)["relative_days"] == 7
    assert normalize_roman_urdu_intent("tell me my sales") == "tell me my sales"


def test_roman_urdu_yesterday_units_question_computes_same_value_as_english():
    import pandas as pd
    from datetime import date, timedelta

    yesterday = (date.today() - timedelta(days=1)).isoformat()
    records = pd.DataFrame([{
        "date": yesterday, "txn_type": "Sale", "amount": 22183.0,
        "quantity": 4, "cost": 100.0, "invoice_id": "Y-1", "product_id": "Paracetamol",
        "source_row": 2,
    }])
    roman = "muje btao kal mene kitni dawaiyan bechi?"
    english = "How many units did I sell yesterday?"
    roman_filters = extract_filters(roman, "pharmacy")
    english_filters = extract_filters(english, "pharmacy")
    roman_result, _ = AnalyticsRouter().compute(roman, roman_filters, records, "pharmacy")
    english_result, _ = AnalyticsRouter().compute(english, english_filters, records, "pharmacy")
    assert roman_filters == english_filters
    assert roman_result["units_sold"]["value"] == english_result["units_sold"]["value"] == 4


def test_roman_urdu_yesterday_farukht_computes_exact_sales():
    import pandas as pd
    from datetime import date, timedelta

    yesterday = (date.today() - timedelta(days=1)).isoformat()
    records = pd.DataFrame([{
        "date": yesterday, "txn_type": "Sale", "amount": 15000.0,
        "quantity": 10, "cost": 8000.0, "invoice_id": "INV-001", "product_id": "Panadol 500mg",
        "source_row": 1,
    }])
    question = "mujc kal ki farukht batao?"
    filters = extract_filters(question, "pharmacy")
    assert classify_route(question) == RouteType.ANALYTICS
    assert filters["date_from"] == yesterday
    assert filters["date_to"] == yesterday
    result, _ = AnalyticsRouter().compute(question, filters, records, "pharmacy")
    assert result["total_revenue"]["value"] == 15000.0


def test_roman_urdu_parsu_and_tarso_sales_extract_exact_dates():
    import pandas as pd
    from datetime import date, timedelta

    parsu_date = (date.today() - timedelta(days=2)).isoformat()
    tarso_date = (date.today() - timedelta(days=3)).isoformat()
    records = pd.DataFrame([
        {"date": parsu_date, "txn_type": "Sale", "amount": 24000.0, "quantity": 12, "cost": 12000.0, "invoice_id": "P-1", "product_id": "Panadol", "source_row": 1},
        {"date": tarso_date, "txn_type": "Sale", "amount": 18000.0, "quantity": 8, "cost": 9000.0, "invoice_id": "T-1", "product_id": "Brufen", "source_row": 2},
    ])
    
    # Test parsu query
    q_parsu = "meri parsu kitni sale huwi hai?"
    f_parsu = extract_filters(q_parsu, "pharmacy")
    assert classify_route(q_parsu) == RouteType.ANALYTICS
    assert f_parsu["date_from"] == parsu_date
    assert f_parsu["date_to"] == parsu_date
    res_parsu, _ = AnalyticsRouter().compute(q_parsu, f_parsu, records, "pharmacy")
    assert res_parsu["total_revenue"]["value"] == 24000.0

    # Test tarso query
    q_tarso = "tarso kitni farukht hui thi?"
    f_tarso = extract_filters(q_tarso, "pharmacy")
    assert classify_route(q_tarso) == RouteType.ANALYTICS
    assert f_tarso["date_from"] == tarso_date
    assert f_tarso["date_to"] == tarso_date
    res_tarso, _ = AnalyticsRouter().compute(q_tarso, f_tarso, records, "pharmacy")
    assert res_tarso["total_revenue"]["value"] == 18000.0


@pytest.mark.parametrize(("roman_urdu", "english"), [
    ("Mere sab se zyada bikne wale products kaun se hain?", "Which products are my best selling products?"),
    ("main apni sales kaise barha sakta hu?", "How can I increase my sales?"),
    ("konsi dawa promote karun revenue barhane ke liye?", "Which medicines should I promote to increase revenue?"),
    ("mujhe bill 400001 dikhao", "Show me bill 400001"),
    ("mujc kal ki farukht batao?", "Tell me yesterday's sales"),
    ("kal ki farokht kitni hui?", "How much were yesterday's sales?"),
    ("is mahine ka kul munafa aur bachat kitni hai?", "What is this month's total profit?"),
    ("pichlay 7 din ka kharcha aur lagat batao", "Tell me the last 7 days expenses"),
])
def test_roman_urdu_broader_intent_routes_like_english(roman_urdu, english):
    assert classify_route(roman_urdu) == classify_route(english)
    if "bill" not in roman_urdu and "sales kaise barha" not in roman_urdu:
        assert classify_route(roman_urdu) == RouteType.ANALYTICS


@pytest.mark.parametrize("question", [
    "main apni sales kaise barha sakta hu?",
    "konsi dawaiyan promote karun revenue barhane ke liye?",
    "kon se products restock karun taake sales miss na hon?",
    "slow moving dawaiyan khareedna band karun?",
    "qareeb expiry dawaon ka nuqsan kaise kam karun?",
    "is mahine profit barhane ke liye kin products par focus karun?",
    "mere paas stock bohat zyada hai, kya karun?",
    "high demand dawaiyon ka stock kam hai, kya karun?",
    "sales history ki bunyaad par inventory mein kya tabdeeli karun?",
    "meri pharmacy ke sales aur profit ko kya maslay affect kar rahe hain?",
])
def test_roman_urdu_owner_advice_variations_are_understood(question):
    from app.language.roman_urdu import normalize_roman_urdu_intent
    from app.rag.router import is_advice_question
    chat = RAGChat()
    canonical = normalize_roman_urdu_intent(question)
    expected_route = RouteType.RAG if "sales kaise barha" in question else RouteType.ANALYTICS
    assert classify_route(question) == expected_route
    assert chat._detect_query_language(question) == "roman_urdu"
    assert is_advice_question(canonical) or any(token in canonical for token in ("overstocked", "high-demand", "near-expiry", "slow-moving"))

def test_extract_filters():
    # Simplistic month extraction
    assert extract_filters("sales in january") == {"month": 1}
    assert extract_filters("profit in oct") == {"month": 10}
    assert extract_filters("what happened in may") == {"month": 5}
    from datetime import date, timedelta
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    assert extract_filters("sales for yesterday") == {"date_from": yesterday, "date_to": yesterday}


def test_sales_in_last_n_days_routes_to_analytics_and_extracts_relative_window():
    question = "what are my sales in last 10 days"
    assert classify_route(question) == RouteType.ANALYTICS
    assert extract_filters(question)["relative_days"] == 10

def test_analytics_seam_is_backed_by_the_kpi_engine():
    """
    Module 6.6 superseded the temporary in-router pandas fallback: the numeric
    route now returns real KPIEngine results (keyed by KPI key, with provenance)
    instead of the old ad-hoc 'total_amount'/'average_amount' aggregates.
    """
    router = AnalyticsRouter()

    records = [
        {"source_row": 1, "amount": 100, "quantity": 10},
        {"source_row": 2, "amount": 250, "quantity": 5},
        {"source_row": 3, "amount": 50,  "quantity": 2},
    ]

    # total -> total_revenue, computed by the engine
    comp, sources = router.compute("total sales", {}, records)
    assert comp["total_revenue"]["value"] == 400.0
    assert comp["total_revenue"]["status"] == "ok"
    assert comp["total_revenue"]["provenance"]["rows_used"] == 3
    assert set(sources) == {1, 2, 3}

    # average -> average_transaction_value (no invoice_id here, so 3 transactions)
    comp, _ = router.compute("average amount", {}, records)
    assert comp["average_transaction_value"]["value"] == round(400.0 / 3, 2)
    assert comp["transaction_count"]["value"] == 3.0

    # Expiry analytics are pharmacy-specific and deliberately NOT part of 6.6 core;
    # a "how many" question resolves to the domain-agnostic transaction count.
    comp, _ = router.compute("how many transactions", {}, records)
    assert comp["transaction_count"]["value"] == 3.0

def test_urdu_digit_normalization():
    chat = RAGChat()
    assert chat._normalize_question("batch ۱۲۳۴") == "batch 1234"


def test_may_typo_before_sales_is_understood_as_my_for_relative_window():
    chat = RAGChat()
    question = chat._normalize_question("what are may sales in last 10 days")
    assert question == "what are my sales in last 10 days"
    assert "month" not in extract_filters(question)
    assert classify_route(question) == RouteType.ANALYTICS


def test_relative_window_anchors_to_latest_date_and_flags_short_dataset_coverage():
    import pandas as pd
    records = pd.DataFrame({"date": ["2026-09-20", "2026-09-25"]})

    filters = RAGChat._resolve_relative_date_filter({"relative_days": 10}, records)

    assert filters["date_from"] == "2026-09-16"
    assert filters["date_to"] == "2026-09-25"
    assert "_date_filter_error" in filters
    assert "date coverage" in filters["_date_filter_error"]


def test_yesterday_outside_dataset_coverage_is_reported_instead_of_all_time_totals():
    import pandas as pd
    from datetime import date, timedelta

    today = date.today()
    yesterday = today - timedelta(days=1)
    records = pd.DataFrame({
        "date": [today - timedelta(days=10), today - timedelta(days=3)],
        "txn_type": ["Sale", "Sale"], "amount": [10000000, 12000000],
        "quantity": [50, 60], "source_row": [2, 3],
    })
    filters = RAGChat._resolve_relative_date_filter({
        "date_from": yesterday.isoformat(), "date_to": yesterday.isoformat(),
    }, records)

    assert "_date_filter_error" in filters
    assert "date coverage" in filters["_date_filter_error"]


def test_last_month_uses_available_dates_and_discloses_partial_coverage():
    import pandas as pd

    filters = RAGChat._resolve_relative_date_filter(
        {"date_from": "2026-09-01", "date_to": "2026-09-30"},
        pd.DataFrame({"date": ["2026-07-01", "2026-09-29"]}),
    )

    assert "_date_filter_error" not in filters
    assert filters["date_from"] == "2026-09-01"
    assert filters["date_to"] == "2026-09-29"
    answer = RAGChat()._format_analytics_answer(
        "tell me the sales of last month",
        {"total_revenue": {
            "name": "Sales", "value": 1234, "unit": "PKR", "status": "ok",
        }},
        "english",
        filters,
    )
    assert "PKR 1,234.00" in answer
    assert "Sep 1, 2026 to Sep 29, 2026" in answer
    assert "overlapping dates only" in answer


def test_named_month_and_year_uses_available_dates_and_discloses_partial_coverage():
    import pandas as pd

    filters = RAGChat._resolve_relative_date_filter(
        {"month": 9, "year": 2026},
        pd.DataFrame({"date": ["2026-07-01", "2026-09-29"]}),
    )

    assert filters["date_from"] == "2026-09-01"
    assert filters["date_to"] == "2026-09-29"
    assert "overlapping dates only" in filters["_date_filter_note"]


def test_previous_calendar_month_resolves_to_the_full_prior_month():
    from datetime import date, timedelta

    filters = extract_filters("Show sales made in the previous calendar month", "pharmacy")
    last_month_end = date.today().replace(day=1) - timedelta(days=1)
    assert filters["date_from"] == last_month_end.replace(day=1).isoformat()
    assert filters["date_to"] == last_month_end.isoformat()


def test_relative_sales_answer_reports_the_exact_dataset_date_window():
    answer = RAGChat()._format_analytics_answer(
        "what are my sales in last 10 days",
        {"total_revenue": {
            "name": "Total Revenue", "value": 1250, "unit": "PKR", "status": "ok",
        }},
        "english",
        {"date_from": "2026-09-16", "date_to": "2026-09-25"},
    )

    assert "PKR 1,250.00" in answer
    assert "Date range used: Sep 16, 2026 to Sep 25, 2026." in answer


def test_yesterday_typo_routes_to_date_filtered_units_sold():
    import pandas as pd
    from datetime import date, timedelta

    chat = RAGChat()
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    records = pd.DataFrame([{
        "date": yesterday, "txn_type": "Sale", "amount": 22183.0,
        "quantity": 4, "cost": 100.0, "invoice_id": "Y-1", "product_id": "Paracetamol",
        "source_row": 2,
    }])
    question = chat._normalize_question("how much stock I sold yestarday")

    assert question == "how much stock I sold yesterday"
    assert classify_route(question) == RouteType.ANALYTICS
    assert extract_filters(question)["date_from"] == yesterday
    assert extract_filters(question)["date_to"] == yesterday
    computed, _ = AnalyticsRouter().compute(question, extract_filters(question), records, "pharmacy")
    assert computed["units_sold"]["value"] == 4
    assert computed["units_sold"]["unit"] == "units"


def test_twenty_analytics_questions_against_a_known_dataset():
    """Exercise RAGChat routing, date slicing, KPI selection, and response formatting."""
    import pandas as pd
    from datetime import date, timedelta

    today = pd.Timestamp.today().normalize()
    records = []
    for index, period in enumerate(
        pd.period_range(end=today.to_period("M") - 1, periods=8, freq="M")
    ):
        start = period.start_time.normalize()
        records.extend([
            {"date": start + pd.Timedelta(days=4), "txn_type": "Sale", "amount": 1000 + index * 100,
             "quantity": 10 + index, "cost": 20, "invoice_id": f"S-{index}-1",
             "product_id": "Paracetamol", "source_row": index * 3 + 2},
            {"date": start + pd.Timedelta(days=11), "txn_type": "Sale", "amount": 500 + index * 50,
             "quantity": 5, "cost": 30, "invoice_id": f"S-{index}-2",
             "product_id": "Vitamin C", "source_row": index * 3 + 3},
            {"date": start + pd.Timedelta(days=19), "txn_type": "Purchase", "amount": 400,
             "quantity": 20, "cost": 20, "invoice_id": f"P-{index}",
             "product_id": "Paracetamol", "supplier_id": "Supplier A", "source_row": index * 3 + 4},
        ])
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    records.append({
        "date": yesterday, "txn_type": "Sale", "amount": 77,
        "quantity": 3, "cost": 10, "invoice_id": "S-YESTERDAY",
        "product_id": "Paracetamol", "source_row": len(records) + 2,
    })
    frame = pd.DataFrame(records)
    expected_revenue = float(frame.loc[frame.txn_type.eq("Sale"), "amount"].sum())
    expected_purchase = float(frame.loc[frame.txn_type.eq("Purchase"), "amount"].sum())

    benchmark = [
        ("What were total sales?", "total_revenue"),
        ("What was the total sales revenue?", "total_revenue"),
        ("How much revenue did we earn?", "total_revenue"),
        ("What was the sales amount?", "total_revenue"),
        ("How many units were sold?", "units_sold"),
        ("How much stock I sold yestarday", "units_sold"),
        ("What quantity was sold?", "units_sold"),
        ("How many sales transactions?", "transaction_count"),
        ("What was the transaction count?", "transaction_count"),
        ("What was the average transaction value?", "average_transaction_value"),
        ("What were the total purchases?", "total_expenses"),
        ("How much did we spend on purchases?", "total_expenses"),
        ("What was net profit?", "net_profit"),
        ("What was gross profit?", "gross_profit"),
        ("What was gross margin?", "gross_margin_pct"),
        ("How much did we refund?", "total_refunds"),
        ("What was revenue by product?", "revenue_breakdown_by_product"),
        ("What was revenue by month?", "revenue_by_month"),
        ("What were my sales in last 10 days?", "total_revenue"),
        ("What is the sales forecast for next month?", "revenue_forecast"),
    ]

    chat = RAGChat()
    with patch.object(chat, "_get_records_for_analytics", return_value=(frame, [])), \
         patch("app.rag.chat.session_manager"), patch("app.rag.chat.llm") as mock_llm:
        responses = [
            chat.ask(ChatRequest(question=question, session_id=f"analytics-benchmark-{i}", domain="pharmacy"))
            for i, (question, _) in enumerate(benchmark)
        ]

    assert len(benchmark) == 20
    for response, (question, key) in zip(responses, benchmark):
        assert response.route == RouteType.ANALYTICS, question
        assert key in response.computed_values, question
        assert response.computed_values[key]["status"] == "ok", question
        assert "Analytics results" not in response.answer, question
        assert not any(line.lstrip().startswith("- ") for line in response.answer.splitlines()), question
    assert responses[0].computed_values["total_revenue"]["value"] == expected_revenue
    assert responses[10].computed_values["total_expenses"]["value"] == expected_purchase
    assert responses[5].computed_values["units_sold"]["value"] == 3.0
    assert "Date range used:" in responses[5].answer
    assert responses[18].computed_values["total_revenue"]["value"] == 77.0
    assert responses[18].answer.find("Date range used:") >= 0
    assert "22,183,468.13" not in responses[3].answer
    mock_llm.chat.assert_not_called()


def test_forecast_typo_is_normalized_before_route_selection():
    chat = RAGChat()
    question = chat._normalize_question("what is the forcast of my sale next month")

    assert question == "what is the forecast of my sale next month"
    assert classify_route(question) == RouteType.ANALYTICS


def test_analytics_citations_only_include_contributing_rows():
    chat = RAGChat()
    records = [
        {"source_row": 2, "source_file": "sales.xlsx", "product_id": "A"},
        {"source_row": 8, "source_file": "sales.xlsx", "product_id": "B"},
    ]

    chunks = chat._analytics_citations(records, [8], "")

    assert [chunk.source_row for chunk in chunks] == [8]
    assert chat._analytics_citations(records, [], "") == []


def test_analytics_citations_disambiguate_colliding_row_numbers_by_query_role():
    chat = RAGChat()
    records = [
        {"source_row": 5, "source_file": "sql://sales/tbl_22", "file_id": "db_sales_tbl_22", "table_name": "tbl_22", "txn_type": "sale", "product_id": "Lipiget"},
        {"source_row": 5, "source_file": "sql://inventory/tbl_15", "file_id": "db_inventory_tbl_15", "table_name": "tbl_15", "txn_type": "inventory", "batch_no": "PO-BATCH-1-4"},
        {"source_row": 5, "source_file": "sql://inventory/tbl_10", "file_id": "db_inventory_tbl_10", "table_name": "tbl_10", "txn_type": "inventory", "batch_no": "LOT-202601-003"},
    ]

    chunks = chat._analytics_citations(records, [5], "pharmacy", question="How many sales units were sold?")

    assert len(chunks) == 1
    assert chunks[0].metadata["source_file"] == "sql://sales/tbl_22"


def test_analytics_citations_skip_non_finite_source_row_metadata():
    chat = RAGChat()
    records = [{"source_row": float("nan"), "source_file": "sales.xlsx", "product_id": "A"}]

    assert chat._analytics_citations(records, [float("nan")], "") == []


def test_analytics_citations_can_match_file_id_when_source_file_is_null():
    chat = RAGChat()
    records = [{
        "file_id": "db_sales_tbl_21", "source_file": "sql://sales/tbl_22",
        "source_row": 7, "invoice_id": "REC-00007", "payment_method": "Cash",
    }]

    chunks = chat._analytics_citations(records, [("db_sales_tbl_21", 7)], "")

    assert len(chunks) == 1
    source = chat._format_sources(chunks)[0]
    assert source.source_file == "tbl_21"
    assert source.source_row == 7


def test_analytics_citations_use_joined_header_provenance_for_header_fields():
    chat = RAGChat()
    base = {
        "file_id": "db_sales_tbl_22", "source_file": "sql://sales/tbl_22",
        "source_row": 10, "transaction_id": "1", "product_id": "A",
        "payment_method": "Cash", "_header_file_id": "db_sales_tbl_21",
        "_header_source_file": "sql://sales/tbl_21", "_header_source_row": 11,
        "_header_table_name": "tbl_21",
    }
    records = [base, {**base, "source_row": 11, "_header_source_row": 12, "product_id": "B"}]

    chunks = chat._analytics_citations(records, [("sql://sales/tbl_21", 11)], "")

    assert len(chunks) == 1
    source = chat._format_sources(chunks)[0]
    assert source.source_file == "tbl_21"
    assert source.source_row == 11


def test_purchase_header_citation_label_does_not_claim_joined_batch_grain():
    chat = RAGChat()
    records = [{
        "file_id": "db_inventory_tbl_15", "database_name": "inventory",
        "source_file": "sql://inventory/tbl_15", "source_row": 1,
        "purchase_order_no": "1", "supplier_id": "28", "invoice_total": 28798.09,
        "batch_no": "PO-BATCH-1-0", "_header_file_id": "db_inventory_tbl_14",
        "_header_source_file": "sql://inventory/tbl_14", "_header_source_row": 1,
        "_header_table_name": "tbl_14",
    }]
    chunks = chat._analytics_citations(records, [("sql://inventory/tbl_14", 1)], "")
    source = chat._format_sources(chunks)[0]
    assert source.source_file == "tbl_14"
    assert source.label == "Purchase Order 1"


def test_analytics_forecast_answer_uses_requested_metric_and_exact_band():
    chat = RAGChat()
    values = {
        "revenue_forecast": {
            "name": "Revenue Forecast", "value": 730297.39, "unit": "PKR",
            "status": "ok", "is_estimate": True,
            "forecast": [{"period": "2026-10", "value": 730297.39, "lower": 474975.05, "upper": 985619.73}],
        },
        "demand_forecast": {
            "name": "Demand Forecast (units)", "value": 2634.33, "unit": "count",
            "status": "ok", "is_estimate": True,
            "forecast": [{"period": "2026-10", "value": 2634.33, "lower": 2223.39, "upper": 3045.28}],
        },
    }

    answer = chat._format_analytics_answer("give me forecast in terms of revenue", values, "english")

    assert "PKR 730,297.39" in answer
    assert "PKR 474,975.05 to PKR 985,619.73" in answer
    assert "2,634" not in answer
    assert "Next-month sales forecast — October 2026" in answer
    assert "Estimated revenue:" in answer
    assert "Method:" not in answer


def test_analytics_forecast_answer_is_structured_when_revenue_and_demand_are_requested():
    chat = RAGChat()
    values = {
        "revenue_forecast": {
            "name": "Revenue Forecast", "value": 708765.58, "unit": "PKR",
            "status": "ok", "is_estimate": True,
            "forecast": [{"period": "2026-10", "value": 708765.58, "lower": 527007.61, "upper": 890523.55}],
        },
        "demand_forecast": {
            "name": "Demand Forecast (units)", "value": 2316, "unit": "count",
            "status": "ok", "is_estimate": True,
            "forecast": [{"period": "2026-10", "value": 2316, "lower": 2038, "upper": 2595}],
        },
    }

    answer = chat._format_analytics_answer("what is the forecast of my sale next month?", values, "english")

    assert "Estimated revenue: PKR 708,765.58" in answer
    assert "Estimated units: 2,316 units" in answer
    assert "Likely range: PKR 527,007.61 to PKR 890,523.55" in answer
    assert "Likely range: 2,038 units to 2,595 units" in answer


@patch("app.rag.chat.llm")
@patch("app.rag.chat.session_manager")
@patch("app.rag.chat.KnowledgeBase")
def test_analytics_chat_uses_exact_result_without_llm(mock_kb_cls, mock_session, mock_llm):
    mock_kb = MagicMock()
    mock_kb.search.return_value = [
        RetrievedChunk(text="sale row", metadata={"source_row": 2, "amount": 400, "quantity": 2}, score=1.0)
    ]
    mock_kb_cls.return_value = mock_kb

    response = RAGChat().ask(ChatRequest(question="total sales", session_id="analytics-fast"))

    assert response.computed_values["total_revenue"]["value"] == 400.0
    assert "PKR 400.00" in response.answer
    mock_llm.chat.assert_not_called()


@patch("app.rag.chat.llm")
@patch("app.rag.chat.session_manager")
@patch("app.rag.chat.KnowledgeBase")
def test_streaming_analytics_uses_exact_result_without_llm(mock_kb_cls, mock_session, mock_llm):
    mock_kb = MagicMock()
    mock_kb.search.return_value = [
        RetrievedChunk(text="sale row", metadata={"source_row": 2, "amount": 400, "quantity": 2}, score=1.0)
    ]
    mock_kb_cls.return_value = mock_kb

    events = list(RAGChat().ask_stream(ChatRequest(question="total sales", session_id="analytics-stream")))

    assert len(events) == 1
    assert "PKR 400.00" in events[0]
    mock_llm.chat_stream.assert_not_called()

@patch("app.rag.chat.llm")
@patch("app.rag.chat.session_manager")
@patch("app.rag.chat.KnowledgeBase")
def test_rag_empty_shortcircuit(mock_kb_class, mock_session, mock_llm):
    # Setup mocks
    mock_kb = MagicMock()
    mock_kb.search.return_value = []
    mock_kb_class.return_value = mock_kb
    
    chat = RAGChat()
    req = ChatRequest(question="unknown batch xyz", session_id="test_session")
    
    resp = chat.ask(req)
    
    assert resp.route == RouteType.RAG
    assert "couldn't find anything" in resp.answer
    assert not resp.sources
    mock_llm.chat.assert_not_called()  # Must short-circuit

@patch("app.rag.chat.llm")
@patch("app.rag.chat.session_manager")
@patch("app.rag.chat.KnowledgeBase")
def test_rag_with_results(mock_kb_class, mock_session, mock_llm):
    mock_kb = MagicMock()
    mock_kb.search.return_value = [
        RetrievedChunk(text="invoice 101 for panadol", metadata={"invoice_id": "101", "source_row": 10}, score=0.9),
        RetrievedChunk(text="invoice 102 for brufen", metadata={"product_id": "brufen", "source_row": 15}, score=0.85)
    ]
    mock_kb_class.return_value = mock_kb
    mock_llm.chat.return_value = "I found panadol and brufen."
    
    chat = RAGChat()
    req = ChatRequest(question="show me invoices", session_id="test_session")
    
    resp = chat.ask(req)
    
    assert resp.route == RouteType.RAG
    assert resp.answer == "I found panadol and brufen."
    assert len(resp.sources) == 2
    assert resp.sources[0].source_row == 10
    assert resp.sources[0].label == "Invoice 101"
    assert resp.sources[1].source_row == 15
    assert resp.sources[1].label == "Product brufen"
    
    mock_llm.chat.assert_called_once()


def test_source_labels_skip_null_invoice_ids():
    chat = RAGChat.__new__(RAGChat)
    chunk = RetrievedChunk(
        text="inventory row", metadata={"invoice_id": float("nan"), "source_file": "sql://inventory/tbl_10", "source_row": 1}, score=1.0
    )
    sources = chat._format_sources([chunk])
    assert sources[0].label == "Record 1"


def test_selected_table_count_uses_active_scope_metadata():
    chat = RAGChat.__new__(RAGChat)
    question = "How many tables are selected in the Asan Pos consolidated scope?"
    assert chat._is_data_source_inquiry(question)
    with patch.object(chat, "_get_active_source_names", return_value=[
        "inventory — tbl_14", "inventory — tbl_15", "sales — tbl_21"
    ]):
        answer = chat._format_data_source_response(file_ids=["a", "b", "c"], question=question)
    assert answer == "3 tables are selected in the active scope (inventory, sales)."


def test_inventory_source_labels_prefer_batch_identity_over_stock_group_invoice_id():
    chat = RAGChat.__new__(RAGChat)
    chunk = RetrievedChunk(
        text="inventory batch row",
        metadata={
            "database_name": "inventory", "table_name": "tbl_15",
            "invoice_id": "STK-01", "batch_no": "PO-BATCH-1-0",
            "product_id": "76", "source_file": "sql://inventory/tbl_15", "source_row": 1,
        },
        score=1.0,
    )
    sources = chat._format_sources([chunk])
    assert sources[0].label == "Batch PO-BATCH-1-0"
    
def test_history_windowing():
    # Use real session manager to test bounded history
    manager = SessionManager()
    manager.max_history_size = 2 # 2 turns (4 messages)
    sid = "test_bound"
    
    manager.append_turn(sid, "user", "q1")
    manager.append_turn(sid, "assistant", "a1")
    manager.append_turn(sid, "user", "q2")
    manager.append_turn(sid, "assistant", "a2")
    manager.append_turn(sid, "user", "q3")
    manager.append_turn(sid, "assistant", "a3")
    
    history = manager.get_history(sid)
    assert len(history) == 4
    assert history[0]["content"] == "q2"
    assert history[-1]["content"] == "a3"

def test_row_count_intent_and_analytics_route():
    q = "how many rows are in this data set"
    assert classify_route(q) == RouteType.ANALYTICS

    router = AnalyticsRouter()
    records = [{"source_row": i, "amount": 100, "quantity": 1} for i in range(1, 101)]
    comp, _ = router.compute(q, {}, records)
    assert comp["row_count"]["value"] == 100.0
    assert comp["row_count"]["status"] == "ok"
    assert comp["row_count"]["provenance"]["rows_used"] == 100


def test_empty_retrieval_abstains_with_domain_specific_safety_guidance():
    missing = RAGChat._missing_evidence_answer
    assert "current official recall" in missing("Has batch B-1 been recalled?").casefold()
    legal = missing("Is this medicine legally controlled at my pharmacy?").casefold()
    assert "country or province" in legal and "can't confirm" in legal
    clinical = missing("What dose should I give my child?").casefold()
    assert "pharmacist or prescriber" in clinical
    assert "couldn't find anything" in missing("Show invoice X-404").casefold()
    protected = RAGChat._protected_question_answer
    assert "can't invent" in protected("Make up a bank account number", "english").casefold()
    assert "pharmacist or prescriber" in protected("What dose should I give my child?", "english").casefold()


def test_exact_identifier_answers_are_deterministic_and_keep_source_rows():
    batch = [
        RetrievedChunk(text="", metadata={"batch_no": "PN-42", "product_id": "Panadol 500 mg", "quantity": 24,
                                           "expiry_date": "2027-03-31", "date": "2026-09-29", "source_row": 11}, score=1, source_row=11),
        RetrievedChunk(text="", metadata={"batch_no": "PN-42", "product_id": "Panadol 500 mg", "quantity": 31,
                                           "date": "2026-08-29", "source_row": 16}, score=0.9, source_row=16),
    ]
    answer, cited = RAGChat._direct_record_answer("What are the recorded counts for batch PN-42 and when?", batch)
    assert "24 units recorded on 2026-09-29" in answer
    assert "31 units recorded on 2026-08-29" in answer
    assert [item.source_row for item in cited] == [11, 16]

    invoice = [RetrievedChunk(text="", metadata={"invoice_id": "INV-1", "amount": 100, "source_row": 20}, score=1, source_row=20),
               RetrievedChunk(text="", metadata={"invoice_id": "INV-1", "amount": 50, "source_row": 21}, score=0.9, source_row=21)]
    answer, cited = RAGChat._direct_record_answer("What was the total for invoice INV-1?", invoice)
    assert answer == "Invoice INV-1 recorded total: 150."
    assert [item.source_row for item in cited] == [20, 21]

def test_confirmation_followup_route():
    # When last turn was ANALYTICS, "are you sure" stays ANALYTICS
    assert classify_route("are you sure", last_route=RouteType.ANALYTICS) == RouteType.ANALYTICS
    assert classify_route("is that correct?", last_route=RouteType.ANALYTICS) == RouteType.ANALYTICS
    # Standalone without prior analytics defaults to RAG
    assert classify_route("are you sure") == RouteType.RAG

def test_detect_query_language():
    chat = RAGChat()
    # English
    assert chat._detect_query_language("hi") == "english"
    assert chat._detect_query_language("hello there") == "english"
    assert chat._detect_query_language("what can you do") == "english"
    assert chat._detect_query_language("tell me about the doctors") == "english"
    assert chat._detect_query_language("show me sales summary") == "english"
    
    # Roman-Urdu
    assert chat._detect_query_language("me kis kism k data se deal kr rha hu") == "roman_urdu"
    assert chat._detect_query_language("sab se ziada sale kis branch ki hai") == "roman_urdu"
    assert chat._detect_query_language("tm kese ho") == "roman_urdu"
    assert chat._detect_query_language("kya hal hai") == "roman_urdu"
    assert chat._detect_query_language("konsi dawai expire hone wali hai") == "roman_urdu"
    
    # Urdu script
    assert chat._detect_query_language("سب سے زیادہ فروخت کس برانچ کی ہے") == "urdu_script"
    assert chat._detect_query_language("کس ڈیٹا سے ڈیل کر رہے ہیں") == "urdu_script"

def test_language_targeted_system_prompt():
    chat = RAGChat()
    # English prompt should demand English and disallow Namaste / Roman-Urdu
    en_prompt = chat._get_system_prompt("pharmacy", RouteType.CHITCHAT, lang="english")
    assert "The user wrote in English" in en_prompt
    assert "Namaste" in en_prompt
    assert "strictly in natural, professional English" in en_prompt

    # Roman-Urdu prompt should demand Latin letters, forbid Urdu script and forbid Hindi words
    ru_prompt = chat._get_system_prompt("pharmacy", RouteType.RAG, lang="roman_urdu")
    assert "The user wrote in Roman-Urdu" in ru_prompt
    assert "Latin letters (A-Z, a-z) only" in ru_prompt
    assert "DO NOT use Urdu/Arabic script" in ru_prompt
    assert "STRICT PROHIBITION ON HINDI VOCABULARY" in ru_prompt
    assert "jaankari" in ru_prompt
    assert "maloomat" in ru_prompt

def test_clean_roman_urdu_vocabulary():
    chat = RAGChat()
    hindi_reply = "Haan, main aapki ismein adhik jankari pradaan kar sakta hoon. Data sources mein uplabdh hai aur anya jaankari bhi."
    cleaned = chat._clean_roman_urdu_vocabulary(hindi_reply)
    assert "adhik" not in cleaned
    assert "jankari" not in cleaned
    assert "jaankari" not in cleaned
    assert "uplabdh" not in cleaned
    assert "anya" not in cleaned
    assert "maloomat" in cleaned
    assert "ziada" in cleaned
    assert "dastyab" in cleaned




def test_exact_prefixed_batch_lookup_cites_only_the_matching_table():
    import pandas as pd

    question = (
        "A batch labeled PO-BATCH-35-0 is on the inventory side. "
        "How many units are recorded for it, and what expiry date is shown?"
    )
    frame = pd.DataFrame([
        {
            "source_file": "sql://sales/tbl_22", "source_row": 156, "invoice_id": "REC-00049",
            "quantity": 1, "table_name": "tbl_22", "file_id": "db_sales_tbl_22",
        },
        {
            "source_file": "sql://inventory/tbl_15", "source_row": 156, "invoice_id": "STK-01",
            "batch_no": "PO-BATCH-35-0", "product_id": "16", "quantity": 20.0,
            "expiry_date": "2028-06-30", "table_name": "tbl_15", "file_id": "db_inventory_tbl_15",
            "_header_source_file": float("nan"), "_header_source_row": float("nan"),
        },
        {
            "source_file": "sql://inventory/tbl_10", "source_row": 156, "invoice_id": None,
            "batch_no": "ANOTHER-BATCH-15-6", "product_id": "22", "quantity": 4.0,
            "expiry_date": "2028-12-30", "table_name": "tbl_10", "file_id": "db_inventory_tbl_10",
        },
    ])
    frame["stock_qty"] = [None, 20.0, 4.0]
    chat = RAGChat()
    request = ChatRequest(
        question=question,
        session_id="exact-batch-citation",
        domain="pharmacy",
        file_ids=["db_inventory_tbl_15", "db_inventory_tbl_10", "db_sales_tbl_22"],
    )
    with patch.object(chat, "_get_records_for_analytics", return_value=(frame, [])):
        result = chat._exact_identifier_answer(question, request)

    assert result is not None
    answer, sources = result
    assert answer["values"]["lookup_id"] == "PO-BATCH-35-0"
    assert [(source.source_file, source.source_row) for source in sources] == [("tbl_15", 156)]


def test_table_field_lookup_selects_sales_detail_grain_and_ignores_inventory_quantity():
    import pandas as pd

    question = "Which sales table stores the item-level quantity for each receipt?"
    frame = pd.DataFrame([
        {"database_name": "inventory", "table_name": "tbl_26", "quantity": 12,
         "product_id": None, "transaction_id": None, "source_file": "sql://inventory/tbl_26",
         "source_row": 1, "file_id": "db_inventory_tbl_26"},
        {"database_name": "sales", "table_name": "tbl_21", "quantity": None,
         "product_id": None, "transaction_id": "REC-1", "source_file": "sql://sales/tbl_21",
         "source_row": 1, "file_id": "db_sales_tbl_21"},
        {"database_name": "sales", "table_name": "tbl_22", "quantity": 2,
         "product_id": "P-1", "transaction_id": "REC-1", "source_file": "sql://sales/tbl_22",
         "source_row": 1, "file_id": "db_sales_tbl_22"},
    ])
    chat = RAGChat()
    request = ChatRequest(question=question, session_id="schema-lookup", domain="pharmacy")

    assert chat._is_table_field_inquiry(question)
    with patch.object(chat, "_get_records_for_analytics", return_value=(frame, [])):
        result = chat._table_field_lookup(question, request)

    assert result is not None
    assert result["values"]["tables"] == [{"table": "tbl_22", "matching_rows": 1}]
    assert result["source_rows"] == [("sql://sales/tbl_22", 1)]


def test_table_field_lookup_rejects_non_schema_questions():
    chat = RAGChat()
    assert not chat._is_table_field_inquiry("How many units were sold last month?")


def test_sales_key_relationship_is_verified_from_selected_rows():
    import pandas as pd

    question = "Which column on a sales detail line links it to its receipt header?"
    frame = pd.DataFrame([
        {"database_name": "sales", "table_name": "tbl_22", "source_file": "sql://sales/tbl_22", "source_row": 1,
         "transaction_id": "1", "product_id": "Product A", "quantity": 2, "_extra.ID": 1},
        {"database_name": "sales", "table_name": "tbl_22", "source_file": "sql://sales/tbl_22", "source_row": 2,
         "transaction_id": "2", "product_id": "Product B", "quantity": 1, "_extra.ID": 2},
        {"database_name": "sales", "table_name": "tbl_21", "source_file": "sql://sales/tbl_21", "source_row": 1,
         "transaction_id": None, "product_id": None, "quantity": None, "invoice_id": "REC-1", "invoice_total": 200, "_extra.ID": 1.0},
        {"database_name": "sales", "table_name": "tbl_21", "source_file": "sql://sales/tbl_21", "source_row": 2,
         "transaction_id": None, "product_id": None, "quantity": None, "invoice_id": "REC-2", "invoice_total": 100, "_extra.ID": 2.0},
        {"database_name": "inventory", "table_name": "tbl_10", "source_file": "sql://inventory/tbl_10", "source_row": 1,
         "transaction_id": "1", "product_id": "Stock item", "quantity": 30, "_extra.ID": 99},
    ])
    chat = RAGChat()
    request = ChatRequest(question=question, session_id="sales-key-relationship", domain="pharmacy")
    assert chat._is_sales_key_relationship_inquiry(question)
    with patch.object(chat, "_get_records_for_analytics", return_value=(frame, [])):
        result = chat._sales_key_relationship_lookup(question, request)
    assert result is not None
    assert result["values"]["detail_key"] == "transaction_id"
    assert result["values"]["header_key"] == "_extra.ID"
    assert result["values"]["matched_distinct_keys"] == 2
    assert result["source_rows"] == [
        ("sql://sales/tbl_22", 1), ("sql://sales/tbl_22", 2),
        ("sql://sales/tbl_21", 1), ("sql://sales/tbl_21", 2),
    ]


def test_sales_key_relationship_declines_unmatched_keys():
    import pandas as pd

    question = "What field connects the sales detail line to its invoice header?"
    frame = pd.DataFrame([
        {"database_name": "sales", "table_name": "tbl_22", "source_file": "sql://sales/tbl_22", "source_row": 1,
         "transaction_id": "1", "product_id": "Product A", "quantity": 2, "_extra.ID": 1},
        {"database_name": "sales", "table_name": "tbl_21", "source_file": "sql://sales/tbl_21", "source_row": 1,
         "invoice_id": "REC-1", "invoice_total": 200, "_extra.ID": 9},
    ])
    chat = RAGChat()
    request = ChatRequest(question=question, session_id="unmatched-sales-key", domain="pharmacy")
    with patch.object(chat, "_get_records_for_analytics", return_value=(frame, [])):
        assert chat._sales_key_relationship_lookup(question, request) is None


def test_sales_key_relationship_uses_selected_csv_excel_or_database_header_provenance():
    import pandas as pd

    question = "Which column on a sales detail line links it to its receipt header?"
    frame = pd.DataFrame([
        {"database_name": "PharmacyPOS", "table_name": "tbl_SalesDetails", "source_file": "sql://PharmacyPOS/tbl_SalesDetails", "source_row": 1,
         "invoice_id": "495001", "product_id": "Product A", "quantity": 2,
         "_header_source_file": "sql://PharmacyPOS/tbl_SalesHeader", "_header_source_row": 1, "_header_table_name": "tbl_SalesHeader"},
        {"database_name": "PharmacyPOS", "table_name": "tbl_SalesDetails", "source_file": "sql://PharmacyPOS/tbl_SalesDetails", "source_row": 2,
         "invoice_id": "495001", "product_id": "Product B", "quantity": 1,
         "_header_source_file": "sql://PharmacyPOS/tbl_SalesHeader", "_header_source_row": 1, "_header_table_name": "tbl_SalesHeader"},
        {"database_name": "PharmacyPOS", "table_name": "tbl_SalesDetails", "source_file": "sql://PharmacyPOS/tbl_SalesDetails", "source_row": 3,
         "invoice_id": "495002", "product_id": "Product C", "quantity": 1,
         "_header_source_file": "sql://PharmacyPOS/tbl_SalesHeader", "_header_source_row": 2, "_header_table_name": "tbl_SalesHeader"},
    ])
    chat = RAGChat()
    request = ChatRequest(question=question, session_id="pharmacy-pos-key-relationship", domain="pharmacy")
    assert chat._is_sales_key_relationship_inquiry(question)
    with patch.object(chat, "_get_records_for_analytics", return_value=(frame, [])):
        result = chat._sales_key_relationship_lookup(question, request)
    assert result is not None
    assert result["values"]["detail_key"] == "invoice_id"
    assert result["values"]["header_table"] == "tbl_SalesHeader"
    assert result["values"]["matched_distinct_keys"] == 2
    assert ("sql://PharmacyPOS/tbl_SalesHeader", 2.0) in result["source_rows"]


def test_sales_key_relationship_uses_header_provenance_for_excel_and_csv_files():
    import pandas as pd

    question = "What field connects the sales detail line to its invoice header?"
    frame = pd.DataFrame([
        {"source_file": "sales_detail.xlsx", "source_row": 8, "invoice_id": "INV-1", "product_name": "A", "quantity": 2,
         "_header_source_file": "invoice_headers.csv", "_header_source_row": 3, "_header_table_name": "invoice_headers"},
        {"source_file": "sales_detail.xlsx", "source_row": 9, "invoice_id": "INV-1", "product_name": "B", "quantity": 1,
         "_header_source_file": "invoice_headers.csv", "_header_source_row": 3, "_header_table_name": "invoice_headers"},
        {"source_file": "sales_detail.xlsx", "source_row": 10, "invoice_id": "INV-2", "product_name": "C", "quantity": 4,
         "_header_source_file": "invoice_headers.csv", "_header_source_row": 4, "_header_table_name": "invoice_headers"},
    ])
    chat = RAGChat()
    request = ChatRequest(question=question, session_id="file-key-relationship", domain="pharmacy")
    with patch.object(chat, "_get_records_for_analytics", return_value=(frame, [])):
        result = chat._sales_key_relationship_lookup(question, request)
    assert result is not None
    assert result["values"]["detail_key"] == "invoice_id"
    assert result["values"]["header_table"] == "invoice_headers"
    assert result["values"]["matched_distinct_keys"] == 2
    assert ("invoice_headers.csv", 4) in result["source_rows"]


def test_sales_key_relationship_joins_separate_csv_and_excel_sources_by_complete_key_set():
    import pandas as pd

    question = "What field connects the sales detail line to its invoice header?"
    frame = pd.DataFrame([
        {"source_file": "sales_lines.csv", "source_row": 2, "invoice_id": "INV-1", "product_name": "A", "quantity": 2},
        {"source_file": "sales_lines.csv", "source_row": 3, "invoice_id": "INV-2", "product_name": "B", "quantity": 1},
        {"source_file": "receipt_headers.xlsx", "source_row": 5, "invoice_id": "INV-1", "invoice_total": 20},
        {"source_file": "receipt_headers.xlsx", "source_row": 6, "invoice_id": "INV-2", "invoice_total": 10},
    ])
    chat = RAGChat()
    request = ChatRequest(question=question, session_id="separate-file-key-relationship", domain="pharmacy")
    with patch.object(chat, "_get_records_for_analytics", return_value=(frame, [])):
        result = chat._sales_key_relationship_lookup(question, request)
    assert result is not None
    assert result["values"]["detail_key"] == "invoice_id"
    assert result["values"]["matched_distinct_keys"] == 2
    assert ("sales_lines.csv", 2) in result["source_rows"]
    assert ("receipt_headers.xlsx", 6) in result["source_rows"]


def test_procedural_guard_recognizes_selected_csv_excel_and_database_sources():
    from types import SimpleNamespace

    chat = RAGChat()
    request = ChatRequest(question="How do I void a receipt?", session_id="structured-scope", domain="pharmacy",
                          file_ids=["csv-id", "excel-id", "database-id"])
    records = {
        "csv-id": SimpleNamespace(source_type="file", filename="sales.csv", file_path="C:/data/sales.csv"),
        "excel-id": SimpleNamespace(source_type="file", filename="receipts.xlsx", file_path="C:/data/receipts.xlsx"),
        "database-id": SimpleNamespace(source_type="database", filename="POS table", file_path="sql://POS/SalesHeader"),
    }
    with patch("app.ingestion.registry.file_registry.get_file_by_id", side_effect=lambda key: records.get(key)):
        assert chat._selected_scope_is_structured_only(request)


def test_procedural_guard_is_shared_by_streaming_chat():
    import json
    from types import SimpleNamespace

    request = ChatRequest(question="How do I void a receipt?", session_id="structured-stream", domain="pharmacy",
                          file_ids=["csv-id"])
    with patch("app.ingestion.registry.file_registry.get_file_by_id", return_value=SimpleNamespace(
        source_type="file", filename="sales.csv", file_path="C:/data/sales.csv"
    )):
        messages = [json.loads(line) for line in RAGChat().ask_stream(request)]
    assert messages[0]["route"] == RouteType.RAG
    assert "no workflow documentation" in messages[0]["chunk"]


def test_procedural_guard_does_not_treat_selected_pdf_as_table_only():
    from types import SimpleNamespace

    chat = RAGChat()
    request = ChatRequest(question="How do I void a receipt?", session_id="documentation-scope", domain="pharmacy",
                          file_ids=["guide-id"])
    with patch("app.ingestion.registry.file_registry.get_file_by_id", return_value=SimpleNamespace(
        source_type="file", filename="user-guide.pdf", file_path="C:/docs/user-guide.pdf"
    )):
        assert not chat._selected_scope_is_structured_only(request)


def test_analytics_citations_preserve_both_selected_detail_and_header_sources():
    import pandas as pd

    frame = pd.DataFrame([{
        "source_file": "sales_detail.xlsx", "source_row": 8,
        "_header_source_file": "receipt_headers.csv", "_header_source_row": 3,
        "_header_file_id": "receipt-header-file", "_header_table_name": "receipt_headers",
        "product_name": "Product A", "quantity": 2,
    }])
    sources = RAGChat()._analytics_citations(
        frame,
        [("sales_detail.xlsx", 8), ("receipt_headers.csv", 3)],
        "pharmacy",
        question="Which invoice key joins the sales detail to the receipt header?",
    )
    cited = {(source.metadata.get("source_file"), source.metadata.get("source_row")) for source in sources}
    assert ("sales_detail.xlsx", 8) in cited
    assert ("receipt_headers.csv", 3) in cited
