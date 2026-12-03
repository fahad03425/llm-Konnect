# Module 6.3 (Part A) — Schema Mapping, Normalization & Domain Packs

The Schema Mapping module provides a **domain-agnostic, 100% deterministic, zero-LLM engine** to map arbitrary raw columns from CSV, Excel, JSON, SQL, Shopify, or Tally sources to canonical fields and normalized types.

> **Related Docs**: See [VALIDATION.md](VALIDATION.md) for post-mapping validation rules and [SCHEMA_MAPPING_AND_VALIDATION_MODULE.md](SCHEMA_MAPPING_AND_VALIDATION_MODULE.md) for the end-to-end review & confirmation workflow.

---

## 1. File Map (`backend/app/schema/`)

| File | Responsibility |
|---|---|
| `schema/canonical.py` | Core domain-agnostic canonical field definitions (`date`, `amount`, `cost`, `quantity`, `unit_price`, `category`, `product_id`, `supplier_id`, `customer_id`, `invoice_id`, `txn_type`) & table-kind detection |
| `schema/domain.py` | `DomainPack` ABC and global `registry` (`available_domains()`, `get_domain_details()`, `get(name)`) |
| `schema/pharmacy.py` | `PharmacyDomainPack` — pharmacy extra fields (`expiry_date`, `batch_no`, `mrp`, `drap_reg_no`, `generic_name`, `manufacturer`, `rack_location`), Urdu/English synonyms, pharmacy evidence gate, pharmacy validation & `report_sections = ["expiry_risk"]` |
| `schema/ecommerce.py` | `EcommerceDomainPack` — e-commerce extra fields (`order_date`, `sale_amount`, `sku`, `channel`, `shipping_cost`, `refund_amount`, `rating`), Excel-serial-date + UTC handling, core `date`/`amount` aliases |
| `schema/finance.py` & `home_finance.py` | Canonical financial column resolution for KPIs and Home Overview v2 materialization |
| `schema/mapper.py` | `suggest_mapping()` — deterministic exact match, domain synonym lookup, fuzzy match, and value-sniffing heuristics returning a JSON-serializable `MappingProposal` |
| `schema/normalize.py` | `apply_mapping()` — renames mapped columns, preserves unmapped columns as `_extra.<name>` (`keep_extras=True`), coerces money/dates/Urdu digits, and records conversion failures in diagnostic metadata |
| `schema/profile.py` | Scoped profile persistence (`backend/data/storage/`) keyed by domain + source identity (file path+sheet, network store/resource without credentials, or SQL connection digest + table) |
| `schema/relational_review.py` | Multi-table relational schema signature, confirmed role/link profiles (`headers`, `lines`, `purchase_headers`, `suppliers`, `products`), used by both offline analytics and `dynamic_sql_analyst._role_hints_for_db()` |
| `schema/file_analytics_review.py` | Per-file analytics review & confirmation workflow (`desktop/src/components/connect/FileAnalyticsReview.tsx`) |
| `schema/source_contract.py` & `source_domain.py` | Source readiness contracts and domain-evidence checks preventing cross-domain contamination |

---

## 2. Pipeline Boundaries

1. **Connectors (`app/connectors/`)** read raw DataFrames + `source_row` / `source_connector` with **no** type coercion or header matching.
2. **Schema Mapping (`app/schema/mapper.py` & `normalize.py`)** proposes mappings, persists user-confirmed profiles, renames columns, and normalizes types deterministically.
3. **Validation (`app/schema/validate.py`)** runs vectorized core + domain rules and produces a usability verdict (`usable`, `usable_with_warnings`, `not_usable`) before KB ingestion.

---

## 3. Adding a New Domain Pack (e.g., `grocery`)

Do **not** modify `mapper.py` or `canonical.py`:
1. Create `backend/app/schema/grocery.py` subclassing `DomainPack`.
2. Implement `name`, `extra_fields`, `header_synonyms`, `report_sections`, and `validate_dataframe()` / `validate_row()`.
3. Register at module bottom: `registry.register(GroceryDomainPack())`.
4. Import the module in `backend/app/schema/__init__.py` so it registers on FastAPI startup (`app/main.py` imports `app.schema`).
