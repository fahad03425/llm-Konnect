"""Deterministic KPI pack for General Finance & SME Accounting (`finance` & `home_finance`)."""
from __future__ import annotations

import pandas as pd

from app.analytics.engine import KPISpec
from app.analytics.filters import KPIFilters
from app.analytics.kpi import build_provenance
from app.analytics.models import KPIResult, STATUS_OK, UNIT_CURRENCY, UNIT_PERCENT, unavailable


FINANCE_QUESTION_RULES = [
    (("ebitda", "operating earnings", "operating profit"), ("ebitda",)),
    (("operating balance", "net cash flow", "cash flow"), ("operating_balance",)),
    (("expense ratio", "cost to income", "expense share"), ("expense_ratio_pct",)),
    (("total income", "gross receipts", "inflow"), ("total_income",)),
    (("net savings", "retained surplus"), ("net_savings",)),
    (("savings rate", "surplus rate"), ("savings_rate",)),
    (("tax collected", "total gst", "total vat", "total tax"), ("tax_collected",)),
]


def _resolve_currency(df: pd.DataFrame) -> str:
    attrs = getattr(df, "attrs", {}) or {}
    curr = str(attrs.get("source_currency") or attrs.get("store_currency") or "").strip().upper()
    if curr and curr != "MIXED":
        return curr
    if "currency" in df.columns and df["currency"].notna().any():
        vals = {str(v).strip().upper() for v in df["currency"].dropna().tolist() if str(v).strip()}
        if len(vals) == 1:
            return next(iter(vals))
    return UNIT_CURRENCY


def _classify_direction(df: pd.DataFrame) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Return boolean masks `(is_inflow, is_outflow, is_refund)` on canonical finance rows."""
    t_col = "txn_type" if "txn_type" in df.columns else ("transaction_type" if "transaction_type" in df.columns else None)
    v_col = "voucher_type" if "voucher_type" in df.columns else None

    if t_col:
        raw = df[t_col].fillna("").astype(str).str.strip().str.lower()
    elif v_col:
        raw = df[v_col].fillna("").astype(str).str.strip().str.lower()
    else:
        raw = pd.Series("sale", index=df.index)

    is_refund = raw.isin({"refund", "return", "credit_note", "sales_return", "reversal"})
    is_outflow = raw.isin({"expense", "purchase", "payment", "debit", "outflow", "bill", "payroll", "overhead"})
    is_inflow = (~is_outflow & ~is_refund) & (
        raw.isin({"sale", "sales", "income", "revenue", "receipt", "credit", "inflow", "invoice", ""})
        | ~raw.isin({"transfer", "adjustment"})
    )
    return is_inflow, is_outflow, is_refund


def _compute_total_income(df: pd.DataFrame, filters: KPIFilters, domain: str = "finance") -> KPIResult:
    currency = _resolve_currency(df)
    if df.empty or "amount" not in df.columns:
        return unavailable(
            "total_income", "Total Income", currency,
            "sum(amount) for income/sale/receipt rows",
            "no numeric 'amount' column present",
            build_provenance(df, pd.Series(False, index=df.index), filters, ["amount"], []),
        )
    amt = pd.to_numeric(df["amount"], errors="coerce")
    inflow, _, _ = _classify_direction(df)
    mask = amt.notna() & inflow
    val = float(amt.loc[mask].sum()) if mask.any() else 0.0
    return KPIResult(
        key="total_income",
        name="Total Income",
        value=round(val, 2),
        unit=currency,
        formula="sum(amount) across sale, receipt, and income ledger entries",
        provenance=build_provenance(df, mask, filters, ["amount", "txn_type"], []),
        status=STATUS_OK,
    )


def _compute_operating_balance(df: pd.DataFrame, filters: KPIFilters, domain: str = "finance") -> KPIResult:
    currency = _resolve_currency(df)
    if df.empty or "amount" not in df.columns:
        return unavailable(
            "operating_balance", "Operating Balance", currency,
            "sum(inflows) - sum(expenses) - sum(refunds)",
            "no numeric 'amount' column present",
            build_provenance(df, pd.Series(False, index=df.index), filters, ["amount"], []),
        )
    amt = pd.to_numeric(df["amount"], errors="coerce")
    inflow, outflow, refund = _classify_direction(df)
    valid = amt.notna() & (inflow | outflow | refund)
    inc = float(amt.loc[amt.notna() & inflow].abs().sum())
    exp = float(amt.loc[amt.notna() & outflow].abs().sum())
    ref = float(amt.loc[amt.notna() & refund].abs().sum())
    bal = inc - exp - ref
    return KPIResult(
        key="operating_balance",
        name="Operating Balance",
        value=round(bal, 2),
        unit=currency,
        formula="total inflows minus operating expenses and refunds",
        provenance=build_provenance(df, valid, filters, ["amount", "txn_type"], []),
        status=STATUS_OK,
    )


def _compute_ebitda(df: pd.DataFrame, filters: KPIFilters, domain: str = "finance") -> KPIResult:
    currency = _resolve_currency(df)
    if df.empty or "amount" not in df.columns:
        return unavailable(
            "ebitda", "EBITDA", currency,
            "net revenue minus COGS and operating expenses",
            "no numeric 'amount' column present",
            build_provenance(df, pd.Series(False, index=df.index), filters, ["amount"], []),
        )
    amt = pd.to_numeric(df["amount"], errors="coerce")
    inflow, outflow, refund = _classify_direction(df)
    inc = float(amt.loc[amt.notna() & inflow].abs().sum())
    exp = float(amt.loc[amt.notna() & outflow].abs().sum())
    ref = float(amt.loc[amt.notna() & refund].abs().sum())
    cogs = 0.0
    if "cost" in df.columns:
        cost_s = pd.to_numeric(df["cost"], errors="coerce")
        if "quantity" in df.columns:
            qty_s = pd.to_numeric(df["quantity"], errors="coerce").fillna(1.0)
            cogs = float((cost_s * qty_s).loc[cost_s.notna() & inflow].abs().sum())
        else:
            cogs = float(cost_s.loc[cost_s.notna() & inflow].abs().sum())
    val = (inc - ref) - cogs - exp
    valid = amt.notna() & (inflow | outflow | refund)
    return KPIResult(
        key="ebitda",
        name="EBITDA",
        value=round(val, 2),
        unit=currency,
        formula="(inflows - refunds) - recorded COGS - operating expenses",
        provenance=build_provenance(df, valid, filters, ["amount", "cost", "txn_type"], []),
        status=STATUS_OK,
    )


def _compute_net_savings(df: pd.DataFrame, filters: KPIFilters, domain: str = "finance") -> KPIResult:
    base = _compute_operating_balance(df, filters, domain)
    return KPIResult(
        key="net_savings",
        name="Net Surplus / Savings",
        value=base.value,
        unit=base.unit,
        formula=base.formula,
        provenance=base.provenance,
        status=base.status,
        reason=base.reason,
    )


def _compute_savings_rate(df: pd.DataFrame, filters: KPIFilters, domain: str = "finance") -> KPIResult:
    inc = _compute_total_income(df, filters, domain)
    bal = _compute_operating_balance(df, filters, domain)
    if inc.status != STATUS_OK or not inc.value or inc.value <= 0:
        return unavailable(
            "savings_rate", "Net Margin / Surplus Rate", UNIT_PERCENT,
            "100 * operating_balance / total_income",
            "positive total income is required to compute surplus rate",
            inc.provenance,
        )
    pct = 100.0 * float(bal.value or 0.0) / float(inc.value)
    return KPIResult(
        key="savings_rate",
        name="Net Margin / Surplus Rate",
        value=round(pct, 2),
        unit=UNIT_PERCENT,
        formula="100 * operating_balance / total_income",
        provenance=bal.provenance,
        status=STATUS_OK,
    )


def _compute_expense_ratio(df: pd.DataFrame, filters: KPIFilters, domain: str = "finance") -> KPIResult:
    if df.empty or "amount" not in df.columns:
        return unavailable(
            "expense_ratio_pct", "Expense Ratio", UNIT_PERCENT,
            "100 * total_expenses / total_income",
            "no numeric 'amount' column present",
            build_provenance(df, pd.Series(False, index=df.index), filters, ["amount"], []),
        )
    amt = pd.to_numeric(df["amount"], errors="coerce")
    inflow, outflow, _ = _classify_direction(df)
    inc = float(amt.loc[amt.notna() & inflow].abs().sum())
    exp = float(amt.loc[amt.notna() & outflow].abs().sum())
    if inc <= 0:
        return unavailable(
            "expense_ratio_pct", "Expense Ratio", UNIT_PERCENT,
            "100 * total_expenses / total_income",
            "positive total income is required to compute expense ratio",
            build_provenance(df, amt.notna(), filters, ["amount", "txn_type"], []),
        )
    return KPIResult(
        key="expense_ratio_pct",
        name="Expense Ratio",
        value=round(100.0 * exp / inc, 2),
        unit=UNIT_PERCENT,
        formula="100 * total_expenses / total_income",
        provenance=build_provenance(df, amt.notna() & (inflow | outflow), filters, ["amount", "txn_type"], []),
        status=STATUS_OK,
    )


def _compute_tax_collected(df: pd.DataFrame, filters: KPIFilters, domain: str = "finance") -> KPIResult:
    currency = _resolve_currency(df)
    tax_col = next((c for c in ("tax", "tax_amount") if c in df.columns), None)
    if df.empty or not tax_col:
        return unavailable(
            "tax_collected", "Total Tax Recorded", currency,
            "sum(tax)",
            "no tax or tax_amount column present",
            build_provenance(df, pd.Series(False, index=df.index), filters, ["tax"], []),
        )
    t_s = pd.to_numeric(df[tax_col], errors="coerce")
    mask = t_s.notna()
    val = float(t_s.loc[mask].sum()) if mask.any() else 0.0
    return KPIResult(
        key="tax_collected",
        name="Total Tax Recorded",
        value=round(val, 2),
        unit=currency,
        formula=f"sum({tax_col})",
        provenance=build_provenance(df, mask, filters, [tax_col], []),
        status=STATUS_OK,
    )


def register(engine, domain: str = "finance") -> None:
    for key, name, unit, defn, fn in (
        ("total_income", "Total Income", UNIT_CURRENCY, "Sum of inflows across sale, receipt, and income rows.", _compute_total_income),
        ("operating_balance", "Operating Balance", UNIT_CURRENCY, "Total inflows minus operating expenses and refunds.", _compute_operating_balance),
        ("ebitda", "EBITDA", UNIT_CURRENCY, "Net inflows minus COGS and operating expenses.", _compute_ebitda),
        ("net_savings", "Net Surplus / Savings", UNIT_CURRENCY, "Retained operating cash surplus.", _compute_net_savings),
        ("savings_rate", "Net Margin / Surplus Rate", UNIT_PERCENT, "Operating surplus as percentage of total income.", _compute_savings_rate),
        ("expense_ratio_pct", "Expense Ratio", UNIT_PERCENT, "Operating expenses as percentage of total income.", _compute_expense_ratio),
        ("tax_collected", "Total Tax Recorded", UNIT_CURRENCY, "Sum of recorded tax/GST/VAT across ledger entries.", _compute_tax_collected),
    ):
        engine.register(
            KPISpec(
                key=key,
                name=name,
                unit=unit,
                definition=defn,
                fn=fn,
                domain=domain,
                tags=("money",) if unit != UNIT_PERCENT else ("ratio",),
            )
        )
