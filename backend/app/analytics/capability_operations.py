"""Role-based history, account, activity, comparison, record-grain, and inventory operations shared by all connectors."""
import calendar
import hashlib
import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo


def page(rows, dataset, plan, today, context, size=100):
    """Snapshot-bound paging over complete semantic result rows."""
    relevant = {
        k: context[k]
        for k in [
            'product_selection',
            'product_query',
            'display_grain',
            'expiry_horizon_days',
            'inventory_expiry_mode',
            'reporting_period',
            'calculation_kind',
        ]
        if k in context
    }
    fingerprint = hashlib.sha256(
        json.dumps(
            dict(relations=dataset.relations, plan=plan, reference_date=str(today), context=relevant),
            sort_keys=True,
            default=str,
        ).encode()
    ).hexdigest()
    request = context.get('pagination', {})
    offset = request.get('offset', 0)
    if type(offset) is not int or offset < 0 or offset > len(rows):
        raise ValueError('Invalid page offset')
    if request and request.get('fingerprint') != fingerprint:
        raise ValueError('Source snapshot or query changed; restart the report')
    end = min(offset + size, len(rows))
    metadata = dict(
        offset=offset,
        page_size=size,
        total_records=len(rows),
        has_more=end < len(rows),
        next_offset=end if end < len(rows) else None,
        fingerprint=fingerprint,
    )
    return rows[offset:end], metadata


def execute_records(plan, ds, today, context):
    """Record-grain operations using only approved semantic relations."""
    from app.analytics.capability_engine import answer, clarify, unsupported, number, day, index, _period, _within, _entity, _group
    kind = context.get('calculation_kind')
    if kind not in {'distinct_sold_products', 'latest_purchase_date', 'invoice_record_max', 'intraday_invoice_count', 'purchased_quantity'}:
        return None
    if plan['group'] and kind != 'purchased_quantity':
        return unsupported('record calculation cannot substitute grouped aggregates')
    allowed = {'product', 'distinct'} if kind == 'distinct_sold_products' else {'product'} if kind in {'latest_purchase_date', 'purchased_quantity'} else set()
    if set(plan['filters']) - allowed:
        return unsupported('unverified condition for record calculation')
    rel = ds.relations
    if kind == 'purchased_quantity':
        bounds = _period(plan, context, today)
        if isinstance(bounds, dict):
            return bounds
        products = rel.get('products', [])
        pindex = index(products)
        entity = _entity(plan, context, products)
        if isinstance(entity, dict):
            return entity
        headers = index(rel.get('purchase_headers', []))
        lines = rel.get('purchase_lines', [])
        if not headers or not lines:
            return unsupported('purchase_headers', 'purchase_lines')
        rows = []
        for line in lines:
            if entity is not None and line.get('product_id') not in entity:
                continue
            header = headers.get(line.get('invoice_id'))
            if header is None:
                raise ValueError('Orphan purchase line')
            d = line.get('date') or header.get('date')
            row = dict(line, date=d)
            if not _within(row, bounds):
                continue
            if row.get('quantity') is None:
                return unsupported('purchase_lines.quantity')
            prod = pindex.get(row.get('product_id'), {})
            unit = row.get('unit') or prod.get('unit') or 'recorded_unit'
            rows.append(dict(row, product=row.get('name') or prod.get('name') or row.get('product_id'), unit=unit, quantity=number(row['quantity'])))
        groups = ['product', 'unit'] if entity is not None or 'product' in plan.get('group', []) else ['unit']
        return answer(
            dict(columns=groups + ['value'], rows=_group(rows, 'quantity', groups)),
            rows,
            ds,
            today,
            'Recorded purchased quantities from purchase lines; native units kept separate without conversion',
            date_range=[str(d) for d in bounds] if bounds else 'all selected records',
            match_status='matched_records' if rows else 'no_matching_records',
            calculation_kind='purchased_quantity',
        )
    if kind == 'latest_purchase_date':
        if plan['metric'] != 'purchase_amount' or plan['operation'] != 'list':
            return unsupported('latest purchase plan shape')
        products = rel.get('products', [])
        entity = _entity(plan, context, products)
        if isinstance(entity, dict):
            return entity
        if entity is None:
            return clarify('product_selection', 'Latest purchase kis medicine ki chahiye? Verified naam ya code dein.')
        headers = index(rel.get('purchase_headers', []))
        rows = []
        if not headers or not rel.get('purchase_lines'):
            return unsupported('purchase headers and lines')
        for line in rel['purchase_lines']:
            if line.get('product_id') not in entity:
                continue
            header = headers.get(line.get('invoice_id'))
            if header is None:
                raise ValueError('Orphan purchase line')
            rows.append(dict(line, date=day(header.get('date'))))
        latest = max((r['date'] for r in rows), default=None)
        selected = [r for r in rows if r['date'] == latest]
        seen = set()
        result = []
        for r in sorted(selected, key=lambda r: (str(r['product_id']), str(r['invoice_id']), str(r['id']))):
            key = (r['product_id'], r['invoice_id'])
            if key not in seen:
                result.append([r['product_id'], r['invoice_id'], str(r['date'])])
                seen.add(key)
        shown, paging = page(result, ds, plan, today, context)
        return answer(
            dict(columns=['product_id', 'purchase_id', 'recorded_purchase_date'], rows=shown, pagination=paging),
            selected,
            ds,
            today,
            'Latest recorded purchase date; all same-date purchases retained; date-only data cannot establish intraday ordering',
            rows_capped=paging['has_more'],
            match_status='matched_records' if selected else 'no_matching_records',
        )
    if kind == 'intraday_invoice_count':
        if plan['metric'] != 'invoice_count' or plan['operation'] != 'count':
            return unsupported('intraday invoice count plan shape')
        interval = context.get('intraday_interval')
        if not isinstance(interval, list) or len(interval) != 2:
            return unsupported('explicit intraday boundaries required')
        start, end = map(datetime.fromisoformat, interval)
        if start.tzinfo is None or end.tzinfo is None or end <= start:
            raise ValueError('Invalid zoned intraday interval')
        rows = rel.get('headers', [])
        if not rows:
            return unsupported('headers')
        precision = ds.evidence.get('source_date_precision')
        if precision == 'date_only' or context.get('source_timestamp_precision') == 'date_only':
            return unsupported('source dates lack time-of-day precision')
        if precision == 'unconfirmed' and context.get('source_timestamp_precision') != 'timestamp':
            return clarify(
                'source_timestamp_precision',
                'File ki dates ko full original timestamps kehna verified hai? Date-only values ko midnight timestamps nahin samjha jayega.',
                [('Original values full timestamps hain', 'timestamp'), ('Sirf calendar dates hain', 'date_only')],
            )
        parsed = []
        naive = False
        for row in rows:
            value = row.get('date')
            raw = str(value)
            if len(raw) <= 10:
                return unsupported('source dates lack time-of-day precision')
            stamp = datetime.fromisoformat(raw)
            naive |= stamp.tzinfo is None
            parsed.append((row, stamp))
        zone = ds.policies.get('timestamp_timezone') or ds.evidence.get('source_options', {}).get('timezone') or context.get('source_timestamp_timezone')
        if naive and not zone:
            return clarify(
                'source_timestamp_timezone',
                'Source ke timezone-naive timestamps kis timezone mein recorded hain? Source owner se confirm karein.',
                [('Asia/Karachi local time', 'Asia/Karachi'), ('UTC timestamps', 'UTC')],
            )
        selected = [row for row, stamp in parsed if start <= (stamp.replace(tzinfo=ZoneInfo(zone)) if stamp.tzinfo is None else stamp) < end]
        return answer(
            dict(value=len(selected)),
            selected,
            ds,
            today,
            'Count of recorded invoices within explicit start-inclusive/end-exclusive zoned timestamps',
            timestamp_interval=interval,
            source_timestamp_timezone=zone or 'offset-aware source values',
            match_status='matched_records' if selected else 'no_matching_records',
        )
    bounds = _period(plan, context, today)
    if isinstance(bounds, dict):
        return bounds
    if kind == 'invoice_record_max':
        if plan['metric'] != 'invoice_amount' or plan['operation'] != 'max':
            return unsupported('per-invoice maximum shape')
        source = rel.get('headers', [])
        if not source:
            return unsupported('headers')
        selected = [r for r in source if _within(r, bounds)]
        value = max((number(r.get('amount')) for r in selected), default=None)
        return answer(
            dict(value=value),
            selected,
            ds,
            today,
            'Maximum individual recorded invoice amount; not a maximum grouped sum',
            date_range=[str(d) for d in bounds] if bounds else 'all selected records',
            match_status='matched_records' if selected else 'no_matching_records',
        )
    if plan['metric'] != 'sold_quantity' or plan['operation'] != 'count' or plan['filters'].get('distinct') != 'product':
        return unsupported('distinct product count plan shape')
    if 'product' in plan['filters']:
        return unsupported('distinct product count with a named product requires separate entity resolution')
    source = rel.get('lines', [])
    headers = index(rel.get('headers', []))
    selected = []
    if not source:
        return unsupported('lines')
    for line in source:
        row = dict(line)
        header = headers.get(line.get('invoice_id'))
        if row.get('date') is None:
            if header is None:
                raise ValueError('Orphan sales line')
            row['date'] = header.get('date')
        if _within(row, bounds):
            selected.append(row)
    if any(r.get('product_id') is None for r in selected):
        return unsupported('verified product identity on every selected sales line; labels cannot substitute')
    return answer(
        dict(value=len({r['product_id'] for r in selected})),
        selected,
        ds,
        today,
        'Distinct verified recorded product IDs appearing on sales lines; not units, invoice count or never-sold products',
        date_range=[str(d) for d in bounds] if bounds else 'all selected records',
        match_status='matched_records' if selected else 'no_matching_records',
    )


def execute_activity(plan, ds, today, context):
    """Source-bound activity predicates with explicit period and threshold policies."""
    from app.analytics.capability_engine import _period, _within, _has, _entity, index, day, number, answer, clarify, unsupported
    m = plan['metric']
    f = plan['filters']
    stock = f.get('stock')
    sales = f.get('sales')
    if not (
        (m == 'sold_quantity' and sales is not None)
        or (m == 'stock_quantity' and stock in {'dead', 'overstock', 'high'})
        or (m == 'stock_movement' and stock in {'low', 'below_reorder_level'})
    ):
        return None
    if plan['operation'] not in {'list', 'rank'}:
        return clarify(
            'activity_output',
            'Plan mein numeric quantity hai. Kya matching products ki activity list chahiye?',
            [('Matching products ki list, quantity ka invented total nahin', 'list')],
        )
    if set(f) - {'product', 'sales', 'stock', 'inactive_days', 'movement'}:
        return unsupported('unmapped activity predicate')
    if m == 'stock_movement' and f.get('movement') not in {'fast', 'slow'}:
        return unsupported('unmapped activity movement')
    if 'lines' not in ds.relations or 'products' not in ds.relations:
        return unsupported('joined sales history and product catalog')
    if 'inactive_days' in f:
        count = f['inactive_days']
        if type(count) is not int or not 1 <= count <= 3660:
            return unsupported('operation:invalid inactivity window')
        if plan['time'] not in {'now', 'unspecified', 'last_days:' + str(count)}:
            return dict(status='replan_required', reasons=['conflicting_inactivity_period'])
        bounds = (today - timedelta(days=count - 1), today + timedelta(days=1))
    else:
        bounds = _period(plan, context, today)
    if isinstance(bounds, dict):
        return bounds
    if stock in {'dead', 'overstock', 'high'} and bounds is None:
        return clarify('reporting_period', 'Is stock decision ke liye finite sales interval chahiye; misal pichlay 90 din.')
    products = ds.relations['products']
    headers = index(ds.relations.get('headers', []))
    catalog = index(products)
    entity = _entity(plan, context, products)
    if isinstance(entity, dict):
        return entity
    active = {pid: set() for pid in catalog}
    for r in ds.relations['lines']:
        pid = r.get('product_id')
        if pid not in catalog:
            return unsupported('verified sales-line product identity in selected catalog')
        h = headers.get(r.get('invoice_id'))
        value = r.get('date') if r.get('date') is not None else h.get('date') if h else None
        if value is None:
            return unsupported('verified sales date or invoice relation')
        d = day(value)
        if bounds and not bounds[0] <= d < bounds[1]:
            continue
        active[pid].add(str(d))
    threshold = None
    if sales == 'occasional':
        if bounds is None:
            return clarify('reporting_period', 'Occasional sales ke liye finite interval chahiye, misal pichlay 30 din.')
        threshold = context.get('occasional_active_days')
        if threshold is None:
            return clarify('occasional_active_days', 'Selected interval mein maximum kitne active-sales days ko occasional kahen?', numeric=True)
    elif sales not in {None, 'never'}:
        return unsupported('unmapped sales-activity definition')
    if stock in {'overstock', 'high'}:
        return clarify('overstock_policy', 'Overstock ke liye approved maximum stock ya days-cover policy chahiye; recorded minimum stock ko maximum nahin bana sakta.')
    if stock and not _has(products, 'stock'):
        return unsupported('product-master stock for activity/stock intersection')
    if stock in {'low', 'below_reorder_level'} and not _has(products, 'reorder_level'):
        return unsupported('products.reorder_level')
    rows = []
    result = []
    for product in products:
        pid = product['id']
        days = len(active[pid])
        quantity = number(product['stock']) if product.get('stock') is not None else None
        if entity is not None and pid not in entity:
            continue
        if sales == 'never' and days:
            continue
        if sales == 'occasional' and not 0 < days <= threshold:
            continue
        if stock == 'dead' and (quantity <= 0 or days):
            continue
        if stock in {'low', 'below_reorder_level'} and not quantity < number(product['reorder_level']):
            continue
        rows.append(product)
        result.append([pid, product.get('name') or pid, days, quantity, product.get('unit')])
    if m == 'stock_movement':
        result.sort(key=lambda r: (-r[2] if f.get('movement') == 'fast' else r[2], str(r[0])))
    else:
        result.sort(key=lambda r: str(r[0]))
    limit = context.get('limit', 100)
    return answer(
        dict(columns=['product_id', 'product', 'active_sales_days', 'recorded_stock', 'native_unit'], rows=result[:limit]),
        rows,
        ds,
        today,
        'Observed activity and stock predicates; absence of sales is within selected source/interval only',
        date_range=[str(x) for x in bounds] if bounds else 'all selected records',
        rows_capped=len(result) > limit,
        match_status='matched_records' if result else 'no_matching_records',
    )


def compare_recorded(plan, ds, today, context):
    """Descriptive comparisons only; no unobserved activity or forecasts inferred."""
    from app.analytics.capability_engine import _numeric, _period, answer, clarify, unsupported
    filters = plan['filters']
    groups = plan['group']
    if filters.get('weekday') == 'weekend_vs_weekdays':
        if set(filters) - {'weekday'} or groups not in ([], ['weekday']):
            return unsupported('unmapped weekday comparison condition')
        bounds = _period(plan, context, today)
        if isinstance(bounds, dict):
            return bounds
        basis = context.get('weekday_comparison_basis')
        if basis not in {'recorded_total', 'per_recorded_day'}:
            return clarify(
                'weekday_comparison_basis',
                'Weekend aur weekdays ko kis basis par compare karna hai?',
                [
                    ('Recorded sales totals; group sizes different ho sakte hain', 'recorded_total'),
                    ('Har recorded sales day ka average; unrecorded days excluded', 'per_recorded_day'),
                ],
            )
        p = dict(plan, operation='sum' if plan['metric'] != 'invoice_count' else 'count', group=['day'], filters={})
        result = _numeric(p, ds, context, today)
        if result['status'] != 'answer':
            return result
        buckets = {'weekday': [], 'weekend': []}
        for d, value in result['result']['rows']:
            buckets['weekend' if date.fromisoformat(d).weekday() >= 5 else 'weekday'].append(Decimal(str(value)))
        output = []
        for key, values in buckets.items():
            output.append([key, len(values), float(sum(values) / len(values) if basis == 'per_recorded_day' and values else sum(values)) if values else None])
        out = answer(
            dict(columns=['day_kind', 'recorded_days', 'value'], rows=output),
            [],
            ds,
            today,
            'Observed weekday/weekend comparison; missing/unrecorded days are not inferred as zero',
            comparison_basis=basis,
        )
        out['sources'] = result['sources']
        return out
    if set(filters) - {'product', 'category'}:
        return unsupported('unmapped comparison filter')
    token = plan['time']
    if token == 'today_vs_yesterday':
        periods = [(today - timedelta(days=1), today), (today, today + timedelta(days=1))]
    elif token == 'current_month_vs_previous_month':
        basis = context.get('month_comparison_basis')
        if basis not in {'full_previous', 'matched_to_date'}:
            return clarify(
                'month_comparison_basis',
                'Is month-to-date ko pichlay mahine ke kis hisse se compare karna hai?',
                [
                    ('Pichla mukammal calendar month; periods unequal ho sakte hain', 'full_previous'),
                    ('Pichlay mahine ki isi tareekh tak', 'matched_to_date'),
                ],
            )
        end = today.replace(day=1)
        previous = (end - timedelta(days=1)).replace(day=1)
        cutoff = end if basis == 'full_previous' else previous.replace(day=min(today.day, calendar.monthrange(previous.year, previous.month)[1])) + timedelta(days=1)
        periods = [(previous, cutoff), (end, today + timedelta(days=1))]
    elif token.startswith('month_compare:'):
        parts = token.split(':')
        if len(parts) != 3:
            return unsupported('operation:comparison time convention ' + token)
        m1, m2 = int(parts[1]), int(parts[2])
        if not (1 <= m1 <= 12 and 1 <= m2 <= 12):
            return unsupported('operation:comparison time convention ' + token)
        y1 = today.year if m1 <= today.month else today.year - 1
        y2 = today.year if m2 <= today.month else today.year - 1
        start1 = date(y1, m1, 1)
        end1 = date(y1 + (m1 == 12), (m1 % 12) + 1, 1)
        start2 = date(y2, m2, 1)
        end2 = date(y2 + (m2 == 12), (m2 % 12) + 1, 1)
        periods = [(start1, end1), (start2, end2)]
    else:
        return unsupported('operation:comparison time convention ' + token)
    results = []
    for start, end in periods:
        p = dict(plan, operation='count' if plan['metric'] == 'invoice_count' else 'sum', time='date_range:' + str(start) + ':' + str(end - timedelta(days=1)))
        ctx = {k: v for k, v in context.items() if k != 'reporting_period'}
        result = _numeric(p, ds, ctx, today)
        if result['status'] != 'answer':
            return result
        results.append(result)

    def values(result):
        r = result['result']
        return {tuple(row[:-1]): row[-1] for row in r['rows']} if 'rows' in r else {(): r['value']}

    before, after = map(values, results)
    rows = []
    for key in sorted(set(before) | set(after), key=lambda k: tuple(map(str, k))):
        a = before.get(key)
        b = after.get(key)
        change = None if a is None or b is None else Decimal(str(b)) - Decimal(str(a))
        pct = None if a in (None, 0) or change is None else change / abs(Decimal(str(a))) * 100
        rows.append(list(key) + [a, b, change, pct])
    out = answer(
        dict(columns=groups + ['previous_recorded', 'current_recorded', 'change', 'change_percent'], rows=rows),
        [],
        ds,
        today,
        'Descriptive recorded comparison; percent change undefined for zero/missing baseline',
        comparison_periods=[[str(a), str(b)] for a, b in periods],
        missing_groups_policy='no matching value is unknown, never silently zero',
    )
    out['sources'] = [r for result in results for r in result.get('sources', [])][:100]
    return out


def execute_extension(plan, ds, today, context):
    recorded = execute_records(plan, ds, today, context)
    if recorded is not None:
        return recorded
    from app.analytics.capability_engine import answer, clarify, unsupported, number, day, index, _has, _entity, _period, _within, norm, aggregate
    metric = plan['metric']
    op = plan['operation']
    filters = plan['filters']
    groups = plan['group']
    rel = ds.relations
    activity = execute_activity(plan, ds, today, context)
    if activity is not None:
        return activity
    if metric == 'product_lookup':
        if op not in {'exists', 'list'} or groups:
            return unsupported('operation:product_lookup')
        products = rel.get('products', [])
        if not products:
            return unsupported('products')
        query = filters.get('product') or filters.get('salt') or filters.get('category') or context.get('product_query')
        if not query or not isinstance(query, str):
            return clarify('product_selection', 'Kis medicine ya formula ko check karna hai? Naam ya salt dein.')
        import re
        q_norm = norm(query)
        q_tokens = re.findall(r'[a-z]+|\d+(?:\.\d+)?', q_norm)
        matched = []
        for p in products:
            p_name = norm(p.get('name', ''))
            p_salt = norm(p.get('salt', '') or p.get('formula', '') or '')
            p_cat = norm(p.get('category', '') or '')
            p_id = norm(p.get('id', ''))
            haystack = f"{p_name} {p_salt} {p_cat} {p_id}"
            h_tokens = re.findall(r'[a-z]+|\d+(?:\.\d+)?', haystack)
            if q_norm in haystack or (q_tokens and set(q_tokens).issubset(set(h_tokens))):
                matched.append(p)
        if not matched and q_tokens:
            def _edit_le2(a, b):
                if abs(len(a) - len(b)) > 2:
                    return False
                dp = list(range(len(b) + 1))
                for i, ca in enumerate(a, 1):
                    ndp = [i]
                    for j, cb in enumerate(b, 1):
                        ndp.append(min(dp[j] + 1, ndp[-1] + 1, dp[j - 1] + (0 if ca == cb else 1)))
                    dp = ndp
                return dp[-1] <= 2
            for p in products:
                p_tokens = re.findall(r'[a-z]+|\d+(?:\.\d+)?', norm(p.get('name', '')))
                if all(any(qt == pt or (len(qt) >= 4 and len(pt) >= 4 and _edit_le2(qt, pt)) for pt in p_tokens) for qt in q_tokens):
                    matched.append(p)
        rows = [[p.get('id'), p.get('name'), p.get('unit'), p.get('stock')] for p in matched[:100]]
        return answer(
            dict(columns=['product_id', 'product', 'unit', 'recorded_stock'], rows=rows),
            matched,
            ds,
            today,
            'Recorded product catalog lookup; matched by name, code, formula or category',
            match_status='matched_records' if matched else 'no_matching_records',
        )
    if metric == 'multi_request':
        if op != 'list' or groups or set(filters) != {'outputs'}:
            return unsupported('operation:multi-request shape')
        children = filters['outputs']
        if not isinstance(children, list) or not 2 <= len(children) <= 4 or any(c.get('metric') == 'multi_request' for c in children):
            return unsupported('operation:nested or invalid multi-request')
        from app.analytics.capability_engine import execute
        outcomes = [execute(child, ds, today, context) for child in children]
        for i, result in enumerate(outcomes):
            if result is None:
                return unsupported('capability:' + children[i]['metric'])
            if result['status'] != 'answer':
                return dict(result, component_outcomes=outcomes, requested_outputs=[p['metric'] for p in children])
        if any('value' not in r['result'] for r in outcomes):
            return unsupported('operation:multi-request table composition')
        selected = []
        for result in outcomes:
            selected.extend(result.get('sources', []))
        out = answer(
            dict(columns=['measure', 'value'], rows=[[child['metric'], result['result']['value']] for child, result in zip(children, outcomes)]),
            [],
            ds,
            today,
            'Separate recorded measures; all requested outputs must validate',
        )
        out['sources'] = selected[:100]
        out['component_outcomes'] = outcomes
        return out
    if metric in {'invoice_amount', 'sales_line_amount', 'invoice_count'} and op == 'compare':
        return compare_recorded(plan, ds, today, context)
    if metric == 'supplier_products' and op == 'rank':
        if groups != ['supplier'] or filters.get('distinct') != 'product' or set(filters) - {'distinct', 'ranking', 'limit'}:
            return unsupported('unmapped supplier product-count ranking')
        if filters.get('ranking') not in {None, 'highest', 'lowest'}:
            return unsupported('unmapped supplier ranking direction')
        bounds = _period(plan, context, today)
        if isinstance(bounds, dict):
            return bounds
        headers = index(rel.get('purchase_headers', []))
        suppliers = index(rel.get('suppliers', []))
        lines = rel.get('purchase_lines', [])
        if not lines:
            return unsupported('purchase_lines')
        identities = {}
        used = []
        for line in lines:
            header = headers.get(line.get('invoice_id'))
            if header is None:
                raise ValueError('Orphan purchase line')
            if not _within(header, bounds):
                continue
            sid = header.get('supplier_id')
            pid = line.get('product_id')
            if sid not in suppliers or pid is None:
                return unsupported('verified supplier and product identities')
            identities.setdefault(sid, set()).add(pid)
            used.append(line)
        descending = filters.get('ranking') != 'lowest'
        ranked = sorted(identities, key=lambda sid: ((-1 if descending else 1) * len(identities[sid]), str(sid)))
        limit = filters.get('limit', context.get('limit', 10))
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError('Ranking limit outside supported range')
        return answer(
            dict(columns=['supplier_id', 'supplier', 'distinct_product_count'], rows=[[sid, suppliers[sid].get('name') or str(sid), len(identities[sid])] for sid in ranked[:limit]]),
            used,
            ds,
            today,
            'Distinct recorded product IDs per supplier in selected purchase history; repeated purchase lines count once',
            rows_capped=len(ranked) > limit,
        )
    if metric == 'order_status':
        if op != 'list' or groups or filters.get('order') != 'pending' or set(filters) - {'order'}:
            return unsupported('unmapped order-status request')
        headers = rel.get('purchase_headers', [])
        if not headers:
            return unsupported('purchase_headers')
        basis = context.get('pending_order_basis')
        selected_status = context.get('pending_status_selection')
        if _has(headers, 'posted') and _has(headers, 'cancelled'):
            if basis != 'unposted_not_cancelled':
                return clarify(
                    'pending_order_basis',
                    'Pending se source ke unposted aur not-cancelled orders murad hain? Unreceived ya unpaid status alag hai.',
                    [('Unposted aur not cancelled recorded orders', 'unposted_not_cancelled')],
                )
            if any(r['posted'] not in {True, False, 0, 1} or r['cancelled'] not in {True, False, 0, 1} for r in headers):
                return unsupported('verified posted/cancelled boolean encoding')
            selected = [r for r in headers if not r['posted'] and not r['cancelled']]
        elif _has(headers, 'status'):
            observed = sorted({str(r['status']) for r in headers})
            if selected_status is None:
                return clarify('pending_status_selection', 'Source ka kaunsa recorded status pending maana jaye?', [(v, v) for v in observed])
            if selected_status not in observed:
                return dict(status='replan_required', reasons=['status_catalog_changed'])
            selected = [r for r in headers if str(r['status']) == selected_status]
        else:
            return unsupported('recorded order status or posted/cancelled fields')
        if plan['time'] not in {'now', 'all'}:
            bounds = _period(plan, context, today)
            if isinstance(bounds, dict):
                return bounds
            selected = [r for r in selected if _within(r, bounds)]
        selected.sort(key=lambda r: (str(r.get('date')), str(r['id'])), reverse=True)
        return answer(
            dict(
                columns=['purchase_id', 'recorded_date', 'recorded_amount', 'recorded_status', 'posted', 'cancelled'],
                rows=[[r['id'], str(r.get('date')), r.get('amount'), r.get('status'), r.get('posted'), r.get('cancelled')] for r in selected[:100]],
            ),
            selected,
            ds,
            today,
            'Recorded orders under explicitly selected pending-state rule; not inferred receipt/payment state',
            pending_rule=basis or selected_status,
            rows_capped=len(selected) > 100,
        )
    if metric in {'customer_balance', 'supplier_balance'}:
        if plan['time'] != 'now' or filters:
            return unsupported('unmapped historical/filtered balance request')
        kind = 'customers' if metric == 'customer_balance' else 'suppliers'
        if op not in {'sum', 'list', 'rank'} or set(groups) - {'customer' if kind == 'customers' else 'supplier'}:
            return unsupported('operation:balance grouping')
        rows = rel.get(kind, [])
        if not _has(rows, 'balance'):
            return unsupported(kind + '.balance')
        identity = context.get('account_identity')
        if 'entity' in plan['needs'] or identity is not None:
            if identity is None:
                return clarify(
                    'account_identity',
                    'Kis account ka balance chahiye? Unresolved account ko tamam accounts ka total nahin banaya jayega.',
                    [(str(r.get('name') or r['id']) + ' [' + str(r['id']) + ']', [r['id'], r.get('name')]) for r in sorted(rows, key=lambda r: str(r['id']))[:40]],
                )
            matched = [r for r in rows if [r['id'], r.get('name')] == identity]
            if len(matched) != 1:
                return dict(status='replan_required', reasons=['account_identity_changed'])
            rows = matched
        basis = context.get('account_balance_basis')
        if basis not in {'signed_recorded', 'positive_only'}:
            return clarify(
                'account_balance_basis',
                'Recorded balances ka kaunsa hisaab chahiye? Positive/negative ki business interpretation source owner se confirm honi chahiye.',
                [('Signed recorded balance; advances/credits included', 'signed_recorded'), ('Sirf positive recorded balances', 'positive_only')],
            )
        chosen = [r for r in rows if basis != 'positive_only' or number(r['balance']) > 0]
        if op == 'sum' and not groups:
            result = {'value': aggregate([number(r['balance']) for r in chosen]) if chosen else 0.}
        else:
            chosen = sorted(chosen, key=lambda r: (-number(r['balance']), str(r['id'])))
            result = dict(columns=['account_id', 'account', 'recorded_balance'], rows=[[r['id'], r.get('name') or str(r['id']), number(r['balance'])] for r in chosen[: context.get('limit', 100)]])
        return answer(
            result,
            chosen,
            ds,
            today,
            'Recorded account balances, not a sum of invoice and account snapshots',
            balance_basis=basis,
            snapshot_asof='not independently verified',
            rows_capped=(op != 'sum' or bool(groups)) and len(chosen) > context.get('limit', 100),
        )
    if metric == 'purchase_amount' and op == 'list':
        if groups or filters:
            return unsupported('unmapped purchase-list grouping/filter')
        bounds = _period(plan, context, today)
        if isinstance(bounds, dict):
            return bounds
        headers = rel.get('purchase_headers', [])
        suppliers = index(rel.get('suppliers', []))
        if not headers:
            return unsupported('purchase_headers')
        if not _has(headers, 'date') or not _has(headers, 'amount'):
            return unsupported('purchase_headers.date/amount')
        selected = [r for r in headers if _within(r, bounds)]
        selected.sort(key=lambda r: (-day(r['date']).toordinal(), str(r['id'])))
        limit = context.get('limit', 100)
        columns = ['purchase_id', 'recorded_date', 'supplier_id', 'supplier', 'recorded_amount']
        result = dict(
            columns=columns,
            rows=[[r['id'], str(day(r['date'])), r.get('supplier_id'), suppliers.get(r.get('supplier_id'), {}).get('name'), number(r['amount'])] for r in selected[:limit]],
        )
        return answer(
            result,
            selected,
            ds,
            today,
            'Recorded purchase transactions, latest date first; source ID breaks ties',
            date_range=[str(x) for x in bounds] if bounds else 'all selected records',
            total_matching_transactions=len(selected),
            rows_capped=len(selected) > limit,
        )
    if metric == 'product_price':
        if set(filters) - {'product', 'price_type'} or groups or op != 'list':
            return unsupported('unmapped price-history request')
        if filters.get('price_type') != 'purchase':
            return unsupported('verified selling price history')
        if plan['time'] not in {'last_time', 'all'}:
            return unsupported('unmapped purchase-price time convention')
        entity = _entity(dict(plan, needs=sorted(set(plan['needs']) | {'entity'})), context, rel.get('products', []))
        if isinstance(entity, dict):
            return entity
        headers = index(rel.get('purchase_headers', []))
        candidates = []
        for r in rel.get('purchase_lines', []):
            if r.get('product_id') not in entity:
                continue
            h = headers.get(r.get('invoice_id'))
            if h is None:
                raise ValueError('Purchase line has no header')
            if r.get('unit_price') is None:
                return unsupported('purchase_lines.unit_price')
            candidates.append(dict(r, date=h.get('date'), supplier_id=h.get('supplier_id')))
        candidates.sort(key=lambda r: (-day(r['date']).toordinal(), str(r['invoice_id']), str(r['id'])))
        # Keep every same-day record. Date-only fields cannot resolve order within a day.
        shown = [r for r in candidates if plan['time'] == 'all' or day(r['date']) == day(candidates[0]['date'])]
        result = dict(
            columns=['product_id', 'purchase_id', 'line_id', 'recorded_date', 'recorded_unit_price', 'recorded_pack_size'],
            rows=[[r.get('product_id'), r['invoice_id'], r['id'], str(day(r['date'])), number(r['unit_price']), r.get('pack_size')] for r in shown[:100]],
        )
        return answer(
            result,
            shown,
            ds,
            today,
            'Recorded purchase-price entries; latest recorded date ties retained; pricing units unconverted',
            rows_capped=len(shown) > 100,
            match_status='matched_records' if shown else 'no_matching_records',
        )
    if metric == 'expiry_batches' and op == 'list':
        allowed = {'product', 'positive_stock', 'expiry', 'expiry_within_days', 'limit', 'batches', 'ranking'}
        if set(filters) - allowed or set(groups) - {'product'}:
            return unsupported('unmapped batch-list condition')
        if plan['time'] != 'now':
            return unsupported('historical batch stock snapshots')
        if filters.get('batches') not in {None, 'multiple'}:
            return unsupported('unmapped batch multiplicity')
        if filters.get('expiry') not in {None, 'near', 'expired', 'earliest'}:
            return unsupported('unmapped expiry condition')
        if filters.get('ranking') not in {None, 'earliest'}:
            return unsupported('unmapped batch ranking')
        if filters.get('expiry_within_days') is not None and filters.get('expiry') != 'near':
            return unsupported('unmapped expiry-window predicate')
        horizon = filters.get('expiry_within_days') or context.get('expiry_horizon_days')
        if horizon is not None and (isinstance(horizon, bool) or not 1 <= int(horizon) <= 3660):
            raise ValueError('Expiry horizon outside supported range')
        if filters.get('expiry') == 'near' and not horizon:
            return clarify('expiry_horizon_days', 'Kitne din ke andar expiry wali remaining stock chahiye?', numeric=True)
        products = index(rel.get('products', []))
        batches = rel.get('batches', [])
        if not products or not batches:
            return unsupported('products', 'batches')
        selected_products = _entity(plan, context, list(products.values()))
        if isinstance(selected_products, dict):
            return selected_products
        selected = []
        for r in batches:
            product = products.get(r.get('product_id'))
            if product is None:
                raise ValueError('Batch product identity missing')
            if selected_products is not None and product['id'] not in selected_products:
                continue
            quantity = number(r.get('quantity'))
            sub_quantity = number(r.get('sub_quantity', 0))
            expiry = day(r.get('expiry'))
            if (filters.get('positive_stock') or filters.get('expiry') in {'near', 'expired', 'earliest'}) and quantity <= 0 and sub_quantity <= 0:
                continue
            if filters.get('expiry') == 'expired' and expiry >= today:
                continue
            if filters.get('expiry') in {'near', 'earliest'} and expiry < today:
                continue
            if filters.get('expiry') == 'near' and expiry > today + timedelta(days=int(horizon)):
                continue
            selected.append(dict(r, product=product.get('name') or product['id'], expiry_date=str(expiry), recorded_quantity=quantity, recorded_sub_quantity=sub_quantity))
        if filters.get('batches') == 'multiple':
            identities = {}
            for r in selected:
                if r.get('batch') is None:
                    return unsupported('actual batch number for distinct-batch multiplicity')
                identities.setdefault(r['product_id'], set()).add(r['batch'])
            selected = [r for r in selected if len(identities[r['product_id']]) > 1]
        selected.sort(key=lambda r: (r['expiry_date'], str(r['id'])))
        limit = filters.get('limit') or context.get('limit', 100)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError('Batch limit outside supported range')
        columns = ['stock_record_id', 'product_id', 'product', 'batch', 'expiry_date', 'recorded_quantity']
        visible = selected[:limit]
        paging = None
        if 'limit' not in filters and context.get('display_grain') != 'distinct_products_with_matching_stock_records':
            visible, paging = page(selected, ds, plan, today, context)
        if context.get('display_grain') == 'distinct_products_with_matching_stock_records':
            identities = []
            for r in selected:
                if r['product_id'] not in identities and len(identities) < limit:
                    identities.append(r['product_id'])
            visible = [r for r in selected if r['product_id'] in identities]
        shown = [[r['id'], r['product_id'], r['product'], r.get('batch'), r['expiry_date'], r['recorded_quantity']] for r in visible]
        if any(number(r.get('sub_quantity', 0)) != 0 for r in batches):
            columns.append('recorded_sub_quantity')
            for output, r in zip(shown, visible):
                output.append(r['recorded_sub_quantity'])
        result = dict(columns=columns, rows=shown)
        if paging:
            result['pagination'] = paging
        return answer(
            result,
            selected,
            ds,
            today,
            'Selected recorded batch stock; expiry-ordered; no assumed dispensing or discount action',
            rows_capped=len(visible) < len(selected),
            matched_stock_records=len(selected),
            requested_limit=limit,
            display_grain=context.get('display_grain', 'stock_records'),
            match_status='matched_records' if selected else 'no_matching_records',
        )
    return None
