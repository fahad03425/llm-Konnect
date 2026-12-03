"""Build candidate labels for the existing structured commerce executor."""

import argparse
import calendar
import csv
from datetime import date
import json
from pathlib import Path
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.analytics.commerce_queries import CommerceIntent, execute_commerce_intent
from app.analytics.filters import KPIFilters


Dimension = Literal["category", "customer_country", "payment_method", "traffic_source"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Period(StrictModel):
    year: int | None = Field(default=None, ge=1900, le=9999)
    month: int | None = Field(default=None, ge=1, le=12)
    quarter: int | None = Field(default=None, ge=1, le=4)
    relative: Literal["current_calendar_year", "last_calendar_month"] | None = None

    @model_validator(mode="after")
    def check_window(self):
        if self.relative:
            if any((self.year, self.month, self.quarter)):
                raise ValueError("Relative and absolute periods are mutually exclusive")
        elif not self.year or (self.month and self.quarter):
            raise ValueError("An absolute period needs a year and at most one month or quarter")
        return self

    def filters(self, as_of: date) -> KPIFilters:
        if self.relative == "current_calendar_year":
            return KPIFilters(year=as_of.year)
        if self.relative == "last_calendar_month":
            year, month = (as_of.year, as_of.month - 1) if as_of.month > 1 else (as_of.year - 1, 12)
            return KPIFilters(year=year, month=month)
        if self.quarter:
            start = 3 * self.quarter - 2
            end = start + 2
            return KPIFilters(date_from=date(self.year, start, 1).isoformat(),
                              date_to=date(self.year, end, calendar.monthrange(self.year, end)[1]).isoformat())
        return KPIFilters(year=self.year, month=self.month)


class Selector(StrictModel):
    field: Dimension
    value: str = Field(min_length=1)


class Analysis(StrictModel):
    version: Literal["commerce-intent/1"] = "commerce-intent/1"
    metric: Literal["revenue", "reported_profit", "shipping_cost", "units", "orders",
                    "customers", "rating", "return_rate", "profit_margin", "aov"]
    group_by: Dimension | None = None
    selectors: list[Selector] = Field(default_factory=list, max_length=1)
    period: Period | None = None
    rank: Literal["asc", "desc"] | None = None
    limit: int | None = Field(default=None, ge=1, le=100)

    @model_validator(mode="after")
    def check_rank(self):
        if (self.rank is None) != (self.limit is None) or (self.rank and not self.group_by):
            raise ValueError("Ranking requires a grouping, direction and limit")
        return self

    def execute(self, records, *, as_of: date):
        intent = CommerceIntent(
            metric=self.metric, dimension=self.group_by, rank=self.rank, limit=self.limit or 20,
            selectors=tuple((item.field, item.value) for item in self.selectors),
        )
        filters = self.period.filters(as_of) if self.period else KPIFilters()
        return execute_commerce_intent(intent, records, filters)


METRICS = {
    ("revenue", "sum"): "revenue", ("profit", "sum"): "reported_profit",
    ("shipping_cost", "sum"): "shipping_cost", ("quantity", "sum"): "units",
    ("order_id", "count_distinct"): "orders", ("increment_id", "count_distinct"): "orders",
    ("customer_id", "count_distinct"): "customers", ("Customer ID", "count_distinct"): "customers",
    ("rating", "avg"): "rating",
}
DIMENSIONS = {
    "product_category": "category", "category_name_1": "category",
    "payment_method": "payment_method", "customer_country": "customer_country",
    "traffic_source": "traffic_source",
}


def measure(step):
    groups = step.get("group_by", [])
    if step["op"] == "aggregate":
        metric = METRICS.get((step["field"], step["aggregation"]))
    elif step["op"] == "conditional_rate" and (
        step["numerator"] == {"field": "is_returned", "op": "eq", "value": 1}
        and step["denominator"] == "all_rows"
    ):
        # The executor verifies flags and counts each eligible order once.
        metric = "return_rate"
    elif step["op"] == "ratio_of_sums" and (
        step["numerator"], step["denominator"], step["scale"], step["zero_denominator"]
    ) == ("profit", "revenue", 100, "null"):
        metric = "profit_margin"
    else:
        metric = None
    if metric is None or len(groups) > 1 or (groups and groups[0] not in DIMENSIONS):
        raise ValueError("Metric or grouping outside executor contract")
    return metric, DIMENSIONS[groups[0]] if groups else None


def convert(row):
    original = json.loads(row["expected_json"])
    if original["version"] != "commerce-plan/1" or original["source"] != row["source_set"]:
        raise ValueError("Source or version mismatch")
    if original["unresolved"]:
        raise ValueError("Needs separate clarification or missing-evidence label review")
    steps = list(original["steps"])
    previous = "dataset"
    for step in steps:
        if step["input"] != previous:
            raise ValueError("Plan is not a linear pipeline")
        previous = step["id"]
    if previous != original["result"]:
        raise ValueError("Invalid result reference")

    rank = steps.pop() if steps and steps[-1]["op"] == "rank" else None
    if rank and rank["by"] != "value":
        raise ValueError("Unsupported ranking")
    limit = rank.get("limit") if rank else None
    if rank and (limit is None or (limit == 1 and re.search(r"\bfrom (?:highest to lowest|lowest to highest)\b", row["question"], re.I))):
        limit = 20
    if not rank and re.search(r"\b(?:rank|top|bottom|highest|lowest|sab se zyada|sab se kam)\b",
                              row["question"], re.I):
        raise ValueError("Question requests a ranking missing from the label")
    if not steps:
        raise ValueError("No measure")
    final = steps.pop()
    if final["op"] == "aggregate" and final["field"] == "value" and len(steps) == 1:
        first = steps.pop()
        groups = final.get("group_by", [])
        if (len(groups) != 1 or groups[0] not in DIMENSIONS
                or (first["op"], first["field"], first["aggregation"], first["group_by"],
                    final["aggregation"]) != ("aggregate", "revenue", "sum", ["order_id", groups[0]], "avg")):
            raise ValueError("Unsupported nested aggregate")
        metric, group_by = "aov", DIMENSIONS[groups[0]]
    else:
        metric, group_by = measure(final)
    period = None
    selectors = []
    for step in steps:
        if step["op"] != "filter":
            raise ValueError("Unsupported intermediate operation")
        condition = step["where"]
        field, op, value = condition["field"], condition["op"], condition["value"]
        if op == "in_period" and field in {"order_date", "created_at"} and period is None:
            period = Period.model_validate(value)
        elif op == "eq" and field in DIMENSIONS and isinstance(value, str):
            selectors.append(Selector(field=DIMENSIONS[field], value=value))
        else:
            raise ValueError("Unsupported filter")
    return Analysis(metric=metric, group_by=group_by, selectors=selectors, period=period,
                    rank=rank["direction"] if rank else None, limit=limit)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with args.input.open(encoding="utf-8-sig", newline="") as source:
        rows = list(csv.DictReader(source))
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "target.schema.json").write_text(
        json.dumps(Analysis.model_json_schema(), indent=2) + "\n", encoding="utf-8",
    )
    with (args.output / "candidates.jsonl").open("w", encoding="utf-8") as accepted, (
        args.output / "review.jsonl"
    ).open("w", encoding="utf-8") as review:
        for row in rows:
            metadata = {key: row[key] for key in ("id", "question", "source_set", "category")}
            try:
                target = convert(row)
            except (ValueError, KeyError, TypeError) as exc:
                review.write(json.dumps(dict(metadata, reason=str(exc), original=json.loads(row["expected_json"])),
                                        ensure_ascii=False) + "\n")
            else:
                # source_set is provenance. The caller supplies approved source capabilities at runtime.
                accepted.write(json.dumps(dict(metadata, target=target.model_dump(exclude_none=True)),
                                          ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
