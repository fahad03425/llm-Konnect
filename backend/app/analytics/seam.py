"""
Module 6.6 (KPI Engine) — seam.py

The seam Module 6.5's numeric (analytics) chat route calls.

This SUPERSEDES the temporary in-module pandas fallback that shipped inside
`app.rag.router.AnalyticsRouter` in 6.5. The class here keeps that exact public
signature — `compute(question, filters, kb_records) -> (computed_values, source_rows)`
— so `app/rag/chat.py` needs no call-site change; `app/rag/router.py` now simply
re-exports this implementation.

The mapping from question to KPI is deterministic keyword matching. The LLM does
not choose the metric and does not compute the number: it only narrates the
`computed_values` this function returns.
"""

import re
from dataclasses import replace
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from app.rag.intent import analytics_request_guard
from app.language.roman_urdu import normalize_roman_urdu_intent
from app.analytics.engine import KPIEngine, engine as default_engine
from app.analytics.filters import KPIFilters
from app.analytics.models import KPIResult

# Question keyword -> KPI keys, evaluated in this order. First match wins, so the
# more specific intents are listed before the generic "total/how much" catch-all.
_INTENT_RULES: List[Tuple[Tuple[str, ...], Tuple[str, ...]]] = [
    # Trend and forecast intents come first: they are more specific than the
    # generic "total/how much" catch-all further down.
    (("will i sell", "how many will", "how much will i sell", "kitni sale hogi", "kitna bikay"),
     ("product_demand_forecast", "demand_forecast")),
    (("forecast", "predict", "prediction", "projection", "next month", "next week",
      "expected sales", "agle mahine", "agle month"),
     ("revenue_forecast", "demand_forecast")),
    (("stock sold", "stock was sold", "units sold", "units were sold", "quantity sold",
      "quantity was sold", "items sold", "items were sold", "how much stock", "how many units", "how many items",
      "kitni dawaiyan bechi", "kitni dawayian bechi", "kitni goliyan biki", "kitni dawa bechi", "kitni dawai bechi", "kitne item beche", "kitne units beche"),
     ("units_sold",)),
    (("rising", "fastest growing", "top movers", "growing fastest"), ("top_rising_products",)),
    (("declining", "falling", "dropping", "slowing down"), ("top_declining_products",)),
    (("trend", "growth", "growing", "increasing", "decreasing", "barh rah", "kam ho rah"),
     ("revenue_trend", "units_trend")),
    # Statistical Anomaly Detection (Module 6.7)
    (("anomaly", "anomalies", "outlier", "outliers", "unusual spike", "unusual spikes",
      "duplicate invoice", "duplicate invoices", "abnormal refund", "fraud", "irregularity", "irregularities",
      "statistical scan", "audit risk", "suspicious"),
     ("anomaly_count", "anomaly_breakdown")),
    (("margin", "margins", "munafay ki sharah"), ("gross_margin_pct", "net_margin_pct", "gross_profit")),
    (("refund", "refunds", "return", "returns", "wapsi", "maal wapsi"),
     ("total_refunds", "refund_rate_pct")),
    (("profit", "munafa", "nafa", "faida", "fayda", "bachat"), ("net_profit", "gross_profit", "total_revenue")),
    (("highest total qty", "highest qty", "highest quantity", "total qty", "total quantity",
      "most purchased", "most bought", "qty purchased", "quantity purchased", "top qty",
      "top quantity", "most sold", "top selling by quantity", "by quantity", "most items", "highest items",
      "highest total quantity"),
     ("quantity_breakdown_by_product", "revenue_breakdown_by_product")),
    (("by supplier", "per supplier", "which supplier", "top supplier", "best supplier", "supplier", "vendor",
      "suppliers", "vendors", "buy the most", "bought the most", "buy most", "bought most"),
     ("expense_breakdown_by_supplier", "revenue_breakdown_by_supplier")),
    (("by product", "per product", "top product", "top products", "best selling", "top selling", "most popular",
      "sb se ziada", "sab se ziada", "sab se zyada", "sb se zyada", "sabse ziada", "sabse zyada",
      "ziada sale", "zyada sale", "dawai ki sale", "dawa ki sale", "kis dawai", "konsi dawai", "kon si dawai",
      "highest sale", "highest selling"),
     ("revenue_breakdown_by_product", "quantity_breakdown_by_product")),
    (("expense", "expenses", "spend", "spent", "purchase", "purchases", "kharcha", "kharch", "karcha", "akhrajat", "lagat", "laagat"),
     ("total_expenses", "expense_breakdown_by_category")),
    # --- Pharmacy / POS convenience KPIs ------------------------------------
    (("prescription count", "prescriptions count", "how many prescriptions", "prescription transactions",
      "rx count", "rx transactions", "prescription sales", "prescription required",
      "kitni prescriptions", "kitne nuskhe", "nuskhe kitne"),
     ("prescription_count", "transaction_count")),
    (("payment method", "payment methods", "payment breakdown", "by payment", "per payment",
      "cash vs card", "card vs cash", "insurance payment", "mobile wallet",
      "which payment", "payment type", "how do customers pay", "payment split",
      "kis tareeqe se", "adaigi ka tareeqa"),
     ("payment_method_breakdown",)),
    (("best month", "best sales month", "highest month", "highest revenue month",
      "top month", "peak month", "which month was best", "busiest month",
      "most revenue month", "best performing month",
      "kis mahine", "konse mahine", "sab se acha mahina"),
     ("best_sales_month", "revenue_by_month")),
    (("highest transaction", "largest transaction", "biggest transaction",
      "highest total transaction", "largest sale", "biggest sale",
      "most expensive transaction", "max transaction",
      "sab se bari sale", "sab se bara bill"),
     ("highest_transaction",)),
    (("flagged transaction", "flagged transactions", "flagged",
      "detected anomalies", "detected flag",
      "true label", "how many flagged"),
     ("anomaly_count", "anomaly_breakdown")),
    # --- end pharmacy / POS KPIs -------------------------------------------
    (("total revenue and average", "revenue and average", "sales and average", "average and total", "total and average", "total sales and average"),
     ("total_revenue", "average_transaction_value", "transaction_count")),
    (("average", "avg", "mean", "ausat"), ("average_transaction_value", "transaction_count")),
    (("how many rows", "row count", "total rows", "number of rows", "dataset size", "total records", "how many records", "rows in this", "rows are in", "how many items are in this data", "transaction rows", "credit rows", "cash rows"),
     ("row_count", "transaction_count")),
    (("registered customers", "how many customers", "unique customers", "total customers", "customer count", "number of customers", "kitne customer", "kitnay customer"),
     ("customer_count",)),
    (("how many", "count", "number of", "kitne"), ("transaction_count",)),
    (("per month", "monthly", "by month", "each month"), ("revenue_by_month",)),
    (("by category", "per category"), ("revenue_breakdown_by_category",)),
    (("revenue", "sales", "sale", "turnover", "total", "how much", "sum", "kitna", "bikri", "bikree", "farukht", "farokht", "frokt", "frokht", "aamdani", "amdani", "kamai", "udhar", "naqad", "naqd", "rokra", "galla"),
     ("total_revenue", "transaction_count")),
]

# Unknown questions must not silently become sales totals.


def _domain_rules(domain: str) -> List[Tuple[Tuple[str, ...], Tuple[str, ...]]]:
    """
    Question vocabulary contributed by the active domain pack.

    Domain intents are checked BEFORE the core rules, so a domain can claim a word
    that the core would otherwise route to a generic KPI. Keeping the vocabulary on
    the pack is what stops domain nouns leaking in here.
    """
    if not domain:
        return []
    try:
        from app.schema.domain import get_domain_pack

        return list(get_domain_pack(domain).kpi_question_rules)
    except (ImportError, ValueError, AttributeError):
        return []


def select_kpi_keys(question: str, domain: str = "") -> List[str]:
    """
    Deterministically pick which KPIs answer a numeric question.

    Pure string matching — no model call, no randomness, same question always
    yields the same keys in the same order. Domain rules first, then core rules.
    First matching rule wins.
    """
    raw_q = (question or "").casefold()
    q = normalize_roman_urdu_intent(question).casefold()
    if (re.search(r"\b(cash|credit)\b", q) or re.search(r"\b(cash|credit)\b", raw_q)) and (re.search(r"\b(rows?|records?)\b", q) or re.search(r"\b(rows?|records?)\b", raw_q)):
        return ["row_count"]

    domain_rules = _domain_rules(domain)
    for keywords, keys in domain_rules:
        if any(word in q or word in raw_q for word in keywords):
            return list(keys)

    for keywords, keys in _INTENT_RULES:
        if any(word in q or word in raw_q for word in keywords):
            return list(keys)
    return []


def infer_product_id(question: str, df: pd.DataFrame) -> Optional[str]:
    """
    Resolve which product a question names, by matching against the product ids
    actually present in the data.

    Data-driven and deterministic: no model, no fuzzy scoring. A question word must
    appear as a whole word of a product id, and a word only counts when it carries
    at least four LETTERS — so packaging noise like "500mg", "tab" or "10s" can
    never match a product, while "panadol" can. The longest match wins; ties break
    alphabetically so the answer never depends on row order.

    Returns the FULL canonical product id, which is what the exact-match
    `product_id` filter needs.
    """
    if "product_id" not in df.columns or not question:
        return None

    asked = set(re.split(r"[^a-z0-9]+", question.casefold()))
    best: Optional[str] = None
    best_len = 0
    for value in sorted({str(v) for v in df["product_id"].dropna()}):
        for token in re.split(r"[^a-z0-9]+", value.casefold()):
            letters = sum(1 for ch in token if ch.isalpha())
            if letters < 4 or token not in asked:
                continue
            if letters > best_len or (letters == best_len and best is not None and value < best):
                best, best_len = value, letters
    return best


def _records_to_frame(records: Any) -> pd.DataFrame:
    """
    Build a canonical-shaped DataFrame from retrieved knowledge-base records or DataFrame.

    KB metadata preserves the canonical field names plus `source_file`/`source_row`,
    so provenance survives the round trip through retrieval.
    """
    if isinstance(records, pd.DataFrame):
        df = records
    else:
        df = pd.DataFrame(records)
    if "source_row" in df.columns:
        df["source_row"] = pd.to_numeric(df["source_row"], errors="coerce")
    return df


def compute_for_question(
    question: str,
    df: pd.DataFrame,
    filters: Optional[Dict[str, Any]] = None,
    domain: str = "",
    kpi_engine: Optional[KPIEngine] = None,
) -> Tuple[Dict[str, KPIResult], List[int]]:
    """
    Compute the KPIs that answer `question` over a canonical DataFrame.

    Returns (results_by_key, source_rows) where `source_rows` is the sorted union
    of the rows that contributed to any available result.
    """
    question = normalize_roman_urdu_intent(question)
    active_engine = kpi_engine or default_engine
    kpi_filters = KPIFilters.from_dict(filters)
    keys = select_kpi_keys(question, domain)

    # Specialized dataset-grain handling belongs to the active domain pack;
    # the shared selector remains independent of any one business vocabulary.
    try:
        from app.analytics.domains import analyze_specialized_question
        specialized = analyze_specialized_question(question, df, kpi_filters, domain)
        if specialized is not None:
            out: Dict[str, KPIResult] = {}
            rows_set: set = set()
            if specialized.key == "ecommerce_net_sales" and "gmv" in keys and active_engine.has("gmv", domain):
                gmv_res = active_engine.compute("gmv", df, kpi_filters, domain)
                out["gmv"] = gmv_res
                if gmv_res.is_available:
                    rows_set |= set(gmv_res.provenance.source_rows)
            out[specialized.key] = specialized
            if specialized.is_available:
                rows_set |= set(specialized.provenance.source_rows)
            return out, sorted(rows_set)
    except ImportError:
        pass

    if domain == "ecommerce":
        from app.analytics.commerce_queries import parse_commerce_intent, execute_commerce_intent
        intent = parse_commerce_intent(question)
        if intent is not None:
            result = execute_commerce_intent(intent, df, kpi_filters)
            return {result.key: result}, result.provenance.source_rows

    # A per-product forecast needs to know WHICH product. Resolve it from the
    # question against the ids present in the data, rather than guessing.
    if "product_demand_forecast" in keys and not kpi_filters.product_id:
        named = infer_product_id(question, df)
        if named:
            kpi_filters = replace(kpi_filters, product_id=named)

    # Trend KPIs must honour an explicitly named product rather than silently
    # reporting a whole-ledger change. Match complete canonical names only.
    if set(keys) & {"revenue_trend", "units_trend"} and not kpi_filters.product_id and "product_id" in df:
        named_products = [str(value) for value in df["product_id"].dropna().unique()
                          if re.search(r"(?<!\w)" + re.escape(str(value).casefold()) + r"(?!\w)", question.casefold())]
        if len(named_products) == 1:
            kpi_filters = replace(kpi_filters, product_id=named_products[0])
        elif len(named_products) > 1:
            from app.analytics.models import unavailable, Provenance
            result = unavailable("product_trend", "Product trend", "percent", "",
                                 "Please request one product trend at a time, or use an explicit per-product time-series comparison.", Provenance())
            return {result.key: result}, []

    results: Dict[str, KPIResult] = {}
    rows: set = set()
    for key in keys:
        if not active_engine.has(key, domain):
            continue
        result = active_engine.compute(key, df, kpi_filters, domain)
        results[key] = result
        if result.is_available:
            rows |= set(result.provenance.source_rows)

    return results, sorted(rows)


def results_to_payload(results: Dict[str, KPIResult]) -> Dict[str, Any]:
    """
    Flatten KPI results into the JSON-serializable `computed_values` dict that
    6.5 puts in the prompt and returns in ChatResponse.

    Both available and unavailable results are included: the chatbot must be able
    to say "that can't be computed from your data, because ..." rather than
    inventing a number.
    """
    payload: Dict[str, Any] = {}
    for key, result in results.items():
        entry: Dict[str, Any] = {
            "name": result.name,
            "value": result.value,
            "unit": result.unit,
            "formula": result.formula,
            "status": result.status,
        }
        if result.reason:
            entry["reason"] = result.reason
        if result.period:
            entry["period"] = result.period.to_dict()
        if result.breakdown:
            entry["breakdown"] = result.breakdown
        if result.series:
            entry["series"] = result.series
        if result.method:
            entry["method"] = result.method
        if result.forecast:
            # The band travels with the number so the narration can express the
            # uncertainty instead of stating an estimate as a fact.
            entry["forecast"] = result.forecast
            entry["is_estimate"] = True
            first = result.forecast[0]
            entry["estimate_range"] = {"lower": first["lower"], "upper": first["upper"]}
        entry["provenance"] = {
            "filter": result.provenance.filter_description,
            "rows_used": result.provenance.row_count,
            "source_rows": result.provenance.source_rows,
            "sources": result.provenance.sources,
        }
        if result.provenance.source_row_refs:
            entry["provenance"]["source_row_refs"] = [list(ref) for ref in result.provenance.source_row_refs]
        if result.provenance.assumptions:
            entry["provenance"]["assumptions"] = result.provenance.assumptions
        payload[key] = entry
    return payload


class AnalyticsRouter:
    """
    The real analytics seam for the 6.5 chat pipeline.

    Drop-in replacement for the temporary 6.5 fallback: identical constructor and
    `compute` signature, but every figure now comes from `KPIEngine` with full
    provenance instead of a handful of ad-hoc aggregates.
    """

    def __init__(self, kpi_engine: Optional[KPIEngine] = None) -> None:
        self.engine = kpi_engine or default_engine

    def compute(
        self,
        question: str,
        filters: Any = None,
        kb_records: Any = None,
        domain: str = "",
    ) -> Tuple[Optional[Dict[str, Any]], list]:
        if isinstance(filters, (pd.DataFrame, list)) and (isinstance(kb_records, dict) or kb_records is None):
            filters, kb_records = kb_records or {}, filters
        """
        Compute the numeric answer for a chat question.

        Args:
            question:   The user's question (already normalized by RAGChat).
            filters:    Filters extracted by `app.rag.router.extract_filters`
                        (e.g. {"month": 1}). Unknown keys are ignored.
            kb_records: Retrieved knowledge-base record metadata or DataFrame (canonical fields
                        plus source_file/source_row).
            domain:     Active domain, so domain KPIs and domain question vocabulary
                        apply. Optional and defaulted, so pre-existing 3-argument
                        callers keep working unchanged.

        Returns:
            (computed_values, source_rows) — `computed_values` is None when there
            is nothing to compute over, matching the 6.5 contract so the chatbot
            replies "no records found" instead of guessing.
        """
        guard = analytics_request_guard(question)
        if guard is not None:
            return {"query": {"name": "Requested analysis", "value": None,
                              "status": guard["values"]["status"],
                              "reason": guard["answer"]}}, []

        if kb_records is None:
            return None, []
        if isinstance(kb_records, pd.DataFrame):
            if kb_records.empty:
                return None, []
            df = kb_records
        else:
            if not kb_records:
                return None, []
            df = _records_to_frame(kb_records)
        if df.empty:
            return None, []

        results, source_rows = compute_for_question(
            question, df, filters, domain=domain, kpi_engine=self.engine
        )
        if not results:
            return {"query": {"name": "Requested analysis", "value": None,
                              "status": "unavailable",
                              "reason": "I could not match this question to a supported calculation. Please specify the measure, grouping, and date range."}}, []

        return results_to_payload(results), source_rows
