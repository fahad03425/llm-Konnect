"""Universal semantic source adapter for Excel, CSV, and arbitrary POS databases.

Synthesizes standardized tabular data structures so that the verified KPI engine
and execution planners can run deterministically on ANY spreadsheet or database.
"""
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import os
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit, unquote

import pandas as pd

from app.connectors.base import detect_connector
from app.connectors.sql import SQLConnector
from app.schema.profile import find_profile, source_signature


PATTERNS = {
    'date': r'(?i)\b(?:date|dated|bill_?date|invoice_?(?:date|datetime|time)|sale_?date|purchase_?date|sent_?date|time_?stamp|txn_?date|order_?date)\b',
    'id': r'(?i)\b(?:bill_?no|invoice_?(?:id|no|num|number)|sale_?(?:id|no)|txn_?id|transaction_?(?:id|number)|purchase_?(?:id|no)|order_?(?:id|no)|id|code)\b',
    'product': r'(?i)\b(?:product_?name|medicine_?name|item_?name|prod_?name|medicine|product|item|description|title|item_?description|name)\b',
    'qty': r'(?i)\b(?:qty|quantity|sale_?qty|sale_?quantity|sold_?qty|units?|stock|stock_?units|current_?stock)\b',
    'sub_items': r'(?i)\b(?:sub_?items?|bonus|bonus_?qty|bonus_?units|free_?qty)\b',
    'amount': r'(?i)\b(?:net_?payable|sub_?total|line_?total|amount|total_?amount|net_?amount|invoice_?total|net_?total_?amount|grand_?total|total|total_?price|unit_?cost|cost|price)\b',
    'grand_total': r'(?i)\b(?:net_?total_?amount|grand_?total|invoice_?total|total_?amount|bill_?total|net_?total|total|net_?payable)\b',
    'unit': r'(?i)\b(?:unit_?name|unit|pack_?size|packing|pack)\b',
    'expiry': r'(?i)\b(?:expiry_?date|expiry|exp_?date|expirystring)\b',
    'batch': r'(?i)\b(?:batch_?no|batch_?number|batch|lot_?no|lot)\b',
}


def _match_column(columns: List[str], role: str, profile_mapping: Optional[Dict[str, str]] = None) -> Optional[str]:
    """Find the column corresponding to a semantic role using profile mapping or regex."""
    if profile_mapping:
        role_to_canonical = {
            'date': {'date', 'time_of_day', 'mfg_date'},
            'id': {'invoice_id', 'transaction_id', 'bill_no', 'purchase_order_no'},
            'product': {'description', 'product_name', 'item_name', 'generic_name', 'product_id'},
            'qty': {'quantity', 'sale_quantity', 'stock_qty'},
            'sub_items': {'sub_items', 'bonus_quantity'},
            'amount': {'amount', 'sales_subtotal', 'line_cost', 'total_amount', 'net_payable'},
            'grand_total': {'invoice_total', 'total_amount', 'net_payable'},
            'unit': {'unit_name', 'pack_size'},
            'expiry': {'expiry_date'},
            'batch': {'batch_no'},
        }
        target_fields = role_to_canonical.get(role, set())
        for col, canonical in profile_mapping.items():
            if canonical in target_fields and col in columns:
                return col
        return None

    pattern = PATTERNS.get(role)
    if not pattern:
        return None
    for col in columns:
        if re.search(pattern, str(col)):
            return col
    return None


def _clean_date_str(val: Any) -> Optional[str]:
    if pd.isna(val) or val is None or val == '':
        return None
    s = str(val).strip()
    if len(s) >= 10 and re.match(r'^\d{4}-\d{2}-\d{2}', s):
        return s[:10]
    try:
        dt = pd.to_datetime(s)
        return dt.strftime('%Y-%m-%d')
    except Exception:
        return s[:10] if len(s) >= 10 else None


def load_generic_tables(records: List[Any], plan: Dict[str, Any], domain: str = 'pharmacy') -> Dict[str, List[Dict[str, Any]]]:
    """Read file dataframes and synthesize canonical tables needed by execute_plan."""
    dfs = []
    for rec in records:
        path = rec.file_path
        if not os.path.exists(path):
            raise ValueError('A selected source file is unavailable; partial-scope calculations are not allowed')
        try:
            conn = detect_connector(path)
            from app.schema.source_contract import read_frame,approved_mapping,prepare_values
            df = read_frame(conn,path,domain)
            mapping=approved_mapping(path,domain,conn,df)
            if mapping is None:raise ValueError('Selected source requires an approved mapping')
            df=prepare_values(df,mapping)
            df.attrs['approved_mapping']=mapping
            if not df.empty:
                df['__source_file'] = Path(path).name
                dfs.append((df, path))
        except Exception as exc:
            raise ValueError('Selected source could not be read with its approved mapping: '+str(exc)) from exc

    if not dfs:
        raise ValueError('Could not read records from the selected files.')

    return _synthesize_tables(dfs, plan, domain)


def _synthesize_tables(dfs: List[Tuple[pd.DataFrame, str]], plan: Dict[str, Any], domain: str = 'pharmacy') -> Dict[str, List[Dict[str, Any]]]:
    metric = plan.get('metric', '')
    is_sales = metric in {'sales_line_amount', 'sold_quantity', 'invoice_amount', 'invoice_count'}
    is_purchase = metric == 'purchase_amount'
    is_inventory = metric in {'stock_quantity', 'expiry_batches'}

    all_tbl_22 = []
    all_tbl_21_dict = {}
    all_tbl_14 = []
    all_tbl_3 = []
    all_tbl_10 = []

    global_row_id = 1

    for df, file_path in dfs:
        cols = list(df.columns)
        sig = source_signature(cols, domain=domain, source=file_path)
        profile_data = find_profile(sig)
        mapping = df.attrs.get('approved_mapping') or (profile_data.get('mapping') if profile_data else None)

        col_date = _match_column(cols, 'date', mapping)
        col_id = _match_column(cols, 'id', mapping)
        col_prod = _match_column(cols, 'product', mapping)
        col_qty = _match_column(cols, 'qty', mapping)
        col_sub = _match_column(cols, 'sub_items', mapping)
        col_amt = _match_column(cols, 'amount', mapping)
        col_gt = _match_column(cols, 'grand_total', mapping)
        col_unit = _match_column(cols, 'unit', mapping)
        col_exp = _match_column(cols, 'expiry', mapping)
        col_batch = _match_column(cols, 'batch', mapping)
        if is_sales and (not col_date or not col_id):raise ValueError('Verified sale date and invoice identifier are required')
        if metric=='invoice_amount' and not col_gt:raise ValueError('Verified invoice total column is required')
        if metric=='sales_line_amount' and not col_amt:raise ValueError('Verified line amount column is required')
        if metric=='sold_quantity' and (not col_qty or not col_unit):raise ValueError('Verified quantity and unit columns are required')
        if is_purchase and (not col_id or not col_date or not col_gt):raise ValueError('Verified purchase identifier, date and total columns are required')
        if is_inventory and (not col_prod or not col_qty):raise ValueError('Verified inventory product and quantity columns are required')
        if metric=='expiry_batches' and not col_exp:raise ValueError('Verified expiry column is required')

        src_name = Path(file_path).name if '/' in file_path or '\\' in file_path else file_path

        for i, row in df.iterrows():
            row_date = _clean_date_str(row.get(col_date)) if col_date else None
            if not row_date:
                row_date = None

            row_id = row.get(col_id) if col_id else None
            if pd.isna(row_id) or str(row_id).strip() == '':
                row_id = None

            row_prod = str(row.get(col_prod)).strip() if col_prod and not pd.isna(row.get(col_prod)) else None
            row_qty = row.get(col_qty) if col_qty else None
            if pd.isna(row_qty):
                row_qty = None
            row_sub = row.get(col_sub) if col_sub else 0
            if pd.isna(row_sub):
                row_sub = 0
            row_amt = row.get(col_amt) if col_amt else 0
            if pd.isna(row_amt):
                row_amt = None
            row_gt = row.get(col_gt) if col_gt else row_amt
            if pd.isna(row_gt):
                row_gt = row_amt
            row_unit = str(row.get(col_unit)).strip() if col_unit and not pd.isna(row.get(col_unit)) else None
            row_exp = _clean_date_str(row.get(col_exp)) if col_exp else None
            row_batch = str(row.get(col_batch)).strip() if col_batch and not pd.isna(row.get(col_batch)) else None

            if is_sales:
                all_tbl_22.append({
                    'ID': global_row_id,
                    'TRANSACTION_ID': row_id,
                    'PRODUCT_NAME': row_prod,
                    'QUANTITY': row_qty,
                    'SUB_ITEMS': row_sub,
                    'SUB_TOTAL': row_amt,
                    'UNIT_NAME': row_unit,
                    'SUB_UNIT_NAME': 'Unit',
                    'source_file': f'source://{src_name}',
                    'source_row': i + 2
                })
                if row_id not in all_tbl_21_dict:
                    all_tbl_21_dict[row_id] = {
                        'ID': row_id,
                        'TIME_STAMP': row_date,
                        'GRAND_TOTAL': row_gt,
                        'source_file': f'source://{src_name}',
                        'source_row': i + 2
                    }
                elif (all_tbl_21_dict[row_id]['TIME_STAMP'],all_tbl_21_dict[row_id]['GRAND_TOTAL'])!=(row_date,row_gt):
                    raise ValueError('Conflicting invoice date or total across repeated rows')

            if is_purchase:
                all_tbl_14.append({
                    'ID': row_id,
                    'SENT_DATE': row_date,
                    'TOTAL': row_gt or row_amt,
                    'source_file': f'source://{src_name}',
                    'source_row': i + 2
                })

            if is_inventory:
                all_tbl_3.append({
                    'ID': global_row_id,
                    'NAME': row_prod
                })
                all_tbl_10.append({
                    'ID': global_row_id,
                    'PRODUCT_ID': global_row_id,
                    'QUANTITY': row_qty,
                    'SUB_ITEMS': row_sub,
                    'EXPIRY_DATE': row_exp,
                    'BATCH_NUMBER': row_batch,
                    'source_file': f'source://{src_name}',
                    'source_row': i + 2
                })

            global_row_id += 1

    tables: Dict[str, List[Dict[str, Any]]] = {}
    if is_sales:
        tables['sales.tbl_21'] = list(all_tbl_21_dict.values())
        tables['sales.tbl_22'] = all_tbl_22
    if is_purchase:
        tables['inventory.tbl_14'] = all_tbl_14
    if is_inventory:
        tables['inventory.tbl_3'] = all_tbl_3
        tables['inventory.tbl_10'] = all_tbl_10

    return tables


def load_connected_db_tables(payload,plan,domain='pharmacy'):
    """Only schema-verified source contracts may feed deterministic calculations."""
    from app.analytics.pos_source_contract import load
    db_name,records,registry=payload
    rec=registry.get_db_connection(db_name)
    if rec is None:raise ValueError('Selected connection is not registered')
    connector=SQLConnector(rec.connection_string,db_type=rec.db_type)
    return load(connector,records,plan,db_name)


@contextmanager
def read_universal_snapshot(sources: Tuple[str, Any], plan: Dict[str, Any], domain: str = 'pharmacy'):
    """Context manager returning standardized tables whether from Asaan SQLite, generic files, or external SQL DB."""
    mode, payload = sources
    if mode == 'asaan_sqlite':
        from app.analytics.asaan_pos import read_snapshot
        paths, wanted = payload
        with read_snapshot(paths, wanted) as (tables, conn, attached):
            yield tables, conn, attached
    elif mode == 'generic_files':
        records = payload
        tables = load_generic_tables(records, plan, domain)
        yield tables, None, None
    elif mode == 'connected_db':
        tables, manifest = load_connected_db_tables(payload, plan, domain)
        yield tables, None, manifest
    else:
        raise ValueError(f'Unknown source mode: {mode}')


def resolve_data_sources(file_ids: Optional[List[str]], source_files: Optional[List[str]], registry: Any) -> Optional[Tuple[str, Any]]:
    """Determine whether selected sources are Asaan SQLite databases, generic files, or connected SQL databases."""
    if not file_ids and not source_files:
        return None

    from app.analytics.asaan_pos import selected_sources, TABLES

    records = registry.list_files()
    selected_records = []
    for wanted in file_ids or []:
        exact = [r for r in records if r.file_id == wanted]
        if not exact and 'asaan' in wanted.casefold():
            matches = [r for r in records if (r.group_name or '').casefold() in {'inventory', 'sales'}]
        else:
            matches = exact or [r for r in records if (r.group_name or '').casefold() == wanted.casefold()]
        selected_records.extend(matches)
    for wanted in source_files or []:
        if wanted.startswith('db://'):
            group = wanted[5:].strip().casefold()
            matches = [r for r in records if (r.group_name or '').casefold() == group]
            selected_records.extend(matches)
        else:
            matches = [r for r in records if r.file_path == wanted]
            selected_records.extend(matches)

    # De-duplicate selected records by file_id
    seen_ids = set()
    deduped = []
    for r in selected_records:
        if r.file_id not in seen_ids:
            seen_ids.add(r.file_id)
            deduped.append(r)
    selected_records = deduped

    # 1. Check if generic files (Excel, CSV, etc.) are selected
    generic_files = [
        r for r in selected_records
        if r.source_type == 'file' or str(r.file_path).lower().endswith(('.xlsx', '.xls', '.csv', '.tsv', '.txt'))
    ]
    if generic_files and len(generic_files)!=len(selected_records):
        raise ValueError('Mixed file/database selections require separate calculations')
    if generic_files:
        return ('generic_files', generic_files)

    # 2. Check if external connected database records (e.g. PharmacyPOS) are selected
    db_records = [
        r for r in selected_records
        if r.source_type == 'database' and (r.group_name or '').casefold() not in TABLES
    ]
    if len({r.group_name.casefold() for r in db_records})>1:
        raise ValueError('Select one connected database per verified calculation')
    if db_records and len(db_records)!=len(selected_records):
        raise ValueError('Mixed database scope is not mapped')
    if db_records:
        db_name = db_records[0].group_name
        return ('connected_db', (db_name, db_records, registry))

    # Also check if a DB connection name was passed in file_ids or source_files directly
    for candidate in (file_ids or []) + [x[5:] for x in (source_files or []) if x.startswith('db://')]:
        if candidate.casefold() not in TABLES:
            conn = registry.get_db_connection(candidate)
            if conn:
                db_recs = [r for r in records if (r.group_name or '').casefold() == candidate.casefold()]
                return ('connected_db', (candidate, db_recs, registry))

    # 3. Otherwise, try the Asaan SQLite database path
    asaan_ids = file_ids
    if asaan_ids and any('asaan' in str(x).casefold() for x in asaan_ids):
        asaan_ids = ['inventory', 'sales']
    asaan_selected = selected_sources(asaan_ids, source_files, registry)
    if asaan_selected is not None:
        return ('asaan_sqlite', asaan_selected)

    return None
