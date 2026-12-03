"""Trusted semantic roles, relational contracts, file snapshot adapters, source readiness, and product identity resolution.

Chroma discovers sources; calculations read complete selected source relations.
Unknown layouts require an approved role profile, never first-name-match SQL.
"""
from collections import Counter
import copy
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import sqlite3
import time
import unicodedata
from zoneinfo import ZoneInfo

import pandas as pd
from sqlalchemy import create_engine, inspect, text


@dataclass
class Dataset:
    relations: dict
    policies: dict = field(default_factory=dict)
    evidence: dict = field(default_factory=dict)


def relation(table, key, fields, links=()):
    return dict(table=table, key=key, fields=dict(id=key, **fields), links=list(links))


POS = {
    'headers': relation(
        'tbl_SalesHeader',
        'BillNo',
        dict(date='InvoiceDateTime', amount='NetTotalAmount', cancelled='IsCancelled', discount='ItemDiscountTotal', paid='PaidAmount', balance='BalanceAmount', cashier='CashierUser'),
    ),
    'lines': relation(
        'tbl_SalesDetails',
        'SaleDetailID',
        dict(invoice_id='BillNo', product_id='ProductCode', name='ProductName', quantity='Quantity', bonus='BonusUnits', amount='Amount', loose='IsLooseUnit', batch='BatchNumber'),
        [('BillNo', 'headers', 'BillNo')],
    ),
    'products': relation(
        'tbl_Products',
        'Code',
        dict(name='Name', unit='Unit', pack_size='PackSize', stock='CurrentStockUnits', reorder_level='MinStockLevel', category='Group', company='Manufacturer', salt='GenericSalt'),
    ),
    'batches': relation(
        'tbl_Batches',
        'BatchID',
        dict(product_id='ProductCode', quantity='StockUnits', expiry='ExpiryDate', batch='BatchNumber', purchase_price='PurchasePrice', sale_price='SalePrice'),
        [('ProductCode', 'products', 'Code')],
    ),
    'purchase_headers': relation(
        'tbl_PurchaseHeader',
        'TransactionNumber',
        dict(date='InvoiceDate', amount='NetPayable', supplier_id='SupplierID', posted='IsPosted', loose_purchase='IsLoosePurchase', cancelled='IsCancelled'),
        [('SupplierID', 'suppliers', 'SupplierID')],
    ),
    'purchase_lines': relation(
        'tbl_PurchaseDetails',
        'PurchaseDetailID',
        dict(invoice_id='TransactionNumber', product_id='ProductCode', quantity='Quantity', unit_price='PurchasePrice', pack_size='PackSize', amount='TotalAmount'),
        [('TransactionNumber', 'purchase_headers', 'TransactionNumber')],
    ),
    'suppliers': relation('tbl_Suppliers', 'SupplierID', dict(name='Name', balance='Balance')),
    'customers': relation('tbl_Customers', 'CustomerID', dict(balance='KhataBalance')),
}

ASAAN = {
    'sales': {
        'headers': relation(
            'tbl_21',
            'ID',
            dict(date='TIME_STAMP', amount='GRAND_TOTAL', tax='TOTAL_TAX', discount='TOTAL_DISCOUNT', customer_id='CUSTOMER_ID', payment_method='PAYMENT_TYPE', paid='PAID', balance='AMOUNT_DUE'),
        ),
        'lines': relation(
            'tbl_22',
            'ID',
            dict(invoice_id='TRANSACTION_ID', name='PRODUCT_NAME', quantity='QUANTITY', sub_quantity='SUB_ITEMS', unit='UNIT_NAME', sub_unit='SUB_UNIT_NAME', amount='SUB_TOTAL', cost_amount='PURCHASE_SUB_TOTAL'),
        ),
    },
    'inventory': {
        'products': relation('tbl_3', 'ID', dict(name='NAME', unit='UNIT_NAME', pack_size='ITEMS_PER_UNIT')),
        'batches': relation(
            'tbl_10',
            'ID',
            dict(product_id='PRODUCT_ID', quantity='QUANTITY', sub_quantity='SUB_ITEMS', expiry='EXPIRY_DATE', batch='BATCH_NUMBER', purchase_price='PURCHASE_PRICE', sale_price='SALE_PRICE', reorder_level='REORDER_LEVEL'),
        ),
        'purchase_headers': relation('tbl_14', 'ID', dict(date='SENT_DATE', amount='TOTAL', supplier_id='VENDOR_ID')),
        'purchase_lines': relation('tbl_15', 'ID', dict(invoice_id='PORDER_ID', product_id='PRODUCT_ID', quantity='QUANTITY', unit_price='UNIT_PRICE', amount='LINE_TOTAL')),
        'suppliers': relation('tbl_5', 'ID', dict(name='NAME', balance='BALANCE')),
        'customers': relation('tbl_8', 'ID', dict(balance='BALANCE')),
    },
}


# ---------------------------------------------------------------------------
# Source readiness (merged from source_readiness.py)
# ---------------------------------------------------------------------------

REQUIREMENTS = {
    'invoice_amount': {'headers': ('id', 'date', 'amount')},
    'sales_line_amount': {'lines': ('id', 'invoice_id', 'amount'), 'headers': ('id', 'date')},
    'sold_quantity': {'lines': ('id', 'invoice_id', 'quantity', 'unit'), 'headers': ('id', 'date')},
    'purchase_amount': {'purchase_headers': ('id', 'date', 'amount')},
    'customer_balance': {'customers': ('id', 'balance')},
    'supplier_balance': {'suppliers': ('id', 'balance')},
    'invoice_count': {'headers': ('id', 'date')},
    'customer_count': {'headers': ('id', 'date', 'customer_id')},
    'cost_amount': {'lines': ('id', 'invoice_id', 'cost_amount'), 'headers': ('id', 'date')},
    'profit': {'lines': ('id', 'invoice_id', 'amount', 'cost_amount'), 'headers': ('id', 'date')},
    'expiry_batches': {'batches': ('id', 'product_id', 'quantity', 'expiry'), 'products': ('id', 'name', 'unit')},
    'stock_value': {'batches': ('id', 'product_id', 'quantity', 'purchase_price'), 'products': ('id', 'name', 'unit')},
}

ALTERNATIVES = {
    'stock_quantity': [
        {'products': ('id', 'name', 'unit', 'stock')},
        {'batches': ('id', 'product_id', 'quantity'), 'products': ('id', 'name', 'unit')},
    ],
}


def assess_source(relations, policies=None):
    coverage = {}
    for role, rows in relations.items():
        fields = {field for row in rows for field in row}
        coverage[role] = dict(
            rows=len(rows),
            fields={
                field: dict(
                    non_null=sum(row.get(field) is not None for row in rows),
                    missing=sum(row.get(field) is None for row in rows),
                )
                for field in sorted(fields)
                if field not in {'source_file', 'source_row'}
            },
        )
    metrics = {}

    def inspect_requirements(requirements):
        issues = []
        for role, fields in requirements.items():
            if role not in relations:
                issues.append(dict(role=role, reason='relation_not_selected_or_mapped'))
                continue
            rows = relations[role]
            if not rows:
                issues.append(dict(role=role, reason='empty_relation_no_value_evidence'))
                continue
            for field in fields:
                missing = sum(row.get(field) is None for row in rows)
                if missing:
                    issues.append(dict(role=role, field=field, reason='incomplete_values', missing=missing))
        return issues

    for metric, requirements in REQUIREMENTS.items():
        issues = inspect_requirements(requirements)
        if metric == 'stock_value' and (policies or {}).get('stock_price_basis') not in {'same_native_unit', 'main_unit_with_sub_items'}:
            issues.append(dict(role='source_policy', field='stock_price_basis', reason='unit_price_relationship_unverified'))
        metrics[metric] = dict(status='missing_prerequisites' if issues else 'prerequisites_present', issues=issues)
        if metric in {'profit', 'cost_amount'}:
            metrics[metric]['basis'] = 'recorded_historical_line_cost_only'
        if metric == 'stock_value':
            metrics[metric]['basis'] = 'recorded_purchase_price_stock_value'
    for metric, alternatives in ALTERNATIVES.items():
        checked = [inspect_requirements(requirements) for requirements in alternatives]
        issues = min(checked, key=len)
        metrics[metric] = dict(status='missing_prerequisites' if issues else 'prerequisites_present', issues=issues, alternative_issues=checked)
    return dict(
        version=1,
        scope='selected_recorded_relations',
        coverage=coverage,
        metrics=metrics,
        qualification='Coverage only; joins, units, filters and business definitions require separate validation',
    )


# ---------------------------------------------------------------------------
# Product identity resolution (merged from product_identity.py)
# ---------------------------------------------------------------------------

ROLES = {'lines', 'purchase_lines', 'batches'}


def token(value, normalization='exact'):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str):
        if not value.strip():
            return None
        if normalization == 'label':
            value = ' '.join(unicodedata.normalize('NFC', value).casefold().split())
        return ('text', value)
    if isinstance(value, (int, float, Decimal)):
        number = Decimal(str(value))
        return ('number', number) if number.is_finite() else None
    raise ValueError('Identity fields must contain scalar identifiers')


def key(row, fields, normalization):
    values = tuple(token(row.get(field), normalization) for field in fields)
    return values if all(value is not None for value in values) else None


def audit_product_references(dataset):
    products = dataset.relations.get('products', [])
    catalog = {token(p.get('id')) for p in products if token(p.get('id')) is not None}
    roles = {}
    for role in ROLES:
        if role not in dataset.relations:
            continue
        counts = Counter()
        for row in dataset.relations[role]:
            identity = token(row.get('product_id'))
            status = 'missing_reference' if identity is None else 'catalog_not_selected' if not products else 'catalog_reference_present' if identity in catalog else 'unknown_reference'
            counts[status] += 1
        roles[role] = dict(
            rows=len(dataset.relations[role]),
            counts=dict(counts),
            complete_catalog_reference_coverage=bool(dataset.relations[role]) and counts['catalog_reference_present'] == len(dataset.relations[role]),
        )
    return dict(version=1, roles=roles, qualification='Reference membership only; source-approved joins establish meaning. No cross-catalog link is inferred.')


def validate_rules(rules):
    if not isinstance(rules, list):
        raise ValueError('Identity rules must be an explicitly approved list')
    for rule in rules:
        if not isinstance(rule, dict) or set(rule) - {'source_role', 'source_fields', 'target_fields', 'method', 'constraints'}:
            raise ValueError('Invalid product identity rule')
        if rule.get('source_role') not in ROLES or rule.get('method') not in {'identifier', 'label'}:
            raise ValueError('Unknown identity role or method')
        source = rule.get('source_fields')
        target = rule.get('target_fields')
        if not isinstance(source, list) or not isinstance(target, list) or not source or len(source) != len(target) or not all(isinstance(x, str) and x for x in source + target):
            raise ValueError('Identity rules require equally sized field lists')
        constraints = rule.get('constraints', [])
        if not isinstance(constraints, list) or any(not isinstance(pair, (list, tuple)) or len(pair) != 2 or not all(isinstance(x, str) and x for x in pair) for pair in constraints):
            raise ValueError('Invalid identity compatibility constraints')
        if rule['method'] == 'label' and not {('unit', 'unit'), ('pack_size', 'pack_size')} <= set(map(tuple, constraints)):
            raise ValueError('Label rules require explicit native-unit and pack-size compatibility')


def apply_approved_rules(dataset, rules):
    """Apply caller-approved rules to a copy. This function never approves rules."""
    validate_rules(rules)
    result = copy.deepcopy(dataset)
    products = result.relations.get('products', [])
    if rules and not products:
        raise ValueError('Select the approved product catalog before applying identity rules')
    catalog = {token(p.get('id')): p for p in products}
    if products and (None in catalog or len(catalog) != len(products)):
        raise ValueError('Product catalog requires unique nonempty identifiers')
    indexes = []
    for rule in rules:
        index = {}
        for product in products:
            value = key(product, rule['target_fields'], 'label' if rule['method'] == 'label' else 'exact')
            if value is not None:
                index.setdefault(value, set()).add(token(product['id']))
        indexes.append((rule, index))
    summaries = {}
    for role in ROLES:
        relevant = [(rule, index) for rule, index in indexes if rule['source_role'] == role]
        if not relevant:
            continue
        counts = Counter()
        for row in result.relations.get(role, []):
            existing = token(row.get('product_id'))
            known = existing in catalog and existing is not None
            resolved = None
            reason = 'unmatched'
            method = None
            for tier in ['identifier', 'label']:
                if known and tier == 'label':
                    break
                evidence = []
                for rule, index in relevant:
                    if rule['method'] != tier:
                        continue
                    value = key(row, rule['source_fields'], 'label' if tier == 'label' else 'exact')
                    candidates = index.get(value, set()) if value is not None else set()
                    if not candidates:
                        continue
                    compatible = {
                        pid
                        for pid in candidates
                        if all(token(row.get(a), 'label') is not None and token(row.get(a), 'label') == token(catalog[pid].get(b), 'label') for a, b in rule.get('constraints', []))
                    }
                    if not compatible:
                        reason = 'incompatible_attributes'
                        continue
                    evidence.append(compatible)
                if evidence:
                    agreed = set.intersection(*evidence)
                    if len(agreed) == 1:
                        resolved = next(iter(agreed))
                        method = tier
                    else:
                        reason = 'conflicting_identifiers' if not agreed else 'ambiguous'
                    break
            if known:
                if resolved is not None and existing != resolved:
                    raise ValueError('Approved identity rule conflicts with an existing canonical product reference')
                if reason == 'conflicting_identifiers':
                    raise ValueError('Approved identity rules disagree')
                counts['existing_reference_preserved'] += 1
                continue
            if resolved is not None and (existing is None or method == 'identifier'):
                if existing is not None:
                    row.setdefault('source_reference_keys', {})['product_id'] = row['product_id']
                row['product_id'] = catalog[resolved]['id']
                row['product_identity_method'] = 'approved_' + method
                counts['resolved_' + method] += 1
            else:
                counts[reason] += 1
        summaries[role] = dict(rows=len(result.relations.get(role, [])), counts=dict(counts))
    result.evidence['product_identity_resolution'] = dict(
        version=1,
        rules=copy.deepcopy(rules),
        roles=summaries,
        qualification='Exact configured identity only; recorded units, costs and quantities are unchanged',
    )
    result.evidence['product_identity'] = audit_product_references(result)
    return result


# ---------------------------------------------------------------------------
# Relational contract (merged from relational_contract.py)
# ---------------------------------------------------------------------------

REFERENCE_ROLES = {
    ('lines', 'invoice_id'): 'headers',
    ('purchase_lines', 'invoice_id'): 'purchase_headers',
    ('lines', 'product_id'): 'products',
    ('purchase_lines', 'product_id'): 'products',
    ('batches', 'product_id'): 'products',
    ('purchase_headers', 'supplier_id'): 'suppliers',
    ('headers', 'customer_id'): 'customers',
}


def validate_profile(profile):
    if not isinstance(profile, dict) or not profile:
        raise ValueError('Empty semantic role profile')
    for role, spec in profile.items():
        if not isinstance(spec, dict) or not spec.get('table') or not spec.get('key'):
            raise ValueError('Invalid semantic relation: ' + role)
        fields = spec.get('fields', {})
        if not isinstance(fields, dict) or not all(isinstance(k, str) and isinstance(v, str) and v for k, v in fields.items()):
            raise ValueError('Invalid semantic fields: ' + role)
        if fields.get('id') != spec['key']:
            raise ValueError('Semantic identity must bind the approved key: ' + role)
        if not isinstance(spec.get('links', []), list) or not isinstance(spec.get('inherit', {}), dict):
            raise ValueError('Invalid relationships or inheritance: ' + role)
        child_columns = []
        for link in spec.get('links', []):
            if not isinstance(link, (list, tuple)) or len(link) != 3 or link[1] not in profile:
                raise ValueError('Invalid semantic relationship: ' + role)
            child, parent, target = link
            if child in child_columns:
                raise ValueError('Ambiguous repeated relationship field: ' + role)
            child_columns.append(child)
            if child not in fields.values() or target not in profile[parent]['fields'].values():
                raise ValueError('Relationship columns must be explicitly mapped: ' + role)
        for field_name, binding in spec.get('inherit', {}).items():
            if field_name in {'id', 'source_file', 'source_row'}:
                raise ValueError('Cannot inherit identity or provenance: ' + role + '.' + field_name)
            if not isinstance(binding, (list, tuple)) or len(binding) != 2 or binding[0] not in profile:
                raise ValueError('Invalid inherited field: ' + role + '.' + field_name)
            parent, parent_field = binding
            if parent_field not in profile[parent]['fields']:
                raise ValueError('Unmapped inherited field: ' + role + '.' + field_name)
            if sum(link[1] == parent for link in spec.get('links', [])) != 1:
                raise ValueError('Inheritance requires one explicit relationship: ' + role + '.' + field_name)


def bind_relationships(relations, profile):
    """Return a copy with only explicitly approved inheritance; never multiply rows."""
    validate_profile(profile)
    output = deepcopy(relations)
    evidence = []
    for role, rows in output.items():
        spec = profile[role]
        for child_column, parent, target_column in spec.get('links', []):
            if parent not in output:
                if any(binding[0] == parent for binding in spec.get('inherit', {}).values()):
                    raise ValueError('Inherited context outside selected scope: ' + parent)
                continue
            child_fields = [k for k, v in spec['fields'].items() if v == child_column]
            target_fields = [k for k, v in profile[parent]['fields'].items() if v == target_column]
            child_field = next((f for f in child_fields if REFERENCE_ROLES.get((role, f)) == parent), child_fields[0])
            target_field = target_fields[0]
            index = {}
            for row in output[parent]:
                value = row.get(target_field)
                if value is None or value in index:
                    raise ValueError('Missing/duplicate relationship target: ' + parent + '.' + target_field)
                index[value] = row
            missing = sum(row.get(child_field) is None for row in rows)
            unmatched = sum(row.get(child_field) is not None and row[child_field] not in index for row in rows)
            evidence.append(
                dict(
                    child=role,
                    parent=parent,
                    child_field=child_field,
                    target_field=target_field,
                    rows=len(rows),
                    null_keys=missing,
                    unmatched_keys=unmatched,
                    cardinality='many_to_one',
                )
            )
            if unmatched:
                raise ValueError('Unmatched relationship keys: ' + role + ' -> ' + parent + ': ' + str(unmatched))
            for field_name, (source, source_field) in spec.get('inherit', {}).items():
                if source != parent:
                    continue
                for row in rows:
                    target = index.get(row.get(child_field))
                    value = target.get(source_field) if target else None
                    if row.get(field_name) is not None and row[field_name] != value:
                        raise ValueError('Conflicting inherited context: ' + role + '.' + field_name)
                    row[field_name] = value
            if REFERENCE_ROLES.get((role, child_field)) == parent and target_field != 'id':
                for row in rows:
                    original = row.get(child_field)
                    target = index.get(original)
                    if target is not None:
                        row.setdefault('source_reference_keys', {})[child_field] = original
                        row[child_field] = target['id']
                evidence[-1]['canonical_identity_translation'] = True
    return output, evidence


# ---------------------------------------------------------------------------
# File snapshot adapters (merged from capability_files.py)
# ---------------------------------------------------------------------------

def build_file_dataset(frame, mapping, record, signature):
    original_dates = [value for source, role in mapping.items() if role == 'date' for value in frame[source].dropna().tolist()]
    date_only = any(isinstance(v, str) and len(v.strip()) == 10 for v in original_dates)
    from app.schema.source_contract import prepare_values
    frame = prepare_values(frame, mapping)

    def column(*roles):
        for role in roles:
            matches = [source for source, target in mapping.items() if target == role]
            if len(matches) > 1:
                raise ValueError('Ambiguous approved role: ' + role)
            if matches:
                return matches[0]
        return None

    roles = {
        'invoice_id': column('invoice_id', 'purchase_order_no'),
        'date': column('date'),
        'invoice_amount': column('invoice_total', 'net_payable'),
        'amount': column('amount', 'sales_subtotal'),
        'quantity': column('quantity'),
        'unit': column('unit_name'),
        'sub_quantity': column('sub_items'),
        'product_id': column('product_code', 'product_id'),
        'name': column('description', 'product_name'),
        'supplier_id': column('supplier_id'),
        'supplier_name': column('supplier_name'),
        'customer_id': column('customer_id'),
        'category': column('category'),
        'company': column('manufacturer'),
        'payment_method': column('payment_method'),
        'tax': column('line_tax_amount', 'tax', 'tax_amount'),
        'discount': column('line_discount_amount', 'discount_amount', 'discount'),
        'invoice_tax': column('invoice_tax'),
        'invoice_discount': column('invoice_discount'),
        'unit_cost': column('cost'),
        'cost_amount': column('line_cost'),
        'stock': column('stock_qty', 'closing_stock_qty'),
        'reorder_level': column('reorder_level'),
        'batch': column('batch_no'),
        'expiry': column('expiry_date'),
        'pack_size': column('pack_size'),
        'sale_price': column('unit_price'),
        'purchase_price': column('cost'),
        'customer_balance': column('customer_balance'),
        'supplier_balance': column('supplier_payable_amount'),
        'status': column('status'),
        'cancelled': column('is_cancelled'),
        'location': column('warehouse', 'rack_location'),
    }
    headers = {}
    products = {}
    suppliers = {}
    lines = []
    raw = []

    def merge(target, k, row, fields):
        if k is None:
            return
        if k in target:
            if any(target[k].get(f) != row.get(f) for f in fields):
                raise ValueError('Conflicting repeated snapshot identity: ' + str(k))
        else:
            target[k] = row

    for i, (_, source) in enumerate(frame.iterrows(), 1):
        row = {}
        for role, col in roles.items():
            if col is None:
                continue
            value = source[col]
            if pd.isna(value):
                value = None
            elif hasattr(value, 'item'):
                value = value.item()
            row[role] = value
        ref = dict(source_file=record.filename, source_row=i + 1)
        raw.append(dict(row, **ref))
        invoice = row.get('invoice_id')
        pid = row.get('product_id')
        header = {k: row.get(k) for k in ['date', 'customer_id', 'payment_method', 'supplier_id', 'status', 'cancelled']}
        header.update(id=invoice, amount=row.get('invoice_amount'), tax=row.get('invoice_tax'), discount=row.get('invoice_discount'), **ref)
        merge(headers, invoice, header, ['date', 'amount', 'customer_id', 'payment_method', 'supplier_id', 'status', 'cancelled', 'tax', 'discount'])
        product = {k: row.get(k) for k in ['name', 'unit', 'category', 'company', 'pack_size', 'reorder_level']}
        product.update(id=pid, **ref)
        merge(products, pid, product, ['name', 'unit', 'category', 'company', 'pack_size', 'reorder_level'])
        sid = row.get('supplier_id')
        merge(suppliers, sid, dict(id=sid, name=row.get('supplier_name'), **ref), ['name'])
        line = {k: v for k, v in row.items() if k not in {'invoice_amount', 'invoice_tax', 'invoice_discount', 'stock', 'customer_balance', 'supplier_balance'}}
        line.update(id=i, **ref)
        lines.append(line)
    dataset = Dataset(
        dict(headers=list(headers.values()), lines=lines, products=list(products.values()), suppliers=list(suppliers.values())),
        {},
        dict(
            adapter='approved_flat_profile_v1',
            mapping_signature=signature,
            columns=roles,
            complete_selected_relations=True,
            snapshot_sha256=hashlib.sha256(Path(record.file_path).read_bytes()).hexdigest(),
        ),
    )
    dataset.file_rows = raw
    dataset.evidence['source_date_precision'] = 'date_only' if date_only else 'unconfirmed'
    dataset.policies['file_record_kind'] = frame.attrs.get('source_options', {}).get('record_kind')
    dataset.evidence['selected_sheet'] = frame.attrs.get('selected_sheet')
    dataset.evidence['source_options'] = frame.attrs.get('source_options', {})
    return validate_dataset(dataset)


def apply_file_kind(dataset, kind):
    """Explicit file grain narrows relations; transaction data never becomes stock implicitly."""
    grain = dataset.evidence.get('source_options', {}).get('record_grain', 'unspecified')
    raw = getattr(dataset, 'file_rows', [])
    if grain in {'sales_invoice', 'purchase_invoice'}:
        ids = [r.get('invoice_id') for r in raw]
        if any(v is None for v in ids) or len(set(ids)) != len(ids):
            raise ValueError('Invoice grain requires one unique invoice identity per row')
    if kind == 'inventory' and grain == 'product' and any(r.get('batch') is not None for r in raw):
        raise ValueError('Product grain conflicts with mapped batch records')
    if kind == 'inventory' and grain == 'inventory_batch' and any(r.get('batch') is None for r in raw):
        raise ValueError('Inventory batch grain requires a batch identity on every row')
    if kind == 'sales':
        dataset.relations = {k: v for k, v in dataset.relations.items() if k in {'headers', 'lines', 'products'}}
    elif kind == 'purchases':
        dataset.relations = dict(
            purchase_headers=dataset.relations['headers'],
            purchase_lines=dataset.relations['lines'],
            products=dataset.relations['products'],
            suppliers=dataset.relations.get('suppliers', []),
        )
        for line in dataset.relations['purchase_lines']:
            if 'unit_cost' in line:
                line['unit_price'] = line['unit_cost']
    elif kind == 'inventory':
        products = {r['id']: dict(r) for r in dataset.relations['products']}
        batches = []
        seen = set()
        raw = getattr(dataset, 'file_rows', [])
        if any(r.get('product_id') is None for r in raw):
            raise ValueError('Inventory requires an approved product identity column')
        has_batch = any(r.get('batch') is not None for r in raw)
        for i, row in enumerate(raw, 1):
            pid = row['product_id']
            quantity = row.get('stock', row.get('quantity'))
            if quantity is None:
                raise ValueError('Inventory record has no approved stock/quantity value')
            if has_batch:
                if row.get('batch') is None:
                    raise ValueError('Mixed batch and non-batch stock grain')
                k = (pid, row['batch'], row.get('location'))
                if k in seen:
                    raise ValueError('Duplicate batch snapshot key; confirm grain instead of summing duplicates')
                batches.append(
                    dict(
                        id=i,
                        product_id=pid,
                        batch=row['batch'],
                        expiry=row.get('expiry'),
                        quantity=quantity,
                        sub_quantity=row.get('sub_quantity', 0),
                        purchase_price=row.get('purchase_price'),
                        sale_price=row.get('sale_price'),
                        source_file=row['source_file'],
                        source_row=row['source_row'],
                    )
                )
            else:
                k = pid
                if k in seen:
                    raise ValueError('Duplicate product snapshot key; select one snapshot or confirm batch grain')
                products[pid]['stock'] = quantity
            seen.add(k)
        dataset.relations = dict(products=list(products.values()), batches=batches)
    elif kind in {'customers', 'suppliers'}:
        identity = 'customer_id' if kind == 'customers' else 'supplier_id'
        balance = 'customer_balance' if kind == 'customers' else 'supplier_balance'
        accounts = {}
        for row in getattr(dataset, 'file_rows', []):
            k = row.get(identity)
            if k is None or row.get(balance) is None:
                raise ValueError('Account snapshot requires approved account ID and account-balance columns')
            if k in accounts and accounts[k]['balance'] != row[balance]:
                raise ValueError('Conflicting account snapshots; choose an as-of snapshot')
            accounts[k] = dict(
                id=k,
                name=row.get('supplier_name') if kind == 'suppliers' else None,
                balance=row[balance],
                source_file=row['source_file'],
                source_row=row['source_row'],
            )
        dataset.relations = {kind: list(accounts.values())}
    else:
        raise ValueError('Unknown explicitly selected file record kind')
    dataset.evidence['record_kind'] = kind
    return validate_dataset(dataset)


def parse_file_dates(dataset, context):
    """Ambiguous date text needs a source-bound format choice, never day-first guessing."""
    from app.analytics.capability_engine import clarify
    formats = {'dmy_slash': '%d/%m/%Y', 'mdy_slash': '%m/%d/%Y', 'dmy_dash': '%d-%m-%Y', 'mdy_dash': '%m-%d-%Y'}
    selected = context.get('source_date_format')
    needs_format = False
    for rows in dataset.relations.values():
        for row in rows:
            for field_name in ['date', 'expiry']:
                value = row.get(field_name)
                if value is None:
                    continue
                try:
                    if isinstance(value, datetime):
                        stamp = value
                    elif isinstance(value, date):
                        stamp = datetime.combine(value, datetime.min.time())
                    else:
                        stamp = datetime.fromisoformat(str(value))
                except ValueError:
                    if selected not in formats:
                        needs_format = True
                        continue
                    stamp = datetime.strptime(str(value), formats[selected])
                if stamp.tzinfo is not None:
                    stamp = stamp.astimezone(ZoneInfo(dataset.evidence.get('source_options', {}).get('timezone', 'Asia/Karachi')))
                row[field_name] = stamp.isoformat()
    if needs_format:
        return clarify(
            'source_date_format',
            'Selected file ki date format kaunsi hai? Ambiguous day/month ko guess nahin karunga.',
            [('DD/MM/YYYY', 'dmy_slash'), ('MM/DD/YYYY', 'mdy_slash'), ('DD-MM-YYYY', 'dmy_dash'), ('MM-DD-YYYY', 'mdy_dash')],
        )
    dataset.evidence['date_policy'] = 'ISO/Excel typed dates, or explicit source format; offset timestamps converted to ' + dataset.evidence.get('source_options', {}).get('timezone', 'Asia/Karachi')
    return None


# ---------------------------------------------------------------------------
# Dataset validation & loading
# ---------------------------------------------------------------------------

def validate_dataset(dataset):
    """Verify identities before any join; unknown values are not defaulted."""
    for role, rows in dataset.relations.items():
        seen = set()
        for row in rows:
            if row.get('id') is None or row['id'] in seen:
                raise ValueError('Missing/duplicate semantic key: ' + role)
            seen.add(row['id'])
    dataset.evidence['source_readiness'] = assess_source(dataset.relations, dataset.policies)
    dataset.evidence['product_identity'] = audit_product_references(dataset)
    return dataset


def load_relational(engine, selected, profile, database, *, policies=None, require_fk=True):
    validate_profile(profile)
    inspector = inspect(engine)
    available = set(inspector.get_table_names())
    selected = set(selected)
    relations = {}
    mapping = {}
    total = 0
    start = time.monotonic()
    for role, spec in profile.items():
        table = spec['table']
        if table not in selected:
            continue
        if table not in available:
            raise ValueError('Mapped table missing: ' + role)
        cols = {c['name'] for c in inspector.get_columns(table)}
        if spec['key'] not in cols:
            raise ValueError('Role profile key missing: ' + role)
        actual_pk = inspector.get_pk_constraint(table).get('constrained_columns')
        if actual_pk != [spec['key']] and spec.get('identity_kind') != 'approved_unique_business_key':
            raise ValueError('Role profile primary key mismatch: ' + role)
        missing = set(spec['fields'].values()) - cols
        if missing:
            raise ValueError('Mapped columns missing: ' + role + ': ' + ', '.join(sorted(missing)))
        fields = dict(spec['fields'])
        if require_fk:
            for child, parent_role, parent_col in spec.get('links', []):
                parent = profile[parent_role]['table']
                if parent not in selected:
                    continue
                if not any(
                    f['constrained_columns'] == [child] and f['referred_table'] == parent and f['referred_columns'] == [parent_col]
                    for f in inspector.get_foreign_keys(table)
                ):
                    raise ValueError('Role profile relationship mismatch: ' + role)
        mapping[role] = dict(table=table, fields=fields)
    with engine.connect() as conn:
        if engine.dialect.name == 'mssql':
            conn.exec_driver_sql('SET LOCK_TIMEOUT 2000')
        if engine.dialect.name == 'sqlite':
            conn.exec_driver_sql('PRAGMA query_only=ON')
        quote = engine.dialect.identifier_preparer.quote
        for role, spec in mapping.items():
            fields = spec['fields']
            physical = list(dict.fromkeys(fields.values()))
            sql = 'SELECT ' + ','.join(quote(c) for c in physical) + ' FROM ' + quote(spec['table']) + ' ORDER BY ' + quote(fields['id'])
            rows = []
            for i, row in enumerate(conn.execute(text(sql)).mappings(), 1):
                total += 1
                if total > 100000 or time.monotonic() - start > 20:
                    raise ValueError('Semantic source read budget')
                rows.append(dict({k: row[v] for k, v in fields.items()}, source_file=f'sql://{database}/{spec["table"]}', source_row=i))
            relations[role] = rows
    validate_dataset(Dataset(relations))
    relations, relationships = bind_relationships(relations, profile)
    evidence = dict(
        adapter='semantic_role_profiles_v1',
        database=database,
        bindings=mapping,
        relationships=relationships,
        complete_selected_relations=True,
        snapshot_sha256=hashlib.sha256(json.dumps(relations, sort_keys=True, default=str).encode()).hexdigest(),
    )
    return validate_dataset(Dataset(relations, policies or {}, evidence))


def _file_dataset(records, domain):
    if len(records) != 1:
        raise ValueError('Select one file snapshot; overlapping files are not automatically merged')
    from app.connectors.base import detect_connector
    from app.schema.profile import source_signature, source_identity, confirmed_mapping
    from app.schema.source_contract import read_frame
    rec = records[0]
    connector = detect_connector(rec.file_path)
    frame = read_frame(connector, rec.file_path, domain)
    if len(frame) > 100000:
        raise ValueError('Semantic source row budget')
    sig = source_signature(list(frame.columns), connector.__class__.__name__, domain, source_identity(rec.file_path, frame.attrs.get('selected_sheet')))
    mapping = confirmed_mapping(sig, frame, domain)
    if mapping is None:
        raise ValueError('Source requires an approved column mapping')
    return build_file_dataset(frame, mapping, rec, sig)


def load_dataset(sources, domain='pharmacy'):
    mode, payload = sources
    if mode == 'generic_files':
        return _file_dataset(payload, domain)
    if mode == 'connected_db':
        from app.connectors.sql import SQLConnector
        name, records, registry = payload
        rec = registry.get_db_connection(name)
        if rec is None:
            raise ValueError('Selected database is not registered')
        connector = SQLConnector(rec.connection_string, db_type=rec.db_type)
        engine = connector._get_engine()
        if not hasattr(engine, 'dialect'):
            engine.close()
            engine = create_engine('sqlite://', creator=connector._get_engine)
        selected = {r.table_name for r in records if getattr(r, 'table_name', None)}
        from app.schema.profile import _get_store_dir  # noqa: F401
        from app.schema.relational_review import schema_signature, profile_path
        signature = schema_signature(engine, name, selected)
        saved = profile_path(signature)
        profile = json.loads(saved.read_text()) if saved.is_file() else None
        if profile is None:
            if not {'tbl_SalesHeader', 'tbl_Products'} <= set(inspect(engine).get_table_names()):
                raise ValueError('Unrecognized database layout needs an approved semantic role profile')
            profile = dict(relations=POS, policies={})
        result = load_relational(engine, selected, profile['relations'], name, policies=profile.get('policies', {}), require_fk=profile.get('require_fk', True))
        if profile.get('version') == 2:
            result.evidence['analytics_review'] = dict(version=2, grains=profile['grains'], schema_signature=signature)
        return result
    if mode == 'asaan_sqlite':
        paths, scope = payload
        all_relations = {}
        bindings = {}
        combined_policies = {}
        legacy_sales = True
        for alias, path in paths.items():
            if alias not in ASAAN:
                continue
            engine = create_engine('sqlite://', creator=lambda p=Path(path): sqlite3.connect(p.resolve().as_uri() + '?mode=ro', uri=True))
            selected = scope.get(alias)
            if selected is None:
                selected = set(inspect(engine).get_table_names())
            from app.schema.relational_review import schema_signature, profile_path
            saved = profile_path(schema_signature(engine, alias, selected))
            profile = json.loads(saved.read_text()) if saved.is_file() else dict(relations=ASAAN[alias], policies={'stock_price_basis': 'main_unit_with_sub_items'})
            if alias == 'sales' and profile.get('version') == 2:
                legacy_sales = False
            try:
                ds = load_relational(engine, selected, profile['relations'], alias, policies=profile.get('policies', {}), require_fk=profile.get('require_fk', False))
            finally:
                engine.dispose()
            if set(all_relations) & set(ds.relations):
                raise ValueError('Overlapping semantic relations across selected databases need a reviewed federation contract')
            for policy, value in ds.policies.items():
                if policy in combined_policies and combined_policies[policy] != value:
                    raise ValueError('Conflicting source policies: ' + policy)
                combined_policies[policy] = value
            all_relations.update(ds.relations)
            bindings[alias] = ds.evidence
        by_name = {}
        for product in all_relations.get('products', []):
            by_name.setdefault(str(product.get('name', '')).strip().casefold(), []).append(product['id'])
        for row in all_relations.get('lines', []) if legacy_sales else []:
            matches = by_name.get(str(row.get('name', '')).strip().casefold(), [])
            if len(matches) == 1:
                row['product_id'] = matches[0]
        return validate_dataset(Dataset(all_relations, combined_policies, dict(adapter='registered_asaan_roles_v1', sources=bindings)))
    raise ValueError('Unsupported semantic source mode')
