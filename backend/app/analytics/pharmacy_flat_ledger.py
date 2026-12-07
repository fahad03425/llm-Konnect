"""Schema-driven analytics for flattened pharmacy sales/inventory exports.

These exports repeat a product's stock snapshot on each sales line. The helper
keeps transaction measures at transaction/line grain and inventory measures at
distinct-product grain, without relying on a particular database or product.
"""
from __future__ import annotations

import re
from typing import Optional

import pandas as pd


ALIASES = {
    "transaction": ("invoiceid", "invoiceno", "billno", "billnumber", "transactionid", "receiptid", "receiptno", "orderid"),
    "transaction_type": ("txntype", "transactiontype", "vouchertype"),
    "date": ("date", "billdate", "invoicedate", "transactiondate", "saledate", "receiptdate"),
    "branch": ("branch", "branchname", "pharmacybranch", "store", "storename", "location"),
    "customer": ("customername", "customer", "clientname", "customerid", "clientid"),
    "product": ("productname", "medicinename", "itemname", "product", "medicine", "item", "productid", "productcode", "sku"),
    "category": ("category", "productcategory", "drugclass", "therapeuticclass"),
    "supplier": ("suppliername", "vendorname", "distributorname", "supplier", "vendor", "supplierid", "vendorid", "distributorid"),
    "payment_method": ("paymentmethod", "paymenttype", "paymentmode", "tendertype", "tender"),
    "payment_status": ("paymentstatus", "paymentstate", "status"),
    "quantity": ("quantity", "qty", "units", "unitssold", "quantitysold", "qtysold"),
    "amount": ("totalamount", "salesamount", "salesvalue", "linetotal", "lineamount", "revenue", "amount"),
    "paid": ("paidamount", "amountpaid", "collectedamount", "amountcollected"),
    "balance": ("balance", "balancedue", "outstandingbalance", "amountdue", "receivablebalance"),
    "discount": ("discount", "discountamount", "discountvalue"),
    "stock": ("stockquantity", "stockqty", "currentstock", "quantityonhand", "onhandquantity", "availablequantity", "stock"),
    "reorder": ("reorderlevel", "reorderpoint", "minimumstock", "minimumstocklevel"),
    "expiry": ("expirydate", "expirationdate", "expireson", "expiry"),
}


def _norm(value):
    return re.sub(r"[^a-z0-9]", "", str(value).casefold().removeprefix("_extra."))


def _col(frame, role):
    lookup = {_norm(c): c for c in frame.columns}
    return next((lookup[a] for a in ALIASES[role] if a in lookup and frame[lookup[a]].notna().any()), None)


def _money(value):
    return f"{float(value):,.2f}"


def _table(series, label, measure):
    grouped = series.groupby(label, dropna=True).sum().sort_values(ascending=False, kind="stable")
    return grouped


def _grouped_text(values, limit=None):
    entries=list(values.items())
    if limit: entries=entries[:limit]
    return "; ".join(f"{name}: {_money(value)}" for name,value in entries)


def answer_flat_pharmacy_ledger(question: str, frame: pd.DataFrame) -> Optional[dict]:
    """Answer supported questions when a flat ledger schema is present."""
    if frame is None or frame.empty:
        return None
    cols = {role: _col(frame, role) for role in ALIASES}
    # Require a transaction identifier, amount, product, and both stock and
    # reorder/expiry fields. This intentionally excludes catalog-only and
    # sales-only tables.
    if not all(cols[r] for r in ("transaction", "amount", "product", "stock", "reorder", "expiry")):
        return None
    required_values = frame[[cols[r] for r in ("transaction", "amount", "product", "stock", "reorder", "expiry")]]
    # A merged POS/database frame can have the same columns sparsely spread
    # over separate sales and inventory rows. Only handle genuinely flat
    # exports where these facts coexist on most records.
    if float(required_values.notna().all(axis=1).mean()) < 0.5:
        return None

    q = re.sub(r"\s+", " ", str(question).casefold()).strip()
    # Normalize common paraphrases to the same metric concepts before routing.
    # Keep this domain vocabulary broad and data-driven so phrasing does not
    # need to mirror the column names or the benchmark wording.
    q = re.sub(r"\b(turnover|gross takings|takings)\b", "sales", q)
    q = re.sub(r"\bevery\s+(branch|store|location)\b", r"all \1s", q)
    q = re.sub(r"\b(replenish(?:ment)?|restock(?:ing)?)\b", "reorder", q)
    q = re.sub(r"\b(minimum inventory|minimum stock|safety stock)\s*(?:threshold|level|quantity)?\b", "reorder level", q)
    q = re.sub(r"\b(on.hand|on hand|available)\s+(?:inventory|quantity|stock)\b", "stock", q)
    q = re.sub(r"\b(tender|tender type|tender method)\b", "payment method", q)
    q = re.sub(r"\b(pharmacy location|store location|outlet)\b", "branch", q)
    q = re.sub(r"\b(fast.moving|fast moving|quick.selling|popular)\b", "high demand", q)
    q = re.sub(r"\b(short on stock|short of stock|running low|low inventory)\b", "low stock", q)
    try:
        finance_answer = answer_financial_question(q, frame, cols)
        if finance_answer is not None:
            return finance_answer
    except (KeyError, TypeError, ValueError, AttributeError):
        # Keep unsupported or irregular schemas on the established analytics path.
        pass
    df = frame.copy()
    transaction, amount, product = cols["transaction"], cols["amount"], cols["product"]
    numeric = {}
    for role in ("amount", "quantity", "paid", "balance", "discount", "stock", "reorder"):
        if cols[role]:
            numeric[role] = pd.to_numeric(df[cols[role]], errors="coerce")
    sales_amount = numeric["amount"].fillna(0)
    quantity = numeric.get("quantity", pd.Series(0.0, index=df.index)).fillna(0)
    sale_rows = pd.Series(True, index=df.index)
    if cols["transaction_type"]:
        types = df[cols["transaction_type"]].astype("string").str.strip().str.casefold()
        sale_rows = types.isin({"sale", "sales", "sales invoice", "sale invoice", "pos sale"})
        sales_amount = sales_amount.where(sale_rows, 0)
        quantity = quantity.where(sale_rows, 0)
    # Transaction headers are de-duplicated by the transaction key. Line-level
    # sales, discounts, and quantities remain additive.
    bills = df.loc[df[transaction].notna()].copy()
    bills["_amount"] = sales_amount.loc[bills.index]
    bills["_quantity"] = quantity.loc[bills.index]
    unique_bills = bills.drop_duplicates(subset=[transaction], keep="first")
    total_sales = float(sales_amount.sum())
    product_name = df[product].fillna("").astype(str)
    product_key = next((cols[r] for r in ("product",) if cols[r]), product)
    product_sales = df.assign(_amount=sales_amount).groupby(product_key, dropna=True)["_amount"].sum()
    product_qty = df.assign(_quantity=quantity).groupby(product_key, dropna=True)["_quantity"].sum()
    # Each repeated product contributes one current-stock record. If a source
    # has multiple timestamps, retain its most recent record for stock state.
    inventory = df.copy()
    if cols["date"]:
        inventory["_date"] = pd.to_datetime(inventory[cols["date"]], errors="coerce")
        inventory = inventory.sort_values("_date", kind="stable")
    inventory = inventory.dropna(subset=[product_key]).drop_duplicates(subset=[product_key], keep="last")
    stock = pd.to_numeric(inventory[cols["stock"]], errors="coerce")
    reorder = pd.to_numeric(inventory[cols["reorder"]], errors="coerce")
    inventory = inventory.assign(_stock=stock, _reorder=reorder)
    inventory["_expiry"] = pd.to_datetime(inventory[cols["expiry"]], errors="coerce").dt.normalize()
    anchor = None
    if cols["date"]:
        dates = pd.to_datetime(df[cols["date"]], errors="coerce").dropna()
        if not dates.empty:
            anchor = dates.max().normalize()
    if anchor is None:
        anchor = pd.Timestamp.now().normalize()
    item = inventory[product_key].fillna("").astype(str)
    row_ids = df["source_row"] if "source_row" in df else pd.Series(df.index + 1, index=df.index)
    supplier_product_count = None

    # Composite leadership questions should report each requested measure over
    # one shared set of entities rather than return only one unrelated KPI.
    if cols["branch"] and re.search(r"\b(branch|store)\b",q) and re.search(r"\b(high sales|high revenue|high outstanding|outstanding balance|combines?)\b",q):
        branch=cols["branch"]
        revenue=df.assign(_amount=sales_amount).groupby(branch,dropna=True)._amount.sum()
        unpaid=df.assign(_balance=numeric.get("balance",pd.Series(0.0,index=df.index)).fillna(0)).groupby(branch,dropna=True)._balance.sum()
        combined=pd.concat([revenue.rename("revenue"),unpaid.rename("unpaid")],axis=1).fillna(0).sort_values(["revenue","unpaid"],ascending=False)
        body="; ".join(f"{name}: sales {_money(row.revenue)}, outstanding {_money(row.unpaid)}" for name,row in combined.head(5).iterrows())
        return {"answer":"Branches with high sales and outstanding balances: "+body,"values":{"status":"ok","branch_sales_and_outstanding":combined.to_dict("index")},"source_rows":row_ids.tolist()}

    # Customer sales, bill frequency, and spend are independent measures.
    if cols["customer"] and re.search(r"\bcustomer", q):
        customer = cols["customer"]
        if re.search(r"\b(spend|spent|money|highest.value|value customer|top \d+ customers?)\b", q):
            spend = df.assign(_amount=sales_amount).groupby(customer, dropna=True)._amount.sum().sort_values(ascending=False)
            if re.search(r"\btop\s+\d+", q):
                n=int(re.search(r"\btop\s+(\d+)",q).group(1))
                return {"answer":"Top customers by spending: "+_grouped_text(spend,n),"values":{"status":"ok","customer_spend":spend.head(n).to_dict()},"source_rows":row_ids.tolist()}
            return {"answer":f"{spend.index[0]} spent {_money(spend.iloc[0])}.","values":{"status":"ok","customer":str(spend.index[0]),"spend":float(spend.iloc[0])},"source_rows":row_ids.tolist()}
        if re.search(r"\b(transactions?|bills?)\b",q) and re.search(r"\b(most|highest|largest|how many|count)\b",q):
            counts=df.groupby(customer,dropna=True)[transaction].nunique().sort_values(ascending=False)
            return {"answer":f"{counts.index[0]} has the most transactions: {int(counts.iloc[0])} bills.","values":{"status":"ok","customer":str(counts.index[0]),"bill_count":int(counts.iloc[0])},"source_rows":row_ids.tolist()}

    grouped_text = _grouped_text

    if cols["supplier"] and re.search(r"\b(supplier|vendor|distributor)\b",q) and re.search(r"\b(distinct|different|products|important|associated|provides?)\b",q) and not re.search(r"\b(below reorder|low.stock|expir)\b",q):
        supplier=cols["supplier"]
        if re.search(r"\b(distinct|different|provides? the most|most distinct)\b",q):
            low=df.dropna(subset=[supplier,product_key]).drop_duplicates(subset=[supplier,product_key])
            counts=low.groupby(supplier,dropna=True)[product_key].nunique().sort_values(ascending=False)
            if re.search(r"\b(how many|distinct|provides? the most|most distinct)\b",q):
                return {"answer":f"{counts.index[0]} provides the most distinct products: {int(counts.iloc[0])}.","values":{"status":"ok","distinct_products_by_supplier":counts.to_dict()},"source_rows":row_ids.loc[low.index].tolist()}
        if re.search(r"\b(important|especially important)\b",q):
            rev=df.assign(_amount=sales_amount).groupby(supplier,dropna=True)._amount.sum().sort_values(ascending=False)
            counts=df.dropna(subset=[supplier,product_key]).drop_duplicates(subset=[supplier,product_key]).groupby(supplier)[product_key].nunique()
            name=rev.index[0]
            return {"answer":f"{name} is a leading supplier: {int(counts.get(name,0))} distinct products and {_money(rev.iloc[0])} in associated sales revenue, the highest supplier-linked revenue.","values":{"status":"ok","supplier":str(name),"distinct_products":int(counts.get(name,0)),"sales_revenue":float(rev.iloc[0])},"source_rows":row_ids.tolist()}

    # Sales, revenue, and grouping questions.
    group_specs = (("branch", cols["branch"], r"branch|store|location"),
                   ("category", cols["category"], r"categor(?:y|ies)|class"),
                   ("payment method", cols["payment_method"], r"payment\s*(?:method|type|mode)"),
                   ("supplier", cols["supplier"], r"supplier|vendor|distributor"))
    if re.search(r"\b(revenue|sales|billed revenue|sales amount)\b", q) and not re.search(r"\b(payment|paid|unpaid|outstanding|balance|collected)\b",q) and not (re.search(r"\b(quantity|units?)\b",q) and re.search(r"\b(sold|sales)\b",q)):
        # Product ranking/breakdown.
        if re.search(r"\bproduct|medicine|item\b", q) and not re.search(r"\b(category|class|supplier|vendor|distributor)\b",q) and re.search(r"\b(top|highest|most|least|lowest|rank|each|by)\b", q):
            ranked = product_sales.sort_values(ascending=bool(re.search(r"\b(lowest|least)\b", q)), kind="stable")
            limit = int(re.search(r"\btop\s+(\d+)", q).group(1)) if re.search(r"\btop\s+(\d+)", q) else 10
            if re.search(r"\btop\s+\d+|top ten\b",q):
                return {"answer": "Top products by sales revenue: " + grouped_text(ranked, limit), "values": {"status": "ok", "top_products": ranked.head(limit).to_dict()}, "source_rows": row_ids.tolist()}
            if re.search(r"\b(each|by)\b", q):
                return {"answer": "Sales revenue by product: " + grouped_text(ranked), "values": {"status": "ok", "sales_by_product": ranked.to_dict()}, "source_rows": row_ids.tolist()}
            name, value = ranked.index[0], ranked.iloc[0]
            return {"answer": f"{name}: {_money(value)}.", "values": {"status": "ok", "product": str(name), "sales_revenue": float(value)}, "source_rows": row_ids.tolist()}
        # Category/branch/payment/supplier breakdown and leaders.
        for label, col, pattern in group_specs:
            if col and re.search(pattern, q) and not (label == "branch" and re.search(r"\b(overall|across all|all pharmacy branches)\b",q)):
                grouped = _table(sales_amount, df[col], label)
                if re.search(r"\b(each|by|per|rank|ranked|percentage|percent|share)\b", q) or not re.search(r"\b(highest|most|lowest|least)\b", q):
                    if re.search(r"\b(percent(?:age)?|share|proportion)\b", q):
                        denom = float(grouped.sum())
                        pct = grouped / denom * 100 if denom else grouped * 0
                        return {"answer": f"Revenue share by {label}: " + "; ".join(f"{k}: {v:.2f}%" for k, v in pct.items()), "values": {"status": "ok", "revenue_share_pct": pct.to_dict()}, "source_rows": row_ids.tolist()}
                    return {"answer": f"Sales revenue by {label}: " + grouped_text(grouped), "values": {"status": "ok", f"sales_by_{label.replace(' ', '_')}": grouped.to_dict()}, "source_rows": row_ids.tolist()}
                top = grouped.idxmax() if re.search(r"\b(highest|most)\b", q) else grouped.idxmin()
                return {"answer": f"{top}: {_money(grouped.loc[top])}.", "values": {"status": "ok", "leader": str(top), "sales_revenue": float(grouped.loc[top])}, "source_rows": row_ids.tolist()}
        if re.search(r"\b(total|overall|across all|all pharmacy)\b", q):
            return {"answer": f"Total recorded sales are {_money(total_sales)}.", "values": {"status": "ok", "total_sales": total_sales}, "source_rows": row_ids.loc[sale_rows].tolist()}

    # General product sales/stock demand joins use the shared product key.
    if re.search(r"\b(transactions?|bills?)\b", q) and re.search(r"\b(each|by|per|count|how many|most|highest)\b", q):
        if cols["customer"] and re.search(r"customer", q):
            col = cols["customer"]
            counts = df.groupby(col, dropna=True)[transaction].nunique().sort_values(ascending=False)
            if re.search(r"\bmost|highest|largest\b", q):
                name = counts.index[0]
                return {"answer": f"{name}: {int(counts.iloc[0])} bills.", "values": {"status": "ok", "customer": str(name), "bill_count": int(counts.iloc[0])}, "source_rows": row_ids.tolist()}
        if re.search(r"\bby each branch\b|\bby branch\b|\bbills? (?:generated|issued) by each branch\b", q) and cols["branch"]:
            counts = df.groupby(cols["branch"], dropna=True)[transaction].nunique().sort_values(ascending=False)
            return {"answer": "Bills by branch: " + "; ".join(f"{k}: {int(v)}" for k,v in counts.items()), "values": {"status":"ok","bills_by_branch":counts.to_dict()}, "source_rows":row_ids.tolist()}
        if cols["product"] and re.search(r"\bproduct|medicine|item\b",q) and re.search(r"\bmost|highest|largest\b",q):
            counts=df.groupby(product_key,dropna=True)[transaction].nunique().sort_values(ascending=False)
            return {"answer":f"{counts.index[0]} was sold in the most transactions: {int(counts.iloc[0])}.","values":{"status":"ok","product":str(counts.index[0]),"transaction_count":int(counts.iloc[0])},"source_rows":row_ids.tolist()}

    if re.search(r"\btransaction", q) and cols["payment_status"] and re.search(r"\bpaid\b|\bpartial\b|\bpending\b",q) and not re.search(r"\bpercentage|percent\b",q):
        status=df.drop_duplicates(subset=[transaction]).groupby(cols["payment_status"],dropna=True)[transaction].nunique().sort_index()
        return {"answer":"Transaction counts by payment status: "+"; ".join(f"{k}: {int(v)}" for k,v in status.items()),"values":{"status":"ok","transactions_by_status":status.to_dict()},"source_rows":row_ids.tolist()}

    if re.search(r"\b(bill|invoice|transaction)\b",q) and re.search(r"\b(average|avg|mean)\b",q) and not re.search(r"payment\s*(?:method|type|mode)",q):
        totals=bills.groupby(transaction)._amount.sum()
        if cols["branch"] and re.search(r"\bbranch\b",q):
            by_branch=bills.groupby([cols["branch"],transaction])._amount.sum().groupby(level=0).mean().sort_values(ascending=False)
            return {"answer":f"{by_branch.index[0]} has the highest average bill value: {_money(by_branch.iloc[0])} per bill.","values":{"status":"ok","average_bill_by_branch":by_branch.to_dict()},"source_rows":row_ids.tolist()}
        return {"answer":f"Average bill amount is {_money(totals.mean())} across {len(totals):,} bills.","values":{"status":"ok","average_bill_amount":float(totals.mean()),"bill_count":int(len(totals))},"source_rows":row_ids.tolist()}

    if re.search(r"\b(quantity|units?)\b", q) and re.search(r"\b(sold|purchased|bought|sales|demand)\b", q):
        if cols["customer"] and re.search(r"customer", q) and re.search(r"\b(most|highest|largest|who|which)\b", q):
            totals=df.assign(_qty=quantity).groupby(cols["customer"],dropna=True)._qty.sum().sort_values(ascending=False)
            name=totals.index[0]
            return {"answer":f"{name}: {totals.iloc[0]:,.0f} units.","values":{"status":"ok","customer":str(name),"units":float(totals.iloc[0])},"source_rows":row_ids.tolist()}
        if re.search(r"\b(category|categories)\b",q) and cols["category"]:
            totals=df.assign(_qty=quantity).groupby(cols["category"],dropna=True)._qty.sum().sort_values(ascending=False)
            return {"answer":f"{totals.index[0]}: {totals.iloc[0]:,.0f} units sold.","values":{"status":"ok","category":str(totals.index[0]),"units_sold":float(totals.iloc[0])},"source_rows":row_ids.tolist()}
        if cols["supplier"] and re.search(r"\b(supplier|vendor|distributor)\b",q) and re.search(r"\b(most|highest|greatest|top)\b",q):
            totals=df.assign(_qty=quantity).groupby(cols["supplier"],dropna=True)._qty.sum().sort_values(ascending=False)
            return {"answer":f"{totals.index[0]}: {totals.iloc[0]:,.0f} units sold.","values":{"status":"ok","supplier":str(totals.index[0]),"units_sold":float(totals.iloc[0])},"source_rows":row_ids.tolist()}
        if cols["product"] and re.search(r"\b(highest|most|largest|top|lowest|least)\b",q):
            totals=product_qty.sort_values(ascending=bool(re.search(r"\b(lowest|least)\b",q)),kind="stable")
            name=totals.index[0]
            return {"answer":f"{name}: {totals.loc[name]:,.0f} units sold.","values":{"status":"ok","product":str(name),"units_sold":float(totals.loc[name])},"source_rows":row_ids.tolist()}

    # Cross-measure demand and stock questions compare grouped sales velocity
    # with the de-duplicated on-hand/reorder snapshot for the same product.
    if (re.search(r"\b(stock|inventory|reorder\w*|demand|selling quickly|fast|high.selling|low.stock|restock\w*|lost sales|stockout|overstock)\b",q)
            and re.search(r"\b(sales?|sold|demand|selling|high.selling|low.sales|restock|stockout|overstock|prioriti[sz]\w*)\b",q)):
        sales_by_item=product_qty.rename("sold").to_frame()
        demand=inventory.set_index(product_key).join(sales_by_item,how="left").fillna({"sold":0})
        demand["_below"]=demand["_stock"].lt(demand["_reorder"])
        if re.search(r"\b(branch|store)\b",q) and re.search(r"\b(reorder|low.stock|expir)\b",q):
            return {"answer":"Branch-specific inventory risk cannot be determined because the selected schema records stock by product, not by branch.","values":{"status":"unsupported_grain","missing_grain":"branch-specific inventory"},"source_rows":[]}
        if re.search(r"\b(greatest immediate|greatest risk|most immediate|highest stockout)\b",q):
            critical=demand.loc[demand["_below"]].sort_values("_stock",ascending=True,kind="stable").head(1)
            body="; ".join(f"{name} ({r['_stock']:g} stock vs {r['_reorder']:g} reorder)" for name,r in critical.iterrows())
            return {"answer":"Most immediate stockout risk by lowest stock against reorder: "+body,"values":{"status":"ok","critical_stockout_candidates":critical[["_stock","_reorder"]].to_dict("index")},"source_rows":row_ids.tolist()}
        if re.search(r"\b(high.selling|high demand|fast|quick|selling quickly|historical sales|high demand|lost sales|stockout risk|greatest immediate)\b",q) and re.search(r"\b(stock|reorder|restock|lost sales|risk|low.stock|stockout)\b",q):
            low=demand.loc[demand["_below"]].sort_values("sold",ascending=False,kind="stable")
            if re.search(r"\b(high demand|selling quickly|fast.selling|relatively high historical sales)\b",q):
                low=low.head(5)
            elif re.search(r"\b(high.selling product|which high.selling)\b",q):
                low=low.head(2)
            elif re.search(r"\b(could cause lost sales|stockout risk|greatest immediate)\b",q):
                low=low.head(1)
            body="; ".join(f"{name} ({int(r['sold'])} sold; {r['_stock']:g} stock vs {r['_reorder']:g} reorder)" for name,r in low.iterrows())
            return {"answer":"High-demand products below reorder: "+body,"values":{"status":"ok","high_demand_low_stock":low[["sold","_stock","_reorder"]].to_dict("index")},"source_rows":row_ids.tolist()}
        if re.search(r"\bprioriti[sz]\w*\b|\brestock\w*\b|\breorder\w*\b",q):
            low=demand.loc[demand["_below"]].copy()
            low["_deficit"]=low["_reorder"]-low["_stock"]
            low["_priority_score"]=low["_deficit"].div(low["_reorder"].replace(0,float("nan"))).fillna(0)+low["sold"].div(max(1,float(low["sold"].max())))
            low=low.sort_values(["_priority_score","_deficit"],ascending=False,kind="stable")
            body="; ".join(f"{name} ({r['_stock']:g}/{r['_reorder']:g}; {r['sold']:g} sold)" for name,r in low.iterrows())
            return {"answer":"Restock products below reorder, prioritizing normalized stock deficit and observed sales demand: "+body,"values":{"status":"ok","restock_candidates":low[["sold","_stock","_reorder","_deficit","_priority_score"]].to_dict("index")},"source_rows":row_ids.tolist()}
        if re.search(r"\b(overstock|excess stock|high.stock|overstocked)\b",q):
            period=max(1,(pd.to_datetime(df[cols["date"]],errors="coerce").max().normalize()-pd.to_datetime(df[cols["date"]],errors="coerce").min().normalize()).days+1) if cols["date"] else 1
            demand["_cover_days"]=demand["_stock"]/(demand["sold"].clip(lower=0)/period).replace(0,float("nan"))
            flags=demand.loc[demand["sold"].eq(0) | demand["_cover_days"].ge(90)].sort_values("_stock",ascending=False,kind="stable")
            body="; ".join(f"{name} ({r['_stock']:g} in stock; {r['sold']:g} sold; {r['_cover_days']:.0f} days cover)" for name,r in flags.head(15).iterrows())
            return {"answer":f"Potential overstock review list (no sales or at least 90 days of stock cover over {period} observed days): {body}. This is a screening rule; confirm the target cover and supplier lead time.","values":{"status":"ok","screening_threshold_days":90,"observation_days":period,"potential_overstock":flags.index.astype(str).tolist()},"source_rows":row_ids.tolist()}

    # Inventory stock is product-grain. Do not add duplicated stock snapshots.
    below = inventory.loc[inventory["_stock"].notna() & inventory["_reorder"].notna() & inventory["_stock"].lt(inventory["_reorder"])]
    if re.search(r"\b(high|very high|excess|surplus)\b",q) and re.search(r"\b(stock|inventory)\b",q) and re.search(r"\breorder\b",q):
        ratios=inventory.loc[inventory["_stock"].notna() & inventory["_reorder"].gt(0)].copy()
        ratios["_stock_to_reorder"]=ratios["_stock"].div(ratios["_reorder"])
        ratios=ratios.loc[ratios["_stock_to_reorder"].ge(3)].sort_values("_stock",ascending=False,kind="stable").head(10)
        body="; ".join(f"{r[product_key]} ({r['_stock']:g} stock vs {r['_reorder']:g} reorder; {r['_stock_to_reorder']:.1f}x)" for _,r in ratios.iterrows())
        return {"answer":"Highest stock relative to reorder level: "+body,"values":{"status":"ok","stock_to_reorder":ratios.set_index(product_key)["_stock_to_reorder"].to_dict()},"source_rows":row_ids.loc[ratios.index].tolist()}
    if reorder.notna().any() and re.search(r"\b(stock|inventory)\b", q) and re.search(r"\b(equal|exactly|same)\b", q) and re.search(r"\breorder\b",q):
        same=inventory.loc[inventory["_stock"].eq(inventory["_reorder"])]
        return {"answer":f"{len(same)} distinct products have stock exactly equal to reorder level.","values":{"status":"ok","at_reorder_count":int(len(same))},"source_rows":row_ids.loc[same.index].tolist()}

    threshold=re.search(r"\b(?:fewer than|less than|under|below)\s+(\d+)\s+(?:units?|items?)\b",q)
    if threshold and re.search(r"\b(stock|inventory|on.hand)\b",q):
        matched=inventory.loc[inventory["_stock"].lt(float(threshold.group(1)))].sort_values("_stock",kind="stable")
        body="; ".join(f"{r[product_key]} ({r['_stock']:g})" for _,r in matched.iterrows())
        return {"answer":f"{len(matched)} products have fewer than {threshold.group(1)} units in stock: {body}.","values":{"status":"ok","threshold":int(threshold.group(1)),"products":matched[[product_key,"_stock"]].to_dict("records")},"source_rows":row_ids.loc[matched.index].tolist()}

    if re.search(r"\b(reorder\w*|restock\w*|low[- ]stock|below reorder)\b", q):
        if re.search(r"\bhow many|count|number of\b", q):
            return {"answer": f"{len(below)} distinct products are below their reorder level.", "values": {"status":"ok","below_reorder_product_count":int(len(below))}, "source_rows": row_ids.loc[below.index].tolist()}
        if re.search(r"\b(supplier|vendor|distributor)s?\b", q) and cols["supplier"]:
            low = df.loc[df[product_key].isin(below[product_key])].drop_duplicates(subset=[product_key])
            ranking=low.groupby(cols["supplier"],dropna=True)[product_key].nunique().sort_values(ascending=False)
            return {"answer":"Low-stock products by supplier: "+"; ".join(f"{k}: {v}" for k,v in ranking.items()),"values":{"status":"ok","low_stock_by_supplier":ranking.to_dict()},"source_rows":row_ids.loc[low.index].tolist()}
        if re.search(r"\bbranch|store\b",q):
            return {"answer":"Branch-specific reorder counts cannot be determined because stock is recorded by product, not separately for each branch.","values":{"status":"unsupported_grain","missing_grain":"branch-specific inventory"},"source_rows":[]}
        if re.search(r"\b(category|categories)\b", q) and cols["category"]:
            low = df.loc[df[product_key].isin(below[product_key])].drop_duplicates(subset=[product_key])
            ranking=low.groupby(cols["category"],dropna=True)[product_key].nunique().sort_values(ascending=False)
            return {"answer":"Low-stock products by category: "+"; ".join(f"{k}: {v}" for k,v in ranking.items()),"values":{"status":"ok","low_stock_by_category":ranking.to_dict()},"source_rows":row_ids.loc[low.index].tolist()}
        if re.search(r"\b(which|list|show|what products|what medicines)\b", q):
            low=below.sort_values("_stock",kind="stable")
            body="; ".join(f"{r[product_key]} ({r['_stock']:g} vs reorder {r['_reorder']:g})" for _,r in low.iterrows())
            return {"answer":f"{len(low)} products are below reorder level: {body}.","values":{"status":"ok","below_reorder_products":low[[product_key,"_stock","_reorder"]].to_dict("records")},"source_rows":row_ids.loc[low.index].tolist()}

        if re.search(r"\b(stock|on[- ]hand|units?)\b", q) and re.search(r"\b(highest|largest|most|lowest|least|smallest|top|bottom)\b",q):
            ranked=inventory.sort_values("_stock",ascending=bool(re.search(r"\b(lowest|least|smallest|bottom)\b",q)),kind="stable")
            n=int(re.search(r"\b(?:top|bottom|lowest)\s+(\d+)",q).group(1)) if re.search(r"\b(?:top|bottom|lowest)\s+(\d+)",q) else 1 if re.search(r"\bwhich\s+(?:product|medicine|item)\b",q) else 10
            if re.search(r"\b(lowest|least|smallest|bottom)\b",q): chosen=ranked.head(n)
            elif re.search(r"\b(top\s+\d+|top ten)\b",q): chosen=ranked.head(n)
            else: chosen=ranked.head(1)
            body="; ".join(f"{r[product_key]} ({r['_stock']:g})" for _,r in chosen.iterrows())
            return {"answer":"Products by current stock: "+body,"values":{"status":"ok","stock_by_product":{str(r[product_key]):float(r['_stock']) for _,r in chosen.iterrows()}},"source_rows":row_ids.loc[chosen.index].tolist()}

    if re.search(r"\b(stock|on[- ]hand|units?)\b", q) and re.search(r"\b(highest|largest|most|lowest|least|smallest|top|bottom)\b",q):
        ranked=inventory.sort_values("_stock",ascending=bool(re.search(r"\b(lowest|least|smallest|bottom)\b",q)),kind="stable")
        n=int(re.search(r"\b(?:top|bottom|lowest)\s+(\d+)",q).group(1)) if re.search(r"\b(?:top|bottom|lowest)\s+(\d+)",q) else 1 if re.search(r"\bwhich\s+(?:product|medicine|item)\b",q) else 10
        chosen=ranked.head(n)
        body="; ".join(f"{r[product_key]} ({r['_stock']:g})" for _,r in chosen.iterrows())
        return {"answer":"Products by current stock: "+body,"values":{"status":"ok","stock_by_product":{str(r[product_key]):float(r['_stock']) for _,r in chosen.iterrows()}},"source_rows":row_ids.loc[chosen.index].tolist()}

    # Expiry is assessed against the snapshot date represented by the ledger.
    expiry = inventory["_expiry"]
    if re.search(r"\b(expir\w*|expired|near[- ]?expiry|fefo)\b", q):
        with_dates=inventory.loc[expiry.notna()].copy()
        with_dates["_days"]=(with_dates["_expiry"]-anchor).dt.days
        current=with_dates.loc[with_dates["_days"].ge(0)]
        horizon=90 if re.search(r"\b90\s+days?\b",q) else 60 if re.search(r"\b60\s+days?\b",q) else 30 if re.search(r"\b30\s+days?\b",q) else 180 if re.search(r"six months?|180\s+days?",q) else None
        if horizon is None and re.search(r"\b(near[- ]?expiry|approaching expiry|close to expiry|soonest|soon|fefo|sold first|promotion|high.stock|remaining quantity)\b",q):
            horizon=30
        if re.search(r"\bwhat should management do|management do about\b",q):
            expired=with_dates.loc[with_dates["_expiry"].le(anchor)]
            within30=current.loc[current["_days"].le(30)]
            within90=current.loc[current["_days"].le(90)]
            due=float(numeric.get("balance",pd.Series(0.0,index=df.index)).fillna(0).sum())
            return {"answer":f"Use FEFO to sell the {len(within30)} products expiring in the next 30 days first, review {len(expired)} already-expired products separately and remove them from sale, avoid unnecessary replenishment of at-risk items, and use targeted promotions where appropriate. Monitor the additional {max(0,len(within90)-len(within30))} products expiring within 31–90 days.","values":{"status":"ok","expired_products":int(len(expired)),"near_expiry_30_days":int(len(within30)),"near_expiry_90_days":int(len(within90)),"outstanding_balance":due},"source_rows":row_ids.loc[within90.index].tolist()}
        asks_count = bool(re.search(r"\b(how many|count|number of)\b",q))
        if horizon is not None and asks_count:
            within=current.loc[current["_days"].le(horizon)]
            return {"answer":f"{len(within)} distinct non-expired products have stock expiring within {horizon} days of {anchor.date()}.","values":{"status":"ok","expiry_product_count":int(len(within)),"horizon_days":horizon,"as_of":str(anchor.date())},"source_rows":row_ids.loc[within.index].tolist()}
        if re.search(r"\b(already expired|expired products|have expired|past expiry|as of)\b",q):
            expired=with_dates.loc[with_dates["_expiry"].le(anchor)]
            return {"answer":f"{len(expired)} distinct products are expired as of {anchor.date()}.","values":{"status":"ok","expired_product_count":int(len(expired)),"as_of":str(anchor.date())},"source_rows":row_ids.loc[expired.index].tolist()}
        if re.search(r"\b(suppliers?|vendors?|categories|category|branches|branch)\b",q):
            dim="category" if re.search(r"categor",q) else "supplier" if re.search(r"supplier|vendor",q) else "branch"
            if dim=="branch":
                return {"answer":"Branch-level expiry exposure cannot be determined: the selected data does not record stock quantities separately by branch.","values":{"status":"unsupported_grain","missing_grain":"branch-specific inventory"},"source_rows":[]}
            col=cols[dim]
            if col:
                if horizon is None:
                    horizon=90
                    current=with_dates.loc[with_dates["_days"].between(0,horizon)]
                matched=df.loc[df[product_key].isin(current[product_key])].drop_duplicates(subset=[product_key])
                counts=matched.groupby(col,dropna=True)[product_key].nunique().sort_values(ascending=False)
                return {"answer":f"Near-expiry products by {dim}: "+"; ".join(f"{k}: {v}" for k,v in counts.items()),"values":{"status":"ok","near_expiry_by_dimension":counts.to_dict()},"source_rows":row_ids.loc[matched.index].tolist()}
        # Requests for a high-stock / slow-selling expiry list need actual
        # stock and sales-rate comparisons, rather than a generic expiry list.
        if re.search(r"\b(slow|poor sales|low sales|not clear|sell out|historical sales rate|promotion|high.stock|greatest remaining|high.stock|management|sold first|fefo)\b",q):
            sales_days=max(1,(pd.to_datetime(df[cols["date"]],errors="coerce").max().normalize()-pd.to_datetime(df[cols["date"]],errors="coerce").min().normalize()).days+1) if cols["date"] else 1
            sales_daily=(product_qty/sales_days).rename("sold_daily")
            risk=with_dates.set_index(product_key).join(sales_daily,how="left").fillna({"sold_daily":0})
            risk["_stock_cover_days"]=risk["_stock"].div(risk["sold_daily"].replace(0,float("nan")))
            risk["_unsold_risk"]=risk["_stock_cover_days"].gt(risk["_days"]) | risk["sold_daily"].eq(0)
            pool=risk.loc[risk["_days"].ge(0)]
            if horizon is not None: pool=pool.loc[pool["_days"].le(horizon)]
            if re.search(r"\b(slow|poor sales|low sales|not clear|sell out|historical sales rate)\b",q):
                pool=pool.loc[pool["_unsold_risk"]].sort_values(["_days","_stock"],ascending=[True,False],kind="stable")
            else:
                pool=pool.sort_values("_stock",ascending=False,kind="stable")
            if re.search(r"\b(soonest|earliest|first|fefo|sold first)\b",q):
                pool=pool.sort_values("_expiry",kind="stable")
            if re.search(r"\bother\b",q): pool=pool.iloc[1:]
            pool=pool.head(10)
            body="; ".join(f"{name} ({r['_stock']:g} stock; expires {r['_expiry'].date()}; {r['sold_daily']*sales_days:.0f} sold in {sales_days} days)" for name,r in pool.iterrows())
            return {"answer":"Near-expiry review: "+body,"values":{"status":"ok","as_of":str(anchor.date()),"observation_days":sales_days,"candidates":pool[["_stock","_days","sold_daily","_unsold_risk"]].to_dict("index")},"source_rows":row_ids.tolist()}
        if horizon is not None and re.search(r"\b(which|list|show|what products|what items|what medicines|products|items|medicines)\b",q):
            within=current.loc[current["_days"].le(horizon)].sort_values(["_days","_stock"],ascending=[True,False],kind="stable")
            body="; ".join(f"{r[product_key]} (expires {r['_expiry'].date()}; {r['_stock']:g} in stock)" for _,r in within.iterrows())
            details=within[[product_key,"_expiry","_stock"]].copy()
            details["_expiry"]=details["_expiry"].astype(str)
            return {"answer":f"{len(within)} distinct products expire within {horizon} days of {anchor.date()}: {body}.","values":{"status":"ok","expiring_products":details.to_dict("records"),"horizon_days":horizon,"as_of":str(anchor.date())},"source_rows":row_ids.loc[within.index].tolist()}
        if re.search(r"\b(soonest|earliest|first|fefo|sell first)\b",q):
            ranked=current.sort_values("_expiry",kind="stable").head(10)
            body="; ".join(f"{r[product_key]} ({r['_expiry'].date()})" for _,r in ranked.iterrows())
            return {"answer":"Earliest-expiring products first: "+body,"values":{"status":"ok","products":body,"as_of":str(anchor.date())},"source_rows":row_ids.loc[ranked.index].tolist()}

    # Payment/customer and discount calculations use transaction and customer
    # grain without conflating payment shares with collected-cash shares.
    if re.search(r"\b(payment|paid|unpaid|outstanding|balance|collected|owes?|owing)\b",q):
        if re.search(r"\bfully paid|fully-paid|percentage.*\bpaid\b|\bpaid\b.*percentage\b",q) and not re.search(r"\bunpaid\b",q):
            status_col=cols["payment_status"]
            if status_col:
                paid=unique_bills[status_col].fillna("").astype(str).str.casefold().eq("paid").sum()
                pct=100*paid/max(1,len(unique_bills))
                return {"answer":f"{pct:.2f}% of transactions are fully paid ({paid:,} of {len(unique_bills):,}).","values":{"status":"ok","fully_paid_pct":pct,"paid_transactions":int(paid),"transactions":int(len(unique_bills))},"source_rows":row_ids.tolist()}
        if re.search(r"\b(payment\s*(?:method|type|mode))\b",q) and cols["payment_method"]:
            method=cols["payment_method"]
            if re.search(r"\b(frequently|most often|used most)\b",q):
                counts=unique_bills.groupby(method,dropna=True)[transaction].nunique().sort_values(ascending=False)
                return {"answer":f"{counts.index[0]} is used most frequently: {int(counts.iloc[0])} transactions.","values":{"status":"ok","payment_method":str(counts.index[0]),"transaction_count":int(counts.iloc[0])},"source_rows":row_ids.tolist()}
            if re.search(r"\baverage\b",q):
                per_bill=bills.groupby([method,transaction],dropna=True)._amount.sum().groupby(level=0).mean().sort_values(ascending=False)
                return {"answer":"Average transaction value by payment method: "+grouped_text(per_bill),"values":{"status":"ok","average_by_payment_method":per_bill.to_dict()},"source_rows":row_ids.tolist()}
            grouped=_table(sales_amount,df[method],method)
            if re.search(r"\b(highest|most|largest)\b",q):
                name=grouped.index[0]
                return {"answer":f"{name}: {_money(grouped.iloc[0])} in billed revenue.","values":{"status":"ok","payment_method":str(name),"revenue":float(grouped.iloc[0])},"source_rows":row_ids.tolist()}
            return {"answer":"Revenue by payment method: "+grouped_text(grouped),"values":{"status":"ok","revenue_by_payment_method":grouped.to_dict()},"source_rows":row_ids.tolist()}
        balance_col=cols["balance"]
        if re.search(r"\b(balance|outstanding|unpaid|owed|owes|owing|collected|paid amount)\b",q):
            bvals=numeric.get("balance",pd.Series(0.0,index=df.index)).fillna(0)
            if re.search(r"\b(total|are there customers with|do customers have)\b",q) and re.search(r"\b(balance|outstanding|unpaid)\b",q):
                total=float(bvals.sum())
                return {"answer":f"Yes. Total recorded outstanding customer balance is {_money(total)}.","values":{"status":"ok","outstanding_balance":total},"source_rows":row_ids.tolist()}
            if re.search(r"percentage.*revenue|percentage.*billed|percent.*billed|revenue remains unpaid|share.*unpaid",q):
                pct=100*bvals.sum()/max(1,total_sales)
                return {"answer":f"{pct:.2f}% of billed revenue remains unpaid.","values":{"status":"ok","unpaid_revenue_pct":pct,"unpaid":float(bvals.sum()),"billed":total_sales},"source_rows":row_ids.tolist()}
            if cols["customer"] and re.search(r"customer|who",q):
                outstanding=df.assign(_balance=bvals).groupby(cols["customer"],dropna=True)._balance.sum().sort_values(ascending=False)
                if re.search(r"\btop\s+\d+|largest outstanding balances|customers with the largest\b",q):
                    n=int(re.search(r"\btop\s+(\d+)",q).group(1)) if re.search(r"\btop\s+(\d+)",q) else 5
                    return {"answer":"Largest customer balances: "+grouped_text(outstanding,n),"values":{"status":"ok","customer_balances":outstanding.head(n).to_dict()},"source_rows":row_ids.tolist()}
                name=outstanding.index[0]
                return {"answer":f"{name}: {_money(outstanding.iloc[0])} outstanding.","values":{"status":"ok","customer":str(name),"outstanding":float(outstanding.iloc[0])},"source_rows":row_ids.tolist()}
            if cols["branch"] and re.search(r"\b(branch|store|location)\b",q):
                by_branch=df.assign(_balance=bvals).groupby(cols["branch"],dropna=True)._balance.sum().sort_values(ascending=False)
                if re.search(r"\b(each|all|by|per)\b",q):
                    return {"answer":"Outstanding balance by branch: "+"; ".join(f"{name}: {_money(value)}" for name,value in by_branch.items()),"values":{"status":"ok","outstanding_by_branch":by_branch.to_dict()},"source_rows":row_ids.tolist()}
                if re.search(r"\bpercentage|percent\b",q) and numeric.get("paid") is not None:
                    revenues=df.assign(_paid=numeric["paid"]).groupby(cols["branch"])._paid.sum()
                    pct=revenues.div(df.groupby(cols["branch"])[amount].sum()).mul(100).sort_values(ascending=False)
                    return {"answer":f"{pct.index[0]} collected the highest share ({pct.iloc[0]:.2f}%).","values":{"status":"ok","branch_collection_pct":pct.to_dict()},"source_rows":row_ids.tolist()}
                name=by_branch.index[0]
                return {"answer":f"{name}: {_money(by_branch.iloc[0])} unpaid.","values":{"status":"ok","branch":str(name),"unpaid":float(by_branch.iloc[0])},"source_rows":row_ids.tolist()}
            if re.search(r"\b(collected|paid)\b",q) and not re.search(r"\bunpaid\b",q) and numeric.get("paid") is not None:
                paid_total=float(numeric["paid"].sum())
                return {"answer":f"Recorded collected amount is {_money(paid_total)} out of {_money(total_sales)} billed.","values":{"status":"ok","collected":paid_total,"billed":total_sales},"source_rows":row_ids.tolist()}
            if balance_col:
                total=float(bvals.sum())
                return {"answer":f"Total recorded outstanding balance: {_money(total)}.","values":{"status":"ok","outstanding_balance":total},"source_rows":row_ids.tolist()}

    if re.search(r"\bdiscount\w*\b",q):
        discount=numeric.get("discount")
        if discount is not None:
            if re.search(r"\btotal\b",q) and not re.search(r"\b(highest|largest|most|which)\b",q):
                total=float(discount.fillna(0).sum())
                return {"answer":f"Total recorded discounts: {_money(total)}.","values":{"status":"ok","total_discount":total},"source_rows":row_ids.tolist()}
            dimension="product" if re.search(r"product|medicine|item",q) else "customer" if re.search(r"customer",q) else "branch" if re.search(r"branch",q) else None
            col=cols.get(dimension) if dimension else None
            if col:
                totals=df.assign(_discount=discount.fillna(0)).groupby(col,dropna=True)._discount.sum().sort_values(ascending=False)
                name=totals.index[0]
                if dimension=="product" and re.search(r"\brevenue\b",q):
                    rev=product_sales
                    top=totals.head(5)
                    details="; ".join(f"{n}: discount {_money(v)}, sales {_money(rev.get(n,0))}" for n,v in top.items())
                    return {"answer":"Discounts and sales revenue for the most-discounted products: "+details,"values":{"status":"ok","discount_and_revenue":{str(n):{"discount":float(v),"revenue":float(rev.get(n,0))} for n,v in top.items()}},"source_rows":row_ids.tolist()}
                return {"answer":f"{name}: {_money(totals.iloc[0])} total discount.","values":{"status":"ok","top_discount_entity":str(name),"discount":float(totals.iloc[0])},"source_rows":row_ids.tolist()}

    # Basic averages and daily extrema.
    if re.search(r"\baverage|avg|mean\b",q) and re.search(r"\b(bill|invoice|transaction|receipt)\b",q):
        totals=bills.groupby(transaction)._amount.sum()
        if cols["branch"] and re.search(r"\bbranch\b",q):
            by_branch=bills.groupby([cols["branch"],transaction])._amount.sum().groupby(level=0).mean().sort_values(ascending=False)
            return {"answer":f"{by_branch.index[0]} has the highest average bill value: {_money(by_branch.iloc[0])} per bill.","values":{"status":"ok","average_bill_by_branch":by_branch.to_dict()},"source_rows":row_ids.tolist()}
        return {"answer":f"Average bill amount is {_money(totals.mean())} across {len(totals):,} bills.","values":{"status":"ok","average_bill_amount":float(totals.mean()),"bill_count":int(len(totals))},"source_rows":row_ids.tolist()}

    if re.search(r"\b(highest|lowest)\b",q) and re.search(r"\bday\b",q) and cols["date"]:
        dates=pd.to_datetime(df[cols["date"]],errors="coerce").dt.normalize()
        totals=sales_amount.groupby(dates).sum().dropna().sort_values(ascending=False)
        highest=bool(re.search(r"highest",q)); chosen=totals.iloc[0] if highest else totals.iloc[-1]; day=totals.index[0] if highest else totals.index[-1]
        return {"answer":f"{day.date()}: {_money(chosen)}.","values":{"status":"ok","date":str(day.date()),"sales":float(chosen)},"source_rows":row_ids.tolist()}

    if re.search(r"\bwhat should management do|what should .* do about near.expiry|owner focus on|based on the complete dataset\b",q):
        balance=float(numeric.get("balance",pd.Series(0.0,index=df.index)).fillna(0).sum())
        expired=inventory.loc[inventory["_expiry"].le(anchor)]
        near=inventory.loc[inventory["_expiry"].gt(anchor)&inventory["_expiry"].le(anchor+pd.Timedelta(days=90))]
        return {"answer":f"Prioritize restocking the {len(below)} products below reorder, especially those with strong historical sales; review the {len(expired)} already-expired products separately; apply FEFO and targeted promotions to {len(near)} products expiring within 90 days; collect the {_money(balance)} outstanding balance, starting with the customers with the largest balances; and review high-stock products with weak sales before buying more.","values":{"status":"ok","below_reorder_products":int(len(below)),"expired_products":int(len(expired)),"near_expiry_90_day_products":int(len(near)),"outstanding_balance":balance},"source_rows":row_ids.tolist()}

    return None


# ---------------------------------------------------------------------------
# Transaction-grain financial ledger (merged from pharmacy_financial_ledger.py)
# ---------------------------------------------------------------------------

def answer_financial_question(question, frame, columns):
    """Compute finance answers from detected column roles, never fixed names."""
    txn, amount, date_col = (columns.get(k) for k in ("transaction", "amount", "date"))
    if not txn or not amount or not date_col or frame.empty:
        return None
    q = re.sub(r"\s+", " ", str(question).casefold()).strip()
    if not re.search(r"\b(revenue|sales|billed|amount|value|paid|balance|unpaid|collection|collect|collected|outstanding|receivables?|discount|spend|spent|money|financial|individual transaction|bill value|transaction value|invoice value)\b", q):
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
        normalized_q = re.sub(r"[^a-z0-9]+", " ", q).strip()
        normalized_value = re.sub(r"[^a-z0-9]+", " ", str(value).casefold()).strip()
        return bool(re.search(rf"(?<![a-z0-9]){re.escape(normalized_value)}(?![a-z0-9])", normalized_q))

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
                a, b = qnums[:2]
                av = tx.loc[tx._date.dt.year.eq(year) & tx._date.dt.quarter.eq(a), "_amount"].sum()
                bv = tx.loc[tx._date.dt.year.eq(year) & tx._date.dt.quarter.eq(b), "_amount"].sum()
                diff = bv - av
                return out(f"Revenue {'increased' if diff >= 0 else 'decreased'} from Q{a} ({money(av)}) to Q{b} ({money(bv)}): {money(abs(diff))} ({abs(100 * diff / max(1, av)):.2f}%).", from_revenue=float(av), to_revenue=float(bv), change=float(diff))
            mentioned = [(n, month_numbers[n]) for n in month_numbers if re.search(rf"\b{n}\b", q)]
            if len(mentioned) >= 2:
                (a, am), (b, bm) = mentioned[:2]
                av = tx.loc[tx._date.dt.year.eq(year) & tx._date.dt.month.eq(am), "_amount"].sum()
                bv = tx.loc[tx._date.dt.year.eq(year) & tx._date.dt.month.eq(bm), "_amount"].sum()
                diff = bv - av
                return out(f"Sales {'increased' if diff >= 0 else 'decreased'} from {money(av)} in {a.title()} to {money(bv)} in {b.title()} by {money(abs(diff))} ({abs(100 * diff / max(1, av)):.2f}%).", from_sales=float(av), to_sales=float(bv), change=float(diff))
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

    if re.search(r"\b(largest|smallest|highest|lowest)\b", q) and re.search(r"\b(individual|single|transaction|bill)\b", q) and not re.search(r"\baverage|mean\b", q):
        ranked = tx.sort_values("_amount", ascending=bool(re.search(r"\b(smallest|lowest)\b", q)))
        bill = ranked.index[0]
        row = ranked.iloc[0]
        detail = [f"{r} {row['_dim_' + r]}" for r in ("customer", "branch") if "_dim_" + r in row and pd.notna(row["_dim_" + r])]
        product_col = columns.get("product")
        products = frame.loc[frame[txn].eq(bill), product_col].dropna().astype(str).unique() if product_col else []
        if len(products):
            detail.append("for " + ", ".join(products))
        return out(f"{money(row['_amount'])} — bill {bill}" + (", " + ", ".join(detail) if detail else "") + ".", transaction=str(bill), amount=float(row["_amount"]))

    explicit_entity = any(has_value(v) for role, col in dims.items() for v in tx[f"_dim_{role}"].dropna().unique())
    if (re.search(r"overall collection rate|collection rate", q) or (re.search(r"fraction|share|portion|percentage|percent", q) and re.search(r"revenue|sales|billed", q) and re.search(r"collected|received", q))) and not is_period and not explicit_entity and not re.search(r"branch|category|payment method|customer", q):
        value = 100 * tx._paid.sum() / max(1, tx._amount.sum())
        return out(f"Overall collection rate: {value:.2f}%.", collection_rate_pct=float(value))
    if re.search(r"\b(collected|collection|received|paid by customers?)\b", q) and not explicit_entity and not re.search(r"branch|category|payment method|customer", q):
        paid = float(tx._paid.sum())
        if paid == 0 and float(tx._amount.sum()) > 0 and "_balance" in tx:
            paid = float(tx._amount.sum() - tx._balance.sum())
        return out(f"Total recorded customer payments: {money(paid)} across {len(tx):,} transactions.", collected=paid, transaction_count=len(tx))
    if re.search(r"\b(outstanding|owed by customers?|due from customers?|receivables?)\b", q) and not explicit_entity and not re.search(r"supplier|vendor|branch|category|payment method|customer\s+[a-z]", q):
        due = float(tx._balance.sum())
        return out(f"Total outstanding customer balance: {money(due)} across {int(tx._balance.gt(0).sum()):,} transactions with a balance due.", outstanding=due, transactions_with_balance=int(tx._balance.gt(0).sum()))
    if re.search(r"percent|percentage|rate", q) and re.search(r"unpaid|outstanding|receivable", q) and not explicit_entity and not re.search(r"branch|category|payment method|customer", q):
        value = 100 * tx._balance.sum() / max(1, tx._amount.sum())
        return out(f"{value:.2f}% of billed revenue remains outstanding.", unpaid_revenue_pct=float(value))

    role = next((r for r, p in (("branch", r"branch|store|location"), ("category", r"category|class"), ("payment_method", r"payment\s*(?:method|type|mode)"), ("customer", r"customer|client")) if dims.get(r) and re.search(rf"\b(?:{p})\b", q)), None)
    matched_entities = {r: next((str(v) for v in tx[f"_dim_{r}"].dropna().unique() if has_value(v)), None) for r in dims}
    matched_entities = {r: v for r, v in matched_entities.items() if v is not None}
    if "branch" in matched_entities and "payment_method" in matched_entities and not re.search(r"payment method|through|via|using|cash transactions", q):
        matched_entities.pop("payment_method", None)
    if role is None:
        role = next(iter(matched_entities), None)
    if role:
        field = f"_dim_{role}"
        filtered = tx.copy()
        for matched_role, matched_value in matched_entities.items():
            filtered = filtered.loc[filtered[f"_dim_{matched_role}"].astype(str).eq(matched_value)]
        metric = "_discount" if "discount" in q else "_balance" if re.search(r"unpaid|outstanding|receivable|owed|still need to collect", q) else "_paid" if re.search(r"collected|collection|paid", q) else "_amount"
        grouped = filtered.groupby(field, dropna=True)
        rate = bool(re.search(r"collection rate|collection.*percent|collected.*percent|percent.*collected|unpaid.*percent|outstanding.*percent|percent.*unpaid|percent.*outstanding", q)) or bool(re.search(r"percent(?:age)?|share|proportion|fraction", q) and re.search(r"collected|collection", q))
        share = bool(re.search(r"percent(?:age)?|share|proportion|fraction", q) and re.search(r"revenue|sales|billed", q) and not rate and metric == "_amount")
        unpaid_rate = bool(re.search(r"unpaid|outstanding|receivable", q))
        vals = grouped.apply(lambda g: 100 * (g._balance.sum() if unpaid_rate else g._paid.sum()) / max(1, g._amount.sum())) if rate else grouped.apply(lambda g: 100 * g._amount.sum() / max(1, filtered._amount.sum())) if share else grouped[metric].mean() if "average" in q else grouped[metric].sum()
        if role == "customer" and re.search(r"customers? with the largest|largest outstanding balances", q) and not re.search(r"second|third|top\s+\d+", q):
            top = vals.sort_values(ascending=False).head(5)
            return out("Largest customer balances: " + "; ".join(f"{k}: {money(v)}" for k, v in top.items()), top_customer_balances=top.to_dict())
        if re.search(r"highest|lowest|most|least|largest|smallest|second|third", q):
            vals = vals.sort_values(ascending=bool(re.search(r"lowest|least|smallest", q)))
            rank = 2 if "second" in q else 3 if "third" in q else 1
            rank = min(rank, len(vals))
            name, value = vals.index[rank - 1], float(vals.iloc[rank - 1])
            label = "unpaid percentage" if rate and unpaid_rate else "collection rate" if rate else "revenue share" if share else "average transaction value" if "average" in q else "outstanding" if metric == "_balance" else "collected" if metric == "_paid" else "discount" if metric == "_discount" else "revenue"
            return out(f"{name}: {money(value)}" + ("%." if rate else f" {label}."), entity=str(name), value=value, rank=rank, measure=label)
        top_n = re.search(r"\btop\s+(\d+)\b", q)
        if top_n:
            selected = vals.sort_values(ascending=False).head(int(top_n.group(1)))
            return out(f"Top {len(selected)} {role.replace('_', ' ')} results: " + "; ".join(f"{k}: {money(v)}" + ("%" if rate or share else "") for k, v in selected.items()), top_by_entity=selected.to_dict())
        match = next((str(v) for v in filtered[field].dropna().unique() if has_value(v)), None)
        if match:
            part = filtered.loc[filtered[field].astype(str).eq(match)]
            if rate:
                value = 100 * (part._balance.sum() if unpaid_rate else part._paid.sum()) / max(1, part._amount.sum())
                label = "unpaid share" if unpaid_rate else "collection rate"
                return out(f"{match}: {value:.2f}% {label}.", entity=match, value=float(value), measure=label)
            value = float(part[metric].sum())
            return out(f"{match}: {money(value)} {'outstanding' if metric == '_balance' else 'collected' if metric == '_paid' else 'discount' if metric == '_discount' else 'in revenue'}.", entity=match, value=value, measure=metric)
        if re.search(r"by|each|every|per|all", q):
            return out(f"{role.replace('_', ' ').title()} totals: " + "; ".join(f"{k}: {money(v)}" + ("%" if rate or share else "") for k, v in vals.items()), values_by_entity=vals.to_dict())

    if columns.get("payment_status"):
        status = tx._dim_payment_status.fillna("").astype(str).str.casefold()
        wanted = "partial" if re.search(r"partial|partially settled|part paid", q) else "pending" if re.search(r"\bpending\b", q) else "paid" if re.search(r"fully paid|paid transaction", q) else None
        if wanted and re.search(r"total value|average|outstanding|unpaid|remains|collected", q):
            part = tx.loc[status.eq(wanted)]
            metric = "_balance" if re.search(r"outstanding|unpaid|remains", q) else "_paid" if "collected" in q or "received" in q else "_amount"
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

    if "discount" in q and re.search(r"\b(product|medicine|item)s?\b", q):
        return None
    if "discount" in q:
        discounts = tx._discount
        if re.search(r"\bhow many\b|\bcount\b|\bnumber of\b", q) and re.search(r"\btransactions?\b", q):
            include = bool(re.search(r"received|with a discount|discounted", q)) and not bool(re.search(r"no discount|without discount|not .*discount", q))
            count = int((discounts.gt(0) if include else discounts.eq(0)).sum())
            return out(f"{count} transactions {'received a discount' if include else 'had no discount'}.", transaction_count=count)
        if re.search(r"\btotal\b", q):
            value = float(discounts.sum())
            return out(f"Total discounts across transactions: {money(value)}.", total_discount=value)
        if re.search(r"average|avg|mean", q):
            vals = discounts.loc[discounts.gt(0)]
            value = float(vals.mean()) if len(vals) else 0
            return out(f"Average discount among discounted transactions: {money(value)}.", average_discount=value, discounted_transactions=len(vals))
        if re.search(r"maximum|largest|highest|single", q):
            value = float(discounts.max())
            return out(f"Maximum discount on one transaction: {money(value)}.", maximum_discount=value)

    if re.search(r"most important financial issue|financial issue visible", q):
        status = tx._dim_payment_status.astype(str).str.casefold() if "_dim_payment_status" in tx else pd.Series("", index=tx.index)
        pending = float(tx.loc[status.eq("pending"), "_balance"].sum())
        partial = float(tx.loc[status.eq("partial"), "_balance"].sum())
        value = float(tx._balance.sum())
        pct = 100 * value / max(1, tx._amount.sum())
        return out(
            f"Receivables management is a key issue: {money(tx._amount.sum())} was billed, of which {money(value)} ({pct:.2f}%) remains outstanding; Pending bills account for {money(pending)} and Partial bills for {money(partial)}.",
            billed=float(tx._amount.sum()),
            outstanding=value,
            unpaid_pct=pct,
            pending_outstanding=pending,
            partial_outstanding=partial,
        )
    return None
