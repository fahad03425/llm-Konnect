import json
import sys
from pathlib import Path

ASAN_ROOT = Path(__file__).parents[1] / "training" / "roman_urdu_planner" / "asaan_pos"
sys.path.insert(0, str(ASAN_ROOT))

from compact_planner import compact_from_full, expand_compact, valid_compact
from deterministic_slot_repair import repair_explicit_slots
from evaluate_model import valid_plan
from offline_quality_gate import statuses_from_margins


def test_every_reviewed_gold_plan_compacts_and_expands_to_a_valid_full_plan():
    rows = []
    for split in ("train", "validation", "test"):
        path = ASAN_ROOT / "data" / f"gold_{split}.jsonl"
        rows.extend(json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip())

    assert len(rows) == 258
    for row in rows:
        compact = compact_from_full(row["target"])
        expanded = expand_compact(compact)
        assert valid_compact(compact), row["id"]
        assert valid_plan(expanded), row["id"]

        expected = row["target"]
        assert expanded["status"] == expected["status"], row["id"]
        assert expanded["reason"] == expected["reason"], row["id"]
        assert expanded["calculation"] == expected["calculation"], row["id"]
        assert expanded["intent"] == expected["intent"], row["id"]
        assert expanded["measure"] == expected["measure"], row["id"]
        assert expanded["time"]["period"] == expected["time"]["period"], row["id"]
        assert expanded["time"]["days"] == expected["time"]["days"], row["id"]
        assert expanded["comparison"] == expected["comparison"], row["id"]
        assert expanded["group_by"] == expected["group_by"], row["id"]
        assert expanded["filters"] == expected["filters"], row["id"]
        assert expanded["sort"] == expected["sort"], row["id"]
        assert expanded["limit"] == expected["limit"], row["id"]


def test_nonready_plan_expands_without_executable_fields():
    original = {
        "status": "clarification", "reason": "clarify_profit_basis:gross_or_net",
        "intent": None, "calculation": None, "source_tables": [], "measure": None,
        "time": {"period": "unspecified", "field": None, "days": None},
        "comparison": None, "group_by": [], "filters": [], "sort": None, "limit": None,
    }
    expanded = expand_compact(compact_from_full(original))
    assert expanded == original


def test_conditional_catalog_calculation_cannot_be_expanded_as_ready():
    compact = {
        "status": "ready", "reason": "", "calculation": "sales.recorded_gross_profit",
        "period": "unspecified", "days": None, "comparison_period": None,
        "group_by": [], "filters": [], "sort": None, "limit": None,
    }
    assert not valid_compact(compact)


def test_explicit_rolling_period_and_day_count_are_repaired():
    compact = {
        "status": "ready", "reason": "", "calculation": "inventory.near_expiry_batches",
        "period": "unspecified", "days": None, "comparison_period": None,
        "group_by": [], "filters": [], "sort": None, "limit": None,
    }
    result = repair_explicit_slots(
        "Aglay 30 din mein expire honay walay batches dikhao.", compact,
        {"inventory.tbl_10": ["ID", "BATCH_NUMBER", "EXPIRY_DATE"]},
    )
    assert result["period"] == "next_n_days"
    assert result["days"] == 30


def test_top_n_product_ranking_fills_product_group_sort_and_limit():
    compact = {
        "status": "ready", "reason": "", "calculation": "inventory.value_at_purchase_cost",
        "period": "unspecified", "days": None, "comparison_period": None,
        "group_by": [], "filters": [], "sort": None, "limit": None,
    }
    schema = {"inventory.tbl_3": ["ID", "NAME", "UNIT_NAME"], "inventory.tbl_10": ["QUANTITY", "PURCHASE_PRICE"]}
    result = repair_explicit_slots("Top 5 products by stock cost value dikhao.", compact, schema)
    assert result["group_by"] == [{"table": "inventory.tbl_3", "field": "NAME"}]
    assert result["sort"] == {"field": "inventory_value", "direction": "desc"}
    assert result["limit"] == 5


def test_repair_does_not_turn_a_nonready_plan_into_an_executable_plan():
    compact = {
        "status": "clarification", "reason": "clarify_threshold:critical_stock",
        "calculation": None, "period": "unspecified", "days": None,
        "comparison_period": None, "group_by": [], "filters": [], "sort": None, "limit": None,
    }
    result = repair_explicit_slots("Top 5 products today", compact, {"inventory.tbl_3": ["NAME"]})
    assert result == compact


def test_answerability_margin_can_abstain_instead_of_defaulting_to_ready():
    # Columns follow the planner's status ordering: ready, clarification,
    # unsupported. A low ready margin must defer to the strongest non-ready class.
    scores = [[0.9, 0.8, 0.1], [1.1, 0.2, 0.1]]
    assert statuses_from_margins(scores, 0.25) == ["clarification", "ready"]
