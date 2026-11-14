"""Retrieve likely calculation choices and reviewed examples by Roman Urdu text similarity."""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.pipeline import FeatureUnion
from sklearn.metrics.pairwise import cosine_similarity

from compact_planner import CALCS, COMPACT_JSON_SCHEMA, SYSTEM, compact_from_full

ROOT = Path(__file__).parent
_CATALOG_STOP = "Allowed calculations (compact catalog):"
SYSTEM_BASE = SYSTEM.split(_CATALOG_STOP, 1)[0] + (
    "The user message contains a shortlist of candidate calculations and similar reviewed examples. "
    "Choose only a listed calculation ID. Similar examples are references for wording, not answers to copy; "
    "use the current question's dates, grouping, filters, sort, and limit."
)


def read_rows(path: Path) -> list[dict[str, Any]]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if any(row.get("label_status") != "reviewed" for row in rows):
        raise ValueError(f"Retrieval examples must all be reviewed: {path}")
    return rows


class CandidateRetriever:
    """Character and word n-grams rank reviewed examples without exact-word rules."""

    def __init__(self, rows: list[dict[str, Any]]):
        if not rows:
            raise ValueError("Candidate retrieval requires at least one reviewed training row")
        self.rows = rows
        self.vectorizer = FeatureUnion([
            ("char", TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), sublinear_tf=True)),
            ("word", TfidfVectorizer(analyzer="word", ngram_range=(1, 2), sublinear_tf=True)),
        ])
        self.matrix = self.vectorizer.fit_transform([row["question"] for row in rows])
        self.calc_info = CALCS

    def retrieve(
        self,
        question: str,
        *,
        candidate_count: int = 10,
        example_count: int = 3,
        exclude_id: str | None = None,
        ensure_calculation: str | None = None,
    ) -> tuple[list[str], list[dict[str, Any]]]:
        scores = cosine_similarity(self.vectorizer.transform([question]), self.matrix)[0]
        ranked_indices = sorted(range(len(scores)), key=lambda index: scores[index], reverse=True)
        ranked_indices = [i for i in ranked_indices if self.rows[i].get("id") != exclude_id]

        calc_scores: dict[str, float] = {}
        for index in ranked_indices:
            calculation = self.rows[index]["target"].get("calculation")
            if calculation:
                calc_scores[calculation] = max(calc_scores.get(calculation, 0.0), float(scores[index]))
        candidate_ids = [
            calc for calc, _ in sorted(calc_scores.items(), key=lambda item: item[1], reverse=True)[:candidate_count]
        ]
        if ensure_calculation and ensure_calculation in self.calc_info and ensure_calculation not in candidate_ids:
            candidate_ids.append(ensure_calculation)
        if not candidate_ids:
            # Empty candidate sets are unsafe; expose catalog IDs by lexical
            # relevance only as a fail-safe, not a ready-to-execute plan.
            candidate_ids = sorted(self.calc_info)[:candidate_count]

        examples = []
        seen_example_targets: set[str] = set()
        for index in ranked_indices:
            row = self.rows[index]
            compact = compact_from_full(row["target"]) if "intent" in row["target"] else row["target"]
            signature = json.dumps(compact, ensure_ascii=False, sort_keys=True)
            if signature in seen_example_targets:
                continue
            seen_example_targets.add(signature)
            examples.append({"question": row["question"], "answer": compact})
            if len(examples) >= example_count:
                break
        return candidate_ids, examples

    def prompt(self, row: dict[str, Any], *, candidate_count: int = 10, example_count: int = 3,
               exclude_id: str | None = None, ensure_calculation: str | None = None):
        candidate_ids, examples = self.retrieve(
            row["question"], candidate_count=candidate_count,
            example_count=example_count, exclude_id=exclude_id,
            ensure_calculation=ensure_calculation,
        )
        candidate_catalog = []
        for calculation in candidate_ids:
            item = self.calc_info[calculation]
            candidate_catalog.append({key: item[key] for key in (
                "id", "intent", "op", "field", "fields", "left", "right", "condition",
                "group_by_field", "numerator", "denominator", "formula", "date_field",
                "time_field", "price_field", "state",
            ) if key in item})
        user = {
            "question": row["question"],
            "schema_id": row["schema_id"],
            "schema": row["schema"],
            "candidate_calculations": candidate_catalog,
            "similar_reviewed_examples": examples,
        }
        schema = copy.deepcopy(COMPACT_JSON_SCHEMA)
        schema["properties"]["calculation"]["enum"] = sorted(candidate_ids) + [None]
        return SYSTEM_BASE, json.dumps(user, ensure_ascii=False, separators=(",", ":")), schema, candidate_ids
