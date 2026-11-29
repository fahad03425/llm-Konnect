import pandas as pd

from app.analytics.filters import KPIFilters
from app.analytics.reviews import analyze_reviews, is_review_analysis


def test_reviews_count_topics_entities_and_evidence():
    rows = pd.DataFrame([
        ("r1", "2026-01-05", "Delivery was late and the box was broken.", 2),
        ("r2", "2026-01-16", "Late delivery again.", 1),
        ("r3", "2026-02-05", "Great packaging but delivery was late.", 4),
        ("r4", "2026-02-06", "I bought this yesterday.", 5),
        ("r1", "2026-01-05", "Duplicate", 2),
    ], columns=["review_id", "review_date", "review_text", "rating"])
    rows["product_name"] = "Insulated travel mug"
    rows["source_row"] = range(2, 7)
    rows["source_file"] = "reviews.csv"
    summary = analyze_reviews(rows, KPIFilters())
    assert summary["text_sentiment"] == {"negative": 2, "mixed": 1, "unclassified": 1}
    assert summary["topics"] == {"Delivery": 3, "Packaging": 2, "Quality": 1}
    assert summary["entities"] == [{"field": "product_name", "value": "Insulated travel mug", "reviews": 4}]
    assert [item["source_row"] for item in summary["evidence"]] == [2, 3, 4, 5]
    assert summary["monthly"]["2026-02"]["reviews"] == 2
    assert summary["recommendations"][0]["topic"] == "Delivery"
    scoped = analyze_reviews(rows, KPIFilters(month=2, year=2026))
    assert [item["source_row"] for item in scoped["evidence"]] == [4, 5]
    assert scoped["recommendations"] == []


def test_review_intent_keeps_existing_rating_route():
    assert is_review_analysis("What are the sentiment and trends in these customer reviews?")
    assert not is_review_analysis("What is the average review rating?")


def test_selected_review_csv_through_chat(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from app.core.config import settings
    from app.connectors.csv_excel import CSVConnector
    from app.ingestion.registry import file_registry
    from app.main import app
    from app.schema.profile import save_profile, source_identity, source_signature

    monkeypatch.setattr(settings, "strict_offline", True)
    path = tmp_path / "reviews.csv"
    path.write_text(
        "review_id,review_date,review_text,rating,product_name\n"
        "r1,2026-01-05,Late delivery.,2,Travel mug\n"
        "r2,2026-02-06,Great packaging.,5,Travel mug\n",
        encoding="utf-8",
    )
    raw = CSVConnector(str(path)).fetch()
    fields = ("review_id", "review_date", "review_text", "rating", "product_name")
    signature = source_signature(list(raw), "CSVConnector", "ecommerce", source_identity(str(path)))
    save_profile(signature, dict(zip(fields, fields)), path.name)
    file_id = file_registry.register_or_update(str(path), 0, domain="ecommerce").file_id
    response = TestClient(app).post("/api/chat", json={
        "question": "Show the topics and sentiment in these reviews",
        "domain": "ecommerce", "session_id": "selected-review-test", "file_ids": [file_id],
    })
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["route"] == "analytics"
    assert data["computed_values"]["reviews"]["topics"] == {"Delivery": 1, "Packaging": 1}
    assert [(source["source_file"], source["source_row"]) for source in data["sources"]] == [
        ("reviews.csv", 2), ("reviews.csv", 3),
    ]
