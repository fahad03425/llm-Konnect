"""Schema-driven transaction-grain financial answers for flat ledger exports."""
import re
import pandas as pd


def answer_financial_question(question, frame, columns):
    """Compute finance answers from detected column roles, never fixed names."""
    txn, amount, date_col = (columns.get(k) for k in ("transaction", "amount", "date"))
    if not txn or not amount or not date_col or frame.empty:
        return None
    q = re.sub(r"\s+", " ", str(question).casefold()).strip()
    if not re.search(r"\b(revenue|sales|billed|amount|value|paid|balance|unpaid|collection|collect|collected|outstanding|receivables?|discount|spend|spent|money|financial|individual transaction|bill value|transaction value|invoice value)\b",q):
        return None
    data = frame.loc[frame[txn].notna()].copy()
    data["_amount"] = pd.to_numeric(data[amount], errors="coerce").fillna(0)
    for role in ("paid", "balance", "discount"):
        col = columns.get(role)
        data[f"_{role}"] = pd.to_numeric(data[col], errors="coerce").fillna(0) if col else 0.0
    data["_date"] = pd.to_datetime(data[date_col], errors="coerce")
    dims = {r: columns.get(r) for r in ("branch", "customer", "category", "payment_method") if columns.get(r)}
    agg = {"_amount": "sum", "_date": "first"}
    for metric in ("paid", "balance", "discount"):
        agg[f"_{metric}"] = lambda s: s.iloc[0] if s.nunique(dropna=True) <= 1 else s.sum()
    for role, col in dims.items():
        data[f"_dim_{role}"] = data[col]
        agg[f"_dim_{role}"] = "first"
    if columns.get("payment_status"):
        data["_dim_payment_status"] = data[columns["payment_status"]]
        agg["_dim_payment_status"] = "first"
    tx = data.groupby(txn, dropna=True).agg(agg)
    if tx.empty:
        return None
    def out(answer, **values):
        return {"answer": answer, "values": {"status": "ok", **values}, "source_rows": frame["source_row"].tolist() if "source_row" in frame else (frame.index + 1).tolist()}
    money = lambda x: f"{float(x):,.2f}"
    def has_value(value):
        normalized_q=re.sub(r"[^a-z0-9]+"," ",q).strip()
        normalized_value=re.sub(r"[^a-z0-9]+"," ",str(value).casefold()).strip()
        return bool(re.search(rf"(?<![a-z0-9]){re.escape(normalized_value)}(?![a-z0-9])",normalized_q))
    month_numbers = {n: i for i, n in enumerate(("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"), 1)}
    month = next((n for n in month_numbers if re.search(rf"\b{n}\b", q)), None)
    year_match = re.search(r"\b(20\d{2})\b", q)
    year = int(year_match.group(1)) if year_match else int(tx._date.dt.year.mode().iloc[0])
    quarter_match = re.search(r"\bq([1-4])\b", q)
    quarter = int(quarter_match.group(1)) if quarter_match else None
    is_quarter = bool(quarter or re.search(r"\bquarters?\b", q))
    is_period = bool(month or is_quarter or re.search(r"\bmonth|january|february|march|april|may|june|july|august|september|october|november|december\b", q))

    if is_period:
        tx = tx.assign(_month=tx._date.dt.to_period("M"), _quarter=tx._date.dt.to_period("Q"))
        key = "_quarter" if is_quarter else "_month"
        groups = tx.groupby(key)
        metric = "_balance" if re.search(r"outstanding|unpaid|receivable|still need to collect|remains outstanding", q) else "_paid" if re.search(r"collected|collection|received", q) else "_amount"
        if re.search(r"collection rate", q):
            grouped = groups.apply(lambda g: 100 * g._paid.sum() / max(1, g._amount.sum()))
        elif re.search(r"unpaid.*percent|percent.*unpaid|outstanding.*percent|percent.*outstanding", q):
            grouped = groups.apply(lambda g: 100 * g._balance.sum() / max(1, g._amount.sum()))
        elif "average" in q:
            grouped = groups._amount.mean()
        else:
            grouped = groups[metric].sum()
        if re.search(r"\bgrowing|trend|across the three quarters?\b", q):
            vals = tx.groupby("_quarter")._amount.sum().sort_index()
            growth = "growing" if len(vals) > 1 and vals.is_monotonic_increasing else "not consistently growing"
            return out(f"Revenue is {growth}: " + "; ".join(f"{k}: {money(v)}" for k, v in vals.items()), quarterly_sales=vals.to_dict())
        if re.search(r"increase|decrease|from .+ to", q):
            qnums = [int(x) for x in re.findall(r"\bq([1-4])\b", q)]
            if len(qnums) >= 2:
                a,b=qnums[:2]
                av=tx.loc[tx._date.dt.year.eq(year)&tx._date.dt.quarter.eq(a),"_amount"].sum()
                bv=tx.loc[tx._date.dt.year.eq(year)&tx._date.dt.quarter.eq(b),"_amount"].sum()
                diff=bv-av
                return out(f"Revenue {'increased' if diff>=0 else 'decreased'} from Q{a} ({money(av)}) to Q{b} ({money(bv)}): {money(abs(diff))} ({abs(100*diff/max(1,av)):.2f}%).",from_revenue=float(av),to_revenue=float(bv),change=float(diff))
            mentioned = [(n, month_numbers[n]) for n in month_numbers if re.search(rf"\b{n}\b", q)]
            if len(mentioned) >= 2:
                (a, am), (b, bm) = mentioned[:2]
                av = tx.loc[tx._date.dt.year.eq(year) & tx._date.dt.month.eq(am), "_amount"].sum()
                bv = tx.loc[tx._date.dt.year.eq(year) & tx._date.dt.month.eq(bm), "_amount"].sum()
                diff = bv - av
                return out(f"Sales {'increased' if diff >= 0 else 'decreased'} from {money(av)} in {a.title()} to {money(bv)} in {b.title()} by {money(abs(diff))} ({abs(100*diff/max(1,av)):.2f}%).", from_sales=float(av), to_sales=float(bv), change=float(diff))
        if re.search(r"highest|lowest|most|least|largest|smallest|strongest|best|peak", q):
            grouped = grouped.sort_values(ascending=bool(re.search(r"lowest|least|smallest", q)))
            k, v = grouped.index[0], float(grouped.iloc[0])
            label = "collection rate" if "collection rate" in q else "outstanding" if metric == "_balance" else "collected" if metric == "_paid" else "average bill" if "average" in q else "sales"
            if "average" in q:
                avgs = groups._amount.mean().sort_values(ascending=bool(re.search(r"lowest|least|smallest", q)))
                k, v, label = avgs.index[0], float(avgs.iloc[0]), "average bill"
            return out(f"{k}: {money(v)}" + ("%." if label == "collection rate" else f" {label}."), period=str(k), value=v, measure=label)
        if month:
            sub = tx.loc[tx._date.dt.year.eq(year) & tx._date.dt.month.eq(month_numbers[month])]
            value = float(sub._amount.mean() if "average" in q else sub[metric].sum())
            label = "average bill value" if "average" in q else "outstanding" if metric == "_balance" else "collected" if metric == "_paid" else "sales"
            return out(f"{money(value)} {label} for {pd.Timestamp(year, month_numbers[month], 1):%B %Y}.", value=value, measure=label)
        if quarter:
            sub = tx.loc[tx._date.dt.year.eq(year) & tx._date.dt.quarter.eq(quarter)]
            value = float(sub[metric].sum())
            label = "outstanding" if metric == "_balance" else "collected" if metric == "_paid" else "sales"
            return out(f"{money(value)} {label} in Q{quarter} {year}.", value=value, measure=label)

    if re.search(r"\b(largest|smallest|highest|lowest)\b",q) and re.search(r"\b(individual|single|transaction|bill)\b",q) and not re.search(r"\baverage|mean\b",q):
        ranked=tx.sort_values("_amount",ascending=bool(re.search(r"\b(smallest|lowest)\b",q)))
        bill=ranked.index[0]; row=ranked.iloc[0]
        detail=[f"{r} {row['_dim_'+r]}" for r in ("customer","branch") if "_dim_"+r in row and pd.notna(row["_dim_"+r])]
        product_col=columns.get("product")
        products=frame.loc[frame[txn].eq(bill),product_col].dropna().astype(str).unique() if product_col else []
        if len(products):detail.append("for "+", ".join(products))
        return out(f"{money(row['_amount'])} — bill {bill}"+(", "+", ".join(detail) if detail else "")+".",transaction=str(bill),amount=float(row["_amount"]))

    explicit_entity = any(has_value(v) for role,col in dims.items() for v in tx[f"_dim_{role}"].dropna().unique())
    if (re.search(r"overall collection rate|collection rate", q) or (re.search(r"fraction|share|portion|percentage|percent",q) and re.search(r"revenue|sales|billed",q) and re.search(r"collected|received",q))) and not is_period and not explicit_entity and not re.search(r"branch|category|payment method|customer",q):
        value = 100 * tx._paid.sum() / max(1, tx._amount.sum())
        return out(f"Overall collection rate: {value:.2f}%.", collection_rate_pct=float(value))
    if re.search(r"\b(collected|collection|received|paid by customers?)\b", q) and not explicit_entity and not re.search(r"branch|category|payment method|customer",q):
        paid = float(tx._paid.sum())
        # Some header-only datasets contain bill amount and balance due but no
        # explicit paid field. Derive this only from their recorded difference.
        if paid == 0 and float(tx._amount.sum()) > 0 and "_balance" in tx:
            paid = float(tx._amount.sum() - tx._balance.sum())
        return out(f"Total recorded customer payments: {money(paid)} across {len(tx):,} transactions.", collected=paid, transaction_count=len(tx))
    if re.search(r"\b(outstanding|owed by customers?|due from customers?|receivables?)\b", q) and not explicit_entity and not re.search(r"supplier|vendor|branch|category|payment method|customer\s+[a-z]",q):
        due = float(tx._balance.sum())
        return out(f"Total outstanding customer balance: {money(due)} across {int(tx._balance.gt(0).sum()):,} transactions with a balance due.", outstanding=due, transactions_with_balance=int(tx._balance.gt(0).sum()))
    if re.search(r"percent|percentage|rate", q) and re.search(r"unpaid|outstanding|receivable", q) and not explicit_entity and not re.search(r"branch|category|payment method|customer", q):
        value = 100 * tx._balance.sum() / max(1, tx._amount.sum())
        return out(f"{value:.2f}% of billed revenue remains outstanding.", unpaid_revenue_pct=float(value))

    role = next((r for r, p in (("branch", r"branch|store|location"), ("category", r"category|class"), ("payment_method", r"payment\s*(?:method|type|mode)"), ("customer", r"customer|client")) if dims.get(r) and re.search(rf"\b(?:{p})\b", q)), None)
    matched_entities={r:next((str(v) for v in tx[f"_dim_{r}"].dropna().unique() if has_value(v)),None) for r in dims}
    matched_entities={r:v for r,v in matched_entities.items() if v is not None}
    if "branch" in matched_entities and "payment_method" in matched_entities and not re.search(r"payment method|through|via|using|cash transactions",q):
        matched_entities.pop("payment_method",None)
    if role is None:
        role = next(iter(matched_entities), None)
    if role:
        field = f"_dim_{role}"
        filtered=tx.copy()
        for matched_role, matched_value in matched_entities.items():
            filtered=filtered.loc[filtered[f"_dim_{matched_role}"].astype(str).eq(matched_value)]
        metric = "_discount" if "discount" in q else "_balance" if re.search(r"unpaid|outstanding|receivable|owed|still need to collect", q) else "_paid" if re.search(r"collected|collection|paid", q) else "_amount"
        grouped = filtered.groupby(field, dropna=True)
        rate = bool(re.search(r"collection rate|collection.*percent|collected.*percent|percent.*collected|unpaid.*percent|outstanding.*percent|percent.*unpaid|percent.*outstanding", q)) or bool(re.search(r"percent(?:age)?|share|proportion|fraction",q) and re.search(r"collected|collection",q))
        share = bool(re.search(r"percent(?:age)?|share|proportion|fraction",q) and re.search(r"revenue|sales|billed",q) and not rate and metric=="_amount")
        unpaid_rate = bool(re.search(r"unpaid|outstanding|receivable",q))
        vals = grouped.apply(lambda g: 100*(g._balance.sum() if unpaid_rate else g._paid.sum())/max(1,g._amount.sum())) if rate else grouped.apply(lambda g:100*g._amount.sum()/max(1,filtered._amount.sum())) if share else grouped[metric].mean() if "average" in q else grouped[metric].sum()
        if role=="customer" and re.search(r"customers? with the largest|largest outstanding balances",q) and not re.search(r"second|third|top\s+\d+",q):
            top=vals.sort_values(ascending=False).head(5)
            return out("Largest customer balances: "+"; ".join(f"{k}: {money(v)}" for k,v in top.items()),top_customer_balances=top.to_dict())
        if re.search(r"highest|lowest|most|least|largest|smallest|second|third", q):
            vals = vals.sort_values(ascending=bool(re.search(r"lowest|least|smallest", q)))
            rank = 2 if "second" in q else 3 if "third" in q else 1
            rank = min(rank, len(vals)); name, value = vals.index[rank-1], float(vals.iloc[rank-1])
            label = "unpaid percentage" if rate and unpaid_rate else "collection rate" if rate else "revenue share" if share else "average transaction value" if "average" in q else "outstanding" if metric == "_balance" else "collected" if metric == "_paid" else "discount" if metric == "_discount" else "revenue"
            return out(f"{name}: {money(value)}" + ("%." if rate else f" {label}."), entity=str(name), value=value, rank=rank, measure=label)
        top_n=re.search(r"\btop\s+(\d+)\b",q)
        if top_n:
            selected=vals.sort_values(ascending=False).head(int(top_n.group(1)))
            return out(f"Top {len(selected)} {role.replace('_',' ')} results: "+"; ".join(f"{k}: {money(v)}"+("%" if rate or share else "") for k,v in selected.items()),top_by_entity=selected.to_dict())
        match = next((str(v) for v in filtered[field].dropna().unique() if has_value(v)), None)
        if match:
            part = filtered.loc[filtered[field].astype(str).eq(match)]
            if rate:
                value=100*(part._balance.sum() if unpaid_rate else part._paid.sum())/max(1,part._amount.sum())
                label="unpaid share" if unpaid_rate else "collection rate"
                return out(f"{match}: {value:.2f}% {label}.",entity=match,value=float(value),measure=label)
            value = float(part[metric].sum())
            return out(f"{match}: {money(value)} {'outstanding' if metric == '_balance' else 'collected' if metric == '_paid' else 'discount' if metric == '_discount' else 'in revenue'}.", entity=match, value=value, measure=metric)
        if re.search(r"by|each|every|per|all", q):
            return out(f"{role.replace('_',' ').title()} totals: " + "; ".join(f"{k}: {money(v)}" + ("%" if rate or share else "") for k,v in vals.items()), values_by_entity=vals.to_dict())

    if columns.get("payment_status"):
        status = tx._dim_payment_status.fillna("").astype(str).str.casefold()
        wanted = "partial" if re.search(r"partial|partially settled|part paid",q) else "pending" if re.search(r"\bpending\b",q) else "paid" if re.search(r"fully paid|paid transaction",q) else None
        if wanted and re.search(r"total value|average|outstanding|unpaid|remains|collected", q):
            part = tx.loc[status.eq(wanted)]; metric = "_balance" if re.search(r"outstanding|unpaid|remains", q) else "_paid" if "collected" in q or "received" in q else "_amount"
            value = float(part[metric].mean() if "average" in q else part[metric].sum())
            label = "average value" if "average" in q else "outstanding" if metric == "_balance" else "collected" if metric == "_paid" else "total value"
            return out(f"{label.title()} for {wanted} transactions: {money(value)}.", value=value, payment_status=wanted, measure=label)
        if re.search(r"contributes more|more to receivables", q):
            vals = tx.groupby("_dim_payment_status")._balance.sum().sort_values(ascending=False)
            leader, runner_up = vals.index[0], float(vals.iloc[0])
            other, other_value = vals.index[1], float(vals.iloc[1])
            return out(f"{leader} bills contribute more to receivables: {money(runner_up)} outstanding versus {money(other_value)} from {other} bills.", outstanding_by_status=vals.to_dict())
        if re.search(r"\bhow many\b|\bcount\b|\bnumber of\b", q) and re.search(r"some outstanding|outstanding balance|greater than|bills have|invoices?.{0,50}(?:overdue|outstanding|more than|above)", q):
            threshold = re.search(r"(?:greater than|more than|over|above)\s*(?:rs\.?\s*)?([\d,]+)", q)
            limit = float(threshold.group(1).replace(",", "")) if threshold else 0
            count = int(tx._balance.gt(limit).sum())
            return out(f"{count} transactions have an outstanding balance" + (f" greater than {money(limit)}." if limit else "."), transaction_count=count, threshold=limit)

    if "discount" in q and re.search(r"\b(product|medicine|item)s?\b",q):
        return None
    if "discount" in q:
        discounts = tx._discount
        if re.search(r"\bhow many\b|\bcount\b|\bnumber of\b", q) and re.search(r"\btransactions?\b",q):
            include = bool(re.search(r"received|with a discount|discounted", q)) and not bool(re.search(r"no discount|without discount|not .*discount",q)); count = int((discounts.gt(0) if include else discounts.eq(0)).sum())
            return out(f"{count} transactions {'received a discount' if include else 'had no discount'}.", transaction_count=count)
        if re.search(r"\btotal\b",q):
            value=float(discounts.sum());return out(f"Total discounts across transactions: {money(value)}.",total_discount=value)
        if re.search(r"average|avg|mean", q):
            vals = discounts.loc[discounts.gt(0)]; value = float(vals.mean()) if len(vals) else 0
            return out(f"Average discount among discounted transactions: {money(value)}.", average_discount=value, discounted_transactions=len(vals))
        if re.search(r"maximum|largest|highest|single", q):
            value = float(discounts.max()); return out(f"Maximum discount on one transaction: {money(value)}.", maximum_discount=value)

    if re.search(r"most important financial issue|financial issue visible", q):
        status = tx._dim_payment_status.astype(str).str.casefold() if "_dim_payment_status" in tx else pd.Series("", index=tx.index)
        pending = float(tx.loc[status.eq("pending"), "_balance"].sum()); partial = float(tx.loc[status.eq("partial"), "_balance"].sum())
        value = float(tx._balance.sum()); pct = 100*value/max(1,tx._amount.sum())
        return out(f"Receivables management is a key issue: {money(tx._amount.sum())} was billed, of which {money(value)} ({pct:.2f}%) remains outstanding; Pending bills account for {money(pending)} and Partial bills for {money(partial)}.", billed=float(tx._amount.sum()), outstanding=value, unpaid_pct=pct, pending_outstanding=pending, partial_outstanding=partial)
    return None
