"""Non-blocking analytics review; document ingestion remains independently usable."""
from types import SimpleNamespace
from pathlib import Path
from typing import Any, Dict, List, Optional
import pandas as pd


def _review_ecommerce_frame(frame: pd.DataFrame, mapping: Dict[str, str], path: str) -> Dict[str, Any]:
    from app.schema.normalize import apply_mapping
    options = dict(frame.attrs.get("source_options", {}) or {})
    explicit_kind = options.get("record_kind", "unspecified")
    explicit_grain = options.get("record_grain", "unspecified")

    canonical = apply_mapping(frame, mapping, domain="ecommerce", keep_extras=True)
    mapped_roles = set(mapping.values())
    conversion_failures = list(canonical.attrs.get("conversion_failures", []) or [])
    rejected_from_connector = list(frame.attrs.get("rejected_rows", []) or [])

    # 1. Detect resource & grain
    has_review = bool({"rating", "review_text", "review_id"} & mapped_roles)
    has_order_key = bool({"order_id", "invoice_id", "platform_order_id", "display_number"} & mapped_roles)
    has_line_cols = bool({"line_id", "shopify_line_item_id", "product_sku", "product_name", "product_id", "variant_id"} & mapped_roles)
    has_sale_amt = bool({"sale_amount", "amount", "gross_amount", "net_amount", "order_total_price"} & mapped_roles)
    has_refund_cols = bool({"refund_id", "refund_date", "merchandise_refund_amount", "refund_amount"} & mapped_roles)
    has_inv_obs = bool({"location_id", "location_name", "quantity_type", "observed_at"} & mapped_roles)
    has_catalog_cols = bool({"product_sku", "product_name", "product_id", "variant_id"} & mapped_roles)

    if has_review and not has_order_key and not has_sale_amt:
        detected_resource = "reviews"
        detected_grain = "review"
    elif has_refund_cols and not has_sale_amt and ("refund_id" in mapped_roles or "refund_date" in mapped_roles or "merchandise_refund_amount" in mapped_roles):
        detected_resource = "refunds"
        detected_grain = "refund_line" if has_line_cols else "refund_event"
    elif has_inv_obs and not has_order_key and not has_sale_amt:
        detected_resource = "inventory"
        detected_grain = "inventory_observation"
    elif has_catalog_cols and not has_order_key and not has_sale_amt:
        detected_resource = "catalog"
        detected_grain = "product_variant"
    elif has_order_key or has_sale_amt:
        if has_line_cols:
            detected_resource = "order_lines"
            detected_grain = "order_line"
        else:
            detected_resource = "orders"
            detected_grain = "order_header"
    else:
        detected_resource = explicit_kind if explicit_kind != "unspecified" else "unspecified"
        detected_grain = explicit_grain if explicit_grain != "unspecified" else "unspecified"

    effective_resource = explicit_kind if explicit_kind != "unspecified" else detected_resource
    effective_grain = explicit_grain if explicit_grain != "unspecified" else detected_grain

    # 2. Candidate keys & conflict detection
    candidate_keys: List[Dict[str, Any]] = []
    for key_col in ("platform_order_id", "order_id", "line_id", "refund_id", "variant_id", "product_sku", "review_id"):
        if key_col in canonical.columns:
            non_null = canonical[key_col].dropna().astype(str).str.strip()
            non_null = non_null[non_null != ""]
            total_non_null = int(len(non_null))
            distinct_cnt = int(non_null.nunique())
            candidate_keys.append({
                "field": key_col,
                "non_null_count": total_non_null,
                "distinct_count": distinct_cnt,
                "is_unique": total_non_null == len(canonical) and distinct_cnt == total_non_null and total_non_null > 0,
            })

    issues: List[str] = []
    conflicting_headers = 0
    sku_collisions = 0

    order_key_col = "platform_order_id" if "platform_order_id" in canonical.columns else ("order_id" if "order_id" in canonical.columns else None)
    if order_key_col and effective_grain == "order_header":
        dup_orders = int(canonical[order_key_col].dropna().duplicated().sum())
        if dup_orders > 0:
            conflicting_headers = dup_orders
            issues.append(
                f"Order-header grain has {dup_orders} repeated '{order_key_col}' row(s); confirm order-line grain or deduplicate headers."
            )
    elif order_key_col and effective_grain == "order_line":
        # Check whether header-level attributes conflict within the same order
        header_check_cols = [c for c in ("payment_status", "financial_status", "currency", "order_currency", "customer_id") if c in canonical.columns]
        if header_check_cols:
            store_col = "store_id" if "store_id" in canonical.columns else None
            group_cols = [store_col, order_key_col] if store_col else [order_key_col]
            for _, grp in canonical.groupby(group_cols, dropna=True):
                for hc in header_check_cols:
                    vals = grp[hc].dropna().astype(str).str.strip().unique()
                    if len(vals) > 1:
                        conflicting_headers += 1
                        break
            if conflicting_headers > 0:
                issues.append(f"{conflicting_headers} order(s) have conflicting header statuses/currencies across line rows.")

    if "product_sku" in canonical.columns and ("variant_id" in canonical.columns or "product_name" in canonical.columns):
        id_col = "variant_id" if "variant_id" in canonical.columns else "product_name"
        for sku_val, grp in canonical.dropna(subset=["product_sku"]).groupby("product_sku"):
            distinct_targets = grp[id_col].dropna().astype(str).str.strip().nunique()
            if distinct_targets > 1:
                sku_collisions += 1
        if sku_collisions > 0:
            issues.append(f"{sku_collisions} SKU value(s) map to multiple distinct '{id_col}' records; SKU joins will require variant_id disambiguation.")

    data_cols = [c for c in canonical.columns if c not in ("source_connector", "source_row") and not str(c).startswith("_extra.")]
    duplicate_rows = int(canonical.duplicated(subset=data_cols).sum()) if data_cols and not canonical.empty else 0

    conflict_counts = {
        "duplicate_rows": duplicate_rows,
        "conflicting_headers": conflicting_headers,
        "sku_collisions": sku_collisions,
        "unparseable_values": len(conversion_failures),
    }

    # 3. Column profiles
    column_profiles: Dict[str, Dict[str, Any]] = {}
    for src_col in frame.columns:
        if src_col in ("source_connector", "source_row"):
            continue
        series = frame[src_col]
        non_empty = series.dropna()
        non_empty = non_empty[non_empty.astype(str).str.strip() != ""]
        mapped_target = mapping.get(src_col)
        inferred_type = "string"
        if mapped_target in canonical.columns:
            c_dtype = str(canonical[mapped_target].dtype)
            if "datetime" in c_dtype:
                inferred_type = "datetime"
            elif "float" in c_dtype or "int" in c_dtype:
                inferred_type = "number"
        column_profiles[str(src_col)] = {
            "canonical_field": mapped_target,
            "data_type": inferred_type,
            "null_count": int(len(frame) - len(non_empty)),
            "sample_values": [str(v) for v in non_empty.head(3).tolist()],
        }

    # 4. Missing fields & available metrics
    missing_fields: List[str] = []
    available_metrics: List[str] = []

    if effective_grain in ("order_header", "order_line"):
        if not ({"order_date", "date"} & mapped_roles):
            missing_fields.append("order_date")
        if not ({"order_id", "invoice_id", "platform_order_id"} & mapped_roles):
            missing_fields.append("order_id")
        if not ({"sale_amount", "amount", "gross_amount", "order_total_price"} & mapped_roles):
            missing_fields.append("sale_amount")
        if not missing_fields:
            available_metrics.extend([
                "gmv", "ecommerce_net_sales", "total_orders", "average_order_value_ecom",
            ])
        if {"discount_amount", "discount"} & mapped_roles:
            available_metrics.append("total_discounts_applied")
        if {"shipping_amount", "order_shipping_amount"} & mapped_roles:
            available_metrics.append("total_shipping_ecom")
        if {"tax_amount", "tax"} & mapped_roles:
            available_metrics.append("total_tax_ecom")
        if {"refund_amount", "merchandise_refund_amount", "order_refund_amount"} & mapped_roles:
            available_metrics.extend(["total_refunds_ecom", "refund_rate_pct_ecom", "refunded_order_pct_ecom"])
        if effective_grain == "order_line" and ({"product_sku", "product_name", "product_id"} & mapped_roles):
            available_metrics.extend(["units_sold_by_sku", "top_products_ecom", "avg_items_per_order"])
            if "category" in mapped_roles:
                available_metrics.append("category_revenue_mix_ecom")
            if {"cost_per_item", "cost", "historical_unit_cost"} & mapped_roles:
                available_metrics.extend(["ecom_cogs", "ecom_gross_profit", "ecom_gross_margin_pct"])
        if {"customer_id", "customer_email", "customer_name"} & mapped_roles:
            available_metrics.extend(["unique_customers_count", "repeat_customer_rate_pct"])
        if {"payment_gateway", "payment_method"} & mapped_roles:
            available_metrics.append("payment_gateway_breakdown_ecom")
        if {"fulfillment_status", "payment_status", "financial_status"} & mapped_roles:
            available_metrics.append("order_status_breakdown_ecom")
    elif effective_grain in ("refund_event", "refund_line"):
        if not ({"refund_date", "order_date", "date"} & mapped_roles):
            missing_fields.append("refund_date")
        if not ({"refund_amount", "merchandise_refund_amount", "amount"} & mapped_roles):
            missing_fields.append("refund_amount")
        if not missing_fields:
            available_metrics.extend(["total_refunds_ecom", "merchandise_refunds_ecom", "unallocated_refunds_ecom"])
    elif effective_grain in ("product_variant", "inventory_observation"):
        if not ({"product_sku", "product_name", "product_id", "variant_id"} & mapped_roles):
            missing_fields.append("product_sku")
        if {"stock_qty", "quantity"} & mapped_roles:
            available_metrics.extend(["inventory_velocity_ecom", "slow_moving_skus_count", "sell_through_rate_ecom"])
        if {"cost_per_item", "cost"} & mapped_roles:
            available_metrics.append("catalog_cost_reference")
    elif effective_grain == "review":
        if not ({"rating", "review_text"} & mapped_roles):
            missing_fields.append("rating")
        if "rating" in mapped_roles:
            available_metrics.extend(["review_count_ecom", "avg_customer_rating", "rating_distribution_ecom", "positive_review_share_pct"])

    # 5. Rejected / problematic rows
    rejected_rows: List[Dict[str, Any]] = list(rejected_from_connector)
    for fail in conversion_failures:
        rejected_rows.append({
            "source_row": fail.get("source_row"),
            "field": fail.get("field"),
            "value": fail.get("value"),
            "reason": f"{fail.get('code')}: value '{fail.get('value')}' could not be parsed for '{fail.get('field')}'",
        })

    auto_proceed_safe = (
        effective_grain != "unspecified"
        and len(missing_fields) == 0
        and conflicting_headers == 0
        and len(conversion_failures) == 0
    )

    status = "coverage_checked" if auto_proceed_safe else ("analytics_mapping_incomplete" if missing_fields else "review_required")

    return {
        "status": status,
        "domain": "ecommerce",
        "grain_reviewed": explicit_grain != "unspecified" or effective_grain != "unspecified",
        "detected_resource": effective_resource,
        "detected_grain": effective_grain,
        "candidate_keys": candidate_keys,
        "column_profiles": column_profiles,
        "conflict_counts": conflict_counts,
        "missing_fields": missing_fields,
        "available_metrics": available_metrics,
        "rejected_rows": rejected_rows,
        "auto_proceed_safe": auto_proceed_safe,
        "readiness": {
            "resource": effective_resource,
            "grain": effective_grain,
            "total_rows": len(canonical),
            "rejected_row_count": len(rejected_rows),
            "available_metrics": available_metrics,
            "missing_fields": missing_fields,
        },
        "issues": issues,
        "relationship_review": (
            f"E-commerce {effective_grain} source: joins require verified foreign keys (platform_order_id / variant_id); "
            "ambiguous SKU joins and cross-store display order merges are blocked."
        ),
    }


def review_frame(frame,mapping,path):
    pass


def review_frame(frame, mapping, path, domain: Optional[str] = None):
    eff_domain = (domain or frame.attrs.get("domain") or "").strip().lower()
    if eff_domain == "ecommerce":
        try:
            return _review_ecommerce_frame(frame, mapping, path)
        except ValueError as exc:
            return dict(status="analytics_mapping_incomplete", domain="ecommerce", issues=[str(exc)])
    from app.analytics.capability_files import build_file_dataset,apply_file_kind
    options=frame.attrs.get('source_options',{})
    kind=options.get('record_kind','unspecified')
    if kind=='unspecified':return dict(status='review_required',issues=['Choose a record type to review calculations'])
    try:
        ds=build_file_dataset(frame,mapping,SimpleNamespace(file_path=path,filename=Path(path).name),'preview_only')
        ds=apply_file_kind(ds,kind)
        return dict(status='coverage_checked',grain_reviewed=options.get('record_grain','unspecified')!='unspecified',
                    readiness=ds.evidence['source_readiness'],
                    relationship_review='Flat file: repeated invoice/product identities must have consistent context; cross-file joins are not inferred')
    except ValueError as exc:return dict(status='analytics_mapping_incomplete',issues=[str(exc)])
