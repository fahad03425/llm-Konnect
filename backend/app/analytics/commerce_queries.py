"""Validated, dataset-independent intent and execution for commerce chat."""
from dataclasses import dataclass, replace
from decimal import Decimal
import re

import pandas as pd

from app.analytics.filters import KPIFilters
from app.analytics.kpi import build_provenance
from app.analytics.models import KPIResult, unavailable

DIMENSIONS = (
    ("traffic_source", r"traffic (?:sources?|channels?)|marketing (?:sources?|channels?)|acquisition (?:sources?|channels?)|channels?"),
    ("customer_country", r"countr(?:y|ies)|mulk"),
    ("payment_method", r"payment (?:methods?|gateways?)|payment ka tareeqa"),
    ("category", r"categor(?:y|ies)|departments?"),
    ("vendor", r"vendors?|brands?"),
    ("shipping_city", r"shipping cit(?:y|ies)|delivery cit(?:y|ies)"),
    ("discount_pct", r"discount (?:bands?|levels?|percentages?|rates?|pct)|different discounts|heavily discounted"),
    ("customer_id", r"customers?|buyers?|kharidar"),
    ("product_id", r"products?|items?"),
    ("order", r"orders?"),
    ("month", r"months?|monthly|mahin[ae]"),
    ("year", r"years?|yearly|annual(?:ly)?|saal"),
    ("week", r"weeks?|weekly|haft[ae]"),
    ("day", r"days?|daily|din"),
)
METRICS = (
    ("delivery_days", r"\b(?:average|mean) delivery (?:time|days|duration)\b"),
    ("category_count", r"\b(?:how many|count(?: of)?|distinct|unique|number of) (?:distinct |unique )?(?:product )?categor(?:y|ies)\b"),
    ("product_count", r"\b(?:how many|count(?: of)?|distinct|unique|number of) (?:distinct |unique )?products\b"),
    ("rating_return", r"rat(?:ing|ings|ed).*\breturn|return.*\brat(?:ing|ings|ed)"),
    ("return_rate", r"return(?:ed)?(?:[- ]order)?\s+(?:rate|percentage|pct)|(?:percentage|percent|share).*return"),
    ("returned_orders", r"\b(?:returned|return hu[ae]y?|return ho[ae]y?|returns?)\b"),
    ("profit_margin", r"profit margin|margin on sales"),
    ("reported_profit", r"\b(?:profit|profits|profitable|munafa)\b"),
    ("shipping_cost", r"shipping (?:costs?|expenses?)|delivery (?:costs?|expenses?)|(?:shipping|delivery).*kharcha"),
    ("aov", r"\baov\b|average (?:(?:delivered|fulfilled|pending|cancelled|canceled|returned) )?(?:order|basket) value|order ki average value"),
    ("selling_price", r"selling price|discounted (?:unit )?price|price per unit|unit price"),
    ("rating", r"\b(?:rating|ratings|rated|stars)\b"),
    ("repeat_customers", r"repeat (?:purchases?|customers?|buyers?)|multiple orders|(?:more than one|do se zyada) orders?"),
    ("customers", r"unique (?:customers?|buyers?)|distinct customers?|how many (?:alag |mukhtalif )?customers?|kitne (?:alag |mukhtalif )?customers?"),
    ("units", r"\b(?:units?|quantity|quantities|products? sold|items? sold|best.selling)\b"),
    ("revenue", r"\b(?:revenue|sales|spend|spending|spent|turnover|bikri|aamdani|highest.value orders)\b"),
    ("orders", r"\b(?:orders?|transactions?)\b"),
)

LABELS = {
    "revenue": "Recorded revenue", "orders": "Distinct orders", "units": "Units sold",
    "aov": "Average order value", "reported_profit": "Reported profit",
    "profit_margin": "Reported profit margin", "shipping_cost": "Recorded shipping cost",
    "returned_orders": "Orders marked returned", "return_rate": "Returned-order rate",
    "selling_price": "Recorded unit selling price", "rating": "Average rating",
    "rating_return": "Rating and return association", "customers": "Distinct purchasing customers",
    "repeat_customers": "Repeat purchasing customers",
    "delivery_days": "Average delivery time", "category_count": "Distinct product categories",
    "product_count": "Distinct products",
}
MONEY = {"revenue", "aov", "reported_profit", "shipping_cost", "selling_price", "profit_margin"}
SELECTOR_FIELDS = {
    "channel": "traffic_source", "traffic source": "traffic_source",
    "country": "customer_country", "mulk": "customer_country",
    "category": "category", "payment method": "payment_method",
}
SELECTOR_NAMES = "|".join(SELECTOR_FIELDS)
SELECTOR_VALUE = r"[\w-]+(?:[ '’&/-]+[\w-]+)*?"
SELECTOR_END = r"(?=\s+(?:in|for|by|during|per|over|and|was|is|rank|show|tell|compare|ke liye|ke hisaab se)\b|[?.!,]|$)"
SELECTOR_PATTERNS = (
    re.compile(rf'\b(?P<label>{SELECTOR_NAMES})\s+"(?P<value>[^"]+)"'),
    re.compile(rf"\b(?:from|for|in|via|with) (?:the )?(?P<label>{SELECTOR_NAMES})\s+(?P<value>{SELECTOR_VALUE}){SELECTOR_END}"),
    re.compile(rf"\b(?P<label>{SELECTOR_NAMES})\s+(?P<value>{SELECTOR_VALUE})\s+ke liye\b"),
)


def commerce_selectors(question: str):
    """Find explicit equality selectors and retain their spans for grouping and follow-ups."""
    matches = []
    for pattern in SELECTOR_PATTERNS:
        for match in pattern.finditer(question):
            if match["value"] in {"is", "was", "the"} or any(
                match.start() < prior.end() and prior.start() < match.end() for prior in matches
            ):
                continue
            matches.append(match)
    return matches


def has_refund_amount_intent(question: str) -> bool:
    """Recognize monetary refund requests that name a supported date basis."""
    return bool(re.search(r"\b(?:refunds?|refunded)\b", question, re.I)
                and re.search(r"\b(?:refund date|when refunded|effective refund|order cohort|cohort date|order date)\b",
                              question, re.I)
                and not re.search(r"\b(?:percent(?:age)?|rate|how many|number of|compare|versus|vs)\b",
                                  question, re.I))


@dataclass(frozen=True)
class CommerceIntent:
    metric: str
    dimension: str | None = None
    rank: str | None = None
    limit: int = 20
    average: bool = False
    share: bool = False
    channels: tuple[str, ...] = ()
    comparison: str | None = None
    selectors: tuple[tuple[str, str], ...] = ()
    periods: tuple[tuple[int, int | None], ...] = ()


def parse_commerce_intent(question: str, frame: pd.DataFrame | None = None) -> CommerceIntent | None:
    """Recognize supported requests without guessing an unrecognized grouping."""
    q = question.casefold().strip()
    if re.search(r"\b(?:refunds?|refunded|net sales|net merchandise|gmv|gross merchandise|gross profit|gross sales|tax(?:es)?|shipping charges?|shipping fees?|fulfillment|cogs|cost of goods sold|forecast|predict|anomal\w*|surge|reviews?|inventory|stock)\b", q):
        return None
    if re.search(r"\b(?:sku|item code|product code|repeat customer rate)\b", q) or (re.search(r"\bcompare\b", q) and re.search(r"\b(?:return|returns)\b", q) and re.search(r"\b20\d{2}\b", q)):
        return None
    if re.search(r"#\d|\b(?:sku|variant|order)\s+(?:id\s+)?[a-z-]*\d", q):
        return None
    if re.search(r"\b(?:how (?:can|do|should) i|recommend|strategy|how to|what (?:is|are) the definition)\b", q):
        return None

    matches = commerce_selectors(q)
    selectors = tuple(dict.fromkeys((SELECTOR_FIELDS[match["label"]], match["value"]) for match in matches))
    for match in sorted(matches, key=lambda item: item.start(), reverse=True):
        q = q[:match.start()] + " " + q[match.end():]

    metric = next((key for key, pattern in METRICS if re.search(pattern, q)), None)
    if metric is None:
        has_named_dim = any(
            re.search(rf"\b(?:{pattern})\b", q)
            for candidate, pattern in DIMENSIONS
            if candidate not in {"order", "month", "year", "week", "day"}
        )
        if has_named_dim and re.search(r"\b(?:popular|frequent|most\s+used|most\s+common|least\s+used|least\s+common|leading)\b", q):
            metric = "orders"
        else:
            return None

    selected = list(selectors)
    if metric in {"orders", "customers", "aov", "delivery_days"}:
        status = re.search(r"\b(delivered|fulfilled|cancelled|canceled|pending|returned)\s+(?:orders?|customers?)\b", q)
        if status:
            selected.append(("fulfillment_status", status[1]))
    if frame is not None and metric in {"revenue", "reported_profit", "profit_margin", "orders", "customers", "aov", "delivery_days"}:
        for field in ("shipping_city", "category"):
            if field not in frame or any(key == field for key, _ in selected):
                continue
            candidates = sorted({str(v).strip().casefold() for v in frame[field].dropna()
                                 if str(v).strip()}, key=len, reverse=True)
            matches = [v for v in candidates if re.search(rf"(?<!\w){re.escape(v)}(?!\w)", q)]
            if matches:
                longest = matches[0]
                if not all(v in longest for v in matches):
                    return CommerceIntent(metric, comparison="ambiguous_filter")
                selected.append((field, longest))
    selectors = tuple(selected)
    if metric == "revenue" and re.search(r"\b(?:growth|change|increase|decrease)\b", q):
        from calendar import month_name
        months = {name.casefold(): i for i, name in enumerate(month_name) if i}
        pairs = re.findall(rf"\b({'|'.join(months)})\b(?:\s+(20\d{{2}}))?", q)
        if len(pairs) == 2:
            if re.search(r"\bfrom\b.*\bto\b", q):
                pairs.reverse()
            return CommerceIntent(metric, selectors=selectors, comparison="month_growth",
                                  periods=tuple((months[name], int(year) if year else None) for name, year in pairs))
        return CommerceIntent(metric, comparison="missing_growth_periods", selectors=selectors)

    sort_order = re.search(
        r"\b(highest|lowest|most|least|fewest|largest|smallest)\s+to\s+(highest|lowest|most|least|fewest|largest|smallest)\b",
        q,
    )
    rank = None
    if sort_order:
        rank = "asc" if sort_order[1] in {"lowest", "least", "fewest", "smallest"} else "desc"
    elif re.search(r"\b(?:lowest|least|fewest|smallest|bottom|sab se kam|sabse kam)\b", q):
        rank = "asc"
    elif re.search(r"\b(?:highest|largest|greatest|most|best|top|rank|led|leading|busiest|max|popular|frequent|sab se zyada|sabse zyada)\b", q):
        rank = "desc"

    dimension = None
    grouped = rank or re.search(r"\b(?:by|per|each|compare|breakdown|over the years|year over year|trend|changed|different|affect|wise|ke hisaab se|kay hisaab se|ke mutabiq|har)\b", q)
    if (grouped or (metric == "repeat_customers" and re.search(r"traffic source|channel", q))) and metric != "rating_return":
        for candidate, pattern in DIMENSIONS:
            if not re.search(rf"\b(?:{pattern})\b", q):
                continue
            if candidate == "order" and (
                metric in {"orders", "aov", "returned_orders", "return_rate", "repeat_customers"}
                or not re.search(r"highest.value orders|top\s+\d+\s+orders|\b(?:per|each|by) order\b", q)
            ):
                continue
            if candidate == "customer_id" and metric in {"customers", "repeat_customers", "rating"}:
                continue
            if candidate in {"month", "year", "week", "day"} and not (
                rank or re.search(r"\b(?:monthly|annual|annually|yearly|weekly|daily|trend|changed|over the years|by|per|each)\b", q)
            ):
                continue
            dimension = candidate
            break

    average = metric != "aov" and bool(re.search(r"\b(?:average|mean|ausat|ausatan)\b", q))
    if metric == "reported_profit" and average and dimension == "order":
        dimension = None
    if metric == "revenue" and average and dimension == "day":
        dimension = None
    if metric == "aov" and dimension == "customer_id" and not re.search(r"each (?:customer|buyer)|by customer", q):
        dimension = None
    # Recognize the channel selection separately from the grouping. Named labels are
    # validated against the selected source before any calculation.
    channels = tuple(
        label for label, pattern in (
            ("paid ads", r"paid (?:advertising|ads?|traffic|search)|paid ads"),
            ("email", r"email(?: traffic| marketing)?"),
            ("organic", r"organic(?: search| traffic)?"),
            ("social media", r"social media|social traffic"),
            ("direct", r"direct traffic|direct channel"),
        ) if re.search(rf"\b(?:{pattern})\b", re.sub(r'"[^"]*"', "", q))
    )
    if len(channels) > 1:
        dimension = "traffic_source"
    comparison = None
    if re.search(r"high sales.*low profits?", q):
        comparison, dimension = "high_sales_low_profit", "product_id"
    elif re.search(r"heavily discounted.*smaller discounts?|large discounts?.*small discounts?", q):
        comparison, dimension, average = "large_small_discount", "discount_pct", True
    elif metric == "revenue" and dimension == "discount_pct" and re.search(r"different|affect", q):
        comparison = "discount_bands"
    share = metric == "revenue" and bool(re.search(r"\b(?:percentage|percent|share)\b", q))
    limit_match = re.search(r"\b(?:top|bottom)\s+(\d+)\b", q)
    limit = min(100, max(1, int(limit_match[1]))) if limit_match else (1 if rank and not sort_order else 20)
    return CommerceIntent(metric, dimension, rank, limit, average, share, channels, comparison, selectors)


def _numeric(frame: pd.DataFrame, column: str) -> pd.Series:
    if column not in frame:
        raise ValueError(f"The selected source has no {column.replace('_', ' ')} column.")
    values = pd.to_numeric(frame[column], errors="coerce")
    if values.isna().any() or values.isin([float("inf"), float("-inf")]).any():
        raise ValueError(f"Some selected rows lack a usable {column.replace('_', ' ')} value.")
    return values


def _labels(frame: pd.DataFrame, candidates: tuple[str, ...]) -> tuple[pd.Series, str]:
    column = next((name for name in candidates if name in frame and frame[name].notna().any()), None)
    if not column:
        raise ValueError(f"The selected source has no {candidates[0].replace('_', ' ')} column.")
    return frame[column].astype("string").str.strip().replace("", pd.NA), column


def execute_commerce_intent(intent: CommerceIntent, df: pd.DataFrame, filters: KPIFilters) -> KPIResult:
    from app.analytics.domains.ecommerce import (
        _extract_valid_reviews, _filter_ecommerce_df, _get_sale_mask, _order_key_series, _period_from_df, _resolve_currency,
    )

    if intent.metric == "returned_orders" and any(
        column in df and df[column].astype("string").str.strip().str.casefold().eq("returned").any()
        for column in ("fulfillment_status", "status")
    ):
        intent = replace(intent, metric="orders", selectors=(*intent.selectors, ("fulfillment_status", "returned")))

    metric, dimension = intent.metric, intent.dimension
    key = "average_order_value_ecom" if metric == "aov" and dimension is None else f"commerce_{metric}"
    name = LABELS[metric]
    unit = "amount (currency unspecified)" if metric in MONEY else "count"
    formula = name
    try:
        if intent.rank and dimension is None and not intent.channels and not intent.selectors:
            raise ValueError("Specify what to rank, such as orders, products, countries, channels, or periods.")
        if df.attrs.get("ecommerce_conflict_error"):
            raise ValueError(df.attrs["ecommerce_conflict_error"])
        if any((filters.date_from, filters.date_to, filters.month, filters.day, filters.year)) and "date" not in df:
            raise ValueError("A date field is required for the requested period.")
        if intent.comparison in {"ambiguous_filter", "missing_growth_periods"}:
            raise ValueError("Specify one value per filter and both months for revenue growth.")
        if intent.periods:
            from calendar import monthrange
            date_field, _ = _labels(df, ("date", "order_date"))
            dates = pd.to_datetime(date_field, errors="coerce")
            sums, refs, rows = [], [], []
            for month, year in intent.periods:
                years = dates.loc[dates.dt.month.eq(month)].dt.year.dropna()
                if year is None and (years.empty or years.nunique() != 1):
                    raise ValueError("Specify a year for each month of the revenue comparison.")
                year = year or int(years.iloc[0])
                period_filters = replace(filters, month=None, day=None, year=None,
                    date_from=f"{year}-{month:02d}-01",
                    date_to=f"{year}-{month:02d}-{monthrange(year, month)[1]:02d}")
                part = execute_commerce_intent(replace(intent, comparison=None, periods=()), df, period_filters)
                if not part.is_available:
                    raise ValueError(part.reason or "A comparison period has no recorded revenue.")
                sums.append({"group": f"{year}-{month:02d}", "value": part.value, "unit": part.unit})
                refs.extend(part.provenance.source_row_refs)
                rows.extend(part.provenance.source_rows)
            if sums[0]["unit"] != sums[1]["unit"]:
                raise ValueError("Both comparison periods must use the same currency.")
            if not sums[1]["value"]:
                raise ValueError("Growth is undefined when the comparison period revenue is zero.")
            provenance = build_provenance(df, df["source_row"].isin(rows) if "source_row" in df else pd.Series(False, index=df.index),
                                          replace(filters, month=None, day=None, year=None, date_from=None, date_to=None),
                                          ["date", "sale_amount"], ["Comparison periods: " + ", ".join(item["group"] for item in sums)])
            provenance = replace(provenance, source_rows=list(dict.fromkeys(rows)), source_row_refs=refs)
            return KPIResult(key="commerce_revenue_growth", name="Recorded revenue growth",
                value=round((sums[0]["value"] / sums[1]["value"] - 1) * 100, 2),
                unit="percent", formula="(target revenue / comparison revenue - 1) * 100",
                provenance=provenance, breakdown=sums, breakdown_columns=["group", "value", "unit"])
        frame, assumptions = _filter_ecommerce_df(df, filters)
        explicit_reviews = (frame["record_grain"].astype("string").str.casefold().eq("review").fillna(False)
                            if "record_grain" in frame else pd.Series(False, index=frame.index))
        if metric == "rating" and explicit_reviews.any():
            frame, _, _, eligibility = _extract_valid_reviews(frame.loc[explicit_reviews])
        else:
            sale_mask, eligibility = _get_sale_mask(frame, include_all_statuses=metric in {
                "orders", "customers", "category_count", "product_count", "delivery_days"
            } or any(field == "fulfillment_status" for field, _ in intent.selectors))
            frame = frame.loc[sale_mask]
        assumptions.extend(eligibility)
        frame = frame.copy().reset_index(drop=True)
        if frame.empty:
            raise ValueError("No eligible records in the selected scope for this calculation.")
        used = []
        if intent.channels:
            channel, column = _labels(frame, ("traffic_source",))
            aliases = {
                "paid ads": {"paid ads", "paid advertising", "paid search", "paid traffic"},
                "email": {"email", "email marketing", "email traffic"},
                "organic": {"organic", "organic search", "organic traffic"},
                "social media": {"social media", "social", "social traffic"},
                "direct": {"direct", "direct traffic"},
            }
            normalized = channel.str.casefold()
            requested = [aliases[label] for label in intent.channels]
            if any(not normalized.isin(names).any() for names in requested):
                raise ValueError("A requested traffic source is missing from the selected records.")
            frame = frame.loc[normalized.isin(set().union(*requested))].copy()
            used.append(column)
            assumptions.append("Traffic source filter: " + ", ".join(intent.channels))

        for dimension_filter, wanted in intent.selectors:
            options = {"payment_method": ("payment_method", "payment_gateway"),
                       "fulfillment_status": ("fulfillment_status", "status")}.get(dimension_filter, (dimension_filter,))
            labels, column = _labels(frame, options)
            normalized = labels.str.casefold()
            if dimension_filter == "fulfillment_status":
                normalized = normalized.replace({"canceled": "cancelled", "fulfilled": "delivered"})
                wanted = {"canceled": "cancelled", "fulfilled": "delivered"}.get(wanted, wanted)
            frame = frame.loc[normalized.eq(wanted.casefold()).fillna(False)].copy()
            if frame.empty:
                raise ValueError(f"No selected records match {dimension_filter.replace('_', ' ')} {wanted}.")
            used.append(column)
            assumptions.append(f"Filtered {dimension_filter.replace('_', ' ')} to {wanted}.")

        if metric in MONEY:
            currency, currency_error = _resolve_currency(frame)
            if currency_error:
                raise ValueError(currency_error)
            unit = currency or unit
        if metric in {"profit_margin", "return_rate"} or intent.share:
            unit = "percent"
        elif metric == "units":
            unit = "units"
        elif metric == "rating":
            unit = "stars"
        elif metric == "rating_return":
            unit = "correlation"

        order_keys, order_cols, _ = _order_key_series(frame)
        if metric in {"orders", "aov", "returned_orders", "return_rate", "rating_return", "repeat_customers", "delivery_days"} or dimension == "order" or (intent.average and metric == "reported_profit"):
            if order_keys is None or order_keys.isna().any():
                raise ValueError("Complete order identifiers are required for this order-level calculation.")
            used.extend(order_cols)
        frame["_order"] = order_keys

        if metric in {"reported_profit", "shipping_cost", "profit_margin"} and (
            order_keys is None or order_keys.isna().any() or order_keys.duplicated().any()
        ):
            raise ValueError("Orders repeat across rows. Confirm whether the recorded amount is a line allocation or an order total.")
        value_column = {
            "revenue": "sale_amount", "aov": "sale_amount", "profit_margin": "reported_profit",
            "reported_profit": "reported_profit", "shipping_cost": "shipping_cost",
            "units": "quantity", "rating": "rating", "rating_return": "rating",
        }.get(metric)
        if metric in {"category_count", "product_count"}:
            candidates = ("category",) if metric == "category_count" else ("product_id", "product_sku", "variant_id")
            frame["_distinct"], column = _labels(frame, candidates)
            used.append(column)
        if metric == "delivery_days":
            _, value_column = _labels(frame, ("delivery_days", "_extra.delivery_days"))
            unit = "days"
            durations = pd.to_numeric(frame[value_column], errors="coerce")
            frame = frame.loc[durations.ge(0) & durations.lt(float("inf"))].copy()
            if frame.empty:
                raise ValueError("No selected orders have a usable delivery duration.")
            assumptions.append("Average uses orders with recorded non-negative delivery durations.")
        if metric == "selling_price":
            value_column = "discounted_unit_price" if "discounted_unit_price" in frame else "unit_price"
        if value_column:
            frame["_value"] = _numeric(frame, value_column)
            used.append(value_column)
        if value_column == "sale_amount" and order_keys is not None and order_keys.duplicated().any():
            lines = next((column for column in ("line_id", "shopify_line_item_id") if column in frame), None)
            if not lines or frame[lines].isna().any() or frame.duplicated(["_order", lines]).any():
                raise ValueError("Repeated order IDs require verified line identities before recorded amounts can be summed.")
            used.append(lines)
        if metric == "profit_margin" or intent.comparison == "high_sales_low_profit":
            frame["_revenue"] = _numeric(frame, "sale_amount")
            used.append("sale_amount")
        if metric in {"customers", "repeat_customers"}:
            customers, column = _labels(frame, ("customer_id",))
            if "store_id" in frame:
                customers = frame["store_id"].astype("string") + "::" + customers
            frame["_customer"] = customers
            used.append(column)
            if customers.isna().any():
                assumptions.append("Counts cover identifiable purchasing customers only.")
            if metric == "repeat_customers":
                counts = frame.groupby("_customer")["_order"].nunique()
                frame["_repeat"] = frame["_customer"].isin(counts[counts > 1].index)
        if metric in {"returned_orders", "return_rate", "rating_return"}:
            flags, column = _labels(frame, ("is_returned",))
            frame["_returned"] = flags.str.casefold().map({
                "true": True, "1": True, "1.0": True, "yes": True, "false": False, "0": False, "0.0": False, "no": False,
            })
            if frame["_returned"].isna().any():
                raise ValueError("Some selected rows lack a known returned flag.")
            if frame.groupby("_order")["_returned"].nunique().gt(1).any():
                raise ValueError("Return flags disagree within orders. Review whether they are line-level flags.")
            used.append(column)

        if dimension in {"day", "week", "month", "year"} or (metric == "revenue" and intent.average):
            dates, column = _labels(frame, ("date", "order_date"))
            frame["_date"] = pd.to_datetime(dates, errors="coerce", utc=True)
            if frame["_date"].isna().any():
                raise ValueError("Some selected rows lack a usable order date.")
            if timezone := frame.attrs.get("store_timezone"):
                frame["_date"] = frame["_date"].dt.tz_convert(timezone)
            used.append(column)
        if dimension in {"day", "week", "month", "year"}:
            frame["_group"] = frame["_date"].dt.strftime({"day": "%Y-%m-%d", "week": "%G-W%V", "month": "%Y-%m", "year": "%Y"}[dimension])
        elif dimension == "order":
            frame["_group"] = frame["_order"]
        elif dimension == "discount_pct":
            discounts = _numeric(frame, "discount_pct")
            if intent.comparison == "large_small_discount":
                frame["_group"] = pd.cut(discounts, [-1, 10, 24.999999, 100], labels=["0–10%", "Intermediate", "25%+"])
                frame = frame.loc[frame["_group"] != "Intermediate"].copy()
                assumptions.append("Large discounts are 25% or higher; small discounts are 0–10%.")
            elif intent.comparison == "discount_bands":
                frame["_group"] = pd.cut(discounts, [-1,0,10,20,30,100], labels=["0%", "1–10%", "11–20%", "21–30%", "31%+"])
            else:
                frame["_group"] = discounts.map(lambda value: f"{value:g}%")
            if frame["_group"].isna().any():
                raise ValueError("Discount percentages are outside the supported range.")
            used.append("discount_pct")
        elif dimension:
            aliases = {
                "payment_method": ("payment_method", "payment_gateway"),
                "customer_country": ("customer_country",),
                "product_id": ("product_id", "product_sku", "variant_id"),
            }
            frame["_group"], column = _labels(frame, aliases.get(dimension, (dimension,)))
            if frame["_group"].isna().any():
                frame["_group"] = frame["_group"].fillna("Unspecified")
            used.append(column)
        if frame.empty:
            raise ValueError("No rows support the requested comparison.")

        def total(values: pd.Series) -> Decimal:
            return sum((Decimal(str(value)) for value in values), Decimal(0))

        def measure(rows: pd.DataFrame) -> float:
            if metric in {"category_count", "product_count"}:
                return float(rows["_distinct"].nunique())
            if metric == "delivery_days":
                if rows.groupby("_order")["_value"].nunique().gt(1).any():
                    raise ValueError("A consistent delivery duration per order is required.")
                return float(rows.drop_duplicates("_order")["_value"].mean())
            if metric == "orders":
                return float(rows["_order"].nunique())
            if metric == "customers":
                return float(rows["_customer"].nunique())
            if metric == "repeat_customers":
                return float(rows.loc[rows["_repeat"], "_customer"].nunique())
            if metric in {"returned_orders", "return_rate"}:
                orders = rows.drop_duplicates("_order")
                returned = float(orders["_returned"].sum())
                return 100 * returned / len(orders) if metric == "return_rate" else returned
            if metric == "rating_return":
                if rows["_order"].duplicated().any() or rows["_returned"].nunique() != 2 or rows["_value"].nunique() < 2:
                    raise ValueError("Association requires one rated record per order and variation in both fields.")
                return float(rows["_value"].corr(rows["_returned"].astype(int)))
            amount = total(rows["_value"])
            if metric == "profit_margin":
                revenue = total(rows["_revenue"])
                if revenue <= 0:
                    raise ValueError("A positive recorded revenue denominator is required for margin.")
                return float(100 * amount / revenue)
            if metric == "aov" or (metric == "reported_profit" and intent.average):
                return float(amount / rows["_order"].nunique())
            if metric in {"rating", "selling_price"} or intent.average and metric == "shipping_cost":
                return float(amount / len(rows))
            if metric == "revenue" and intent.average:
                days = (rows["_date"].max().date() - rows["_date"].min().date()).days + 1
                return float(amount / days)
            return float(amount)

        overall = measure(frame)
        breakdown = []
        if dimension == "order" and metric == "revenue" and intent.rank and not intent.average and not intent.share:
            totals = frame.assign(_money=frame["_value"].map(lambda value: Decimal(str(value)))).groupby("_group")["_money"].agg(["sum", "size"])
            totals = totals.sort_values("sum", ascending=intent.rank == "asc", kind="stable")
            if len(totals) > intent.limit:
                assumptions.append(f"Showing {intent.limit} of {len(totals)} groups.")
            breakdown = [
                {"group": str(label), "value": float(value), "records": int(count)}
                for label, value, count in totals.head(intent.limit).itertuples()
            ]
            overall = breakdown[0]["value"]
        elif dimension:
            for label, rows in frame.groupby("_group", sort=True, observed=True):
                amount = measure(rows)
                if intent.share:
                    if overall <= 0:
                        raise ValueError("A positive total is required to calculate revenue share.")
                    amount = 100 * amount / overall
                item = {"group": str(label), "value": amount, "records": len(rows)}
                if dimension == "product_id" and "product_name" in rows:
                    names = rows["product_name"].dropna().astype(str).str.strip()
                    unique_names = names[names.ne("")].unique()
                    if len(unique_names) == 1:
                        item["product_name"] = unique_names[0]
                if intent.comparison == "high_sales_low_profit":
                    item["revenue"] = float(total(rows["_revenue"]))
                breakdown.append(item)
            if intent.comparison == "high_sales_low_profit":
                if len(breakdown) < 4:
                    raise ValueError("At least four products are required for a relative high-sales, low-profit comparison.")
                revenues = pd.Series([row["revenue"] for row in breakdown])
                profits = pd.Series([row["value"] for row in breakdown])
                breakdown = [row for row in breakdown if row["revenue"] >= revenues.quantile(.75) and row["value"] <= profits.quantile(.25)]
                assumptions.append("High sales is the top revenue quartile; low profit is the bottom reported-profit quartile.")
                if not breakdown:
                    raise ValueError("No products fall in both the top revenue quartile and bottom reported-profit quartile.")
            if intent.rank:
                breakdown.sort(key=lambda row: ((-1 if intent.rank == "desc" else 1) * row["value"], row["group"]))
            if intent.rank:
                overall = breakdown[0]["value"]
            if len(breakdown) > intent.limit:
                assumptions.append(f"Showing {intent.limit} of {len(breakdown)} groups.")
            breakdown = breakdown[:intent.limit]
        if metric == "rating_return":
            breakdown = [
                {"group": "Returned" if returned else "Not returned", "value": float(rows["_value"].mean()), "records": len(rows)}
                for returned, rows in frame.groupby("_returned")
            ]
            assumptions.append("Correlation describes association; it does not establish causation.")
        if metric == "reported_profit":
            assumptions.append("Uses the source’s recorded profit.")
        if metric == "repeat_customers" and dimension == "traffic_source":
            assumptions.append("Counts repeat customers with orders from each channel; customers may appear in more than one channel.")
        if metric == "revenue" and intent.average:
            name = "Average daily recorded revenue"
        if metric in {"reported_profit", "shipping_cost"} and intent.average:
            name = f"Average {name.lower()}"
        if dimension:
            name += f" by {dimension.replace('_', ' ')}"
        if intent.share:
            name = f"Share of recorded revenue by {dimension.replace('_', ' ')}" if dimension else "Share of recorded revenue"
            overall = 100.0
        mask = pd.Series(True, index=frame.index)
        provenance = build_provenance(frame, mask, filters, used, assumptions)
        if intent.rank and dimension and breakdown:
            winner_mask = frame["_group"].isin([row["group"] for row in breakdown])
            ranked = build_provenance(frame, winner_mask, filters, used, assumptions)
            provenance = replace(
                provenance, source_rows=ranked.source_rows,
                source_row_refs=ranked.source_row_refs,
                source_rows_truncated=ranked.source_rows_truncated or ranked.row_count < provenance.row_count,
            )
        for row in breakdown:
            row["value"] = round(row["value"], 6 if unit == "correlation" else 4)
        return KPIResult(key, name, round(overall, 6 if unit == "correlation" else 2), unit, formula, provenance,
                         period=_period_from_df(frame, mask), breakdown=breakdown or None)
    except ValueError as exc:
        return unavailable(key, name, unit, formula, str(exc))
