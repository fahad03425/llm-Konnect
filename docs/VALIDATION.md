# Module 6.3 (Part B) — Data Validation & Cleaning

Validation is **deterministic, rule-based, vectorized (pandas), and 100% offline**. It operates on the canonical post-mapping DataFrame produced by `apply_mapping()` (`backend/app/schema/normalize.py`) before any data enters the Knowledge Base or Analytics engine.

- **Core Implementation**: `backend/app/schema/validate.py` (`validate()`, `clean()`, `ValidationReport`)
- **Domain Rules**: `backend/app/schema/pharmacy.py`, `backend/app/schema/ecommerce.py`
- **API Entry Points**: `backend/app/api/files.py` (file upload/validate/clean/import), `backend/app/api/kb.py` (`POST /api/kb/ingest-database`)

---

## 1. Rule Codes, Severities & Descriptions

### Core Domain-Agnostic Rules (`canonical.py` / `validate.py`)
Core validation contains **zero** industry-specific vocabulary.

| Code | Severity | Description |
| :--- | :--- | :--- |
| `EMPTY_ROW` | `error` | All canonical data fields are missing or empty string. |
| `MISSING_REQUIRED_FIELD` | `error` | Required transaction fields (`date`, `amount`) or inventory fields (`product_id`/`description`) are missing. |
| `UNPARSEABLE_DATE` | `error` | Date field contains an unparseable timestamp string (original raw value retained in conversion diagnostics). |
| `DUPLICATE_ROW` | `warning` | Exact duplicate record detected across canonical data fields. |
| `INVALID_DATE_RANGE` | `warning` | Date is in the future (> today + 1 day) or older than 1990. |
| `NEGATIVE_QUANTITY` | `warning` | Quantity value is negative. |
| `LINE_TOTAL_MISMATCH` | `warning` | Calculated line total (`unit_price * quantity`) differs from reported `amount` by > 0.5 units. |

### Pharmacy Domain Pack Rules (`backend/app/schema/pharmacy.py`)
| Code | Severity | Description |
| :--- | :--- | :--- |
| `MISSING_EXPIRY` | `warning` | Batch number provided without expiry date, or pharmacy stock item missing expiry date. |
| `INVALID_EXPIRY` | `warning` | Expiry date string could not be parsed into a valid timestamp. |
| `EXPIRED_STOCK` | `warning` | Stock item `expiry_date` is in the past (< today). |
| `MRP_OVERCHARGE` | `warning` | Sale `unit_price` exceeds printed Maximum Retail Price (`mrp`). |
| `BELOW_COST` | `warning` | `mrp` or sale `unit_price` is below cost/trade price (`cost`). |
| `MISSING_MRP` | `warning` / `info` | Maximum Retail Price (`mrp`) is missing for an item (advisory; does not block ingestion). |
| `UNREGISTERED_HINT` | `info` | DRAP registration number (`drap_reg_no`) is missing (advisory; does not block ingestion). |

### E-Commerce Domain Pack Rules (`backend/app/schema/ecommerce.py`)
- Order-shaped data is validated as transactions even when dates are missing.
- Negative sales and product ratings outside `1–5` produce explicit domain warnings instead of crashing or being silently dropped.
- Supports Excel-serial-date parsing and UTC normalization while exposing canonical `date` and `amount` aliases.

---

## 2. Verdicts & Public API Usage

`validate()` returns a `ValidationReport` with:
- `verdict`: `"usable"` | `"usable_with_warnings"` | `"not_usable"`
- `errors`, `warnings`, row references, sample values, and null counts
- `.to_json()` for API/UI rendering

```python
from app.schema.validate import validate, clean

report = validate(canonical_df, domain="pharmacy", table_kind="auto")
cleaned_df, summary = clean(
    canonical_df,
    options={"drop_empty": True, "trim_whitespace": True, "drop_duplicates": False},
)
```

---

## 3. Extending Validation for New Domain Packs
Implement `validate_dataframe(self, df: pd.DataFrame) -> list[Problem]` on your `DomainPack` subclass in `backend/app/schema/<domain>.py` and register it with `registry.register(...)`. Core `validate()` automatically runs core rules + domain pack rules when `domain="<domain>"` is passed.
