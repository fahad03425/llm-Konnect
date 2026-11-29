"""Deterministic, evidence-backed analysis of selected customer reviews."""
from collections import Counter, defaultdict
import re

import pandas as pd

TOPICS = {
    "Delivery": r"\b(?:delivery|shipping|courier|arrived)\b",
    "Packaging": r"\b(?:packaging|package|box|packed)\b",
    "Quality": r"\b(?:quality|durable|broken|defective|sturdy|flimsy)\b",
    "Price": r"\b(?:price|expensive|affordable|overpriced|value)\b",
    "Support": r"\b(?:customer service|support|refund|replacement|return)\b",
    "Fit": r"\b(?:fit|size|sizing|too small|too large)\b",
}
POSITIVE = {"excellent", "great", "love", "sturdy", "helpful", "perfect", "fast"}
NEGATIVE = {"broken", "defective", "late", "terrible", "flimsy", "overpriced", "disappointed"}
SENTIMENT = re.compile(r"\b(?:(not|never|no)\s+)?(" + "|".join(sorted(POSITIVE | NEGATIVE)) + r")\b", re.I)
ENTITY_FIELDS = ("product_name", "product_sku", "variant_title", "vendor", "category")


def is_review_analysis(question):
    return bool(re.search(r"\b(?:reviews?|feedback|sentiment)\b", question, re.I)
                and re.search(r"\b(?:sentiment|topics?|themes?|entities|trends?|insights|recommendations)\b", question, re.I))


def analyze_reviews(frame, filters, *, resolve_period=None):
    """Count one match per review, keeping unknowns and original evidence."""
    from app.analytics.filters import apply_filters

    rows = frame.copy()
    review = rows.get("record_grain", pd.Series("", index=rows.index)).eq("review")
    for field in ("review_id", "review_text"):
        if field in rows:
            values = rows[field].astype("string").str.strip()
            review |= values.notna() & values.ne("").fillna(False)
    rows = rows.loc[review].copy()
    rows["date"] = rows["review_date"] if "review_date" in rows else pd.NaT
    if resolve_period is not None:
        filters = resolve_period(rows)
        if filters is None:
            return None
    rows, notes = apply_filters(rows, filters)
    if any("not applied" in note.casefold() for note in notes):
        return None
    if rows.empty:
        return None

    seen = set()
    sentiment = Counter()
    ratings = Counter()
    topics = Counter()
    entities = Counter()
    months = defaultdict(Counter)
    evidence = []
    negative_topics = Counter()
    for row in rows.astype(object).where(rows.notna(), None).to_dict("records"):
        review_id = row.get("review_id")
        key = tuple(str(row.get(field)) for field in ("store_id", "review_provider", "review_id"))
        if pd.notna(review_id) and str(review_id).strip():
            if key in seen:
                continue
            seen.add(key)
        text = str(row["review_text"]) if pd.notna(row.get("review_text")) else ""
        cues = [(match.group(), (match[2].casefold() in POSITIVE) != bool(match[1]))
                for match in SENTIMENT.finditer(text)]
        signs = {sign for _, sign in cues}
        label = "mixed" if len(signs) == 2 else "positive" if signs == {True} else "negative" if signs == {False} else "unclassified"
        sentiment[label] += 1
        rating = pd.to_numeric(row.get("rating"), errors="coerce")
        if pd.notna(rating) and 1 <= rating <= 5:
            ratings[str(float(rating))] += 1
        matched = {name: hit.group() for name, pattern in TOPICS.items()
                   if (hit := re.search(pattern, text, re.I))}
        topics.update(matched.keys())
        if label == "negative":
            negative_topics.update(matched.keys())
        linked = {field: str(row[field]).strip() for field in ENTITY_FIELDS
                  if pd.notna(row.get(field)) and str(row[field]).strip()}
        entities.update(linked.items())
        date = pd.to_datetime(row.get("date"), errors="coerce")
        month = date.strftime("%Y-%m") if pd.notna(date) else None
        if month:
            months[month][label] += 1
        evidence.append({"file_id": row.get("file_id"), "source_file": row.get("source_file"),
                         "source_row": row.get("source_row"), "review_id": review_id,
                         "sentiment": label, "matched_cues": [cue for cue, _ in cues],
                         "topics": matched, "entities": linked, "month": month})
    recommendations = [
        {"topic": topic, "negative_reviews_with_topic": count,
         "action": f"Inspect the cited negative reviews mentioning {topic.lower()} before deciding what to change."}
        for topic, count in negative_topics.most_common() if count >= 2
    ]
    return {"review_count": len(evidence), "text_sentiment": dict(sentiment), "ratings": dict(ratings),
            "topics": dict(topics), "entities": [{"field": field, "value": value, "reviews": count}
                                               for (field, value), count in entities.most_common()],
            "monthly": {month: {"reviews": sum(counts.values()), "text_sentiment": dict(counts)}
                        for month, counts in sorted(months.items())},
            "undated_reviews": sum(item["month"] is None for item in evidence),
            "recommendations": recommendations, "evidence": evidence}

