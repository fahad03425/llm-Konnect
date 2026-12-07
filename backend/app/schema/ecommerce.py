from typing import Dict, List, Any, Optional
import datetime
import pandas as pd

from app.schema.domain import DomainPack, Problem, registry


class EcommerceDomainPack(DomainPack):
    """
    E-commerce Store Domain Pack.
    Provides standard entity modeling, synonyms, validation rules, and
    text generation for online stores (Shopify, WooCommerce, Amazon, Stripe, POS).
    Supports multi-grain canonical data: order header, order line, refund event/allocation,
    product/variant catalog, inventory observation, and review.
    """

    @property
    def name(self) -> str:
        return "ecommerce"

    @property
    def extra_fields(self) -> List[str]:
        return [
            # Core e-commerce fields (preserved)
            "order_id", "product_sku", "product_name", "category",
            "sale_amount", "gross_amount", "net_amount", "discount_amount", "discount_pct",
            "discounted_unit_price", "shipping_cost", "reported_profit",
            "reported_gross_profit", "reported_net_profit", "margin_pct",
            "customer_country", "traffic_source", "is_returned",
            "refund_amount", "shipping_amount", "tax_amount",
            "cost_per_item", "unit_price", "quantity",
            "customer_id", "customer_name", "customer_email",
            "shipping_city", "shipping_country", "payment_gateway",
            "payment_status", "fulfillment_status", "rating", "review_text",
            "order_date",
            # Multi-grain canonical extensions
            "store_id", "platform_order_id", "display_number", "line_id",
            "shopify_line_item_id", "platform_product_id", "variant_id",
            "variant_title", "barcode", "vendor", "product_type", "tags", "status",
            "processed_at", "cancelled_at", "updated_at",
            "is_test",
            "currency", "order_currency", "presentment_currency",
            "presentment_amount", "presentment_total_price", "presentment_unit_price",
            "order_total_price", "order_subtotal_price", "order_total_discounts",
            "order_total_shipping", "order_total_tax", "order_shipping_amount",
            "order_refund_amount",
            "refund_id", "refund_line_id", "refund_date", "refund_status",
            "merchandise_refund_amount", "shipping_refund_amount",
            "tax_refund_amount", "unallocated_order_refund_amount",
            "refunded_qty", "refund_restock_type",
            "historical_unit_cost", "cost_observed_at", "compare_at_price",
            "stock_qty", "location_id", "location_name", "quantity_type", "observed_at",
            "review_id", "review_date", "review_provider", "linkage_status",
            "record_grain", "store_timezone",
        ]

    @property
    def searchable_fields(self) -> List[str]:
        return [
            "store_id", "order_id", "display_number", "platform_order_id",
            "product_sku", "product_name", "variant_id", "variant_title",
            "category", "vendor", "customer_id", "customer_name", "customer_email",
            "shipping_city", "shipping_country", "payment_gateway",
            "payment_status", "financial_status", "fulfillment_status",
            "refund_id", "location_name", "review_id", "review_text",
        ]

    @property
    def filter_metadata_fields(self) -> List[str]:
        # Keep only non-sensitive structural/status filters in plaintext Chroma
        # metadata; financial figures and order/SKU/customer IDs live encrypted
        # inside `record_json` (with keyed blind indexes for exact ID lookups).
        return [
            "store_id", "payment_status", "financial_status",
            "fulfillment_status", "category", "currency",
            "order_currency", "record_grain",
        ]

    @property
    def header_synonyms(self) -> Dict[str, List[str]]:
        return {
            "store_id": [
                "store_id", "shop_name", "shop_id", "store", "store_name",
                "shop_domain", "merchant_id",
            ],
            "platform_order_id": [
                "platform_order_id", "shopify_order_id", "order_gid", "external_order_id",
            ],
            "display_number": [
                "display_number", "order_display_number",
            ],
            "order_id": [
                "order_id", "order_no", "order_number", "order_name",
                "name", "transaction_id", "receipt_id", "invoice_no",
            ],
            "line_id": [
                "line_id", "line_item_id", "lineitem_id", "order_line_id",
                "shopify_line_item_id",
            ],
            "order_date": [
                "order_date", "date", "created_at", "order_timestamp",
                "order_time", "processed_at", "timestamp", "datetime",
                "transaction_date", "sale_date", "sales_date", "invoice_date",
                "purchase_date", "start_date", "campaign_date", "session_date",
            ],
            "processed_at": [
                "processed_at", "paid_at", "settled_at",
            ],
            "cancelled_at": [
                "cancelled_at", "canceled_at", "voided_at",
            ],
            "product_sku": [
                "product_sku", "sku", "lineitem_sku", "item_code",
                "product_code", "variant_sku", "barcode",
            ],
            "product_name": [
                "product_name", "title", "product_title", "lineitem_name",
                "item_name", "item_description", "description",
            ],
            "variant_id": [
                "variant_id", "shopify_variant_id", "variant_gid", "product_variant_id",
            ],
            "variant_title": [
                "variant_title", "variant_name", "option_title",
            ],
            "platform_product_id": [
                "platform_product_id", "shopify_product_id", "product_gid",
            ],
            "category": [
                "category", "product_type", "type", "department",
                "collection", "tag", "product_category",
            ],
            "vendor": [
                "vendor", "brand", "manufacturer", "supplier",
                "supplier_name", "vendor_name", "brand_name",
            ],
            "sale_amount": [
                "sale_amount", "total", "total_price", "amount",
                "total_amount", "order_amount", "sales_amount", "line_amount",
                "invoice_total", "invoice_amount", "billed_amount", "revenue_generated",
                "revenue", "sales_revenue", "line_revenue", "order_revenue",
                "lineitem_price", "total_sales", "line_total",
            ],
            "gross_amount": [
                "gross_amount", "subtotal", "subtotal_price", "sub_total",
                "base_amount", "undiscounted_subtotal", "pre_discount_amount",
                "gross_sales", "gross_revenue", "gross_line_amount",
            ],
            "net_amount": [
                "net_amount", "net_sales", "net_payment", "settlement_amount",
                "net_total",
            ],
            "order_total_price": [
                "order_total_price", "order_total", "header_total", "grand_total",
            ],
            "discount_amount": [
                "discount_amount", "discount", "total_discounts", "coupon_discount",
                "voucher_discount", "promo_discount", "allocated_discount",
            ],
            "discount_pct": [
                "discount_percent", "discount_percentage", "percent_discount",
                "percentage_discount", "discount_rate_pct", "promo_discount_pct",
                "promotion_percent", "markdown_percent", "percent_off", "pct_off",
            ],
            "discounted_unit_price": [
                "discounted_price", "discount_price", "price_after_discount",
                "unit_price_after_discount", "net_unit_price", "sale_unit_price",
                "effective_unit_price", "unit_selling_price_after_discount",
            ],
            "shipping_cost": [
                "delivery_cost", "freight_cost", "postage_cost", "carrier_cost",
                "shipping_expense", "fulfillment_shipping_cost", "cost_of_shipping",
            ],
            "reported_profit": ["profit", "profit_amount", "reported_profit_amount", "order_profit", "line_profit"],
            "reported_gross_profit": ["gross_profit", "gross_profit_amount", "gross_earnings"],
            "reported_net_profit": ["net_profit", "net_profit_amount", "net_earnings"],
            "margin_pct": ["margin_percent", "profit_margin_pct", "gross_margin_pct", "gross_margin_percent"],
            "customer_country": ["buyer_country", "client_country", "customer_country_code", "buyer_country_code"],
            "traffic_source": [
                "acquisition_source", "marketing_source", "utm_source",
                "referral_source", "visit_source", "channel", "marketing_channel",
            ],
            "is_returned": ["returned", "return_flag", "returned_flag", "item_returned", "order_returned"],
            "refund_amount": [
                "refund_amount", "refunds", "refunded_amount", "return_amount",
                "credit_note_amount",
            ],
            "merchandise_refund_amount": [
                "merchandise_refund_amount", "merchandise_refund", "item_refund_amount",
                "line_refund_amount", "refund_subtotal",
            ],
            "shipping_refund_amount": [
                "shipping_refund_amount", "shipping_refund", "refunded_shipping",
            ],
            "tax_refund_amount": [
                "tax_refund_amount", "tax_refund", "refunded_tax",
            ],
            "unallocated_order_refund_amount": [
                "unallocated_order_refund_amount", "unallocated_refund_amount",
                "unallocated_refund", "order_adjustment_refund",
            ],
            "refund_id": [
                "refund_id", "refund_event_id", "return_id", "credit_note_id",
            ],
            "refund_line_id": [
                "refund_line_id", "refund_line_item_id", "return_line_id",
            ],
            "refund_date": [
                "refund_date", "refunded_at", "refund_timestamp", "return_date",
            ],
            "refund_status": [
                "refund_status", "refund_state", "return_status",
            ],
            "refunded_qty": [
                "refunded_qty", "refund_quantity", "returned_qty", "returned_quantity",
            ],
            "refund_restock_type": [
                "refund_restock_type", "restock_type", "restock_action",
            ],
            "shipping_amount": [
                "shipping_amount", "shipping_fee", "shipping_price",
                "shipping_charges", "shipping_charge", "delivery_fee", "freight_charge", "freight",
            ],
            "tax_amount": [
                "tax_amount", "tax", "total_tax", "vat", "gst",
            ],
            "cost_per_item": [
                "cost_per_item", "cost", "cogs", "unit_cost", "cost_price",
                "purchase_price", "supplier_price",
            ],
            "historical_unit_cost": [
                "historical_unit_cost", "historical_cost", "order_time_unit_cost",
            ],
            "cost_observed_at": [
                "cost_observed_at", "cost_updated_at", "cost_timestamp",
            ],
            "unit_price": [
                "unit_price", "price", "variant_price", "rate", "selling_price",
                "product_price", "item_price", "price_per_unit", "unit_selling_price",
                "undiscounted_unit_price", "price_before_discount", "original_unit_price",

            ],
            "compare_at_price": [
                "compare_at_price", "compare_price", "msrp", "list_price",
            ],
            "quantity": [
                "quantity", "qty", "lineitem_quantity", "units", "items_count", "sold_qty",
            ],
            "stock_qty": [
                "stock_qty", "stock_quantity", "inventory_quantity", "available_qty",
                "available_stock", "on_hand_qty", "qty_on_hand", "quantity_on_hand",
                "current_stock", "stock_on_hand", "inventory_level", "stock",
            ],
            "location_id": [
                "location_id", "warehouse_id", "fulfillment_location_id",
            ],
            "location_name": [
                "location_name", "location", "warehouse", "warehouse_name",
                "warehouse_location", "store_location", "storage_location",
            ],
            "quantity_type": [
                "quantity_type", "inventory_state", "stock_type",
            ],
            "observed_at": [
                "observed_at", "inventory_observed_at", "snapshot_time", "as_of_date",
            ],
            "currency": [
                "currency", "currency_code", "shop_currency", "order_currency",
            ],
            "presentment_currency": [
                "presentment_currency", "presentment_currency_code", "customer_currency",
            ],
            "presentment_amount": [
                "presentment_amount", "presentment_total", "presentment_total_price",
            ],
            "customer_id": [
                "customer_id", "user_id", "buyer_id", "client_id", "account_id",
            ],
            "customer_name": [
                "customer_name", "billing_name", "shipping_name", "customer",
                "buyer_name", "client_name",
            ],
            "customer_email": [
                "customer_email", "email", "billing_email", "buyer_email",
                "contact_email",
            ],
            "shipping_city": [
                "shipping_city", "city", "delivery_city", "destination_city",
                "shipping_address_city",
            ],
            "shipping_country": [
                "shipping_country", "country", "shipping_address_country", "region",
            ],
            "payment_gateway": [
                "payment_gateway", "gateway", "payment_method", "source_name",
                "processor",
            ],
            "payment_status": [
                "payment_status", "financial_status", "display_financial_status", "payment_state", "paid",
            ],
            "fulfillment_status": [
                "fulfillment_status", "shipping_status", "status", "delivery_status",
                "order_status", "display_fulfillment_status",
            ],
            "is_test": [
                "is_test", "test", "test_order",
            ],
            "review_id": [
                "review_id", "feedback_id",
            ],
            "review_date": [
                "review_date", "reviewed_at", "review_timestamp",
            ],
            "review_provider": [
                "review_provider", "review_source", "review_app",
            ],
            "rating": [
                "rating", "score", "review_rating", "stars",
            ],
            "review_text": [
                "review_text", "review", "comment", "feedback", "body"
            ]
        }

    @property
    def kpi_question_rules(self) -> List[tuple]:
        """
        E-commerce question vocabulary for the chatbot's numeric route.
        Delegates lazily to the domain pack so no domain vocabulary leaks into KPI engine core.
        """
        try:
            from app.analytics.domains.ecommerce import ECOMMERCE_QUESTION_RULES
            return list(ECOMMERCE_QUESTION_RULES)
        except ImportError:
            return []

    @property
    def report_sections(self) -> List[str]:
        return [
            "ecommerce_financials",
            "order_velocity",
            "product_profitability",
            "refund_risk",
            "customer_retention",
        ]

    def register_kpis(self, engine) -> None:
        """
        Attach the E-Commerce domain KPIs to the KPI engine lazily.
        """
        try:
            from app.analytics.domains.ecommerce import register as register_ecommerce_kpis
            register_ecommerce_kpis(engine, domain=self.name)
        except ImportError:
            pass

    def row_to_text(self, row: dict) -> str:
        """
        Convert a canonical row into an explicit, labeled sentence for semantic search and RAG.
        """
        def safe_str(val):
            return str(val).strip() if pd.notna(val) and str(val).strip() != "" else None

        curr = safe_str(row.get("currency")) or safe_str(row.get("order_currency"))
        money_prefix = f"{curr} " if curr else "$"

        order_val = safe_str(row.get("order_id")) or safe_str(row.get("display_number"))
        order_prefix = "" if (order_val and order_val.startswith("#")) else "#"

        fields = [
            ("store_id", "Store", ""),
            ("order_id", "Order", order_prefix),
            ("platform_order_id", "Platform Order ID", ""),
            ("order_date", "Date", ""),
            ("product_name", "Product", ""),
            ("variant_title", "Variant", ""),
            ("product_sku", "SKU", ""),
            ("variant_id", "Variant ID", ""),
            ("category", "Category", ""),
            ("quantity", "Qty", ""),
            ("stock_qty", "Stock Qty", ""),
            ("location_name", "Location", ""),
            ("unit_price", "Unit Price", money_prefix),
            ("sale_amount", "Total", money_prefix),
            ("cost_per_item", "Cost", money_prefix),
            ("discount_amount", "Discount", money_prefix),
            ("refund_amount", "Refund", money_prefix),
            ("refund_id", "Refund ID", ""),
            ("refund_date", "Refund Date", ""),
            ("customer_name", "Customer", ""),
            ("customer_email", "Email", ""),
            ("shipping_city", "City", ""),
            ("payment_gateway", "Gateway", ""),
            ("payment_status", "Payment", ""),
            ("fulfillment_status", "Fulfillment", ""),
            ("review_id", "Review ID", ""),
            ("rating", "Rating", "★"),
            ("review_text", "Review", ""),
        ]

        parts = []
        for key, label, prefix in fields:
            val = safe_str(row.get(key))
            if val:
                parts.append(f"{label}: {prefix}{val}")

        sentence = ". ".join(parts)
        if sentence and not sentence.endswith("."):
            sentence += "."
        return sentence or "Empty e-commerce record."

    def validate_row(self, row: dict, row_idx: int) -> List[Problem]:
        """
        Domain-specific validation checks for e-commerce records.
        """
        problems = []

        # Validate sale amount / unit price
        sale_amt = row.get("sale_amount")
        if pd.notna(sale_amt) and str(sale_amt).strip() == "":
            sale_amt = None
        if pd.notna(sale_amt):
            try:
                amt_val = float(sale_amt)
                if amt_val < 0:
                    problems.append(Problem(
                        severity="warning", code="NEGATIVE_SALE_AMOUNT",
                        field="sale_amount",
                        row_index=row_idx,
                        message=f"Negative sale amount ({amt_val}) on non-refund record"
                    ))
            except (ValueError, TypeError):
                problems.append(Problem(
                    severity="error", code="UNPARSEABLE_NUMBER",
                    field="sale_amount",
                    row_index=row_idx,
                    message="Invalid numeric format for sale_amount"
                ))

        # Validate rating if present
        rating = row.get("rating")
        if pd.notna(rating) and str(rating).strip() == "":
            rating = None
        if pd.notna(rating):
            try:
                r_val = float(rating)
                if r_val < 1 or r_val > 5:
                    problems.append(Problem(
                        severity="warning", code="INVALID_RATING",
                        field="rating",
                        row_index=row_idx,
                        message=f"Review rating {r_val} outside expected 1-5 range"
                    ))
            except (ValueError, TypeError):
                problems.append(Problem(
                    severity="warning", code="INVALID_RATING",
                    field="rating",
                    row_index=row_idx,
                    message=f"Review rating '{rating}' is not numeric"
                ))

        return problems


# Automatically register the Ecommerce domain pack
registry.register(EcommerceDomainPack())
