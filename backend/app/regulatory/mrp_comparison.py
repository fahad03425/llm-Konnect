"""Compare recorded sale prices to the cached DRAP price for the same pack."""

from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import re
import sqlite3

from app.regulatory.drap_store import get_drap_connection


_SALE_FIELDS = {
    "product": ("productname", "medicinename", "drugname", "itemname", "brandname"),
    "registration": ("drapregno", "drapregistrationnumber", "drugregistrationnumber", "drugregno"),
    "pack": ("drappacksize", "registeredpacksize", "packsize"),
    "date": ("saledate", "salesdate", "transactiondate", "invoicedate", "date"),
    "price": ("actualunitpricepkr", "netunitsalepricepkr", "chargedunitpricepkr",
              "unitpriceafterdiscount", "actualunitprice", "netunitsaleprice", "chargedunitprice"),
    "unit": ("saleunit", "sellingunit", "unitofsale", "unit"),
    "currency": ("currency", "currencycode", "salecurrency"),
}


def _key(value):
    return re.sub(r"[^a-z0-9]", "", str(value or "").casefold())


def _pack_key(value):
    return " ".join(str(value or "").casefold().split())


def _day(value):
    if isinstance(value, date):
        return value.date() if isinstance(value, datetime) else value
    text = str(value or "").strip()
    try:
        return datetime.fromisoformat(text).date()
    except ValueError:
        for fmt in ("%d %b, %Y", "%d %b %Y", "%d-%b-%Y"):
            try:
                return datetime.strptime(text, fmt).date()
            except ValueError:
                continue
    return None


def _price(value):
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return amount if amount.is_finite() and amount >= 0 else None


def _quote(name):
    return '"' + name.replace('"', '""') + '"'


def _selected_sales(file_ids, source_files):
    from app.rag.dynamic_sql_analyst import _execute_readonly_sql, _resolve_db_tables
    from app.security.crypto import open_readonly_sqlite

    db_paths, db_tables = _resolve_db_tables(file_ids, source_files)
    for database, path in db_paths.items():
        selected = db_tables[database]
        with closing(open_readonly_sqlite(path)) as conn:
            for table in selected:
                fields = {_key(row[1]): row[1] for row in conn.execute(f"PRAGMA table_info({_quote(table)})")}
                mapping = {
                    role: next((fields[alias] for alias in aliases if alias in fields), None)
                    for role, aliases in _SALE_FIELDS.items()
                }
                if any(not mapping[role] for role in ("product", "registration", "pack", "date", "price", "unit")):
                    continue
                if not mapping["currency"] and not _key(mapping["price"]).endswith("pkr"):
                    continue
                projected = [
                    f"{_quote(column)} AS {_quote(role)}" if column else f"'PKR' AS {_quote(role)}"
                    for role, column in mapping.items()
                ]
                qualified = f"{_quote(database)}.{_quote(table)}"
                columns, rows = _execute_readonly_sql(
                    {database: path}, f"SELECT {', '.join(projected)} FROM {qualified}",
                    max_rows=50_001, selected_tables={database: [table]},
                )
                if len(rows) > 50_000:
                    raise ValueError("A selected sales table exceeds the 50,000-row comparison limit.")
                yield database, table, [dict(zip(columns, row)) for row in rows]


def compare_prices(file_ids, source_files, db_path):
    values = {"drap_intent": "mrp_comparison", "checked_rows": 0, "unmatched_rows": 0, "exceedances": 0}
    sources = []
    try:
        selling_tables = list(_selected_sales(file_ids, source_files))
    except (OSError, sqlite3.Error, ValueError):
        return "I couldn't read the selected sales records for an MRP comparison.", sources, dict(values, status="unavailable")
    if not selling_tables:
        return (
            "I can't verify overpricing from the selected data. A comparable sales record needs a DRAP registration number, "
            "the registered pack size, the sale date, and the actual price charged in PKR for one sealed pack. "
            "The selected tables don't provide those fields together.",
            sources, dict(values, status="unsupported"),
        )

    references = defaultdict(list)
    with closing(get_drap_connection(db_path)) as conn:
        for row in conn.execute("SELECT product_name, reg_no, pack_size, mrp_pkr, effective_from, source_url FROM drap_mrp_index"):
            registration, pack = _pack_key(row["reg_no"]), _pack_key(row["pack_size"])
            if registration and pack:
                if effective := _day(row["effective_from"]):
                    references[(registration, pack)].append((effective, row))

    unmatched = Counter()
    exceedances = []
    for database, table, rows in selling_tables:
        if rows:
            sources.append({"title": f"{database}.{table}", "source_file": table})
        for sale in rows:
            registration, pack = _pack_key(sale["registration"]), _pack_key(sale["pack"])
            sold_on, charged = _day(sale["date"]), _price(sale["price"])
            if (not registration or not pack or not sold_on or charged is None
                    or _key(sale["currency"]) != "pkr"
                    or _key(sale["unit"]) not in {"pack", "sealedpack", "fullpack", "wholepack"}):
                unmatched["missing identity, date, or comparable PKR pack price"] += 1
                continue
            candidates = [
                (effective, row) for effective, row in references[(registration, pack)] if effective <= sold_on
            ]
            if not candidates:
                unmatched["no cached same-pack MRP effective by the sale date"] += 1
                continue
            effective = max(day for day, _ in candidates)
            latest = [row for day, row in candidates if day == effective]
            prices = {_price(row["mrp_pkr"]) for row in latest}
            if len(prices) != 1 or None in prices or Decimal(0) in prices:
                unmatched["missing or conflicting cached MRP"] += 1
                continue
            mrp = prices.pop()
            values["checked_rows"] += 1
            if charged > mrp:
                exceedances.append((charged - mrp, latest[0], sold_on, charged, mrp))

    values["unmatched_rows"] = sum(unmatched.values())
    values["exceedances"] = len(exceedances)
    values["status"] = "answer" if values["checked_rows"] else "unavailable"
    if exceedances:
        lines = [f"**{len(exceedances)} sale lines exceeded the cached DRAP pack MRP.**"]
        for delta, row, sold_on, charged, mrp in sorted(exceedances, key=lambda item: item[0], reverse=True)[:10]:
            lines.append(f"- **{row['product_name']}** ({row['pack_size']}, registration {row['reg_no']}) on {sold_on} · charged PKR {charged:,.2f}, cached MRP PKR {mrp:,.2f}, difference PKR {delta:,.2f}.")
            sources.append({"title": row["product_name"], "url": row["source_url"], "date": row["effective_from"]})
        if len(exceedances) > 10:
            lines.append("Showing the 10 largest differences.")
    elif values["checked_rows"]:
        lines = ["No exceedances were found among the matched sale lines."]
    else:
        lines = ["I couldn't verify whether any medicine exceeded the DRAP MRP. No sale line had a usable price and matching reference."]
    lines.append(f"Checked **{values['checked_rows']}** sale lines in {len(selling_tables)} selected tables with comparable fields. **{values['unmatched_rows']}** lines in those tables could not be compared.")
    if unmatched:
        lines.extend(f"- {count}: {reason}." for reason, count in unmatched.items())
    lines.append("The result uses cached DRAP prices and covers only matched lines. Check the applicable notification and pack label before drawing a compliance conclusion.")
    return "\n\n".join(lines), sources, values
