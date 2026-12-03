"""
Module 6.6 (KPI Engine) — kpi.py

The CORE, domain-agnostic financial KPIs. Every figure here is computed
deterministically in pandas and carries provenance back to the contributing
canonical rows (`source_row`).

Rules this file obeys without exception:
  * The LLM is NEVER involved: this package does not import the LLM client module.
  * Deterministic: same input -> identical output. Breakdowns are sorted explicitly.
  * Offline, CPU-only, pure pandas.
  * Domain-agnostic: NO domain-specific vocabulary. Domain KPIs register additively
    via `KPIEngine.register` (see engine.py) and never require editing this file.
  * A KPI that cannot be computed returns an `unavailable` result WITH A REASON.
    It never returns a silently-wrong 0 and it never raises.
"""

from dataclasses import dataclass
from typing import List, Optional, Tuple

import pandas as pd

from app.core.config import settings
from app.analytics.filters import KPIFilters
from app.analytics.models import (
    UNIT_COUNT,
    UNIT_CURRENCY,
    UNIT_PERCENT,
    KPIResult,
    Period,
    Provenance,
    unavailable,
)

# ---------------------------------------------------------------------------
# Transaction-kind vocabulary (generic business terms, not domain nouns)
# ---------------------------------------------------------------------------

_SALE_TOKENS = frozenset({"sale", "sales", "sold", "sell", "invoice", "pos", "revenue", "income"})
_EXPENSE_TOKENS = frozenset(
    {"expense", "expenses", "purchase", "purchases", "buy", "bought", "bill", "payable", "cogs", "overhead"}
)
_REFUND_TOKENS = frozenset({"refund", "refunds", "return", "returns", "returned", "creditnote", "reversal"})

_MONEY_ROUND = 2
_PCT_ROUND = 2


@dataclass(frozen=True)
class TxnClassification:
    """Boolean masks splitting rows into sales / expenses / refunds."""

    has_column: bool
    sale: pd.Series
    expense: pd.Series
    refund: pd.Series
    notes: List[str]


def classify_transactions(df: pd.DataFrame) -> TxnClassification:
    """
    Split rows by `txn_type`.

    When the canonical `txn_type` column is absent (common for a plain sales/POS
    export), every row is treated as a sale and that assumption is recorded. In
    that case expense and refund masks are all-False but `has_column` is False, so
    callers can return "unavailable + reason" rather than a misleading zero.
    """
    has_txn_type = "txn_type" in df.columns
    notes: List[str] = []
    if has_txn_type:
        tokens = (
            df["txn_type"]
            .fillna("")
            .astype(str)
            .str.casefold()
            .str.replace(r"[^a-z]+", " ", regex=True)
            .str.strip()
        )

        def _match(vocab: frozenset) -> pd.Series:
            return tokens.apply(lambda t: bool(vocab & set(t.split())) if t else False)

        sale = _match(_SALE_TOKENS)
        expense = _match(_EXPENSE_TOKENS)
        refund = _match(_REFUND_TOKENS)
    else:
        sale = pd.Series(True, index=df.index)
        expense = pd.Series(False, index=df.index)
        refund = pd.Series(False, index=df.index)
        notes.append("canonical 'txn_type' column is absent; all rows initially treated as sales")

    # POS exports often keep TransactionType="Sale" and put the return in a
    # separate Status column. Treat a full return as a refund even when the
    # transaction type itself still says "Sale". Partial returns cannot be
    # valued reliably without a returned quantity/amount, so exclude them from
    # both sales and refund totals and disclose that limitation.
    partial_return = pd.Series(False, index=df.index)
    purchase_return = pd.Series(False, index=df.index)
    cancelled = pd.Series(False, index=df.index)
    if "status" in df.columns:
        status = (
            df["status"].fillna("").astype(str).str.casefold()
            .str.replace(r"[^a-z]+", " ", regex=True).str.strip()
        )
        status_words = status.str.split()
        status_return = status_words.apply(lambda words: bool({"return", "returned", "refund", "refunded"} & set(words)))
        partial_return = status_return & status_words.apply(lambda words: "partial" in words or "partially" in words)
        purchase_return = status_return & expense & ~partial_return
        # A returned purchase is not customer sales revenue/refund. Exclude it
        # from expense totals until a separate return amount is available.
        expense &= ~purchase_return
        full_return = status_return & ~partial_return & (sale | (not has_txn_type))
        refund |= full_return
        cancelled = status_words.apply(lambda words: bool({"cancelled", "canceled", "void", "voided"} & set(words)))
        sale &= ~partial_return & ~cancelled
        expense &= ~partial_return & ~cancelled

    if "is_cancelled" in df.columns:
        flag = df["is_cancelled"].fillna("").astype(str).str.casefold().str.strip().isin(
            {"1", "true", "yes", "y", "cancelled", "canceled", "void", "voided"}
        )
        cancelled |= flag
        sale &= ~flag
        expense &= ~flag

    # A refund is a refund even when the label also says "sale return".
    sale = sale & ~refund
    expense = expense & ~refund

    if partial_return.any():
        notes.append(
            f"{int(partial_return.sum())} partially returned row(s) were excluded because "
            "the returned portion is not separately recorded"
        )
    if purchase_return.any():
        notes.append(
            f"{int(purchase_return.sum())} returned purchase row(s) were excluded from expenses; "
            "the returned purchase value is not represented as a separate amount"
        )
    if cancelled.any():
        notes.append(f"{int(cancelled.sum())} cancelled/void row(s) were excluded")
    unclassified = ~(sale | expense | refund | partial_return | cancelled)
    if has_txn_type and unclassified.any():
        labels = sorted(str(x) for x in df.loc[unclassified, "txn_type"].dropna().unique())[:5]
        notes.append(
            f"{int(unclassified.sum())} row(s) have a txn_type that matched no known "
            f"sale/expense/refund term and were excluded (e.g. {labels})"
        )

    return TxnClassification(has_column=has_txn_type, sale=sale, expense=expense, refund=refund, notes=notes)


# ---------------------------------------------------------------------------
# Provenance helpers
# ---------------------------------------------------------------------------


def _row_refs(df: pd.DataFrame, mask: pd.Series) -> List[int]:
    """`source_row` values of the masked rows, sorted. Falls back to 1-based position."""
    if df.empty:
        return []
    positions = {label: i for i, label in enumerate(df.index)}
    if "source_row" in df.columns:
        refs: List[int] = []
        for label, value in zip(df.index[mask], df.loc[mask, "source_row"]):
            try:
                refs.append(int(value) if pd.notna(value) else positions[label] + 1)
            except (TypeError, ValueError):
                refs.append(positions[label] + 1)
        return sorted(refs)
    return sorted(positions[label] + 1 for label in df.index[mask])


def _source_labels(df: pd.DataFrame, mask: pd.Series) -> List[str]:
    """Distinct origin labels for the contributing rows, sorted for determinism."""
    for col in ("source_file", "source_connector"):
        if col in df.columns:
            return sorted(set(df.loc[mask, col].dropna().astype(str).tolist()))
    return []


def _qualified_row_refs(df: pd.DataFrame, mask: pd.Series, cap: int) -> List[tuple[str, int]]:
    identifiers = [column for column in ("file_id", "source_file", "filename") if column in df]
    if cap <= 0 or not identifiers or "source_row" not in df:
        return []
    rows = df.loc[mask, ["source_row", *identifiers]]
    refs = {}
    for row_number, *names in rows.itertuples(index=False, name=None):
        source = next((str(name).strip() for name in names
                       if pd.notna(name) and str(name).strip().casefold() not in {"", "nan", "none", "null"}), None)
        try:
            number = float(row_number)
        except (TypeError, ValueError, OverflowError):
            continue
        if source and number > 0 and number.is_integer():
            refs[(source, int(number))] = None
            if len(refs) >= cap:
                break
    return list(refs)


def _period(df: pd.DataFrame, mask: pd.Series) -> Optional[Period]:
    """Date span actually covered by the contributing rows."""
    if "date" not in df.columns:
        return None
    dates = pd.to_datetime(df.loc[mask, "date"], errors="coerce").dropna()
    if dates.empty:
        return None
    return Period(start=dates.min().strftime("%Y-%m-%d"), end=dates.max().strftime("%Y-%m-%d"))


def build_provenance(
    df: pd.DataFrame,
    mask: pd.Series,
    filters: KPIFilters,
    columns_used: List[str],
    assumptions: List[str],
) -> Provenance:
    """Assemble the audit trail for one KPI from the rows that actually contributed."""
    refs = _row_refs(df, mask)
    cap = int(settings.analytics_max_provenance_rows)
    return Provenance(
        filters=filters.as_dict(),
        filter_description=filters.describe(),
        row_count=len(refs),
        source_rows=refs[:cap],
        source_row_refs=_qualified_row_refs(df, mask, cap),
        source_rows_truncated=len(refs) > cap,
        sources=_source_labels(df, mask),
        columns_used=list(dict.fromkeys(columns_used)),
        assumptions=list(dict.fromkeys(assumptions)),
    )


def _merge_provenance(
    filters: KPIFilters, components: List[KPIResult], row_source: Optional[KPIResult] = None
) -> Provenance:
    """
    Combine the provenance of several component KPIs into one audit trail.

    `row_source`, when given, supplies the contributing rows instead of the union
    (used by average_transaction_value, whose rows are the revenue rows).
    """
    cap = int(settings.analytics_max_provenance_rows)
    if row_source is not None:
        rows = list(row_source.provenance.source_rows)
        qualified = row_source.provenance.source_row_refs
        row_count = row_source.provenance.row_count
        truncated = row_source.provenance.source_rows_truncated
    else:
        merged = set()
        for c in components:
            merged |= set(c.provenance.source_rows)
        rows = sorted(merged)
        qualified = list(dict.fromkeys(ref for c in components for ref in c.provenance.source_row_refs))
        row_count = len(rows)
        truncated = len(rows) > cap

    assumptions: List[str] = []
    for c in components:
        for note in c.provenance.assumptions:
            if note not in assumptions:
                assumptions.append(note)

    sources, columns = set(), set()
    for c in components:
        sources |= set(c.provenance.sources)
        columns |= set(c.provenance.columns_used)

    return Provenance(
        filters=filters.as_dict(),
        filter_description=filters.describe(),
        row_count=row_count,
        source_rows=rows[:cap],
        source_row_refs=qualified[:cap],
        source_rows_truncated=truncated,
        sources=sorted(sources),
        columns_used=sorted(columns),
        assumptions=assumptions,
    )


# ---------------------------------------------------------------------------
# Column access helpers
# ---------------------------------------------------------------------------


def _amount_series(df: pd.DataFrame) -> Tuple[Optional[pd.Series], List[str], List[str]]:
    """
    The monetary value of each row.

    Prefers the canonical `amount` (line total) or `total_amount`. If absent, derives
    `unit_price x quantity` and records that derivation as an assumption.

    Returns (series_or_None, columns_used, notes).
    """
    for col in ["amount", "total_amount", "total", "sales_subtotal", "sale_amount", "net_amount", "invoice_total", "line_total"]:
        if col in df.columns and df[col].notna().any():
            return pd.to_numeric(df[col], errors="coerce"), [col], []
    if "unit_price" in df.columns and "quantity" in df.columns:
        series = pd.to_numeric(df["unit_price"], errors="coerce") * pd.to_numeric(
            df["quantity"], errors="coerce"
        )
        return (
            series,
            ["unit_price", "quantity"],
            ["canonical 'amount' column is absent; amount derived as unit_price x quantity"],
        )
    if "mrp" in df.columns and "quantity" in df.columns:
        series = pd.to_numeric(df["mrp"], errors="coerce") * pd.to_numeric(
            df["quantity"], errors="coerce"
        )
        return (
            series,
            ["mrp", "quantity"],
            ["canonical 'amount' column is absent; amount derived as mrp x quantity"],
        )
    return None, [], []


def _cogs_series(df: pd.DataFrame) -> Tuple[Optional[pd.Series], List[str], List[str]]:
    """
    Cost of goods sold per row.

    `cost` is a UNIT cost in the canonical schema, so COGS is `cost x quantity`
    when a quantity is available; otherwise `cost` is taken as the line cost.
    Whichever rule applied is recorded in the result's formula and assumptions.
    """
    if "line_cost" in df.columns and df["line_cost"].notna().any():
        return pd.to_numeric(df["line_cost"], errors="coerce"), ["line_cost"], [
            "Recorded line cost used directly; no pack-size assumption"]
    cost_col = None
    for c in ["cost", "unit_cost", "cost_price", "purchase_price", "purchase_rate", "buying_price", "cogs", "item_cost", "product_cost", "unit_purchase_price"]:
        if c in df.columns and df[c].notna().any():
            cost_col = c
            break
    if cost_col is None:
        return None, [], []
    cost = pd.to_numeric(df[cost_col], errors="coerce")
    if "quantity" in df.columns:
        qty = pd.to_numeric(df["quantity"], errors="coerce")
        return cost * qty, [cost_col, "quantity"], []
    return (
        cost,
        [cost_col],
        [f"canonical 'quantity' column is absent; '{cost_col}' treated as a per-row line cost, not a unit cost"],
    )


def _round_money(value) -> float:
    return round(float(value), _MONEY_ROUND)


def _round_pct(value) -> float:
    return round(float(value), _PCT_ROUND)


def _no_rows(df: pd.DataFrame) -> pd.Series:
    return pd.Series(False, index=df.index, dtype=bool)


# ---------------------------------------------------------------------------
# Generic building blocks
# ---------------------------------------------------------------------------


def _sum_over(
    df: pd.DataFrame,
    filters: KPIFilters,
    kind_mask: pd.Series,
    key: str,
    name: str,
    formula: str,
    extra_notes: List[str],
) -> KPIResult:
    """Sum row amounts over `kind_mask`, with full provenance. Shared by the money KPIs."""
    amounts, cols, notes = _amount_series(df)
    if amounts is None:
        return unavailable(
            key, name, UNIT_CURRENCY, formula,
            "no monetary column available: need 'amount', or both 'unit_price' and 'quantity'",
            build_provenance(df, _no_rows(df), filters, [], extra_notes),
        )

    contributing = kind_mask & amounts.notna()
    provenance = build_provenance(df, contributing, filters, cols, extra_notes + notes)

    if not contributing.any():
        return unavailable(
            key, name, UNIT_CURRENCY, formula,
            "no rows with a usable amount matched this KPI's criteria",
            provenance,
        )

    return KPIResult(
        key=key,
        name=name,
        value=_round_money(amounts[contributing].sum()),
        unit=UNIT_CURRENCY,
        formula=formula,
        provenance=provenance,
        period=_period(df, contributing),
    )


def _ratio(
    key: str,
    name: str,
    formula: str,
    numerator: KPIResult,
    denominator: KPIResult,
    filters: KPIFilters,
) -> KPIResult:
    """
    Percentage of two KPIResults, with zero-division safety.

    NaN and inf never escape: a zero denominator yields unavailable + reason.
    """
    provenance = _merge_provenance(filters, [numerator, denominator])

    for component, role in ((numerator, "numerator"), (denominator, "denominator")):
        if not component.is_available:
            return unavailable(
                key, name, UNIT_PERCENT, formula,
                f"{role} '{component.key}' is unavailable: {component.reason}",
                provenance,
            )

    if float(denominator.value) == 0.0:
        return unavailable(
            key, name, UNIT_PERCENT, formula,
            f"cannot compute a percentage: {denominator.key} is zero",
            provenance,
        )

    return KPIResult(
        key=key,
        name=name,
        value=_round_pct(100.0 * float(numerator.value) / float(denominator.value)),
        unit=UNIT_PERCENT,
        formula=formula,
        provenance=provenance,
        period=numerator.period or denominator.period,
    )


def _breakdown(
    df: pd.DataFrame,
    filters: KPIFilters,
    kind_mask: pd.Series,
    group_column: str,
    key: str,
    name: str,
    formula: str,
    extra_notes: List[str],
    top_n: Optional[int] = None,
) -> KPIResult:
    """
    Grouped sum of amounts, returned as a small breakdown table.

    Sorting is explicit (amount desc, then group label asc) so output is stable
    across runs and pandas versions. `value` is the total across ALL groups, even
    when the breakdown itself is truncated to top-N.
    """
    if group_column not in df.columns:
        return unavailable(
            key, name, UNIT_CURRENCY, formula,
            f"canonical '{group_column}' column is not present in this data",
            build_provenance(df, _no_rows(df), filters, [], extra_notes),
        )

    amounts, cols, notes = _amount_series(df)
    if amounts is None:
        return unavailable(
            key, name, UNIT_CURRENCY, formula,
            "no monetary column available: need 'amount', or both 'unit_price' and 'quantity'",
            build_provenance(df, _no_rows(df), filters, [], extra_notes),
        )

    contributing = kind_mask & amounts.notna() & df[group_column].notna()
    provenance = build_provenance(df, contributing, filters, cols + [group_column], extra_notes + notes)

    if not contributing.any():
        return unavailable(
            key, name, UNIT_CURRENCY, formula,
            f"no rows with both a usable amount and a '{group_column}' value matched this KPI's criteria",
            provenance,
        )

    grouped = (
        pd.DataFrame(
            {
                group_column: df.loc[contributing, group_column].astype(str),
                "amount": amounts[contributing],
            }
        )
        .groupby(group_column, as_index=False, sort=False)
        .agg(amount=("amount", "sum"), row_count=("amount", "size"))
        .sort_values(["amount", group_column], ascending=[False, True], kind="mergesort")
        .reset_index(drop=True)
    )

    total = _round_money(grouped["amount"].sum())
    truncated_note = []
    if top_n is not None and len(grouped) > top_n:
        truncated_note = [
            f"breakdown shows the top {top_n} of {len(grouped)} groups; "
            f"'value' is the total across all groups"
        ]
        grouped = grouped.head(top_n)

    if truncated_note:
        provenance = build_provenance(
            df, contributing, filters, cols + [group_column], extra_notes + notes + truncated_note
        )

    return KPIResult(
        key=key,
        name=name,
        value=total,
        unit=UNIT_CURRENCY,
        formula=formula,
        provenance=provenance,
        period=_period(df, contributing),
        breakdown=[
            {
                group_column: row[group_column],
                "amount": _round_money(row["amount"]),
                "row_count": int(row["row_count"]),
            }
            for _, row in grouped.iterrows()
        ],
        breakdown_columns=[group_column, "amount", "row_count"],
    )


# ---------------------------------------------------------------------------
# Core KPI implementations
# Each takes (df, filters, domain) and returns a KPIResult. `domain` is accepted
# for signature uniformity with domain-registered KPIs; core KPIs ignore it.
# ---------------------------------------------------------------------------


def total_revenue(df: pd.DataFrame, filters: KPIFilters, domain: str = "") -> KPIResult:
    """Sum of sale amounts."""
    txn = classify_transactions(df)
    return _sum_over(
        df, filters, txn.sale,
        "total_revenue", "Total Revenue",
        "sum of amount for sale rows, excluding returned, partial-return and cancelled statuses",
        txn.notes,
    )


def total_expenses(df: pd.DataFrame, filters: KPIFilters, domain: str = "") -> KPIResult:
    """Sum of expense/purchase amounts."""
    txn = classify_transactions(df)
    formula = "sum of amount where txn_type is an expense or purchase"
    if not txn.has_column:
        return unavailable(
            "total_expenses", "Total Expenses", UNIT_CURRENCY, formula,
            "canonical 'txn_type' column is absent, so expense rows cannot be distinguished "
            "from sales; reporting unavailable rather than a misleading zero",
            build_provenance(df, _no_rows(df), filters, [], txn.notes),
        )
    return _sum_over(df, filters, txn.expense, "total_expenses", "Total Expenses", formula, txn.notes)


def total_refunds(df: pd.DataFrame, filters: KPIFilters, domain: str = "") -> KPIResult:
    """
    Sum of refund amounts, reported as a positive magnitude.

    Sources model refunds either as positive rows tagged 'refund' or as negative
    amounts; the absolute value is taken so the figure is direction-independent.
    """
    txn = classify_transactions(df)
    formula = "sum of |amount| where txn_type or status identifies a full refund or return"
    if not txn.has_column and "status" not in df.columns:
        return unavailable(
            "total_refunds", "Total Refunds", UNIT_CURRENCY, formula,
            "canonical 'txn_type' column is absent, so refund rows cannot be identified; "
            "reporting unavailable rather than a misleading zero",
            build_provenance(df, _no_rows(df), filters, [], txn.notes),
        )

    amounts, cols, notes = _amount_series(df)
    if amounts is None:
        return unavailable(
            "total_refunds", "Total Refunds", UNIT_CURRENCY, formula,
            "no monetary column available: need 'amount', or both 'unit_price' and 'quantity'",
            build_provenance(df, _no_rows(df), filters, [], txn.notes),
        )

    contributing = txn.refund & amounts.notna()
    provenance = build_provenance(df, contributing, filters, cols, txn.notes + notes)

    # txn_type exists and no row is a refund: a genuine, auditable zero.
    value = 0.0 if not contributing.any() else _round_money(amounts[contributing].abs().sum())

    return KPIResult(
        key="total_refunds", name="Total Refunds", value=value, unit=UNIT_CURRENCY,
        formula=formula, provenance=provenance, period=_period(df, contributing),
    )


def net_profit(df: pd.DataFrame, filters: KPIFilters, domain: str = "") -> KPIResult:
    """
    Net profit = total revenue - total expenses - total refunds.

    Refunds are subtracted separately from expenses; a source that models refunds
    as negative sale rows would otherwise double-count them, which is why refunds
    are classified out of the sale mask in `classify_transactions`.
    """
    formula = "total_revenue - total_expenses - total_refunds"
    revenue = total_revenue(df, filters)
    expenses = total_expenses(df, filters)
    refunds = total_refunds(df, filters)
    provenance = _merge_provenance(filters, [revenue, expenses, refunds])

    for component in (revenue, expenses, refunds):
        if not component.is_available:
            return unavailable(
                "net_profit", "Net Profit", UNIT_CURRENCY, formula,
                f"component '{component.key}' is unavailable: {component.reason}",
                provenance,
            )

    return KPIResult(
        key="net_profit", name="Net Profit",
        value=_round_money(float(revenue.value) - float(expenses.value) - float(refunds.value)),
        unit=UNIT_CURRENCY, formula=formula, provenance=provenance, period=revenue.period,
    )


def gross_profit(df: pd.DataFrame, filters: KPIFilters, domain: str = "") -> KPIResult:
    """Gross profit = sale revenue - COGS, over sale rows that have both figures."""
    formula = "sum(amount) - sum(cost x quantity) over sale rows where cost is known"
    if "line_cost" in df and df["line_cost"].notna().any():
        formula = "sum(amount) - sum(recorded line_cost) over sale rows where cost is known"
    txn = classify_transactions(df)

    amounts, amount_cols, amount_notes = _amount_series(df)
    if amounts is None:
        return unavailable(
            "gross_profit", "Gross Profit", UNIT_CURRENCY, formula,
            "no monetary column available: need 'amount', or both 'unit_price' and 'quantity'",
            build_provenance(df, _no_rows(df), filters, [], txn.notes),
        )

    cogs, cost_cols, cost_notes = _cogs_series(df)
    if cogs is None:
        return unavailable(
            "gross_profit", "Gross Profit", UNIT_CURRENCY, formula,
            "canonical 'cost' column is not present, so cost of goods sold is unknown",
            build_provenance(df, _no_rows(df), filters, [], txn.notes),
        )

    contributing = txn.sale & amounts.notna() & cogs.notna()
    provenance = build_provenance(
        df, contributing, filters, amount_cols + cost_cols, txn.notes + amount_notes + cost_notes
    )
    if not contributing.any():
        return unavailable(
            "gross_profit", "Gross Profit", UNIT_CURRENCY, formula,
            "no sale rows have both an amount and a cost, so gross profit cannot be computed",
            provenance,
        )

    return KPIResult(
        key="gross_profit", name="Gross Profit",
        value=_round_money(amounts[contributing].sum() - cogs[contributing].sum()),
        unit=UNIT_CURRENCY, formula=formula, provenance=provenance,
        period=_period(df, contributing),
    )


def _revenue_matched_to_cost(df: pd.DataFrame, filters: KPIFilters) -> KPIResult:
    """
    Revenue restricted to exactly the rows gross_profit used.

    Gross margin must divide by the revenue of the costed rows only; dividing by
    total revenue would understate margin whenever some rows lack a cost.
    """
    formula = "sum of amount over sale rows that also have a known cost"
    txn = classify_transactions(df)
    amounts, amount_cols, amount_notes = _amount_series(df)
    cogs, cost_cols, cost_notes = _cogs_series(df)

    if amounts is None or cogs is None:
        return unavailable(
            "costed_revenue", "Revenue (costed rows)", UNIT_CURRENCY, formula,
            "a required column ('amount'/'unit_price'+'quantity', or 'cost') is not present",
            build_provenance(df, _no_rows(df), filters, [], txn.notes),
        )

    contributing = txn.sale & amounts.notna() & cogs.notna()
    provenance = build_provenance(
        df, contributing, filters, amount_cols + cost_cols, txn.notes + amount_notes + cost_notes
    )
    if not contributing.any():
        return unavailable(
            "costed_revenue", "Revenue (costed rows)", UNIT_CURRENCY, formula,
            "no sale rows have both an amount and a cost", provenance,
        )

    return KPIResult(
        key="costed_revenue", name="Revenue (costed rows)",
        value=_round_money(amounts[contributing].sum()),
        unit=UNIT_CURRENCY, formula=formula, provenance=provenance,
        period=_period(df, contributing),
    )


def gross_margin_pct(df: pd.DataFrame, filters: KPIFilters, domain: str = "") -> KPIResult:
    """Gross margin % = gross profit / revenue of costed rows x 100."""
    res = _ratio(
        "gross_margin_pct", "Gross Margin %",
        "gross_profit / revenue of costed sale rows x 100",
        gross_profit(df, filters), _revenue_matched_to_cost(df, filters), filters,
    )
    if not res.is_available:
        return res

    prod_col = "product_id" if "product_id" in df.columns else ("product_name" if "product_name" in df.columns else None)
    if prod_col and "cost" in df.columns:
        txn = classify_transactions(df)
        amounts, _, _ = _amount_series(df)
        cogs, _, _ = _cogs_series(df)
        if amounts is not None and cogs is not None:
            mask = txn.sale & amounts.notna() & cogs.notna() & df[prod_col].notna()
            if mask.any():
                sub = pd.DataFrame({
                    "product": df.loc[mask, prod_col].astype(str),
                    "amount": amounts[mask],
                    "cogs": cogs[mask],
                    "quantity": pd.to_numeric(df.loc[mask, "quantity"], errors="coerce").fillna(1.0) if "quantity" in df.columns else 1.0,
                })
                grp = sub.groupby("product", as_index=False).agg(
                    total_amount=("amount", "sum"),
                    total_cogs=("cogs", "sum"),
                    total_qty=("quantity", "sum"),
                )
                grp["profit"] = grp["total_amount"] - grp["total_cogs"]
                grp["margin_pct"] = (grp["profit"] / grp["total_amount"].replace(0, float("nan"))) * 100
                grp = grp.sort_values("total_qty", ascending=False).head(5)
                breakdown = [
                    {
                        "product_name": str(r["product"]),
                        "quantity_sold": round(float(r["total_qty"]), 2),
                        "profit_margin": f"{round(float(r['margin_pct']), 2)}%",
                        "profit_pkr": round(float(r["profit"]), 2),
                    }
                    for _, r in grp.iterrows()
                ]
                return KPIResult(
                    key=res.key,
                    name=res.name,
                    value=res.value,
                    unit=res.unit,
                    formula=res.formula,
                    provenance=res.provenance,
                    period=res.period,
                    breakdown=breakdown,
                )
    return res


def net_margin_pct(df: pd.DataFrame, filters: KPIFilters, domain: str = "") -> KPIResult:
    """Net margin % = net profit / total revenue x 100."""
    return _ratio(
        "net_margin_pct", "Net Margin %",
        "net_profit / total_revenue x 100",
        net_profit(df, filters), total_revenue(df, filters), filters,
    )


def refund_rate_pct(df: pd.DataFrame, filters: KPIFilters, domain: str = "") -> KPIResult:
    """Refund rate % = total refunds / total revenue x 100."""
    return _ratio(
        "refund_rate_pct", "Refund Rate %",
        "total_refunds / total_revenue x 100",
        total_refunds(df, filters), total_revenue(df, filters), filters,
    )


def transaction_count(df: pd.DataFrame, filters: KPIFilters, domain: str = "") -> KPIResult:
    """
    Number of sale transactions.

    Counts distinct invoice/transaction identifiers when available (a multi-line invoice is
    one transaction); otherwise counts individual sale rows. Handles partial invoice IDs,
    blank/null strings, and un-invoiced counter sales accurately.
    """
    formula = "count of distinct invoice_id over sale rows"
    txn = classify_transactions(df)
    notes = list(txn.notes)

    if df.empty:
        return unavailable(
            "transaction_count", "Transaction Count", UNIT_COUNT, formula,
            "no rows are available to count",
            build_provenance(df, _no_rows(df), filters, [], notes),
        )

    # Check for candidate invoice/transaction columns
    id_col = None
    for cand in ["transaction_id", "invoice_id", "order_id", "trans_id", "bill_no", "bill_id", "receipt_no", "receipt_id", "sale_id"]:
        if cand in df.columns and df.loc[txn.sale, cand].notna().any():
            id_col = cand
            break

    invalid_id_tokens = {"", "nan", "none", "null", "n/a", "na", "-", "undefined"}

    if id_col is not None:
        raw_series = df[id_col].astype(str).str.strip()
        is_valid_id = df[id_col].notna() & ~raw_series.str.lower().isin(invalid_id_tokens)
        
        valid_sale_ids = raw_series[txn.sale & is_valid_id]
        distinct_invoices = int(valid_sale_ids.nunique()) if not valid_sale_ids.empty else 0
        unidentified_sale_rows = int((txn.sale & ~is_valid_id).sum())
        
        total_txns = distinct_invoices + unidentified_sale_rows
        
        if total_txns == 0:
            total_txns = int(txn.sale.sum())
            formula = "count of sale rows"
            columns = []
            notes.append(f"canonical '{id_col}' column contains no valid transaction IDs; each row counted as one transaction")
        else:
            formula = f"count of distinct {id_col} over sale rows"
            columns = [id_col]
        
        contributing = txn.sale
        value = total_txns
    else:
        contributing = txn.sale
        formula = "count of sale rows"
        columns = []
        notes.append("canonical 'invoice_id' column is absent; each row counted as one transaction")
        value = int(contributing.sum())

    provenance = build_provenance(df, contributing, filters, columns, notes)
    if not contributing.any():
        return unavailable(
            "transaction_count", "Transaction Count", UNIT_COUNT, formula,
            "no sale rows matched the requested filter", provenance,
        )

    return KPIResult(
        key="transaction_count", name="Transaction Count", value=float(value),
        unit=UNIT_COUNT, formula=formula, provenance=provenance, period=_period(df, contributing),
    )


def units_sold(df: pd.DataFrame, filters: KPIFilters, domain: str = "") -> KPIResult:
    """Sum sale quantities, excluding purchases, returns, and cancelled rows."""
    key = "units_sold"
    formula = "sum of quantity over sale rows"
    txn = classify_transactions(df)
    if "quantity" not in df.columns:
        return unavailable(
            key, "Units Sold", "units", formula,
            "canonical 'quantity' column is not present in this data",
            build_provenance(df, _no_rows(df), filters, [], txn.notes),
        )
    quantity = pd.to_numeric(df["quantity"], errors="coerce")
    contributing = txn.sale & quantity.notna() & (quantity > 0)
    provenance = build_provenance(df, contributing, filters, ["quantity"], txn.notes)
    if not contributing.any():
        return unavailable(
            key, "Units Sold", "units", formula,
            "no sale rows with a positive quantity matched the requested filter",
            provenance,
        )
    return KPIResult(
        key=key, name="Units Sold", value=round(float(quantity[contributing].sum()), 2),
        unit="units", formula=formula, provenance=provenance,
        period=_period(df, contributing),
    )


def purchase_count(df: pd.DataFrame, filters: KPIFilters, domain: str = "") -> KPIResult:
    """
    Number of purchase transactions.
    Counts distinct invoice_id / purchase_order_no over expense/purchase rows.
    """
    formula = "count of distinct invoice_id over purchase rows"
    txn = classify_transactions(df)
    notes = list(txn.notes)

    if df.empty:
        return unavailable(
            "purchase_count", "Purchase Count", UNIT_COUNT, formula,
            "no rows are available to count",
            build_provenance(df, _no_rows(df), filters, [], notes),
        )

    contributing = txn.expense if txn.expense.any() else pd.Series(True, index=df.index)

    if "invoice_id" in df.columns:
        valid_inv = contributing & df["invoice_id"].notna()
        value = int(df.loc[valid_inv, "invoice_id"].astype(str).nunique())
        columns = ["invoice_id"]
    elif "purchase_order_no" in df.columns:
        valid_po = contributing & df["purchase_order_no"].notna()
        value = int(df.loc[valid_po, "purchase_order_no"].astype(str).nunique())
        columns = ["purchase_order_no"]
    else:
        formula = "count of purchase rows"
        value = int(contributing.sum())
        columns = []
        notes.append("canonical 'invoice_id' column is absent; each row counted as one purchase")

    provenance = build_provenance(df, contributing, filters, columns, notes)
    if not contributing.any():
        return unavailable(
            "purchase_count", "Purchase Count", UNIT_COUNT, formula,
            "no purchase rows matched the requested filter", provenance,
        )

    return KPIResult(
        key="purchase_count", name="Purchase Count", value=float(value),
        unit=UNIT_COUNT, formula=formula, provenance=provenance, period=_period(df, contributing),
    )


def row_count(df: pd.DataFrame, filters: KPIFilters, domain: str = "") -> KPIResult:
    """Total count of rows/records in the dataset matching the active filter."""
    formula = "count of rows in dataset matching filter"
    notes: List[str] = []
    if df.empty:
        return unavailable(
            "row_count", "Row Count", UNIT_COUNT, formula,
            "no rows are available to count",
            build_provenance(df, _no_rows(df), filters, [], notes),
        )
    contributing = pd.Series(True, index=df.index)
    provenance = build_provenance(df, contributing, filters, [], notes)
    return KPIResult(
        key="row_count", name="Row Count", value=float(len(df)),
        unit="rows", formula=formula, provenance=provenance, period=_period(df, contributing),
    )


def customer_count(df: pd.DataFrame, filters: KPIFilters, domain: str = "") -> KPIResult:
    """Distinct count of customers/buyers in the records."""
    formula = "distinct count of customer identifiers"
    cust_col = next((c for c in ["customer_id", "customer_name", "customer_code", "client_id", "buyer_id"] if c in df.columns and df[c].notna().any()), None)
    if not cust_col:
        return unavailable("customer_count", "Registered / Unique Customers", UNIT_COUNT, formula, "No customer identification column found")
    
    usable = df[cust_col].notna() & (df[cust_col].astype(str).str.strip() != "")
    unique_count = df.loc[usable, cust_col].astype(str).str.strip().nunique() if usable.any() else 0
    provenance = build_provenance(df, usable, filters, [cust_col], [])
    return KPIResult(
        key="customer_count", name="Registered / Unique Customers",
        value=float(unique_count), unit=UNIT_COUNT, formula=formula,
        provenance=provenance, period=_period(df, usable) if usable.any() else None
    )



def average_transaction_value(df: pd.DataFrame, filters: KPIFilters, domain: str = "") -> KPIResult:
    """Average bill value = total revenue / transaction count."""
    formula = "total_revenue / transaction_count"
    revenue = total_revenue(df, filters)
    count = transaction_count(df, filters)
    provenance = _merge_provenance(filters, [revenue, count], row_source=revenue)

    for component in (revenue, count):
        if not component.is_available:
            return unavailable(
                "average_transaction_value", "Average Transaction Value", UNIT_CURRENCY, formula,
                f"component '{component.key}' is unavailable: {component.reason}", provenance,
            )

    if float(count.value) == 0.0:
        return unavailable(
            "average_transaction_value", "Average Transaction Value", UNIT_CURRENCY, formula,
            "transaction_count is zero", provenance,
        )

    return KPIResult(
        key="average_transaction_value", name="Average Transaction Value",
        value=_round_money(float(revenue.value) / float(count.value)),
        unit=UNIT_CURRENCY, formula=formula, provenance=provenance, period=revenue.period,
    )


def expense_breakdown_by_category(df: pd.DataFrame, filters: KPIFilters, domain: str = "") -> KPIResult:
    """Expenses grouped by canonical `category`."""
    formula = "sum of amount grouped by category, over expense rows"
    txn = classify_transactions(df)
    if not txn.has_column:
        return unavailable(
            "expense_breakdown_by_category", "Expense Breakdown by Category", UNIT_CURRENCY, formula,
            "canonical 'txn_type' column is absent, so expense rows cannot be identified",
            build_provenance(df, _no_rows(df), filters, [], txn.notes),
        )
    return _breakdown(
        df, filters, txn.expense, "category",
        "expense_breakdown_by_category", "Expense Breakdown by Category", formula, txn.notes,
    )


def expense_breakdown_by_supplier(df: pd.DataFrame, filters: KPIFilters, domain: str = "") -> KPIResult:
    """Expenses grouped by the supplier identifier/name available in this source."""
    txn = classify_transactions(df)
    supplier_col = next((col for col in ("supplier_id", "supplier_name", "vendor_name") if col in df and df[col].notna().any()), None)
    formula = f"sum of amount grouped by {supplier_col}, over expense rows" if supplier_col else "sum of amount grouped by supplier, over expense rows"
    if not txn.has_column:
        return unavailable(
            "expense_breakdown_by_supplier", "Expense Breakdown by Supplier", UNIT_CURRENCY, formula,
            "canonical 'txn_type' column is absent, so expense rows cannot be identified",
            build_provenance(df, _no_rows(df), filters, [], txn.notes),
        )
    if not supplier_col:
        return unavailable(
            "expense_breakdown_by_supplier", "Expense Breakdown by Supplier", UNIT_CURRENCY, formula,
            "supplier name or identifier is not recorded in the selected data",
            build_provenance(df, _no_rows(df), filters, [], txn.notes),
        )
    return _breakdown(
        df, filters, txn.expense, supplier_col,
        "expense_breakdown_by_supplier", "Expense Breakdown by Supplier", formula, txn.notes,
    )


def revenue_breakdown_by_category(df: pd.DataFrame, filters: KPIFilters, domain: str = "") -> KPIResult:
    """Revenue grouped by canonical `category`."""
    txn = classify_transactions(df)
    return _breakdown(
        df, filters, txn.sale, "category",
        "revenue_breakdown_by_category", "Revenue Breakdown by Category",
        "sum of amount grouped by category, over sale rows", txn.notes,
    )


def revenue_breakdown_by_supplier(df: pd.DataFrame, filters: KPIFilters, domain: str = "") -> KPIResult:
    """Revenue grouped by the supplier identifier/name available in this source."""
    txn = classify_transactions(df)
    supplier_col = next((col for col in ("supplier_id", "supplier_name", "vendor_name") if col in df and df[col].notna().any()), None)
    if not supplier_col:
        return unavailable(
            "revenue_breakdown_by_supplier", "Revenue Breakdown by Supplier", UNIT_CURRENCY,
            "sum of amount grouped by supplier over sale rows",
            "supplier name or identifier is not recorded in the selected data",
            build_provenance(df, _no_rows(df), filters, [], txn.notes),
        )
    return _breakdown(
        df, filters, txn.sale, supplier_col,
        "revenue_breakdown_by_supplier", "Revenue Breakdown by Supplier",
        f"sum of amount grouped by {supplier_col}, over sale rows", txn.notes,
    )



def revenue_breakdown_by_product(df: pd.DataFrame, filters: KPIFilters, domain: str = "") -> KPIResult:
    """Revenue grouped by canonical `product_id`, top-N by amount."""
    txn = classify_transactions(df)
    top_n = int(settings.analytics_top_n)
    return _breakdown(
        df, filters, txn.sale, "product_id",
        "revenue_breakdown_by_product", f"Revenue Breakdown by Product (top {top_n})",
        f"sum of amount grouped by product_id, over sale rows, top {top_n} by amount",
        txn.notes, top_n=top_n,
    )


def quantity_breakdown_by_product(df: pd.DataFrame, filters: KPIFilters, domain: str = "") -> KPIResult:
    """Quantity grouped by canonical `product_id`, top-N by quantity."""
    txn = classify_transactions(df)
    top_n = int(settings.analytics_top_n)
    key = "quantity_breakdown_by_product"
    name = f"Quantity Breakdown by Product (top {top_n})"
    formula = f"sum of quantity grouped by product_id, top {top_n} by quantity"

    prod_col = "product_id" if "product_id" in df.columns else ("product_name" if "product_name" in df.columns else None)
    if not prod_col:
        return unavailable(
            key, name, UNIT_COUNT, formula,
            "canonical 'product_id' column is not present in this data",
            build_provenance(df, _no_rows(df), filters, [], txn.notes),
        )
    if "quantity" not in df.columns:
        return unavailable(
            key, name, UNIT_COUNT, formula,
            "canonical 'quantity' column is not present in this data",
            build_provenance(df, _no_rows(df), filters, [], txn.notes),
        )

    qty_series = pd.to_numeric(df["quantity"], errors="coerce")
    mask = txn.sale if txn.sale.any() else pd.Series(True, index=df.index)
    contributing = mask & qty_series.notna() & df[prod_col].notna()
    provenance = build_provenance(df, contributing, filters, [prod_col, "quantity"], txn.notes)

    if not contributing.any():
        return unavailable(
            key, name, UNIT_COUNT, formula,
            "no rows with both a usable quantity and a product_id matched this KPI's criteria",
            provenance,
        )

    grouped = (
        pd.DataFrame(
            {
                prod_col: df.loc[contributing, prod_col].astype(str),
                "quantity": qty_series[contributing],
            }
        )
        .groupby(prod_col, as_index=False, sort=False)
        .agg(quantity=("quantity", "sum"), row_count=("quantity", "size"))
        .sort_values(["quantity", prod_col], ascending=[False, True], kind="mergesort")
        .reset_index(drop=True)
    )

    total_qty = round(float(grouped["quantity"].sum()), 2)
    truncated_note = []
    if top_n is not None and len(grouped) > top_n:
        truncated_note = [
            f"breakdown shows the top {top_n} of {len(grouped)} products; "
            f"'value' is the total quantity across all products"
        ]
        grouped = grouped.head(top_n)

    breakdown_list = [
        {
            "product_id": str(r[prod_col]),
            "quantity": round(float(r["quantity"]), 2),
            "row_count": int(r["row_count"]),
        }
        for _, r in grouped.iterrows()
    ]

    return KPIResult(
        key=key,
        name=name,
        value=total_qty,
        unit=UNIT_COUNT,
        formula=formula,
        provenance=build_provenance(
            df, contributing, filters, [prod_col, "quantity"], txn.notes + truncated_note
        ),
        period=_period(df, contributing),
        breakdown=breakdown_list,
    )


def revenue_by_month(df: pd.DataFrame, filters: KPIFilters, domain: str = "") -> KPIResult:
    """
    Revenue aggregated per calendar month, ascending.

    This is a plain historical aggregation. It is NOT a forecast and performs no
    trend fitting or prediction of any kind.
    """
    formula = "sum of amount grouped by calendar month (YYYY-MM), over sale rows"
    txn = classify_transactions(df)

    if "date" not in df.columns:
        return unavailable(
            "revenue_by_month", "Revenue by Month", UNIT_CURRENCY, formula,
            "canonical 'date' column is not present, so rows cannot be grouped by month",
            build_provenance(df, _no_rows(df), filters, [], txn.notes),
        )

    amounts, cols, notes = _amount_series(df)
    if amounts is None:
        return unavailable(
            "revenue_by_month", "Revenue by Month", UNIT_CURRENCY, formula,
            "no monetary column available: need 'amount', or both 'unit_price' and 'quantity'",
            build_provenance(df, _no_rows(df), filters, [], txn.notes),
        )

    dates = pd.to_datetime(df["date"], errors="coerce")
    contributing = txn.sale & amounts.notna() & dates.notna()
    provenance = build_provenance(df, contributing, filters, cols + ["date"], txn.notes + notes)

    if not contributing.any():
        return unavailable(
            "revenue_by_month", "Revenue by Month", UNIT_CURRENCY, formula,
            "no sale rows have both a usable amount and a parseable date", provenance,
        )

    grouped = (
        pd.DataFrame({"month": dates[contributing].dt.strftime("%Y-%m"), "amount": amounts[contributing]})
        .groupby("month", as_index=False, sort=False)
        .agg(amount=("amount", "sum"), row_count=("amount", "size"))
        .sort_values("month", ascending=True, kind="mergesort")
        .reset_index(drop=True)
    )

    return KPIResult(
        key="revenue_by_month", name="Revenue by Month",
        value=_round_money(grouped["amount"].sum()),
        unit=UNIT_CURRENCY, formula=formula, provenance=provenance,
        period=_period(df, contributing),
        breakdown=[
            {"month": row["month"], "amount": _round_money(row["amount"]), "row_count": int(row["row_count"])}
            for _, row in grouped.iterrows()
        ],
        breakdown_columns=["month", "amount", "row_count"],
    )


# ---------------------------------------------------------------------------
# Module 6.7 — Statistical Anomaly Detection KPIs
# ---------------------------------------------------------------------------


def anomaly_count(df: pd.DataFrame, filters: KPIFilters, domain: str = "") -> KPIResult:
    """Total count of statistically detected anomalies (duplicates, spikes, abnormal refunds)."""
    formula = "count of anomalies detected via Module 6.7 statistical analysis"
    if df.empty:
        return unavailable("anomaly_count", "Statistical Anomalies Count", UNIT_COUNT, formula, "dataset is empty", build_provenance(df, _no_rows(df), filters, [], []))
    try:
        from app.anomaly.detectors import detect_all_anomalies
        scan_res = detect_all_anomalies(df, domain=domain)
        contributing = pd.Series(True, index=df.index)
        provenance = build_provenance(df, contributing, filters, ["amount", "invoice_id"], [])
        breakdown_list = [
            {"anomaly_type": k, "count": v}
            for k, v in scan_res.by_type.items()
        ]
        return KPIResult(
            key="anomaly_count",
            name="Statistical Anomalies Count",
            value=float(scan_res.total_anomalies),
            unit=UNIT_COUNT,
            formula=formula,
            provenance=provenance,
            period=_period(df, contributing),
            breakdown=breakdown_list,
        )
    except Exception as e:
        return unavailable("anomaly_count", "Statistical Anomalies Count", UNIT_COUNT, formula, str(e), build_provenance(df, _no_rows(df), filters, [], []))


def anomaly_breakdown(df: pd.DataFrame, filters: KPIFilters, domain: str = "") -> KPIResult:
    """Detailed itemized list of top statistical anomalies with provenance and explanations."""
    formula = "top anomalies from Module 6.7 statistical detectors (Z-score, IQR, collisions)"
    if df.empty:
        return unavailable("anomaly_breakdown", "Statistical Anomaly Breakdown", UNIT_COUNT, formula, "dataset is empty", build_provenance(df, _no_rows(df), filters, [], []))
    try:
        from app.anomaly.detectors import detect_all_anomalies
        from app.anomaly.explainer import explain_all
        scan_res = detect_all_anomalies(df, domain=domain)
        explain_all(scan_res.anomalies, max_items=15, use_llm=False)
        contributing = pd.Series(True, index=df.index)
        provenance = build_provenance(df, contributing, filters, ["amount", "invoice_id"], [])
        breakdown_list = [
            {
                "type": a.anomaly_type.value if hasattr(a.anomaly_type, "value") else str(a.anomaly_type),
                "severity": a.severity.value if hasattr(a.severity, "value") else str(a.severity),
                "metric": a.metric_name,
                "observed": str(a.observed_value),
                "score": a.statistical_score,
                "row": a.source_row,
                "explanation": a.explanation,
            }
            for a in scan_res.anomalies[:15]
        ]
        return KPIResult(
            key="anomaly_breakdown",
            name="Statistical Anomaly Breakdown",
            value=float(len(scan_res.anomalies)),
            unit=UNIT_COUNT,
            formula=formula,
            provenance=provenance,
            period=_period(df, contributing),
            breakdown=breakdown_list,
            breakdown_columns=["type", "severity", "metric", "observed", "score", "row", "explanation"],
        )
    except Exception as e:
        return unavailable("anomaly_breakdown", "Statistical Anomaly Breakdown", UNIT_COUNT, formula, str(e), build_provenance(df, _no_rows(df), filters, [], []))


# ---------------------------------------------------------------------------
# Pharmacy-specific KPIs (prescription, payment method, best month, top txn)
# ---------------------------------------------------------------------------


def prescription_count(df: pd.DataFrame, filters: KPIFilters, domain: str = "") -> KPIResult:
    """Count of prescription-required transactions (Rx_Required == 'Yes' / True)."""
    formula = "count of rows where prescription_required is 'Yes', 'True', or 1"
    rx_col = next((c for c in ("prescription_required", "rx_required", "schedule_flag") if c in df.columns), None)
    if rx_col is None:
        return unavailable(
            "prescription_count", "Prescription Transaction Count", UNIT_COUNT, formula,
            "no prescription_required / rx_required column found in dataset",
            build_provenance(df, _no_rows(df), filters, [], []),
        )
    flags = df[rx_col].fillna("").astype(str).str.casefold().str.strip()
    mask = flags.isin({"yes", "true", "1", "required", "y"}) | flags.str.startswith("prescription")
    count = int(mask.sum())
    provenance = build_provenance(df, mask, filters, [rx_col], [])
    return KPIResult(
        key="prescription_count",
        name="Prescription Transaction Count",
        value=float(count),
        unit=UNIT_COUNT,
        formula=formula,
        provenance=provenance,
        period=_period(df, mask),
    )


def payment_method_breakdown(df: pd.DataFrame, filters: KPIFilters, domain: str = "") -> KPIResult:
    """Revenue and count broken down by payment method."""
    formula = "count of rows and sum of amount grouped by payment_method"
    pay_col = next((c for c in ("payment_method", "payment_type", "pay_method") if c in df.columns), None)
    if pay_col is None:
        return unavailable(
            "payment_method_breakdown", "Payment Method Breakdown", UNIT_COUNT, formula,
            "no payment_method column found in dataset",
            build_provenance(df, _no_rows(df), filters, [], []),
        )
    txn = classify_transactions(df)
    amounts, cols, notes = _amount_series(df)
    contributing = txn.sale & df[pay_col].notna()
    if not contributing.any():
        contributing = df[pay_col].notna()

    grouped = df[contributing].copy()
    grouped["_pay"] = grouped[pay_col].fillna("Unknown").astype(str).str.strip()
    if amounts is not None:
        grouped["_amt"] = amounts[contributing]
        agg = grouped.groupby("_pay", sort=False).agg(
            count=("_pay", "size"),
            total_amount=("_amt", "sum"),
        ).sort_values("count", ascending=False).reset_index()
        breakdown_list = [
            {"payment_method": str(r["_pay"]), "count": int(r["count"]), "total_amount": round(float(r["total_amount"]), 2)}
            for _, r in agg.iterrows()
        ]
        headline_val = float(agg["count"].iloc[0]) if not agg.empty else 0.0
    else:
        agg = grouped.groupby("_pay", sort=False).size().sort_values(ascending=False).reset_index()
        agg.columns = ["_pay", "count"]
        breakdown_list = [
            {"payment_method": str(r["_pay"]), "count": int(r["count"])}
            for _, r in agg.iterrows()
        ]
        headline_val = float(agg["count"].iloc[0]) if not agg.empty else 0.0

    provenance = build_provenance(df, contributing, filters, [pay_col] + (cols or []), txn.notes + notes)
    return KPIResult(
        key="payment_method_breakdown",
        name="Payment Method Breakdown",
        value=headline_val,
        unit=UNIT_COUNT,
        formula=formula,
        provenance=provenance,
        period=_period(df, contributing),
        breakdown=breakdown_list,
        breakdown_columns=["payment_method", "count", "total_amount"],
    )


def best_sales_month(df: pd.DataFrame, filters: KPIFilters, domain: str = "") -> KPIResult:
    """Month with the highest total sales revenue."""
    formula = "calendar month with the highest sum of sale amount"
    if "date" not in df.columns:
        return unavailable(
            "best_sales_month", "Best Sales Month", UNIT_CURRENCY, formula,
            "canonical 'date' column is not present",
            build_provenance(df, _no_rows(df), filters, [], []),
        )
    txn = classify_transactions(df)
    amounts, cols, notes = _amount_series(df)
    if amounts is None:
        return unavailable(
            "best_sales_month", "Best Sales Month", UNIT_CURRENCY, formula,
            "no monetary amount column available",
            build_provenance(df, _no_rows(df), filters, [], []),
        )
    dates = pd.to_datetime(df["date"], errors="coerce")
    contributing = txn.sale & amounts.notna() & dates.notna()
    provenance = build_provenance(df, contributing, filters, cols + ["date"], txn.notes + notes)
    if not contributing.any():
        return unavailable(
            "best_sales_month", "Best Sales Month", UNIT_CURRENCY, formula,
            "no sale rows with both a parseable date and an amount",
            provenance,
        )
    grouped = (
        pd.DataFrame({"month": dates[contributing].dt.strftime("%Y-%m"), "amount": amounts[contributing]})
        .groupby("month", sort=False)
        .agg(amount=("amount", "sum"), row_count=("amount", "size"))
        .reset_index()
    )
    best_row = grouped.loc[grouped["amount"].idxmax()]
    best_month_str = str(best_row["month"])
    best_amount = round(float(best_row["amount"]), 2)
    all_months = grouped.sort_values("month").to_dict("records")
    return KPIResult(
        key="best_sales_month",
        name="Best Sales Month",
        value=best_amount,
        unit=UNIT_CURRENCY,
        formula=formula,
        provenance=provenance,
        period=_period(df, contributing),
        breakdown=[
            {
                "month": str(r["month"]),
                "amount": round(float(r["amount"]), 2),
                "row_count": int(r["row_count"]),
                "is_best": str(r["month"]) == best_month_str,
            }
            for r in all_months
        ],
        breakdown_columns=["month", "amount", "row_count", "is_best"],
    )


def highest_transaction(df: pd.DataFrame, filters: KPIFilters, domain: str = "") -> KPIResult:
    """Single transaction with the highest total amount."""
    formula = "row with the maximum sale amount (total / net payable)"
    txn = classify_transactions(df)
    amounts, cols, notes = _amount_series(df)
    if amounts is None:
        return unavailable(
            "highest_transaction", "Highest Transaction", UNIT_CURRENCY, formula,
            "no monetary amount column available",
            build_provenance(df, _no_rows(df), filters, [], []),
        )
    contributing = txn.sale & amounts.notna()
    if not contributing.any():
        contributing = amounts.notna()  # fallback: all rows
    provenance = build_provenance(df, contributing, filters, cols, txn.notes + notes)
    if not contributing.any():
        return unavailable(
            "highest_transaction", "Highest Transaction", UNIT_CURRENCY, formula,
            "no rows with a valid amount",
            provenance,
        )
    sub = amounts[contributing]
    max_idx = sub.idxmax()
    max_val = round(float(sub[max_idx]), 2)
    row = df.loc[max_idx]
    txn_id = str(row.get("invoice_id") or row.get("transaction_id") or row.get("invoice_no") or "")
    date_val = str(row.get("date") or "")
    prod = str(row.get("product_id") or row.get("medicine_name") or "")
    breakdown_entry: dict = {"amount": max_val}
    if txn_id and txn_id not in ("nan", ""):
        breakdown_entry["transaction_id"] = txn_id
    if date_val and date_val not in ("nan", ""):
        breakdown_entry["date"] = date_val
    if prod and prod not in ("nan", ""):
        breakdown_entry["product"] = prod
    return KPIResult(
        key="highest_transaction",
        name="Highest Transaction",
        value=max_val,
        unit=UNIT_CURRENCY,
        formula=formula,
        provenance=provenance,
        period=_period(df, contributing),
        breakdown=[breakdown_entry],
    )

