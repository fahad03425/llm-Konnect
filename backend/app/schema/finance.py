from typing import Dict, List
import pandas as pd
from app.schema.domain import DomainPack, registry


class FinanceDomainPack(DomainPack):
    """General SME Finance, Bookkeeping & Tally Accounting Domain Pack."""

    @property
    def name(self) -> str:
        return "finance"

    @property
    def extra_fields(self) -> List[str]:
        return [
            "transaction_id", "account_name", "account_number", "category",
            "transaction_type", "amount", "currency", "vendor_customer",
            "invoice_number", "payment_method", "tax_amount", "status",
            "transaction_date", "voucher_type", "opening_balance",
            "closing_balance", "source_ref", "narration", "cost_center",
        ]

    @property
    def searchable_fields(self) -> List[str]:
        return [
            "transaction_id", "invoice_id", "invoice_number", "account_name",
            "category", "txn_type", "transaction_type", "voucher_type",
            "vendor_customer", "customer_id", "supplier_id", "description",
            "narration", "payment_method", "status",
        ]

    @property
    def filter_metadata_fields(self) -> List[str]:
        # Only non-sensitive categorical/structural fields in plaintext Chroma metadata;
        # financial amounts, party names, and IDs are AES-256-GCM encrypted in `record_json`
        # and indexed via vault-keyed HMAC blind indexes.
        return [
            "txn_type", "transaction_type", "category", "status",
            "payment_method", "voucher_type", "currency",
        ]

    @property
    def kpi_question_rules(self) -> List[tuple]:
        from app.analytics.domains.finance import FINANCE_QUESTION_RULES
        return list(FINANCE_QUESTION_RULES)

    def register_kpis(self, engine) -> None:
        from app.analytics.domains.finance import register as register_finance_kpis
        register_finance_kpis(engine, domain=self.name)

    @property
    def header_synonyms(self) -> Dict[str, List[str]]:
        return {
            "date": [
                "date", "transaction_date", "txn_date", "entry_date",
                "posting_date", "voucher_date", "invoice_date", "bill_date",
            ],
            "invoice_id": [
                "invoice_id", "invoice_no", "invoice_number", "bill_no",
                "voucher_number", "voucher_no", "ref_no", "doc_no",
            ],
            "transaction_id": [
                "transaction_id", "txn_id", "id", "reference_no", "ledger_entry_id",
            ],
            "account_name": [
                "account_name", "account", "ledger", "ledger_name",
                "bank_account", "account_title", "gl_account",
            ],
            "account_number": [
                "account_number", "account_no", "gl_code", "account_code",
            ],
            "category": [
                "category", "expense_type", "income_type", "ledger_group",
                "classification", "department", "account_group", "parent",
            ],
            "txn_type": [
                "txn_type", "transaction_type", "type", "vouchertypename",
                "voucher_type", "credit_debit", "direction", "dr_cr", "entry_type",
            ],
            "amount": [
                "amount", "value", "net_amount", "total", "sum",
                "debit", "credit", "gross_amount", "voucher_amount",
            ],
            "cost": [
                "cost", "cogs", "cost_of_sales", "direct_cost", "purchase_cost",
            ],
            "tax": [
                "tax", "tax_amount", "vat", "gst", "sales_tax", "withholding_tax",
            ],
            "discount": [
                "discount", "discount_amount", "rebate",
            ],
            "currency": [
                "currency", "curr", "currency_code",
            ],
            "customer_id": [
                "customer_id", "customer", "client_name", "client_id", "payer",
            ],
            "supplier_id": [
                "supplier_id", "supplier", "vendor", "vendor_name", "payee",
            ],
            "vendor_customer": [
                "vendor_customer", "party", "partyledgername", "party_ledger_name",
                "counterparty",
            ],
            "description": [
                "description", "narration", "memo", "particulars", "remarks", "notes",
            ],
            "payment_method": [
                "payment_method", "mode", "payment_mode", "cash_bank", "settlement_mode",
            ],
            "status": [
                "status", "state", "cleared", "reconciled", "payment_status",
            ],
            "opening_balance": [
                "opening_balance", "openingbalance",
            ],
            "closing_balance": [
                "closing_balance", "closingbalance",
            ],
        }

    def row_to_text(self, row: dict) -> str:
        def safe_str(val):
            return str(val).strip() if pd.notna(val) and str(val).strip() != "" else None

        fields = [
            ("txn_type", "Type", ""),
            ("transaction_type", "Entry Type", ""),
            ("date", "Date", ""),
            ("transaction_date", "Transaction Date", ""),
            ("invoice_id", "Invoice", "#"),
            ("invoice_number", "Invoice Ref", "#"),
            ("transaction_id", "Txn ID", "#"),
            ("account_name", "Account", ""),
            ("category", "Category", ""),
            ("amount", "Amount", ""),
            ("cost", "COGS", ""),
            ("tax", "Tax", ""),
            ("vendor_customer", "Party", ""),
            ("customer_id", "Customer", ""),
            ("supplier_id", "Supplier", ""),
            ("payment_method", "Payment Mode", ""),
            ("description", "Narration", ""),
            ("status", "Status", ""),
        ]

        parts = []
        seen_labels = set()
        for key, label, prefix in fields:
            val = safe_str(row.get(key))
            if val and label not in seen_labels:
                if key in ("txn_type", "transaction_type"):
                    val = val.capitalize()
                parts.append(f"{label}: {prefix}{val}")
                seen_labels.add(label)

        if not parts:
            return "Empty financial record."
        sentence = ". ".join(parts)
        if not sentence.endswith("."):
            sentence += "."
        return sentence


# Automatically register
registry.register(FinanceDomainPack())
