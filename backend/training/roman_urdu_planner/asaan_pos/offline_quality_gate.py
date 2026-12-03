"""CPU-only planner diagnostics over reviewed data and saved predictions.

This script does not load a language model or call Ollama/Transformers. It
scores an existing prediction JSON and a small TF-IDF/LinearSVC baseline so
that answerability and individual plan slots are visible before GPU training.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))
from compact_planner import compact_from_full
from deterministic_slot_repair import repair_explicit_slots
from retrieval_candidates import CandidateRetriever, read_rows

STATUSES = ("ready", "clarification", "unsupported")
SLOTS = ("calculation", "period", "days", "comparison_period", "group_by", "filters", "sort", "limit")


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def div(n: int, d: int) -> float | None:
    return n / d if d else None


def status_metrics(expected: list[str], predicted: list[str]) -> dict[str, Any]:
    confusion = {actual: {guess: 0 for guess in STATUSES} for actual in STATUSES}
    for actual, guess in zip(expected, predicted):
        if actual in confusion and guess in confusion[actual]:
            confusion[actual][guess] += 1
    per_class = {}
    for label in STATUSES:
        tp = confusion[label][label]
        actual_n = sum(confusion[label].values())
        predicted_n = sum(confusion[other][label] for other in STATUSES)
        precision, recall = div(tp, predicted_n), div(tp, actual_n)
        f1 = (2 * precision * recall / (precision + recall)) if precision is not None and recall is not None and precision + recall else 0.0
        per_class[label] = {"support": actual_n, "precision": precision, "recall": recall, "f1": f1}
    macro_f1 = sum(item["f1"] for item in per_class.values()) / len(STATUSES)
    total = len(expected)
    ready_indices = [i for i, status in enumerate(expected) if status == "ready"]
    pred_ready = sum(status == "ready" for status in predicted)
    true_ready = sum(expected[i] == predicted[i] == "ready" for i in range(total))
    false_ready = sum(expected[i] != "ready" and predicted[i] == "ready" for i in range(total))
    return {
        "accuracy": div(sum(a == p for a, p in zip(expected, predicted)), total),
        "macro_f1": macro_f1,
        "per_class": per_class,
        "confusion_actual_rows_predicted_columns": confusion,
        "ready_precision": div(true_ready, pred_ready),
        "ready_recall": div(true_ready, len(ready_indices)),
        "false_ready_count": false_ready,
        "false_ready_rate_among_predicted_ready": div(false_ready, pred_ready),
    }


def svm_predictions(train: list[dict[str, Any]], validation: list[dict[str, Any]], label_fn):
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.pipeline import FeatureUnion, make_pipeline
    from sklearn.svm import LinearSVC

    x_train = [row["question"] for row in train]
    y_train = [label_fn(row) for row in train]
    x_val = [row["question"] for row in validation]
    vectorizer = FeatureUnion([
        ("char", TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), sublinear_tf=True)),
        ("word", TfidfVectorizer(analyzer="word", ngram_range=(1, 2), sublinear_tf=True)),
    ])
    model = make_pipeline(vectorizer, LinearSVC(class_weight="balanced", random_state=0))
    model.fit(x_train, y_train)
    return list(model.predict(x_val))


def svm_status_threshold_sweep(train: list[dict[str, Any]], validation: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Show the ready/abstain trade-off; thresholds are diagnostic only."""
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.pipeline import FeatureUnion, make_pipeline
    from sklearn.svm import LinearSVC

    model = make_pipeline(FeatureUnion([
        ("char", TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), sublinear_tf=True)),
        ("word", TfidfVectorizer(analyzer="word", ngram_range=(1, 2), sublinear_tf=True)),
    ]), LinearSVC(class_weight="balanced", random_state=0))
    model.fit([r["question"] for r in train], [r["target"]["status"] for r in train])
    scores = model.decision_function([r["question"] for r in validation])
    classes = list(model[-1].classes_)
    ready_index = classes.index("ready")
    other_indices = [index for index, label in enumerate(classes) if label != "ready"]
    margins = scores[:, ready_index] - scores[:, other_indices].max(axis=1)
    expected = [r["target"]["status"] for r in validation]
    output = []
    for threshold in (-0.5, 0.0, 0.25, 0.5, 0.75, 1.0, 1.5):
        predicted = []
        for row_scores, margin in zip(scores, margins):
            if margin >= threshold:
                predicted.append("ready")
            else:
                best_other = max(other_indices, key=lambda index: row_scores[index])
                predicted.append(classes[best_other])
        metrics = status_metrics(expected, predicted)
        output.append({
            "ready_margin_threshold": threshold,
            "accuracy": metrics["accuracy"],
            "macro_f1": metrics["macro_f1"],
            "ready_precision": metrics["ready_precision"],
            "ready_recall": metrics["ready_recall"],
            "clarification_recall": metrics["per_class"]["clarification"]["recall"],
            "unsupported_recall": metrics["per_class"]["unsupported"]["recall"],
            "false_ready_count": metrics["false_ready_count"],
        })
    return output


def grouped_oof_threshold_selection(train: list[dict[str, Any]]) -> dict[str, Any]:
    """Select a ready-margin operating point using family-grouped OOF only.

    Group IDs keep near-duplicate phrasings from the same authored question
    family in one fold. Multiple fixed fold seeds expose the instability that
    comes from the small dataset, especially the two unsupported families.
    """
    import re
    import numpy as np
    from sklearn.model_selection import StratifiedGroupKFold

    texts = [row["question"] for row in train]
    labels = np.asarray([row["target"]["status"] for row in train])
    groups = np.asarray([re.sub(r"-\d+$", "", row["id"]) for row in train])
    candidates = (-0.5, 0.0, 0.25, 0.5, 0.75, 1.0, 1.5)
    seeds = (7, 19, 31)
    per_seed: dict[str, list[dict[str, Any]]] = {}

    for seed in seeds:
        scores = np.zeros((len(train), len(STATUSES)), dtype=float)
        seen = np.zeros(len(train), dtype=bool)
        splitter = StratifiedGroupKFold(n_splits=3, shuffle=True, random_state=seed)
        for fit_indices, held_indices in splitter.split(texts, labels, groups):
            model = make_status_svm()
            model.fit([texts[i] for i in fit_indices], labels[fit_indices])
            fold_scores = model.decision_function([texts[i] for i in held_indices])
            for column, label in enumerate(model[-1].classes_):
                scores[held_indices, STATUSES.index(label)] = fold_scores[:, column]
            seen[held_indices] = True
        if not seen.all():
            raise RuntimeError("Grouped OOF failed to predict every training row")

        actual = labels.tolist()
        rows = []
        for threshold in candidates:
            predicted = statuses_from_margins(scores, threshold)
            metrics = status_metrics(actual, predicted)
            rows.append({
                "ready_margin_threshold": threshold,
                "ready_precision": metrics["ready_precision"],
                "ready_recall": metrics["ready_recall"],
                "clarification_recall": metrics["per_class"]["clarification"]["recall"],
                "unsupported_recall": metrics["per_class"]["unsupported"]["recall"],
                "accuracy": metrics["accuracy"],
                "macro_f1": metrics["macro_f1"],
                "false_ready_count": metrics["false_ready_count"],
            })
        per_seed[str(seed)] = rows

    averages = []
    for threshold in candidates:
        matching = [next(r for r in rows if r["ready_margin_threshold"] == threshold)
                    for rows in per_seed.values()]
        averages.append({
            "ready_margin_threshold": threshold,
            **{key: float(np.mean([row[key] or 0.0 for row in matching]))
               for key in ("ready_precision", "ready_recall", "clarification_recall",
                           "unsupported_recall", "accuracy", "macro_f1")},
            "false_ready_count_mean": float(np.mean([row["false_ready_count"] for row in matching])),
        })
    # Production gate target matches the broader preflight requirement. If no
    # operating point reaches it, report no selected threshold; retain a
    # separate high-precision diagnostic point to show its coverage cost.
    eligible = [row for row in averages if row["ready_precision"] >= 0.95]
    selected = max(eligible, key=lambda row: row["ready_recall"]) if eligible else None
    conservative = max(averages, key=lambda row: (row["ready_precision"], row["ready_recall"]))
    return {
        "method": "3-fold StratifiedGroupKFold by question-family ID; three fixed seeds",
        "group_count": len(set(groups)),
        "class_counts": dict(Counter(labels.tolist())),
        "selection_rule": "Production threshold requires mean grouped-OOF ready precision >= 0.95; if none qualifies, no production threshold is selected.",
        "candidate_thresholds": list(candidates),
        "per_seed": per_seed,
        "mean_metrics": averages,
        "selected_threshold": selected["ready_margin_threshold"] if selected else None,
        "selected_oof_metrics": selected,
        "production_threshold_found": selected is not None,
        "conservative_diagnostic_threshold": conservative["ready_margin_threshold"],
        "conservative_diagnostic_oof_metrics": conservative,
        "caveat": "Only two unsupported question families exist in training; grouped folds are noisy and this is a research diagnostic, not a production safety guarantee.",
    }


def make_status_svm():
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.pipeline import FeatureUnion, make_pipeline
    from sklearn.svm import LinearSVC
    return make_pipeline(FeatureUnion([
        ("char", TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), sublinear_tf=True)),
        ("word", TfidfVectorizer(analyzer="word", ngram_range=(1, 2), sublinear_tf=True)),
    ]), LinearSVC(class_weight="balanced", random_state=0))


def statuses_from_margins(scores, threshold: float) -> list[str]:
    import numpy as np
    scores = np.asarray(scores)
    # Scores use STATUSES column order.
    ready_index = STATUSES.index("ready")
    other_indices = [i for i, label in enumerate(STATUSES) if label != "ready"]
    margins = scores[:, ready_index] - scores[:, other_indices].max(axis=1)
    output = []
    for index, margin in enumerate(margins):
        if margin >= threshold:
            output.append("ready")
        else:
            output.append(STATUSES[max(other_indices, key=lambda col: scores[index, col])])
    return output


def svm_status_at_threshold(train: list[dict[str, Any]], validation: list[dict[str, Any]], threshold: float) -> list[str]:
    model = make_status_svm()
    model.fit([r["question"] for r in train], [r["target"]["status"] for r in train])
    raw = model.decision_function([r["question"] for r in validation])
    scores = raw[:, [list(model[-1].classes_).index(label) for label in STATUSES]]
    return statuses_from_margins(scores, threshold)


def slot_report(results: list[dict[str, Any]]) -> dict[str, Any]:
    ready = [r for r in results if r.get("expected", {}).get("status") == "ready"]
    predicted_ready = [r for r in ready if r.get("predicted", {}).get("status") == "ready"]
    per_slot: dict[str, Any] = {}
    is_present = lambda slot, value: value is not None and value != []
    for slot in SLOTS:
        correct = sum(
            r.get("predicted", {}).get(slot) == r.get("expected", {}).get(slot)
            for r in ready if isinstance(r.get("predicted"), dict)
        )
        conditional_correct = sum(
            r["predicted"].get(slot) == r["expected"].get(slot)
            for r in predicted_ready if isinstance(r.get("predicted"), dict)
        )
        present_rows = [r for r in ready if is_present(slot, r["expected"].get(slot))]
        absent_rows = [r for r in ready if not is_present(slot, r["expected"].get(slot))]
        present_correct = sum(
            isinstance(r.get("predicted"), dict)
            and r["predicted"].get(slot) == r["expected"].get(slot)
            for r in present_rows
        )
        absent_correct = sum(
            isinstance(r.get("predicted"), dict)
            and r["predicted"].get(slot) == r["expected"].get(slot)
            for r in absent_rows
        )
        per_slot[slot] = {
            "correct_on_all_expected_ready": correct,
            "support": len(ready),
            "accuracy_on_all_expected_ready": div(correct, len(ready)),
            "correct_when_model_said_ready": conditional_correct,
            "predicted_ready_support": len(predicted_ready),
            "accuracy_when_model_said_ready": div(conditional_correct, len(predicted_ready)),
            "expected_present_support": len(present_rows),
            "accuracy_when_expected_present": div(present_correct, len(present_rows)),
            "expected_absent_support": len(absent_rows),
            "accuracy_when_expected_absent": div(absent_correct, len(absent_rows)),
        }
    return {
        "expected_ready_support": len(ready),
        "predicted_ready_support": len(predicted_ready),
        "exact_compact_plan_on_ready": sum(
            r.get("predicted") == r.get("expected") for r in ready
        ),
        "exact_compact_plan_rate_on_ready": div(sum(r.get("predicted") == r.get("expected") for r in ready), len(ready)),
        "slots": per_slot,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--train", type=Path, default=ROOT / "data" / "gold_train.jsonl")
    parser.add_argument("--validation", type=Path, default=ROOT / "data" / "gold_validation.jsonl")
    parser.add_argument("--predictions", type=Path, default=ROOT / "artifacts" / "compact_retrieval_base_validation.json")
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts" / "offline_quality_gate.json")
    args = parser.parse_args()

    train = read_rows(args.train)
    validation = read_rows(args.validation)
    if set(r["id"] for r in train) & set(r["id"] for r in validation):
        raise SystemExit("Train/validation ID leakage detected")
    train_statuses = {r["target"]["status"] for r in train}
    val_statuses = {r["target"]["status"] for r in validation}
    if not val_statuses <= train_statuses:
        raise SystemExit(f"Validation statuses absent from train: {sorted(val_statuses - train_statuses)}")

    status_actual = [r["target"]["status"] for r in validation]
    status_pred = svm_predictions(train, validation, lambda row: row["target"]["status"])
    status_threshold_sweep = svm_status_threshold_sweep(train, validation)
    grouped_threshold_report = grouped_oof_threshold_selection(train)
    selected_threshold = grouped_threshold_report["selected_threshold"]
    conservative_threshold = grouped_threshold_report["conservative_diagnostic_threshold"]
    # No production threshold passed the predeclared criterion. Use the
    # conservative point only to quantify the coverage trade-off in diagnostics.
    selected_status_pred = svm_status_at_threshold(train, validation, conservative_threshold)
    answerable_train = [r for r in train if r["target"]["status"] == "ready"]
    answerable_val = [r for r in validation if r["target"]["status"] == "ready"]
    calc_pred = svm_predictions(answerable_train, answerable_val, lambda row: row["target"]["calculation"])
    calc_expected = [r["target"]["calculation"] for r in answerable_val]
    calc_accuracy = div(sum(a == p for a, p in zip(calc_expected, calc_pred)), len(calc_expected))

    retriever = CandidateRetriever(train)
    topk_hits = Counter()
    retrieval_counts = Counter()
    for row in answerable_val:
        candidates, _ = retriever.retrieve(row["question"], candidate_count=10, example_count=0)
        retrieval_counts["answerable"] += 1
        for k in (1, 3, 5, 10):
            topk_hits[k] += row["target"]["calculation"] in candidates[:k]

    saved = json.loads(args.predictions.read_text(encoding="utf-8"))
    result_by_id = {r["id"]: r for r in saved.get("results", [])}
    expected_ids = {r["id"] for r in validation}
    if not set(result_by_id) <= expected_ids:
        raise SystemExit("Saved predictions include IDs outside the reviewed validation split")
    validation_by_id = {row["id"]: row for row in validation}
    for rid, result in result_by_id.items():
        expected_now = compact_from_full(validation_by_id[rid]["target"])
        if result.get("expected") != expected_now:
            raise SystemExit(f"Saved prediction target is stale for {rid}; regenerate its evaluation")
    prediction_results = [r for r in saved.get("results", [])]
    qwen_rows = [validation_by_id[r["id"]] for r in prediction_results]
    predicted_status = [
        (r.get("predicted") or {}).get("status", "<invalid>")
        for r in prediction_results
    ]
    qwen_actual_status = [r["target"]["status"] for r in qwen_rows]
    llm_status = status_metrics(qwen_actual_status, predicted_status)
    llm_slots = slot_report(prediction_results)

    # Compare clear lexical slot extraction and a separate CPU status veto with
    # raw Qwen. These are offline experiments; they are not wired into the app.
    svm_status_by_id = {row["id"]: guess for row, guess in zip(validation, selected_status_pred)}
    repaired_results = []
    hybrid_results = []
    slot_repair_changes = []
    for result in prediction_results:
        source_row = validation_by_id[result["id"]]
        original = result.get("predicted")
        if isinstance(original, dict):
            repaired = repair_explicit_slots(result["question"], original, source_row["schema"])
        else:
            repaired = original
        repaired_result = {**result, "predicted": repaired}
        repaired_results.append(repaired_result)
        if isinstance(original, dict) and isinstance(repaired, dict):
            changed = [slot for slot in SLOTS if original.get(slot) != repaired.get(slot)]
            if changed:
                slot_repair_changes.append({
                    "id": result["id"], "question": result["question"], "changed_slots": changed,
                    "before": {slot: original.get(slot) for slot in changed},
                    "after": {slot: repaired.get(slot) for slot in changed},
                })
        gate_status = svm_status_by_id[result["id"]]
        if gate_status == "ready":
            hybrid_prediction = repaired
        else:
            hybrid_prediction = {
                "status": gate_status, "reason": "offline_status_gate:review_required",
                "calculation": None, "period": "unspecified", "days": None,
                "comparison_period": None, "group_by": [], "filters": [], "sort": None, "limit": None,
            }
        hybrid_results.append({**result, "predicted": hybrid_prediction})

    train_ready_calcs = {r["target"]["calculation"] for r in answerable_train}
    catalog = json.loads((ROOT / "calculation_catalog.json").read_text(encoding="utf-8"))
    ready_catalog_calcs = {
        c["id"] for c in catalog["calculations"]
        if c.get("state", "").startswith("ready")
    }
    validation_ready_calcs = {
        r["target"]["calculation"] for r in validation
        if r["target"]["status"] == "ready"
    }
    no_train_coverage = [
        c["id"] for c in catalog["calculations"]
        if c.get("state", "").startswith("ready") and c["id"] not in train_ready_calcs
    ]
    support_per_status = Counter(status_actual)
    slot_present_accuracy = {
        name: metrics["accuracy_when_expected_present"]
        for name, metrics in llm_slots["slots"].items()
        if metrics["expected_present_support"] > 0
    }
    joint_ready_accuracy = llm_slots["exact_compact_plan_rate_on_ready"]
    proposed_minimums = {
        "validation_support_per_status": 20,
        "saved_model_prediction_coverage": 1.0,
        "ready_precision": 0.95,
        "ready_recall": 0.90,
        "ready_calculation_accuracy": 0.90,
        "each_slot_accuracy_when_expected_present": 0.90,
        "joint_exact_ready_plan_accuracy": 0.80,
    }
    failed_checks = []
    for status in STATUSES:
        if support_per_status[status] < proposed_minimums["validation_support_per_status"]:
            failed_checks.append(f"{status}_support={support_per_status[status]} (<20)")
    prediction_coverage = div(len(prediction_results), len(validation))
    if (prediction_coverage or 0) < proposed_minimums["saved_model_prediction_coverage"]:
        failed_checks.append(f"saved_model_prediction_coverage={prediction_coverage:.3f} (<1.0)")
    if (llm_status["ready_precision"] or 0) < proposed_minimums["ready_precision"]:
        failed_checks.append(f"ready_precision={llm_status['ready_precision']:.3f} (<0.95)")
    if (llm_status["ready_recall"] or 0) < proposed_minimums["ready_recall"]:
        failed_checks.append(f"ready_recall={llm_status['ready_recall']:.3f} (<0.90)")
    calculation_accuracy = llm_slots["slots"]["calculation"]["accuracy_on_all_expected_ready"]
    if (calculation_accuracy or 0) < proposed_minimums["ready_calculation_accuracy"]:
        failed_checks.append(f"ready_calculation_accuracy={calculation_accuracy:.3f} (<0.90)")
    for slot, accuracy in slot_present_accuracy.items():
        if (accuracy or 0) < proposed_minimums["each_slot_accuracy_when_expected_present"]:
            failed_checks.append(f"{slot}_accuracy_when_present={accuracy:.3f} (<0.90)")
    if (joint_ready_accuracy or 0) < proposed_minimums["joint_exact_ready_plan_accuracy"]:
        failed_checks.append(f"joint_exact_ready_plan_accuracy={joint_ready_accuracy:.3f} (<0.80)")

    report = {
        "gpu_used": False,
        "validation_n": len(validation),
        "train_n": len(train),
        "validation_status_counts": dict(Counter(status_actual)),
        "train_status_counts": dict(Counter(r["target"]["status"] for r in train)),
        "cpu_tfidf_svm_status_baseline": status_metrics(status_actual, status_pred),
        "cpu_tfidf_svm_status_margin_sweep": {
            "note": "Thresholds are an exploratory sweep on the held-out set, not a selected deployment threshold.",
            "results": status_threshold_sweep,
        },
        "cpu_tfidf_svm_grouped_oof_threshold_selection": {
            **grouped_threshold_report,
            "heldout_metrics_at_selected_threshold": (
                status_metrics(status_actual, svm_status_at_threshold(train, validation, selected_threshold))
                if selected_threshold is not None else None
            ),
            "heldout_metrics_at_conservative_diagnostic_threshold": status_metrics(status_actual, selected_status_pred),
            "note": "No threshold met the 95% grouped-OOF production precision requirement. The conservative diagnostic threshold is chosen from train-only grouped OOF and applied once to validation; it is not approved for deployment.",
        },
        "cpu_tfidf_svm_ready_calculation_baseline": {
            "support": len(answerable_val), "accuracy": calc_accuracy,
            "correct": sum(a == p for a, p in zip(calc_expected, calc_pred)),
            "predictions": [{"id": row["id"], "expected": exp, "predicted": pred}
                            for row, exp, pred in zip(answerable_val, calc_expected, calc_pred)],
        },
        "retrieval_calculation_recall_on_answerable": {
            str(k): {"correct": topk_hits[k], "support": retrieval_counts["answerable"],
                     "recall": div(topk_hits[k], retrieval_counts["answerable"])}
            for k in (1, 3, 5, 10)
        },
        "saved_qwen_retrieval_status": llm_status,
        "saved_qwen_retrieval_plan_slots": llm_slots,
        "saved_qwen_after_deterministic_slot_repair": {
            "plan_slots": slot_report(repaired_results),
            "changed_row_count": len(slot_repair_changes),
            "changes": slot_repair_changes,
        },
        "experimental_svm_status_gate_plus_slot_repair": {
            "status": status_metrics(qwen_actual_status, [svm_status_by_id[r["id"]] for r in qwen_rows]),
            "plan_slots": slot_report(hybrid_results),
            "ready_margin_threshold": conservative_threshold,
            "production_threshold_found": selected_threshold is not None,
            "note": "CPU-only diagnostic composition using a threshold selected through grouped OOF on train only; generic reason codes and small-data instability make it unsuitable for production.",
        },
        "saved_qwen_prediction_coverage": {
            "n": len(prediction_results),
            "validation_n": len(validation),
            "fraction": prediction_coverage,
            "covered_status_counts": dict(Counter(qwen_actual_status)),
            "note": "Full 75-row Qwen evaluation was run locally through Ollama with num_gpu=0; no Colab GPU or VRAM was used.",
        },
        "ready_calculations_without_training_examples": no_train_coverage,
        "catalog_calculation_coverage": {
            "ready_catalog_calculation_count": len(ready_catalog_calcs),
            "ready_train_calculation_count": len(train_ready_calcs & ready_catalog_calcs),
            "ready_validation_calculation_count": len(validation_ready_calcs & ready_catalog_calcs),
            "ready_calculations_without_validation_examples": sorted(ready_catalog_calcs - validation_ready_calcs),
            "validation_nonempty_slot_support": {
                slot: sum(
                    (compact_target := compact_from_full(row["target"]))[slot] is not None
                    and compact_target[slot] != []
                    for row in validation if row["target"]["status"] == "ready"
                )
                for slot in SLOTS
            },
        },
        "gpu_gate": {
            "decision": "GO" if not failed_checks else "NO_GO",
            "proposed_minimums": proposed_minimums,
            "validation_support_per_status": dict(support_per_status),
            "saved_model_prediction_coverage": prediction_coverage,
            "ready_precision": llm_status["ready_precision"],
            "ready_recall": llm_status["ready_recall"],
            "ready_calculation_accuracy": calculation_accuracy,
            "slot_accuracy_when_expected_present": slot_present_accuracy,
            "joint_exact_ready_plan_accuracy": joint_ready_accuracy,
            "failed_checks": failed_checks,
            "gpu_used": False,
        },
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"CPU-only diagnostics; GPU used: no; train={len(train)} validation={len(validation)}")
    print(f"SVM status accuracy={report['cpu_tfidf_svm_status_baseline']['accuracy']:.1%}; macro-F1={report['cpu_tfidf_svm_status_baseline']['macro_f1']:.3f}")
    print(f"SVM ready-calculation accuracy={calc_accuracy:.1%} ({sum(a == p for a,p in zip(calc_expected,calc_pred))}/{len(calc_expected)})")
    print("Saved Qwen slot accuracy:")
    for slot, metrics in llm_slots["slots"].items():
        print(f"  {slot}: {metrics['accuracy_on_all_expected_ready']:.1%} ({metrics['correct_on_all_expected_ready']}/{metrics['support']})")
    print(f"GPU decision: {report['gpu_gate']['decision']}; failed checks: {len(failed_checks)}; report: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
