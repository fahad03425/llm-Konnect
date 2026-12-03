# Module 6.2 — Data Connectors & Credential Management

This document explains every data connector in LLM-Konnect, how files and databases are read and secured, and how to extend the connector layer without modifying core ingestion code.

---

## 1. Connector File Map (`backend/app/connectors/`)

| File | Classes / Functions | Supported Sources |
|---|---|---|
| `connectors/base.py` | `Connector` (ABC), `detect_connector()` | Base interface: `fetch()`, `preview()`, `describe()`, `capabilities()` |
| `connectors/csv_excel.py` | `CSVConnector`, `ExcelConnector` | `.csv` (auto delimiter/encoding detection; strict malformed-row errors), `.xlsx` / `.xls` (`openpyxl` + `xlrd`, multi-sheet listing & validation) |
| `connectors/json.py` | `JSONConnector` | `.json` / `.jsonl` structured arrays & nested exports |
| `connectors/sql.py` | `SQLConnector` | Universal SQLAlchemy connector: **SQLite**, **PostgreSQL** (`psycopg` v3), **MySQL/MariaDB** (`PyMySQL`), **MS SQL Server** (`pyodbc`). Table discovery, quoted identifiers, complete reads, read-only queries |
| `connectors/shopify.py` | `ShopifyConnector` | Shopify Admin REST & GraphQL (`orders`, `products`, `reviews` metaobjects; inventory unit cost; line-level refunds; shipping once per order; rate-limit retries & host-locked pagination) |
| `connectors/tally.py` | `LocalDBConnector`, `TallyConnector` | Local SQLite/Access POS DBs, Tally XML HTTP export, Tally ODBC (`tally+odbc://YourDSN` read-only single `SELECT`) |
| `connectors/credentials.py` | `CredentialStore` | Encrypts Shopify tokens and SQL connection strings at rest using `app.security.crypto` (AES-256-GCM) and masks secrets in API responses |
| `connectors/watcher.py` | File/DB change watchers | Feeds live updates to `app/ingestion/sync_worker.py` |

### Strict Boundary Rule
Connectors **only** read raw data and attach traceability columns (`source_row`, `source_connector`). They **never** coerce business types or perform schema mapping — that is exclusively Module 6.3 (`app/schema/`).

---

## 2. Security & Encryption at Rest
- **Uploaded Files (`data/uploads/`)**: Encrypted at rest with AES-256-GCM via `app/security/crypto.py` (`encrypt_file`, `decrypt_file_to_bytes`, `is_encrypted_file`). Existing plaintext files can be encrypted via `POST /api/security/encrypt-all`.
- **Database & Shopify Credentials**: Connection strings and access tokens are encrypted in local storage using the vault key (`data/.vault_key`). Source URLs store opaque connection IDs instead of plaintext tokens, and list endpoints mask all credentials.

---

## 3. Ingestion & Review API Flow

1. **File Upload / Preview**: `backend/app/api/files.py` handles upload, sheet selection, preview, header mapping suggestion (`suggest_mapping`), user mapping confirmation, validation (`validate`), optional cleaning (`clean`), and atomic KB ingestion.
2. **Relational Database Ingestion**: `POST /api/kb/ingest-database` (in `backend/app/api/kb.py`) discovers tables, supports per-table mapping review (`schema/relational_review.py`), and indexes every selected table with `sql://<db_name>/<table_name>` paths and row-level provenance.
3. **Materialized Local SQLite Facts**: Connected SQL tables and uploaded CSV/Excel files are materialized into read-only SQLite caches (`backend/data/storage/home_facts/*.sqlite3` and `_tabular_cache/*.sqlite3`) so both the Home Overview v2 dashboard (`app/home/`) and Dynamic Text-to-SQL (`dynamic_sql_analyst.py`, `online_router.py`) can execute exact SQL aggregations locally.

---

## 4. Extending Connectors & Domain Packs

### Adding a New Connector Type
1. Create a module in `backend/app/connectors/` subclassing `app.connectors.base.Connector`.
2. Implement `fetch()`, `preview()`, `describe()`, and `capabilities()`.
3. Register file-extension/URL detection in `detect_connector()` inside `backend/app/connectors/base.py`.
4. Store any secrets via `app/connectors/credentials.py`.

### Adding a New Domain Pack (e.g., `grocery`)
1. Create `backend/app/schema/grocery.py` subclassing `DomainPack` (`app/schema/domain.py`).
2. Define `name`, `extra_fields`, `header_synonyms`, `report_sections`, and `validate_dataframe()` / `validate_row()`.
3. Register via `registry.register(GroceryDomainPack())` and import it in `backend/app/schema/__init__.py`.

> **Testing**: See [DATA_CONNECTOR_TESTING.md](DATA_CONNECTOR_TESTING.md) for the repeatable loopback HTTP/ODBC connector test suite.
