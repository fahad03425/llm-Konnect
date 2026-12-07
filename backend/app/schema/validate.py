import pandas as pd
from typing import List, Dict, Any, Optional, Tuple

from app.schema.domain import Problem, ValidationReport, CleaningSummary, get_domain_pack
from app.schema.canonical import validate_core_dataframe


def validate(
    canonical_df: pd.DataFrame, 
    domain: Optional[str] = None, 
    table_kind: str = "auto"
) -> ValidationReport:
    """
    Module 6.3 (Part B) - Data Validation.
    Executes core domain-agnostic rules and active domain pack rules over a canonical DataFrame.

    Returns a structured, serializable ValidationReport containing problems, table stats, and a verdict.
    Does NOT call any LLM or external networks. Deterministic and vectorized.
    """
    if not isinstance(canonical_df, pd.DataFrame):
        raise ValueError("canonical_df must be a pandas DataFrame")

    problems: List[Problem] = []
    for failure in canonical_df.attrs.get('conversion_failures', []):
        problems.append(
            Problem(
                severity='error' if failure['code'] == 'UNPARSEABLE_DATE' else 'warning',
                code=failure['code'],
                field=failure['field'],
                message=f"Original value could not be converted: {failure['value']}",
                row_refs=[failure['source_row']],
                sample=[failure['value']],
            )
        )

    try:
        domain_pack = get_domain_pack(domain)
    except ValueError:
        domain_pack = None

    # 1. Core rules
    core_frame = canonical_df
    if domain == 'ecommerce':
        core_frame = canonical_df.copy()
        has_review_cols = any(c in canonical_df.columns for c in ('rating', 'review_text', 'review_id'))
        has_order_cols = any(c in canonical_df.columns for c in ('order_id', 'platform_order_id', 'sale_amount', 'order_total_price'))
        has_refund_cols = any(c in canonical_df.columns for c in ('refund_id', 'refund_amount', 'merchandise_refund_amount'))
        has_catalog_cols = any(c in canonical_df.columns for c in ('product_sku', 'product_name', 'variant_id', 'stock_qty'))

        for date_alias in ('order_date', 'refund_date', 'review_date', 'observed_at'):
            if 'date' not in core_frame and date_alias in core_frame:
                core_frame['date'] = core_frame[date_alias]
                break
        for amt_alias in ('sale_amount', 'order_total_price', 'gross_amount', 'net_amount', 'refund_amount', 'merchandise_refund_amount', 'order_subtotal_price', 'order_refund_amount'):
            if 'amount' not in core_frame and amt_alias in core_frame:
                core_frame['amount'] = core_frame[amt_alias]
                break
        if 'amount' not in core_frame and 'quantity' in core_frame and 'unit_price' in core_frame:
            q_num = pd.to_numeric(core_frame['quantity'], errors='coerce')
            p_num = pd.to_numeric(core_frame['unit_price'], errors='coerce')
            if (q_num.notna() & p_num.notna()).any():
                core_frame['amount'] = q_num * p_num
        for prod_alias in ('product_sku', 'product_name', 'variant_id', 'review_id'):
            if 'product_id' not in core_frame and prod_alias in core_frame:
                core_frame['product_id'] = core_frame[prod_alias]
                break
        if 'description' not in core_frame and 'product_name' in core_frame:
            core_frame['description'] = core_frame['product_name']

        has_money_cols = any(
            c in core_frame for c in (
                'amount', 'sale_amount', 'order_total_price', 'gross_amount',
                'net_amount', 'refund_amount', 'merchandise_refund_amount',
                'order_subtotal_price', 'order_refund_amount',
            )
        )
        if table_kind == 'auto':
            if has_review_cols and not has_order_cols:
                table_kind = 'inventory'
                if 'product_id' not in core_frame:
                    core_frame['product_id'] = core_frame.get('review_text')
            elif has_catalog_cols and not has_order_cols and not has_refund_cols:
                table_kind = 'inventory'
            elif has_money_cols:
                table_kind = 'transactions'
            elif not has_money_cols:
                table_kind = 'auto'

    core_problems = validate_core_dataframe(core_frame, table_kind=table_kind)
    problems.extend(core_problems)

    # 2. Domain pack rules
    if domain_pack:
        domain_problems = domain_pack.validate_dataframe(canonical_df)
        problems.extend(domain_problems)

    # 3. Calculate summary statistics
    total_rows = len(canonical_df)

    error_row_set = set()
    warning_row_set = set()

    for p in problems:
        if p.severity == "error":
            error_row_set.update(p.row_refs)
        elif p.severity == "warning":
            warning_row_set.update(p.row_refs)

    error_rows = len(error_row_set)
    warning_rows = len(warning_row_set)

    # Calculate null counts per field
    null_counts: Dict[str, int] = {}
    for col in canonical_df.columns:
        if col not in ("source_connector", "source_row") and not str(col).startswith("Unnamed:"):
            s = canonical_df[col]
            null_c = int((s.isna() | (s.astype(str).str.strip() == "") | (s.astype(str) == "nan")).sum())
            null_counts[str(col)] = null_c

    if total_rows == 0 or any(p.severity == 'error' and not p.row_refs for p in problems):
        verdict = "not_usable"
    elif error_rows > 0 and (error_rows / total_rows) > 0.20:
        verdict = "not_usable"
    elif error_rows > 0 or warning_rows > 0:
        verdict = "usable_with_warnings"
    else:
        verdict = "usable"

    return ValidationReport(
        total_rows=total_rows,
        error_rows=error_rows,
        warning_rows=warning_rows,
        null_counts=null_counts,
        verdict=verdict,
        problems=problems
    )


def clean(
    canonical_df: pd.DataFrame, 
    options: Optional[Dict[str, Any]] = None
) -> Tuple[pd.DataFrame, CleaningSummary]:
    """
    Module 6.3 (Part B) - Optional Opt-In Data Cleaning.
    """
    if not isinstance(canonical_df, pd.DataFrame):
        raise ValueError("canonical_df must be a pandas DataFrame")

    opts = {
        "drop_empty": True,
        "trim_whitespace": True,
        "drop_duplicates": False
    }
    if options:
        opts.update(options)

    df = canonical_df.copy()
    original_rows = len(df)
    details: List[str] = []
    whitespace_trimmed_cells = 0
    empty_rows_dropped = 0
    duplicate_rows_dropped = 0

    if opts.get("trim_whitespace"):
        for col in df.columns:
            if col in ("source_connector", "source_row"):
                continue
            if df[col].dtype == object or isinstance(df[col].dtype, pd.StringDtype):
                is_str_mask = df[col].notna()
                if not is_str_mask.any():
                    continue
                s_str = df.loc[is_str_mask, col].astype(str)
                s_trimmed = s_str.str.strip()
                diff_idx = s_str.index[s_str.values != s_trimmed.values]
                cell_diff = len(diff_idx)
                if cell_diff > 0:
                    whitespace_trimmed_cells += cell_diff
                    df.loc[diff_idx, col] = s_trimmed.loc[diff_idx]

        if whitespace_trimmed_cells > 0:
            details.append(f"Trimmed leading/trailing whitespace in {whitespace_trimmed_cells} cell(s)")

    if opts.get("drop_empty"):
        data_cols = [
            c for c in df.columns 
            if c not in ("source_connector", "source_row") 
            and not str(c).startswith("Unnamed:")
            and not str(c).startswith("_extra.")
        ]
        if data_cols:
            empty_mask = df[data_cols].apply(
                lambda col: col.isna() | (col.astype(str).str.strip() == "") | (col.astype(str) == "nan")
            ).all(axis=1)

            empty_rows_dropped = int(empty_mask.sum())
            if empty_rows_dropped > 0:
                df = df[~empty_mask].copy()
                details.append(f"Dropped {empty_rows_dropped} completely empty row(s)")

    if opts.get("drop_duplicates"):
        data_cols = [
            c for c in df.columns 
            if c not in ("source_connector", "source_row") 
            and not str(c).startswith("Unnamed:")
            and not str(c).startswith("_extra.")
        ]
        if data_cols:
            before_dup = len(df)
            df = df.drop_duplicates(subset=data_cols, keep="first").copy()
            duplicate_rows_dropped = before_dup - len(df)
            if duplicate_rows_dropped > 0:
                details.append(f"Dropped {duplicate_rows_dropped} exact duplicate row(s)")

    cleaned_rows = len(df)
    rows_dropped = original_rows - cleaned_rows

    summary = CleaningSummary(
        original_rows=original_rows,
        cleaned_rows=cleaned_rows,
        rows_dropped=rows_dropped,
        empty_rows_dropped=empty_rows_dropped,
        duplicate_rows_dropped=duplicate_rows_dropped,
        whitespace_trimmed_cells=whitespace_trimmed_cells,
        details=details
    )

    return df, summary
