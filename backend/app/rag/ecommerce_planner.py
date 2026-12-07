"""Optimized local-only E-Commerce Typo Normalizer & Typed-Intent Planner.

Zero pharmacy dependencies and zero cloud/online calls.
Layer 0: <0.2ms typo & broad-vocabulary normalization (preserves exact IDs/SKUs/quotes).
Layer 2: Single-pass local Ollama JSON planner emitting allowlisted typed intents
         (CommerceIntent, ecommerce KPI key, or read-only in-memory SQL over the
         already-scoped canonical ecommerce DataFrame) with LRU caching.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import time
from collections import OrderedDict
from difflib import SequenceMatcher
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from app.analytics.commerce_queries import CommerceIntent, DIMENSIONS, METRICS, SELECTOR_FIELDS

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Layer 0: Broad Commerce Vocabulary & Typo Tolerance (<0.2ms, zero LLM)
# ---------------------------------------------------------------------------

_COMMERCE_VOCAB: Tuple[str, ...] = (
    # Metrics & financials
    "revenue", "sales", "sale", "gross", "net", "gmv", "turnover", "spend", "spending",
    "profit", "profits", "profitable", "margin", "cogs", "cost", "costs", "price", "prices",
    "discount", "discounts", "discounted", "coupon", "coupons", "promo",
    "refund", "refunds", "refunded", "return", "returns", "returned",
    "shipping", "delivery", "freight", "tax", "taxes", "collected",
    "average", "mean", "total", "sum", "count", "number", "percentage", "percent", "rate", "share",
    "conversion", "velocity", "retention",
    # Entities & dimensions
    "order", "orders", "transaction", "transactions", "basket", "cart",
    "product", "products", "item", "items", "variant", "variants", "sku", "skus",
    "category", "categories", "department", "departments", "collection",
    "vendor", "vendors", "brand", "brands", "supplier", "suppliers",
    "customer", "customers", "buyer", "buyers", "repeat", "unique", "distinct",
    "channel", "channels", "traffic", "source", "sources", "marketing", "organic", "email", "direct", "social",
    "country", "countries", "city", "cities", "region", "location", "locations", "warehouse",
    "payment", "payments", "gateway", "gateways", "method", "methods",
    "fulfillment", "fulfilled", "unfulfilled", "shipped", "pending", "cancelled", "canceled", "status",
    "inventory", "stock", "stockout", "stockouts", "available", "quantity", "quantities", "units", "sold",
    "review", "reviews", "rating", "ratings", "rated", "stars", "feedback", "complaint", "complaints", "complaining",
    # Ranking, comparison & time
    "popular", "frequent", "common", "leading", "highest", "lowest", "largest", "smallest",
    "greatest", "most", "least", "fewest", "best", "worst", "top", "bottom", "rank", "ranked", "busiest",
    "compare", "comparison", "versus", "difference", "trend", "breakdown", "change", "increase", "decrease",
    "daily", "weekly", "monthly", "yearly", "annual", "annually", "quarter", "month", "week", "year", "yesterday",
    "january", "february", "march", "april", "june", "july", "august", "september", "october", "november", "december",
    "summarize", "summary", "investigate", "recommend", "actions", "attention", "cohort",
)
_COMMERCE_VOCAB_SET = frozenset(_COMMERCE_VOCAB)

# High-frequency multi-edit misspellings & broad vocabulary synonyms
_EXACT_TYPO_AND_SYNONYM_MAP: Dict[str, str] = {
    # Common spelling mistakes
    "catagory": "category", "catagories": "categories", "categry": "category", "catgory": "category",
    "catogory": "category", "cetegory": "category", "catergory": "category", "catgeory": "category",
    "poplar": "popular", "populer": "popular", "popualr": "popular", "popolar": "popular", "populr": "popular",
    "revnue": "revenue", "revenu": "revenue", "revneue": "revenue", "revenew": "revenue",
    "refnd": "refund", "refnds": "refunds", "refud": "refund", "refudn": "refund", "rfund": "refund",
    "inventry": "inventory", "invntory": "inventory", "invetory": "inventory", "invenotry": "inventory",
    "stck": "stock", "stok": "stock", "stoks": "stock",
    "prodct": "product", "prodcts": "products", "prodcut": "product", "prodcuts": "products", "prduct": "product",
    "custmer": "customer", "custmers": "customers", "cusomer": "customer", "cusomers": "customers",
    "paymnt": "payment", "paymnet": "payment", "payemnt": "payment",
    "shiping": "shipping", "shippng": "shipping", "delivry": "delivery", "delvery": "delivery",
    "discnt": "discount", "disocunt": "discount", "disount": "discount", "discout": "discount",
    "avrage": "average", "avergae": "average", "avarage": "average", "avrg": "average",
    "proft": "profit", "proift": "profit", "marign": "margin", "mragin": "margin",
    "compaire": "compare", "comapre": "compare", "comparision": "comparison",
    "febuary": "february", "febraury": "february", "januray": "january", "septmber": "september",
    "octber": "october", "novmber": "november", "decmber": "december",
    "fulfilment": "fulfillment", "fulfiled": "fulfilled", "cancled": "cancelled",
    "quantiy": "quantity", "qunatity": "quantity", "qnty": "quantity",
    "complants": "complaints", "complaning": "complaining", "reveiw": "review", "reveiws": "reviews",
    "ratng": "rating", "ratngs": "ratings", "feeback": "feedback", "feedbck": "feedback",
    "varient": "variant", "varients": "variants", "chanel": "channel", "chanels": "channels",
    "contry": "country", "countires": "countries", "vendr": "vendor", "vendrs": "vendors",
    "higest": "highest", "heighest": "highest", "lowst": "lowest", "sumarize": "summarize", "summrize": "summarize",
    # Broad vocabulary synonyms -> canonical commerce terms
    "bestseller": "best-selling", "bestsellers": "best-selling", "bestselling": "best-selling",
    "earnings": "revenue", "income": "revenue", "proceeds": "revenue",
    "merchandise": "products", "goods": "products", "catalogue": "catalog",
    "shoppers": "customers", "shopper": "customer", "clients": "customers", "purchasers": "customers",
    "chargeback": "refund", "chargebacks": "refunds", "reimbursements": "refunds", "reimbursement": "refund",
    "coupon": "discount", "coupons": "discounts", "voucher": "discount", "vouchers": "discounts",
    "markdown": "discount", "markdowns": "discounts",
    "dispatch": "fulfillment", "dispatched": "fulfilled", "undispatched": "unfulfilled",
    "warehouse": "location", "warehouses": "locations", "depot": "location", "depots": "locations",
    "maker": "vendor", "makers": "vendors", "label": "brand", "labels": "brands",
    "merchant": "vendor", "merchants": "vendors",
    "segment": "category", "segments": "categories", "division": "category", "divisions": "categories",
    "genre": "category", "genres": "categories",
    "favorite": "popular", "favourite": "popular", "fave": "popular", "hottest": "popular", "trending": "popular",
    "demanded": "popular", "preferred": "popular", "chosen": "popular",
}

_STOP_WORDS = frozenset({
    "what", "which", "where", "when", "that", "this", "these", "those", "with", "from", "into",
    "have", "were", "been", "being", "does", "done", "make", "made", "give", "show", "tell",
    "name", "list", "find", "know", "want", "need", "about", "over", "under", "more", "than",
    "very", "just", "only", "also", "then", "them", "they", "their", "your", "ours", "here",
    "there", "some", "many", "much", "each", "last", "next", "same", "both", "such", "only",
    "blue", "black", "white", "green", "pink", "grey", "gray", "gold", "silver", "small", "large",
    "medium", "coat", "shirt", "shoes", "dress", "jacket", "pants", "hoodie", "jeans", "watch",
    # Roman Urdu function words (never rewrite these into English words!)
    "mein", "main", "kitna", "kitni", "kitne", "kaun", "kaunsi", "kaunsa", "kaisa", "kaise",
    "karo", "karein", "batao", "batayein", "dikhao", "dikhayein", "sirf", "pichle", "pichlay",
    "mahine", "mahina", "hisaab", "zyada", "ziada", "humara", "hamara", "hamari", "aapka",
    "wapas", "shukriya", "salam", "assalam", "walaikum", "theek", "alhamdulillah",
})


def _damerau_levenshtein_le2(a: str, b: str) -> int:
    """Fast bounded Damerau-Levenshtein distance (returns 3 if > 2)."""
    la, lb = len(a), len(b)
    if abs(la - lb) > 2:
        return 3
    prev2 = list(range(lb + 1))
    prev1 = list(range(lb + 1))
    for i in range(1, la + 1):
        curr = [i] + [0] * lb
        ai = a[i - 1]
        row_min = i
        for j in range(1, lb + 1):
            cost = 0 if ai == b[j - 1] else 1
            val = min(prev1[j] + 1, curr[j - 1] + 1, prev1[j - 1] + cost)
            if i > 1 and j > 1 and ai == b[j - 2] and a[i - 2] == b[j - 1]:
                val = min(val, prev2[j - 2] + 1)
            curr[j] = val
            if val < row_min:
                row_min = val
        if row_min > 2:
            return 3
        prev2, prev1 = prev1, curr
    return prev1[lb]


def correct_ecommerce_typos(text: str) -> str:
    """Fix clear spelling mistakes and broad vocabulary aliases in commerce queries (<0.2ms).

    Preserves quoted strings, identifiers containing digits/#/-, proper-cased values
    that look like SKUs/codes, and Roman Urdu function words.
    """
    if not text:
        return text

    parts = re.split(r'("[^"]*")', text)
    out: List[str] = []

    def _fix_word(match: re.Match) -> str:
        word = match.group(0)
        low = word.casefold()
        if low in _COMMERCE_VOCAB_SET or low in _STOP_WORDS or len(low) < 4:
            return word
        if low in _EXACT_TYPO_AND_SYNONYM_MAP:
            repl = _EXACT_TYPO_AND_SYNONYM_MAP[low]
            return repl.capitalize() if word[0].isupper() else repl
        # Never mutate ALL-CAPS codes (e.g. USD, PKR, COD, SKU)
        if word.isupper():
            return word
        # Bounded edit-distance correction against commerce vocabulary
        max_dist = 2 if len(low) >= 7 else 1
        best_word: Optional[str] = None
        best_dist = 3
        best_ratio = 0.0
        second_ratio = 0.0
        for cand in _COMMERCE_VOCAB:
            if abs(len(low) - len(cand)) > max_dist:
                continue
            # Require matching first letter for short words (4-6 chars) to prevent false merges
            if len(low) < 7 and low[0] != cand[0]:
                continue
            d = _damerau_levenshtein_le2(low, cand)
            if d <= max_dist:
                ratio = SequenceMatcher(None, low, cand).ratio()
                if d < best_dist or (d == best_dist and ratio > best_ratio):
                    second_ratio = best_ratio
                    best_dist = d
                    best_ratio = ratio
                    best_word = cand
                elif ratio > second_ratio:
                    second_ratio = ratio
        if best_word and best_ratio >= 0.78 and (best_ratio - second_ratio >= 0.08 or best_dist == 1):
            return best_word.capitalize() if word[0].isupper() else best_word
        return word

    for idx, part in enumerate(parts):
        if idx % 2 == 1:
            out.append(part)
        else:
            # Match pure alphabetic words NOT adjacent to digits, #, /, or _
            out.append(re.sub(r"(?<![A-Za-z0-9_/#-])[A-Za-z]{4,}(?![A-Za-z0-9_/#-])", _fix_word, part))
    return "".join(out)


# ---------------------------------------------------------------------------
# Layer 2: Local LLM Typed-Intent Planner (Validated Allowlist + In-Memory SQL)
# ---------------------------------------------------------------------------

_ALLOWED_METRICS = frozenset(k for k, _ in METRICS)
_ALLOWED_DIMENSIONS = frozenset(k for k, _ in DIMENSIONS)
_ALLOWED_SELECTORS = frozenset(SELECTOR_FIELDS.values())
_ALLOWED_KPI_KEYS = frozenset({
    "gmv", "ecommerce_net_sales", "total_orders", "average_order_value_ecom",
    "total_discounts_applied", "total_tax_ecom", "total_shipping_ecom",
    "total_collected_cash_ecom", "total_refunds_ecom", "merchandise_refunds_ecom",
    "unallocated_refunds_ecom", "refunded_order_pct_ecom", "refund_rate_pct_ecom",
    "ecom_cogs", "ecom_gross_profit", "ecom_gross_margin_pct",
    "unique_customers_count", "repeat_customer_rate_pct", "avg_items_per_order",
    "order_status_breakdown_ecom", "payment_gateway_breakdown_ecom",
    "fulfillment_metrics_ecom", "units_sold_by_sku", "top_products_ecom",
    "category_revenue_mix_ecom", "slow_moving_skus_count", "inventory_velocity_ecom",
    "sell_through_rate_ecom", "review_count_ecom", "avg_customer_rating",
    "rating_distribution_ecom", "positive_review_share_pct",
})

_PII_COLUMNS = frozenset({
    "customer_email", "email", "billing_email", "buyer_email",
    "phone", "customer_phone", "billing_phone", "shipping_phone",
    "customer_name", "billing_name", "shipping_name", "buyer_name", "recipient_name",
    "customer_id", "shipping_address", "billing_address", "address",
})
_PLAN_CACHE: "OrderedDict[Tuple[str, str], Dict[str, Any]]" = OrderedDict()
_PLAN_CACHE_MAX = 256


def _schema_summary_for_planner(records: pd.DataFrame) -> str:
    """Compact schema description (no row data or PII) for the local intent planner."""
    cols = [c for c in records.columns if not str(c).startswith("_") and c not in _PII_COLUMNS]
    lines = [f"Columns ({len(records)} rows): {', '.join(cols[:35])}"]
    for cat_col in ("category", "traffic_source", "payment_gateway", "payment_method", "customer_country", "fulfillment_status", "payment_status", "currency", "record_grain"):
        if cat_col in records.columns:
            vals = [str(v).strip() for v in records[cat_col].dropna().unique()[:6] if str(v).strip()]
            if vals:
                lines.append(f"  {cat_col} examples: {', '.join(vals)}")
    return "\n".join(lines)


def _select_local_planner_model() -> Optional[str]:
    """Return a compatible local non-planner Ollama model, or None if offline/online-mode."""
    from app.rag.chat import llm

    # Never send commerce schema/questions to cloud online mode
    if hasattr(llm, "is_online_mode") and llm.is_online_mode():
        return None
    active = str(getattr(llm, "model", "") or "").strip()
    if active and not active.casefold().startswith("pharmacy-planner-"):
        return active
    try:
        resolved = llm.resolve_chat_model("english", domain="ecommerce")
        if resolved and not str(resolved).casefold().startswith("pharmacy-planner-"):
            return str(resolved)
    except Exception:
        return None
    return None


def _build_planner_prompt(question: str, records: pd.DataFrame) -> List[Dict[str, str]]:
    schema_desc = _schema_summary_for_planner(records)
    system = (
        "You are an e-commerce analytics intent planner. Output ONLY one valid JSON object.\n"
        "Choose the best action for the merchant's question given the table schema:\n"
        "1. action='commerce_query': structured aggregation/ranking/breakdown.\n"
        "   Allowed metric: revenue, orders, units, aov, reported_profit, profit_margin, shipping_cost, returned_orders, return_rate, selling_price, rating, customers, repeat_customers.\n"
        "   Allowed dimension (or null): category, product_id, vendor, traffic_source, customer_country, payment_method, shipping_city, discount_pct, customer_id, order, month, year, week, day.\n"
        "   rank: 'desc' (highest/most/top/popular) or 'asc' (lowest/least/bottom) or null. limit: integer 1..20 (use 1 when asking for 'the most/top/name of one').\n"
        "   selectors: optional list of [field, value] where field in (traffic_source, customer_country, category, payment_method).\n"
        "2. action='kpi': single standard e-commerce KPI. Allowed kpi_key: gmv, ecommerce_net_sales, total_orders, average_order_value_ecom, total_discounts_applied, total_tax_ecom, total_shipping_ecom, total_refunds_ecom, refund_rate_pct_ecom, ecom_gross_profit, ecom_gross_margin_pct, unique_customers_count, repeat_customer_rate_pct, avg_items_per_order, order_status_breakdown_ecom, payment_gateway_breakdown_ecom, fulfillment_metrics_ecom, units_sold_by_sku, top_products_ecom, category_revenue_mix_ecom, review_count_ecom, avg_customer_rating.\n"
        "3. action='sql': read-only SQLite SELECT over table commerce_records when the question needs custom filtering/grouping not covered by (1) or (2). Always include LIMIT 20.\n"
        "4. action='retrieval': qualitative review/feedback/complaint text question.\n"
        "5. action='unsupported': required columns are missing from the schema (set 'reason').\n"
        "Respond with JSON only."
    )
    user = f"Schema:\n{schema_desc}\n\nQuestion: {question}"
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def plan_ecommerce_intent_local(
    question: str,
    records: pd.DataFrame,
    scope_sig: str,
) -> Optional[Dict[str, Any]]:
    """Call local non-planner Ollama model to produce a validated typed intent JSON."""
    if records is None or records.empty:
        return None
    cache_key = (scope_sig, question.strip().casefold())
    if cache_key in _PLAN_CACHE:
        _PLAN_CACHE.move_to_end(cache_key)
        return _PLAN_CACHE[cache_key]

    model_name = _select_local_planner_model()
    if not model_name:
        return None

    try:
        from app.rag.chat import llm
        if hasattr(llm, "is_online_mode") and llm.is_online_mode():
            return None
        messages = _build_planner_prompt(question, records)
        raw = llm.chat(
            messages=messages,
            model=model_name,
            options={"temperature": 0, "num_predict": 180},
        )
        if not raw or not isinstance(raw, str):
            return None
        # Extract JSON object from model output
        text = raw.strip()
        if "```" in text:
            m_code = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
            if m_code:
                text = m_code.group(1)
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end == -1 or end <= start:
            return None
        plan = json.loads(text[start : end + 1])
        if not isinstance(plan, dict):
            return None
        validated = validate_planned_intent(plan)
        if validated is not None:
            _PLAN_CACHE[cache_key] = validated
            if len(_PLAN_CACHE) > _PLAN_CACHE_MAX:
                _PLAN_CACHE.popitem(last=False)
        return validated
    except Exception as exc:
        logger.debug("Local ecommerce planner skipped (%s)", exc)
        return None


def validate_planned_intent(plan: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Strictly validate an LLM-emitted plan against allowlists before any execution."""
    action = str(plan.get("action") or "").strip().lower()
    if action == "commerce_query":
        metric = str(plan.get("metric") or "").strip().lower()
        if metric not in _ALLOWED_METRICS:
            return None
        dim_raw = plan.get("dimension")
        dimension = str(dim_raw).strip().lower() if dim_raw not in (None, "", "null") else None
        if dimension is not None and dimension not in _ALLOWED_DIMENSIONS:
            return None
        rank_raw = plan.get("rank")
        rank = str(rank_raw).strip().lower() if rank_raw in ("asc", "desc") else None
        try:
            limit = max(1, min(50, int(plan.get("limit") or (1 if rank else 20))))
        except (TypeError, ValueError):
            limit = 1 if rank else 20
        selectors: List[Tuple[str, str]] = []
        for item in plan.get("selectors") or []:
            if isinstance(item, (list, tuple)) and len(item) == 2:
                k, v = str(item[0]).strip().lower(), str(item[1]).strip()
                if k in _ALLOWED_SELECTORS and v:
                    selectors.append((k, v))
        return {
            "action": "commerce_query",
            "intent": CommerceIntent(
                metric=metric,
                dimension=dimension,
                rank=rank,
                limit=limit,
                average=bool(plan.get("average", False)),
                share=bool(plan.get("share", False)),
                selectors=tuple(selectors),
            ),
        }

    if action == "kpi":
        kpi_key = str(plan.get("kpi_key") or "").strip().lower()
        if kpi_key not in _ALLOWED_KPI_KEYS:
            return None
        date_basis = plan.get("date_basis")
        if date_basis not in ("order_cohort", "refund_date"):
            date_basis = None
        return {"action": "kpi", "kpi_key": kpi_key, "date_basis": date_basis}

    if action == "sql":
        sql = str(plan.get("sql") or "").strip().rstrip(";")
        if not _is_safe_readonly_sql(sql):
            return None
        if not re.search(r"\bLIMIT\s+\d+\b", sql, re.I):
            sql = f"{sql} LIMIT 25"
        return {"action": "sql", "sql": sql}

    if action in ("retrieval", "clarify", "unsupported"):
        return {
            "action": action,
            "reason": str(plan.get("reason") or plan.get("clarify_question") or "").strip(),
        }

    return None


def _is_safe_readonly_sql(sql: str) -> bool:
    """Allow only single read-only SELECT statements over commerce_records."""
    if not sql or ";" in sql:
        return False
    low = sql.strip().casefold()
    if not (low.startswith("select ") or low.startswith("with ")):
        return False
    forbidden = (
        "insert ", "update ", "delete ", "drop ", "alter ", "create ",
        "attach ", "detach ", "pragma ", "replace ", "vacuum", "reindex",
        "sqlite_master", "load_extension",
    )
    if any(tok in low for tok in forbidden):
        return False
    if "commerce_records" not in low:
        return False
    return True


def execute_scoped_commerce_sql(
    records: pd.DataFrame,
    sql: str,
    timeout_sec: float = 4.0,
) -> Optional[Tuple[List[str], List[Tuple[Any, ...]]]]:
    """Execute a validated read-only SELECT over an ephemeral in-memory SQLite table."""
    if not _is_safe_readonly_sql(sql) or records is None or records.empty:
        return None

    safe_cols = [c for c in records.columns if not str(c).startswith("_") and c not in _PII_COLUMNS]
    frame = records[safe_cols].copy()
    # Convert Timestamp/complex columns to ISO strings for clean SQLite binding
    for col in frame.columns:
        if pd.api.types.is_datetime64_any_dtype(frame[col]):
            frame[col] = frame[col].astype("string")
        elif frame[col].dtype == object:
            frame[col] = frame[col].map(lambda v: v.isoformat() if isinstance(v, pd.Timestamp) else v)

    conn = sqlite3.connect(":memory:")
    try:
        frame.to_sql("commerce_records", conn, index=False, if_exists="replace")
        deadline = time.monotonic() + timeout_sec
        conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10000)
        cur = conn.execute(sql)
        cols = [d[0] for d in (cur.description or [])]
        rows = cur.fetchmany(50)
        return cols, rows
    except Exception as exc:
        logger.debug("Scoped ecommerce SQL execution failed: %s", exc)
        return None
    finally:
        conn.close()
