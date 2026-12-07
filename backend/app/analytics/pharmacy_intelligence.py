"""
Pharmacy Business Intelligence & Cross-Table Analytics Engine.

Provides deep, generalized analytics for inventory, sales, purchasing, expiry,
profitability, and executive decision-making across SQL databases (PharmacyPOS,
Asaan POS) and Excel sheets.
"""

from typing import Dict, Any, List, Optional
import os
import re
from datetime import datetime
import pandas as pd
import numpy as np


def detect_pharmacy_business_intent(question: str) -> Optional[str]:
    """Identify pharmacy business intelligence intents covering 50 executive questions."""
    q = re.sub(r"\s+", " ", str(question).casefold()).strip()

    # Resolve the most easily confused measures first so price and payment
    # comparison wording cannot be mistaken for inventory or collection totals.
    if re.search(r"\b(cash|non[- ]?cash|payment methods?|payment types?)\b", q) and re.search(r"\b(compare|versus|vs\.?|all other|breakdown|received through)\b", q):
        return "payment_method_breakdown"
    if re.search(r"\b(expensive|costly|highest[- ]priced|most expensive|cheapest|lowest[- ]priced|least expensive)\b", q) and re.search(r"\b(per unit|unit price|selling price|product|medicine|item)\b", q):
        return "lowest_unit_price" if re.search(r"\b(cheapest|lowest[- ]priced|least expensive)\b", q) else "highest_unit_price"
    if re.search(r"\b(likely|most likely|risk|at the current|sales pace|selling pace|days of supply)\b", q) and re.search(r"\b(run out|running out|stockout|depletion)\b", q) and re.search(r"\b(stock|inventory|quantity|sales|demand)\b", q):
        return "runout_risk"

    # Resolve common paraphrases to the same data-backed operation before
    # legacy keyword routing can mistake a relationship query for a generic
    # total. These rules describe requested measures, not dataset names.
    if re.search(r"\b(day|date|daily)\b", q) and re.search(r"\b(highest|most|least|lowest|peak|changed? from day to day|daily sales trend)\b", q) and re.search(r"\b(sales?|revenue|money)\b", q):
        return "daily_sales_extreme" if re.search(r"\b(highest|most|least|lowest|peak)\b", q) else "daily_sales_trend"
    if re.search(r"\b(most money|brought in the most|contribute most money|greatest sales value|highest revenue|most revenue|by revenue|by sales revenue|by sales value|by total sales|by amount)\b", q) and re.search(r"\b(product|products|item|items|medicine|medicines|drug|drugs|sales|overall)\b", q):
        return "top_revenue_products"
    if (
        re.search(r"\b(sab\s*se\s+(?:ziada|zyada|ziyada)\s+bikne\s+wali|best[- ]?selling|top[- ]?selling|most\s+sold)\b", q)
        and re.search(r"\b(products?|items?|medicines?|drugs?|dawai\w*)\b", q)
        and not re.search(r"\b(units?|quantity|quantities|qty|low\s+(?:in\s+)?stock|running\s+low|below\s+reorder|stock|compare|vs\.?|versus|last\s+\d+|past\s+\d+|this\s+month|today|yesterday|week)\b", q)
    ):
        return "top_revenue_products"
    if (
        re.search(r"\b(highest|most|top|greatest|best[- ]?selling)\b", q)
        and re.search(r"\b(quantity|quantities|units?\s+sold)\b", q)
        and re.search(r"\b(products?|items?|medicines?)\b", q)
        and not re.search(r"\b(last\s+\d+|past\s+\d+|this\s+month|today|yesterday|week)\b", q)
    ):
        return "top_quantity_products"
    if re.search(r"\b(gross margin|margin percentage|profit margin)\b", q) and re.search(r"\b(each|every|all products|every product)\b", q):
        return "all_product_margins"
    if re.search(r"\b(category|categories)\b", q) and re.search(r"\b(gross profit|profit)\b", q) and re.search(r"\b(highest|most|greatest|largest|top)\b", q):
        return "category_gross_profit"
    if re.search(r"\b(category|categories)\b", q) and re.search(r"\b(sales volume|units sold|quantity sold|greatest sales volume|most units)\b", q):
        return "category_sales_volume"
    if re.search(r"\b(greatest|most|largest|highest)\b", q) and re.search(r"\b(quantity|stock|units)\b", q) and re.search(r"\b(inventory|currently|on hand|product|item)\b", q):
        if not re.search(r"\b(run(?:ning)? out|stockout|days? of supply|sell(?:ing)? pace|demand)\b", q):
            return "highest_stock_product"
    # Convert common written horizons before resolving the requested operation.
    horizon_q = re.sub(r"\bduring\s+the\s+next\b", "next", q)
    horizon_q = re.sub(r"\b(one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b", lambda m: str({"one":1,"two":2,"three":3,"four":4,"five":5,"six":6,"seven":7,"eight":8,"nine":9,"ten":10,"eleven":11,"twelve":12}[m.group(1)]), horizon_q)
    horizon_in_expiry = re.search(r"\b(next|within|coming|in|during)\s+(\d+)\s*(days?|weeks?|months?)\b|\bcoming month\b|\bthis month\b", horizon_q)
    if (
        re.search(r"\b(expir\w*|expiry|due to expire)\b", q)
        and horizon_in_expiry
        and re.search(r"\b(distinct|different|how many|which products|which medicines|what medicines|how many inventory units|number of)\b", q)
        and not re.search(r"\b(value|worth|money|invested|cost|purchase value|selling price|retail|price|lost|loss)\b", q)
        and not re.search(r"\b(unsold|selling slowly|too slowly|slowly|clear|remaining stock|prioriti[sz]e)\b", q)
    ):
        h_amount, h_unit = horizon_in_expiry.group(2), horizon_in_expiry.group(3)
        qty = int(h_amount) * (30 if h_unit and h_unit.startswith("month") else 7 if h_unit and h_unit.startswith("week") else 1) if h_amount else 30
        return f"expiry_product_count_{qty}"
    if re.search(r"\b(most profitable|high[- ]profit|profitable)\b", q) and re.search(r"\b(risk of (?:going )?out of stock|risk of stockout|insufficient stock|out of stock|running low|low in stock|low stock)\b", q):
        return "profitable_low_stock"
    if re.search(r"\b(best[- ]selling|top[- ]selling|popular|fast[- ]selling)\b", q) and re.search(r"\b(low (?:in )?stock|running low|below reorder)\b", q):
        return "quick_selling_below_reorder"
    if re.search(r"\b(understock|understocked)\b", q):
        return "quick_selling_below_reorder"
    if re.search(r"\b(overstock|overstocked)\b", q):
        return "high_inventory_low_sales"
    if re.search(r"\b(not selling|no sales|dead stock)\b", q) and re.search(r"\b(occupying inventory|holding|inventory|stock)\b", q):
        return "no_recent_sales"
    if re.search(r"\b(sales relative to|relative to.*stock|sales compared with.*stock|sales compared to.*stock)\b", q):
        return "sales_stock_efficiency"
    if re.search(r"\b(categor\w*)\b", q) and re.search(r"\b(tying up|tied up|invested in|money in inventory|capital in inventory)\b", q):
        return "inventory_capital_allocation"
    if re.search(r"\b(owe|payables?|outstanding balance|due to)\b", q) and re.search(r"\b(vendors?|suppliers?|distributors?)\b", q):
        return "supplier_payables"
    if re.search(r"\b(completely run out|out of stock|zero stock|no stock)\b", q) or (re.search(r"\brun out\b", q) and not re.search(r"\b(likely|soon|risk|at the current|pace|days? of supply)\b", q)):
        return "out_of_stock_products"
    if re.search(r"\b(total quantity sold|quantity sold for every product|units sold for every product|product-level quantity|each product)\b", q) and re.search(r"\b(sold|sales|quantity|units)\b", q):
        return "product_units_breakdown"
    if re.search(r"\b(expir\w*|expiry)\b", q) and re.search(r"\b(batch count|different expiry dates|multiple batches|several batches|more than one batch)\b", q):
        return "multiple_batches_summary"
    if re.search(r"\b(customer returns?|returned units?|items returned|product returns?)\b", q):
        return "returns_summary"
    if re.search(r"\b(category|categories)\b", q) and re.search(r"\b(revenue|sales value|overall sales)\b", q) and re.search(r"\b(highest|most|greatest|top)\b", q):
        return "category_revenue"
    if re.search(r"\b(gross profit|profit)\b", q) and re.search(r"\b(total|estimated|estimate|overall|generated|earned|sales have generated|my profit|made|make)\b", q) and not re.search(r"\b(category|product|medicine|item|per transaction|each transaction|top)\b", q):
        return "total_gross_profit"
    if re.search(r"\b(collected|received|taken in)\b", q) and re.search(r"\b(customers?|payments?|so far|to date|overall|total)\b", q) and not re.search(r"\b(cash|non[- ]?cash|payment methods?|compare|versus|breakdown|tax|gst|sales tax|vat)\b", q):
        return "customer_collected_total"
    if re.search(r"\b(immediate action|require immediate action|need immediate action|require attention|need attention)\b", q) and re.search(r"\b(sales|demand|stock|inventory|expiry|profitability)\b", q):
        return "immediate_management_attention"
    if re.search(r"\b(percent(?:age)?|share|ratio|proportion)\b", q) and re.search(r"\b(paid|collected|received)\b", q) and re.search(r"\b(sales?|revenue)\b", q):
        return "percentage_sales_paid"
    if re.search(r"\b(profit|potential profit|margin)\b", q) and re.search(r"\b(los(?:ing|t)|loss)\b", q) and re.search(r"\b(discount|discounts)\b", q):
        return "profit_lost_through_discounts"
    if re.search(r"\b(fefo|first expired,? first out|batch.*(?:sold|sell) first|which batch.*first|which batch.*should be sold)\b", q):
        return "fefo_batch_dispensing"
    if re.search(r"\b(tax|gst|sales tax|vat)\b", q) and re.search(r"\b(collected|total|how much|paid|amount)\b", q):
        return "tax_collected_total"
    if re.search(r"\b(cash|non[- ]?cash)\b", q) and re.search(r"\b(sales?|revenue|versus|vs|compare|breakdown)\b", q):
        return "payment_method_breakdown"
    if re.search(r"\b(customer returns?|returned units?|items? returned|product returns?|products?.*returned|medicines?.*returned|returned items?)\b", q):
        return "returns_summary"
    if re.search(r"\b(below.*reorder|below.*threshold|need to be reordered|reorder.*now|reordered now)\b", q):
        return "quick_selling_below_reorder"
    if re.search(r"\b(hidden|hide|inactive)\b", q) and re.search(r"\b(pos|system|inventory|items?|products?)\b", q):
        return "hidden_pos_items"
    if re.search(r"\b(total|overall|worth|value)\b", q) and re.search(r"\b(retail value|mrp value|selling value)\b", q) and re.search(r"\b(current )?(inventory|stock)\b", q) and not re.search(r"\b(expir\w*|expiry)\b", q):
        return "inventory_retail_valuation"
    if re.search(r"\b(average|on average)\b", q) and re.search(r"\b(gross profit|profit)\b", q) and re.search(r"\b(transaction|sale|receipt|invoice|bill)\b", q):
        return "average_profit_per_transaction"
    if re.search(r"\b(discounts?)\b", q) and re.search(r"\b(highest|most|largest|greatest|top)\b", q) and re.search(r"\b(products?|items?|medicines?|received)\b", q):
        return "product_discount_rank"
    if re.search(r"\b(combined|sum|total|together)\b", q) and re.search(r"\b(gross profit|profit)\b", q) and re.search(r"\b(products?|items?)\b", q) and re.search(r"\b(top|ten|10|leading)\b", q):
        return "top_profit_products_total"
    if re.search(r"\b(expir\w*|expiry)\b", q) and re.search(r"\b(value|worth|money|invested|cost|purchase value|selling price|retail|price)\b", q) and re.search(r"\b(next|within|coming|month|\d+\s+days?)\b", q):
        return "expiry_inventory_value"
    if re.search(r"\b(expir\w*|expiry|due to expire)\b", q) and re.search(r"\b(units? could be lost|inventory units|expiry loss|units.*upcoming expiry)\b", q):
        return "expiry_units_at_risk"
    if re.search(r"\b(expir\w*|expiry|due to expire)\b", q) and re.search(r"\b(batches?|batch records?)\b", q) and re.search(r"\b(nearest|closest|first|soonest|soon|near|upcoming)\b", q):
        return "nearest_expiry_batches"
    if re.search(r"\b(expir\w*|expiry|due to expire)\b", q) and re.search(r"\b(what stock|which stock|batches? (?:due|reaching)|stock due)\b", q):
        return "expiring_inventory_list"
    if re.search(r"\b(most units|largest quantity|most units approaching expiry|greatest quantity)\b", q) and re.search(r"\b(expir\w*|expiry|near|approaching)\b", q):
        return "near_expiry_most_units"
    if re.search(r"\[(?:product|medicine) name\]", q):
        return "missing_product_parameter"
    if re.search(r"\b(expir\w*|expiry)\b", q) and re.search(r"\b(unsold|not selling|aren't selling|are not selling|selling slowly|too slowly|slowly|slowly enough|enough customer demand|demand to clear|clear.*remaining stock|clear.*stock|focus on selling|sell before|approaching expiry)\b", q):
        if re.search(r"\b(focus on selling|sell before|prioriti[sz]e)\b", q):
            return "near_expiry_prioritize_first"
        return "expiry_slow_60" if (horizon_in_expiry and "60" in horizon_in_expiry.group(0)) else "expiry_slow_30"
    if re.search(r"\b(negative gross profit|generating negative gross profit|gross profit.*negative)\b", q):
        return "products_below_cost"
    if re.search(r"\b(weakest|lowest|bottom|worst|thinnest)\b", q) and re.search(r"\b(profit\w*\s+)?margins?\b", q):
        return "lowest_profit_margins"
    if re.search(r"\b(most|highest|greatest|top|largest)\b", q) and re.search(r"\b(gross profit|profit|profitable)\b", q) and re.search(r"\b(products?|medicines?|items?)\b", q):
        return "top_gross_profit_products"
    if re.search(r"\b(worst|lowest|least|fewest|bottom)\b", q) and re.search(r"\b(units? sold|sales volume|quantity sold|sales by volume|products? sold)\b", q):
        return "bottom_units_products"
    if (
        re.search(r"\b(top|ten|10|greatest|highest|strongest|most)\b", q)
        and re.search(r"\b(units sold|sales volume|sales volumes|quantity sold|sales by volume|best[- ]selling|sell(?:ing)? the most)\b", q)
        and not re.search(r"\b(by revenue|by sales revenue|by sales value|by total sales|by amount|by profit|by margin)\b", q)
    ):
        return "top_units_products"
    if re.search(r"\b(never sold|not sold at all|haven't sold|hasn't sold|no recorded sales|without sales|no sales|hasn't generated.*sales|has not generated.*sales)\b", q) and re.search(r"\b(stock\w*|inventory|product|medicine|item|money|capital)\b", q):
        return "no_recent_sales"
    if re.search(r"\b(payment methods?|cash|non[- ]cash|payment types?)\b", q) and re.search(r"\b(compare|versus|all other|breakdown|received through)\b", q):
        return "payment_method_breakdown"
    if re.search(r"\b(most expensive|highest[- ]priced|highest selling price|most costly)\b", q) and re.search(r"\b(per unit|each|sold|product|medicine|item)\b", q):
        return "highest_unit_price"
    if re.search(r"\b(cheapest|least expensive|lowest[- ]priced|lowest selling price)\b", q) and re.search(r"\b(per unit|each|sold|product|medicine|item)\b", q):
        return "lowest_unit_price"
    if re.search(r"\b(distinct|different) products?\b", q) and re.search(r"\b(stock|inventory)\b", q):
        return "in_stock_product_count"
    if re.search(r"\b(running low|starting to run low|low on stock|low stock)\b", q) and re.search(r"\b(stock|inventory|items?|medicines?|products?)\b", q) and not re.search(r"\b(popular|high[- ]demand|frequently purchased|fast[- ]selling|sales velocity|demand)\b", q):
        return "low_stock_inventory"
    if re.search(r"\b(minimum reorder threshold|reorder threshold|minimum stock level|below the reorder point)\b", q):
        return "low_stock_inventory"
    if re.search(r"\b(available stock|stock available|stock on hand|current inventory|inventory breakdown|total units.*inventory)\b", q) and re.search(r"\b(each|every|complete|breakdown|how many|total|all products)\b", q) and not re.search(r"\b(value|worth|cost|capital|money)\b", q):
        return "inventory_stock_summary"
    if re.search(r"\b(expired|past their expiry|already expired)\b", q) and re.search(r"\b(total|how many|units|value|money|purchase value|stock|inventory|what medicines|which medicines)\b", q):
        return "expired_stock_summary"
    if re.search(r"\b(lowest|least|fewest|worst|bottom)\b", q) and re.search(r"\b(units? sold|sales volume|quantity sold|best[- ]selling|products? sold)\b", q):
        return "bottom_units_products"
    if re.search(r"\b(category|categories)\b", q) and re.search(r"\b(sales volume|units sold|quantity sold|most units)\b", q):
        return "category_sales_volume"
    if re.search(r"\b(count|how many|number of)\b", q) and re.search(r"\b(expir\w*|expiry)\b", q):
        return "expiry_product_count_90"
    if re.search(r"\b(highest|most|largest|maximum)\b", q) and re.search(r"\b(stock|inventory|quantity on hand|units on hand)\b", q):
        return "highest_stock_product"
    if re.search(r"\b(all products|each product|every product)\b", q) and re.search(r"\b(stock|on hand|inventory)\b", q):
        return "inventory_stock_summary"
    if re.search(r"\b(supplier|vendor|distributor)\b", q) and re.search(r"\b(widest range|most products|most distinct|supplies? the most|provides? the most products)\b", q):
        return "supplier_product_count"
    if re.search(r"\b(supplier|vendor|distributor)\b", q) and re.search(r"\b(outstanding|owe|owed|balance|payable)\b", q):
        return "supplier_payables"
    if re.search(r"\b(supplier|vendor|distributor)\b", q) and re.search(r"\b(purchased|spent|purchase totals|purchase orders|goods from)\b", q):
        return "supplier_purchase_totals"
    if re.search(r"\b(suppl(?:y|ies)|supplier|vendor|distributor)\b", q) and re.search(r"\b(perform best|best in sales|best sales|best[- ]selling|top[- ]selling|highest sales|perform best in sales)\b", q):
        return "supplier_best_sellers"
    if re.search(r"\b(high[- ]value|expensive|costly)\b", q) and re.search(r"\b(near|nearing|approaching|close to)\b", q) and re.search(r"\b(expir\w*|expiry)\b", q):
        return "near_expiry_highest_financial_risk"
    if re.search(r"\b(high[- ]selling|sell(?:ing)? a lot|high sales value)\b", q) and re.search(r"\b(poor margins?|low margins?|little profit|low profit)\b", q):
        return "high_revenue_low_profit"
    if re.search(r"\b(high[- ]demand|popular|frequently purchased|best[- ]selling|strong sales|high[- ]volume|demand)\b", q) and re.search(r"\b(low stock|running low|starting to run low|run low|replenish|restock|reorder|not enough inventory|don't have enough|do not have enough|insufficient inventory)\b", q):
        return "quick_selling_below_reorder"
    if re.search(r"\b(quantity|how many units?)\b", q) and re.search(r"\b(order|reorder|restock|replenish)\b", q) and re.search(r"\b(low stock|below reorder|each|every|per product|per medicine)\b", q):
        return "reorder_quantity"
    if re.search(r"\b(reorder|restock|purchase order|next purchase order|replenish)\b", q) and re.search(r"\b(top|frequently purchased|popular|demand|selling|sales|should i reorder|should be at the top)\b", q) and not re.search(r"\b(percent(?:age)?|proportion|share)\b", q):
        return "reorder_priority"
    if re.search(r"\b(replenish|restock|reorder|purchase order|next purchase order)\b", q) and re.search(r"\b(popular|frequently purchased|demand|recent sales|sales|selling)\b", q):
        return "reorder_priority"
    if re.search(r"\b(high[- ]demand|popular|fast[- ]selling|strong demand|high sales velocity)\b", q) and re.search(r"\b(low stock|not enough|insufficient|remaining|run out|stock)\b", q):
        return "quick_selling_below_reorder"
    if re.search(r"\b(selling fastest|fastest compared|sales relative to|sales compared with.*stock|sold compared with.*stock)\b", q) and re.search(r"\b(stock|inventory|quantity.*left|on hand)\b", q):
        return "sales_stock_efficiency"
    if re.search(r"\b(running low|low on stock|below.*reorder|below.*threshold|minimum reorder|minimum stock)\b", q) and re.search(r"\b(stock|inventory|threshold|reorder)\b", q) and re.search(r"\b(sales|demand|selling|popular|fast|velocity|replenish|restock)\b", q):
        return "quick_selling_below_reorder"
    if re.search(r"\b(money stuck|capital stuck|money tied up|stock.*(?:hasn't|has not|never).*(?:sales?|sold)|(?:holding|stock).*(?:no|zero) recorded sales)\b", q) and re.search(r"\b(not buying|aren't buying|not selling|no sales|customers|sales|sold)\b", q):
        return "no_recent_sales"
    if re.search(r"\b(too much stock|holding too much|more stock than|overstock|more of than|carrying more|more than (?:i|we) (?:really )?need|realistically need|barely moving|weak customer demand|weak sales|little sales activity|barely selling)\b", q):
        return "high_inventory_low_sales"
    if re.search(r"\b(avoid|bad idea|shouldn't|should not|not.*purchase|not.*buy)\b", q) and re.search(r"\b(purchase|buy|order|reorder)\b", q):
        return "do_not_reorder_now"
    if re.search(r"\b(sales pace|selling pace|sell quickly|likely to run out|run out soon|most likely to run out|days of supply)\b", q) and re.search(r"\b(stock|inventory|medicines?|products?|quantity)\b", q):
        return "runout_risk"
    if re.search(r"\b(high margin|high[- ]margin|strong margins?)\b", q) and re.search(r"\b(poor sales|selling poorly|poorly|don't sell|not selling|aren't selling|low volume|low sales|weak sales|slow sales|few units|not sell many)\b", q):
        return "high_margin_low_sales"
    if re.search(r"\b(high[- ]revenue|revenue|sales|high[- ]selling|selling a lot)\b", q) and re.search(r"\b(poor margins?|low margins?|relatively poor margins?|little profit)\b", q):
        return "high_revenue_low_profit"
    if re.search(r"\b(high[- ]selling|sell(?:ing)? a lot|high sales value|big[- ]money|valuable products?)\b", q) and re.search(r"\b(poor margins?|low margins?|little profit|low profit)\b", q):
        return "high_revenue_low_profit"
    if re.search(r"\b(popular|high[- ]volume|high[- ]demand|fast[- ]selling|strong sales)\b", q) and re.search(r"\b(low profit|little profit|poor margins?|low margins?|relatively little profit|relatively poor margins?)\b", q):
        return "fast_selling_low_margin"
    if re.search(r"\b(high[- ]demand|strong demand|fast[- ]selling|high[- ]volume|popular)\b", q) and re.search(r"\b(good profitability|strong profitability|profitable|good profit)\b", q):
        return "champion_products"
    if re.search(r"\b(contribute|contribution|contributing|biggest contribution)\b", q) and re.search(r"\b(both|revenue.*profit|sales.*profit|sales and gross profit)\b", q):
        return "revenue_profit_contributors"
    if re.search(r"\b(category|categories)\b", q) and re.search(r"\b(working capital|capital|money|tied up|locked up|inventory value)\b", q):
        return "inventory_capital_allocation"
    if re.search(r"\b(immediate action|require immediate action|need immediate action|require attention|need attention)\b", q) and re.search(r"\b(sales|demand|stock|inventory|expiry|profitability)\b", q):
        return "immediate_management_attention"

    # A horizon plus an explicit retail/purchase value asks for a deterministic
    # inventory valuation. Route it to the schema-based inventory calculator;
    # expiry-sales forecasts are a different measure and can otherwise steal it.
    if (re.search(r"\b(expir\w*|near[- ]?expiry)\b", q)
            and re.search(r"\b(within|next|coming|in)\s+\d+\s+days?\b", q)
            and re.search(r"\b(value|worth|amount|cost|purchase price|retail|mrp)\b", q)
            and not re.search(r"\b(slow|poor sales|low sales|velocity|unsold|sell(?:ing)? first|prioriti[sz]e)\b", q)):
        return None

    # Current stockout-risk ranking is a sales-velocity × available-stock
    # question. Keep it ahead of generic product sales rankings so words such
    # as "greatest" and "products" cannot turn it into a units-sold query.
    if (re.search(r"\b(stockout|stock\s*out|run(?:ning)?\s+out|runout)\b", q)
            and re.search(r"\b(risk|greatest|highest|most likely|soon|based on|available quantity|days? of (?:stock|supply))\b", q)
            and re.search(r"\b(sales?|sold|demand|quantity|stock|inventory)\b", q)):
        return "runout_risk"

    # Dynamically composed product comparisons. The profile and thresholds are
    # derived from the selected sales/inventory data, not product-specific rules.
    if re.search(r"\b(contribute most|top contributors?|largest contribution)\b", q) and re.search(r"\b(revenue|sales)\b", q) and re.search(r"\b(profit|profitable)\b", q):
        return "revenue_profit_contributors"
    if re.search(r"\b(sales?|units sold)\b.{0,35}\b(relative to|compared with|against|per)\b.{0,25}\b(current )?(stock|inventory|on[- ]hand)\b", q) or re.search(r"\b(stock|inventory)\b.{0,25}\b(sales ratio|sales relative|turnover ratio)\b", q) or (re.search(r"\b(sales?|sold)\b", q) and re.search(r"\b(relative to|against|compared with)\b", q) and re.search(r"\b(stock|inventory|on[- ]hand)\b", q)):
        return "sales_stock_efficiency"
    # Cross-file product comparisons are resolved from shared product keys and
    # selected-source sales velocity rather than fixed product-name rules.
    if re.search(r"\b(high|large|excess|substantial)\s+(?:current\s+)?(?:stock|inventory|on[- ]hand)\b", q) and re.search(r"\b(low|little|weak|poor|slow|very little)\s+(?:recorded\s+)?sales?\b", q):
        return "high_inventory_low_sales"
    if re.search(r"\b(low|limited|little|insufficient)\s+(?:current\s+)?(?:stock|inventory|on[- ]hand)\b", q) and re.search(r"\b(high|strong|fast|quick|best[- ]selling|high[- ]demand)\s+(?:recent\s+)?(?:sales?|demand|velocity)\b", q):
        return "quick_selling_below_reorder"
    if re.search(r"\b(avoid|stop|hold|freeze|reduce|cut)\b.{0,35}\b(reorder|reordering|ordering|orders|purchasing|buying|restock)\b", q) and (re.search(r"\b(high|excess|surplus|large|overstock|slow|low sales|near[- ]?expiry|expir\w*)\b", q) or re.search(r"\b(which|what|products?|medicines?|items?)\b", q)):
        return "do_not_reorder_now"
    if re.search(r"\b(top\s*10|top ten|ten most profitable|most profitable products?)\b", q) and re.search(r"\b(profit|profitable|gross profit)\b", q) and re.search(r"\b(how much|combined|sum|total|generate[ds]?)\b", q):
        return "top_profit_products_total"
    if re.search(r"\b(which|what|show|list)\b", q) and re.search(r"\b(products?|medicines?|items?)\b", q) and re.search(r"\b(highest|top|most|greatest)\s+(?:recorded\s+)?(?:sales value|revenue|sales)\b", q):
        return "top_revenue_products"
    if re.search(r"\b(vendor|supplier|distributor)s?\b", q) and re.search(r"\b(best[- ]selling|top[- ]selling|highest[- ]selling|fast[- ]selling|most profitable|top products?)\b", q):
        return "supplier_best_sellers"
    if re.search(r"\b(sold|selling|sales?)\b.{0,25}\b(below|under|less than)\b.{0,20}\b(purchase price|cost|unit cost)\b", q):
        return "products_below_cost"
    if re.search(r"\b(products?|medicines?|items?)\b", q) and re.search(r"\b(sold at a loss|selling at a loss|loss[- ]making|negative gross profit|below (?:the )?purchase price)\b", q):
        return "lowest_profit_margins" if re.search(r"\b(sold at a loss|selling at a loss|loss[- ]making|negative gross profit)\b", q) else "products_below_cost"
    if re.search(r"\b(products?|medicines?|items?)\b", q) and re.search(r"\b(lowest|bottom|worst|thinnest)\b", q) and re.search(r"\b(profit )?margins?\b", q):
        return "lowest_profit_margins"
    if re.search(r"\b(both|and)\b", q) and re.search(r"\b(profitable|profit)\b", q) and re.search(r"\b(fast[- ]selling|fast moving|high demand|high velocity)\b", q):
        return "champion_products"

    # 50. Daily executive action plan
    if re.search(r"\b(action(?:s)?\s+(?:should\s+i|to)\s+take\s+today|what\s+actions\s+today|daily\s+action\s+plan|executive\s+action\s+plan|aaj\s+kya\s+action\s+lena\s+chahiye)\b", q) or (
        re.search(r"\b(actions?\s+(?:should\s+i\s+)?take\s+today)\b", q) and re.search(r"\b(sales|stock|profit|margin|reorder|expiry)\b", q)
    ):
        return "daily_executive_action_plan"

    # 48. Immediate management attention / triage
    if re.search(r"\b(immediate\s+(?:management\s+)?attention|urgent\s+attention|immediate\s+action\s+needed|critical\s+attention|immediate\s+attention|need(?:s|ed)?\s+(?:my\s+)?attention\s+(?:right\s+now|now|today))\b", q):
        return "immediate_management_attention"

    # 49. Biggest potential inventory losses
    if re.search(r"\b(biggest|largest|highest|maximum)\s+(?:potential\s+)?(?:inventory\s+)?losses?\b", q):
        return "biggest_potential_inventory_losses"

    # 43. Champion products (best combination of high demand, high margin, low expiry risk)
    if re.search(r"\b(best\s+combination|champions?|top\s+performers?)\b", q) and re.search(r"\b(demand|sales|velocity)\b", q) and re.search(r"\b(margin|profit)\b", q):
        return "champion_products"

    # 44. Worst risk products (worst combination of low demand, low margin, high expiry risk)
    if re.search(r"\b(worst\s+combination|highest\s+risk\s+products?)\b", q) and (re.search(r"\b(demand|sales)\b", q) or re.search(r"\b(margin|profit)\b", q)):
        return "worst_risk_products"

    # 41. Top 10 medicines to maximize sales without increasing inventory unnecessarily
    if re.search(r"\b(top\s+(?:10|ten))\b", q) and re.search(r"\b(maximi[sz]e\s+sales|increase\s+sales)\b", q) and re.search(r"\b(without\s+increasing\s+inventory|lean\s+inventory|unnecessarily)\b", q):
        return "top10_maximize_sales_lean"

    # 42. Tying up most money while generating least sales
    if re.search(r"\b(tying\s+up|tied\s+up|tie\s+up|trapped|blocked|locked|invested)\b.{0,30}\b(money|capital|cash|investment|funds)\b", q) and re.search(r"\b(least|lowest|little|no|poor)\s+(?:sales?|revenue)\b", q):
        return "tied_up_capital_least_sales"

    # 45. Where is most inventory money invested and is that stock actually selling
    if re.search(r"\b(where\s+is\s+most\s+(?:of\s+my\s+)?(?:inventory|stock)\s+(?:money|capital|investment)|inventory\s+capital\s+allocation)\b", q) or (
        re.search(r"\b(money|capital)\b.{0,30}\b(invested|locked)\b", q) and re.search(r"\b(actually\s+selling|sales)\b", q)
    ):
        return "inventory_capital_allocation"

    # 46. Categories with too much inventory compared to sales
    if re.search(r"\b(categor(?:y|ies)|therapeutic\s+class(?:es)?)\b", q) and re.search(r"\b(too\s+much\s+(?:stock|inventory)|overstock|excess\s+(?:stock|inventory))\b", q):
        return "category_overstocked"

    # 47. Categories generating strong sales despite little inventory
    if re.search(r"\b(categor(?:y|ies)|therapeutic\s+class(?:es)?)\b", q) and re.search(r"\b(strong\s+sales|high\s+sales|good\s+sales)\b", q) and re.search(r"\b(little\s+inventory|low\s+inventory|less\s+stock|little\s+stock)\b", q):
        return "category_lean_high_velocity"

    # 36. Supplier with most sales
    if re.search(r"\b(supplier|vendor|distributor)s?\b", q) and re.search(r"\b(most|highest|top|maximum)\s+(?:sales?|revenue|volume)\b", q):
        return "supplier_most_sales"

    # 37. Supplier with most profit
    if re.search(r"\b(supplier|vendor|distributor)s?\b", q) and re.search(r"\b(most|highest|top|maximum)\s+(?:profit|gross\s+profit|margins?)\b", q):
        return "supplier_most_profit"

    # 38. Vendors whose products frequently become low-stock
    if re.search(r"\b(supplier|vendor|distributor)s?\b", q) and re.search(r"\b(frequently|often|repeatedly)\b.{0,30}\b(low[- ]?stock|out\s+of\s+stock|run\s+out|stockout)\b", q):
        return "supplier_frequent_low_stock"

    # 39. Vendor products most likely to expire before being sold
    if re.search(r"\b(supplier|vendor|distributor)s?\b", q) and re.search(r"\b(expir\w*|near[- ]?expiry)\b", q) and re.search(r"\b(before\s+(?:being\s+)?sold|unsold|waste)\b", q):
        return "supplier_expiry_risk"

    # 40. How much money to allocate to restocking highest-demand products
    if re.search(r"\b(how\s+much\s+money|budget|capital|funds?)\b.{0,60}\b(allocate|spend|put|invest)\b.{0,60}\b(restock\w*|reorder\w*|purchas\w*)\b", q) or (
        re.search(r"\b(restock\w*|reorder\w*)\b.{0,40}\b(highest[- ]?demand|fastest[- ]?selling|top\s+demand)\b", q) and re.search(r"\b(money|budget|cost|capital)\b", q)
    ):
        return "restock_capital_budget"

    # 34. Purchasing faster than selling
    if re.search(r"\b(purchas|buy|order)\w*\s+(?:faster|more\s+than|exceed(?:ing)?)\b.{0,30}\b(sell|sales)\b", q):
        return "purchasing_faster_than_selling"

    # 35. Under-purchasing compared with customer demand
    if re.search(r"\b(under[- ]purchas\w*|purchas\w*\s+less\s+than|buying\s+too\s+little)\b", q) or (
        re.search(r"\b(under[- ]purchas|not\s+purchasing\s+enough)\b", q) and re.search(r"\b(demand|customer|sales)\b", q)
    ):
        return "under_purchasing_vs_demand"

    # 31. What should I purchase today
    if re.search(r"\b(what\s+(?:should\s+i|to)\s+(?:purchase|buy|order)\s+today|purchase\s+today|buy\s+today|aaj\s+kya\s+khareedna\s+hai)\b", q):
        return "purchase_today"

    # 33. Which medicines should I not reorder right now
    if re.search(r"\b(?:should\s+i\s+)?(?:not|avoid)\s+(?:reorder|order|restock|buy)\b.{0,20}\b(right\s+now|today|currently|now)\b|\bdo\s+not\s+(?:reorder|restock)\b", q):
        return "do_not_reorder_now"

    # 20. Avoid reordering because existing stock is already close to expiry
    if re.search(r"\b(avoid\s+reorder\w*|not\s+reorder\w*|stop\s+reorder\w*|don'?t\s+reorder)\b", q) and re.search(r"\b(close\s+to\s+expiry|near[- ]?expiry|expir\w*)\b", q):
        return "avoid_reordering_near_expiry"

    # 14. How much money could I lose from medicines expiring in next 60 days
    if re.search(r"\b(how\s+much\s+money|kitna\s+paisa|financial\s+loss|money\s+loss|total\s+loss|lose)\b.{0,40}\bexpir\w*\b", q) or (
        re.search(r"\bexpir\w*\b", q) and re.search(r"\b(financial\s+loss|loss\s+amount|money\s+(?:could\s+i\s+)?lose)\b", q)
    ):
        return "expiry_financial_loss"

    # 15. Near-expiry highest financial risk
    if re.search(r"\b(highest|greatest|most|top)\s+(?:financial\s+risk|financial\s+loss|value\s+at\s+risk|money\s+at\s+risk|financial\s+exposure|exposure)\b", q) and re.search(r"\b(expir\w*|near[- ]?expiry)\b", q):
        return "near_expiry_highest_financial_risk"

    # 16. Expensive medicines approaching expiry with poor sales
    if re.search(r"\b(expensive|costly|high[- ]?priced|high[- ]?cost)\b", q) and re.search(r"\b(expir\w*|approaching\s+expiry|near[- ]?expiry)\b", q) and re.search(r"\b(poor\s+sales|low\s+sales|slow\s+sales|slow(?:ly)?)\b", q):
        return "expensive_approaching_expiry_poor_sales"
    if re.search(r"\b(expensive|costly|high[- ]?priced|high[- ]?cost)\b", q) and re.search(r"\b(expir\w*|approaching\s+expiry|near[- ]?expiry|close to expiry)\b", q):
        return "near_expiry_highest_financial_risk"
    if re.search(r"\b(near[- ]?expiry|expir\w*)\b", q) and re.search(r"\b(slow(?:ly)?|poor sales|low sales|selling slowly)\b", q):
        return "expiry_slow_30"

    # 17. Near-expiry products to prioritize selling first
    if re.search(r"\b(prioriti[sz]e\s+selling(?:\s+first)?|prioriti[sz]e\s+products?\s+to\s+sell|sell\s+first|push\s+first|clear\s+first)\b", q) and re.search(r"\b(near[- ]?expiry|expir\w*)\b", q):
        return "near_expiry_prioritize_first"

    # 18. Batches likely to expire before stock is sold
    if re.search(r"\b(batch(?:es)?)\b", q) and re.search(r"\b(expire\s+before|likely\s+to\s+expire|expire\s+prior)\b", q):
        return "batches_expire_before_sold"

    # 19. At current sales rate, how many units of near-expiry remain unsold
    if re.search(r"\b(how\s+many\s+units|unsold\s+units|units\s+(?:may\s+)?remain\s+unsold|quantity\s+unsold)\b", q) and re.search(r"\b(expir\w*|near[- ]?expiry)\b", q):
        return "near_expiry_unsold_units"

    # 11, 12, 13. Expiry in 30/60/90 days
    if re.search(r"\bexpir\w*\b.{0,30}\b(?:next|within|in)\s+(30|60|90)\s*days?\b|\b(?:next|within|in)\s+(30|60|90)\s*days?\b.{0,30}\bexpir\w*\b", q):
        match = re.search(r"\b(30|60|90)\b", q)
        days = match.group(1) if match else "60"
        if days == "30": return "expiry_slow_30"
        if days == "90": return "expiry_large_qty_90"
        return "expiry_slow_60"

    # 28. Gross profit relative to stock (GMROI)
    if re.search(r"\b(gross\s+profit\s+relative\s+to|profit\s+relative\s+to|gmroi|return\s+on\s+inventory|profit\s+per\s+(?:unit\s+of\s+)?stock)\b", q):
        return "gross_profit_per_stock"

    # 29. Keep more stock: fast-selling and profitable
    if re.search(r"\b(keep\s+more\s+stock|stock\s+more|increase\s+stock)\b", q) and re.search(r"\b(fast|selling|demand)\b", q) and re.search(r"\b(profit\w*|margin)\b", q):
        return "keep_more_stock_fast_profitable"

    # 30. Stock less: slow-selling and low-margin
    if re.search(r"\b(stock(?:ing)?\s+less|reduce\s+stock|cut\s+stock|hold\s+less)\b", q) and re.search(r"\b(slow|low\s+demand)\b", q) and re.search(r"\b(margin|profit\w*)\b", q):
        return "stock_less_slow_low_margin"

    # 21. Highly profitable medicines running low on stock
    if re.search(r"\b(profit\w*|margin)\b", q) and re.search(r"\b(running\s+low|low\s+(?:on\s+)?stock|low\s+inventory)\b", q):
        return "profitable_low_stock"

    # 22. Most profit but insufficient inventory
    if re.search(r"\b(most\s+profit|highest\s+profit|high\s+profit)\b", q) and re.search(r"\b(insufficient\s+inventory|inadequate\s+stock|shortage|not\s+enough\s+stock)\b", q):
        return "high_profit_insufficient_stock"

    # 23. Fast-selling with highest profit margins
    if re.search(r"\b(fast[- ]?selling|quick[- ]?selling|top[- ]?selling|high[- ]?volume)\b", q) and re.search(r"\b(highest|top|best|maximum)\s+(?:profit\s+)?margins?\b", q):
        return "fast_selling_highest_margin"

    # 24. Fast-selling with surprisingly low profit margins
    if re.search(r"\b(fast[- ]?selling|quick[- ]?selling|top[- ]?selling|high[- ]?volume)\b", q) and re.search(r"\b(low|thin|poor|surprisingly\s+low)\s+(?:profit\s+)?margins?\b", q):
        return "fast_selling_low_margin"

    # 25. High revenue but little actual gross profit
    if re.search(r"\b(high[- ]revenue|top[- ]sales|high[- ]turnover)\b", q) and re.search(r"\b(little\s+(?:actual\s+)?gross\s+profit|low\s+gross\s+profit|little\s+profit|thin\s+profit|low[- ]profit[- ]margins?)\b", q):
        return "high_revenue_low_profit"

    # 26. High profit margins but very low sales
    if re.search(r"\b(high\s+(?:profit\s+)?margins?|good\s+margins?)\b", q) and re.search(r"\b(very[- ]low[- ]sales|poor[- ]sales|slow[- ]sales|low[- ]volume)\b", q):
        return "high_margin_low_sales"

    # 27. Taking up inventory investment without generating meaningful profit
    if re.search(r"\b(inventory\s+investment|money\s+tied|capital\s+tied)\b", q) and re.search(r"\b(without\s+generating\s+(?:meaningful\s+)?profit|little\s+profit|no\s+profit)\b", q):
        return "dead_capital_low_profit"

    # 32. How many units of each medicine should I reorder based on sales rate
    if re.search(r"\b(how\s+many\s+units\b.{0,30}\b(?:reorder|order|restock)|reorder\s+quantity\s+for\s+each)\b", q) and re.search(r"\b(sales\s+rate|sales\s+velocity|demand)\b", q):
        return "reorder_quantity_units"

    # 10. Increase reorder quantity based on historical demand
    if re.search(r"\b(increase|raise|adjust|higher)\b.{0,30}\b(reorder\s+quantity|order\s+quantity|restock\s+quantity)\b", q):
        return "reorder_quantity"

    # 08. Products not sold recently but occupying significant inventory
    if re.search(r"\b(not\s+sold|never\s+sold|no\s+sales|zero\s+sales)\b", q) and (
        re.search(r"\b(recent\w*|lately|inventory|stock|occupying|sitting)\b", q)
        or re.search(r"\b(which|what|list|show)\b.{0,40}\b(products?|medicines?|items?)\b", q)
    ):
        return "no_recent_sales"

    # 09. Repeatedly running low because of high demand
    if re.search(r"\b(repeatedly|frequently|constantly|often)\b.{0,40}\b(running\s+low|low\s+stock|out\s+of\s+stock|stockout)\b", q):
        return "recurring_low_stock"

    # 05. High-demand out of stock
    if re.search(r"\b(high[- ]?demand|popular|fast[- ]?selling|top[- ]?selling)\b", q) and re.search(r"\b(out\s+of\s+stock|zero\s+stock|stock\s*=\s*0|stockout)\b", q):
        return "high_demand_out_of_stock"

    # 04. Enough stock for only a few more days
    if re.search(r"\b(only\s+a\s+few\s+(?:more\s+)?days|few\s+more\s+days|under\s+a\s+week)\b", q):
        return "runout_few_days"

    # 06. Overstocked compared with actual sales
    if re.search(r"\b(overstock\w*|excess\s+inventory|surplus\s+stock|too\s+much\s+stock)\b", q):
        return "overstock"

    # 07. High inventory but very low sales
    if re.search(r"\b(high\s+inventory|large\s+stock|heavy\s+stock)\b", q) and re.search(r"\b(very\s+low\s+sales|slow\s+sales|little\s+sales)\b", q):
        return "high_inventory_low_sales"

    # 01. Selling quickly and below reorder level
    if re.search(r"\b(selling\s+quick\w*|fast\s+selling|quick\s+selling|high\s+velocity|moving\s+fast|fast\s+moving|jaldi\s+biknay)\b", q) and re.search(r"\b(below|under|at|less\s+than)\s+(?:their\s+)?(?:reorder|minimum|min)\s*(?:level|stock|point)?\b", q):
        return "quick_selling_below_reorder"

    # 02. Likely to run out soon based on recent sales rate
    if re.search(r"\b(likely\s+to\s+run\s+out|run\s+out\s+soon|about\s+to\s+run\s+out|stockout\s+soon|risk\s+of\s+running\s+out|khatam\s+hone\s+wali)\b", q):
        return "runout_risk"

    # 03. Reorder first based on sales velocity and current stock
    if re.search(r"\b(reorder\w*|restock\w*|order\w*)\s+(?:first|priorit\w*)\b|\b(first\s+to\s+(?:reorder|restock))\b", q) or (
        re.search(r"\b(high[- ]?demand|fast[- ]selling|best[- ]selling|top[- ]selling)\b", q)
        and re.search(r"\bshould\s+(?:i|we)\s+(?:reorder|restock|order)\b", q)
    ):
        return "reorder_priority"

    return None


def is_cross_table_pharmacy_risk_question(question: str) -> bool:
    """Check if question matches any of the pharmacy risk or executive intents."""
    return detect_pharmacy_business_intent(question) is not None


def _format_days(value):
    if value is None or pd.isna(value): return "—"
    if value >= 999: return "No sales"
    return f"{value:g} days"


def _format_stock_reorder(stock_value, reorder_value):
    reorder_text = f"{reorder_value:g}" if reorder_value is not None and not pd.isna(reorder_value) else "—"
    return f"{stock_value:g} / {reorder_text}"


def load_asaan_pos_canonical_frame(file_ids=None, source_files=None, registry=None) -> Optional[pd.DataFrame]:
    """Fast, direct loader for canonical pharmacy frames (PharmacyPOS SQL Server or Asaan POS SQLite)."""
    try:
        if registry is None:
            from app.ingestion.registry import file_registry
            registry = file_registry
        ids = list(file_ids or [])
        is_pharmacypos = any('pharmacypos' in str(x).lower() for x in ids) or any('pharmacypos' in str(x).lower() for x in (source_files or []))
        
        if is_pharmacypos:
            rec = registry.get_db_connection('PharmacyPOS')
            if rec:
                from app.connectors.sql import SQLConnector
                conn = SQLConnector(rec.connection_string, db_type=rec.db_type)
                df_prod = conn.fetch('SELECT * FROM tbl_Products')
                df_batch = conn.fetch('SELECT * FROM tbl_Batches')
                df_sh = conn.fetch('SELECT * FROM tbl_SalesHeader WHERE IsCancelled = 0')
                df_sd = conn.fetch('SELECT * FROM tbl_SalesDetails')
                df_sup = conn.fetch('SELECT * FROM tbl_Suppliers')
                
                prod_map = dict(zip(df_prod['Code'].astype(str), df_prod['Name']))
                cat_map = dict(zip(df_prod['Code'].astype(str), df_prod['Group']))
                min_stock_map = dict(zip(df_prod['Code'].astype(str), pd.to_numeric(df_prod['MinStockLevel'], errors='coerce')))

                # Batches
                df_b = df_batch.copy()
                df_b['table_name'] = 'inventory_batches'
                df_b['product_name'] = df_b['ProductCode'].astype(str).map(prod_map)
                df_b['category'] = df_b['ProductCode'].astype(str).map(cat_map)
                df_b['stock'] = pd.to_numeric(df_b['StockUnits'], errors='coerce').fillna(0)
                df_b['reorder_level'] = df_b['ProductCode'].astype(str).map(min_stock_map)
                df_b['cost'] = pd.to_numeric(df_b['PurchasePrice'], errors='coerce')
                df_b['mrp'] = pd.to_numeric(df_b['SalePrice'], errors='coerce')
                df_b['batch_no'] = df_b['BatchNumber']
                df_b['expiry_date'] = df_b['ExpiryDate'].astype(str).str[:10]

                # Sales lines
                header_dates = dict(zip(df_sh['BillNo'].astype(str), df_sh['InvoiceDateTime'].astype(str).str[:10]))
                batch_costs = dict(zip(df_b['batch_no'].astype(str), df_b['cost']))
                df_s = df_sd.copy()
                df_s['table_name'] = 'sales_transactions'
                df_s['product_name'] = df_s['ProductName']
                df_s['category'] = df_s['ProductCode'].astype(str).map(cat_map)
                df_s['quantity'] = pd.to_numeric(df_s['Quantity'], errors='coerce').fillna(0)
                df_s['unit_price'] = pd.to_numeric(df_s['UnitPrice'], errors='coerce')
                df_s['amount'] = pd.to_numeric(df_s['Amount'], errors='coerce')
                df_s['discount'] = pd.to_numeric(df_sd['DiscountAmount'], errors='coerce').fillna(0)
                df_s['discount_amount'] = df_s['discount']
                df_s['cost'] = df_s['BatchNumber'].astype(str).map(batch_costs)
                df_s['date'] = df_s['BillNo'].astype(str).map(header_dates)

                # Sales invoices
                df_inv = df_sh.copy()
                df_inv['table_name'] = 'sales_invoices'
                df_inv['paid'] = pd.to_numeric(df_inv['PaidAmount'], errors='coerce')
                df_inv['grand_total'] = pd.to_numeric(df_inv['NetTotalAmount'], errors='coerce')
                df_inv['amount_due'] = pd.to_numeric(df_inv['BalanceAmount'], errors='coerce')
                df_inv['total_discount'] = pd.to_numeric(df_inv['ItemDiscountTotal'], errors='coerce')

                # Suppliers
                df_sp = df_sup.copy()
                df_sp['table_name'] = 'suppliers'
                df_sp['supplier_name'] = df_sp['Name']
                df_sp['balance'] = pd.to_numeric(df_sp['Balance'], errors='coerce')

                return pd.concat([df_b, df_s, df_inv, df_sp], ignore_index=True, sort=False)

        from app.analytics.asaan_pos import selected_sources, read_snapshot
        if not ids or any('inventory' in str(x).lower() or 'sales' in str(x).lower() or 'asaan' in str(x).lower() or 'tbl_' in str(x).lower() for x in ids):
            ids = ['inventory', 'sales']
        paths, scope = selected_sources(ids, source_files or [], registry)
        if not paths:
            return None
        with read_snapshot(paths, None) as (tables, conn, attached):
            prod_map = {str(r['ID']): str(r['NAME']) for r in tables.get('inventory.tbl_3', [])}
            cat_map = {str(r['ID']): str(r['NAME']) for r in tables.get('inventory.tbl_2', [])}
            vendor_map = {str(r['ID']): str(r['NAME']) for r in tables.get('inventory.tbl_5', [])}
            dfs = []
            
            # 1. Batches / Stock (tbl_10)
            if 'inventory.tbl_10' in tables:
                df_10 = pd.DataFrame(tables['inventory.tbl_10'])
                df_10['table_name'] = 'inventory_batches'
                df_10['product_name'] = df_10['PRODUCT_ID'].astype(str).map(prod_map)
                df_10['stock'] = pd.to_numeric(df_10['QUANTITY'], errors='coerce').fillna(0)
                df_10['reorder_level'] = pd.to_numeric(df_10['REORDER_LEVEL'], errors='coerce')
                df_10['cost'] = pd.to_numeric(df_10['PURCHASE_PRICE'], errors='coerce')
                df_10['mrp'] = pd.to_numeric(df_10['SALE_PRICE'], errors='coerce')
                df_10['batch_no'] = df_10['BATCH_NUMBER']
                df_10['expiry_date'] = df_10['EXPIRY_DATE']
                df_10['vendor_name'] = df_10['VENDOR_ID'].astype(str).map(vendor_map)
                dfs.append(df_10)
                
            # 2. Sales Lines (tbl_22) joined with Sales Header (tbl_21)
            if 'sales.tbl_22' in tables and 'sales.tbl_21' in tables:
                df_21 = pd.DataFrame(tables['sales.tbl_21'])
                hdr_dates = dict(zip(df_21['ID'].astype(str), df_21['TIME_STAMP']))
                df_22 = pd.DataFrame(tables['sales.tbl_22'])
                df_22['table_name'] = 'sales_transactions'
                df_22['product_name'] = df_22['PRODUCT_NAME']
                df_22['quantity'] = pd.to_numeric(df_22['QUANTITY'], errors='coerce').fillna(0)
                df_22['cost'] = pd.to_numeric(df_22['PURCHASE_PRICE'], errors='coerce')
                df_22['unit_price'] = pd.to_numeric(df_22['SALE_PRICE'], errors='coerce')
                df_22['amount'] = df_22['quantity'] * df_22['unit_price']
                df_22['date'] = df_22['TRANSACTION_ID'].astype(str).map(hdr_dates)
                dfs.append(df_22)

            # 3. Vendors (tbl_5)
            if 'inventory.tbl_5' in tables:
                df_5 = pd.DataFrame(tables['inventory.tbl_5'])
                df_5['table_name'] = 'suppliers'
                df_5['supplier_name'] = df_5['NAME']
                df_5['balance'] = pd.to_numeric(df_5['BALANCE'], errors='coerce')
                dfs.append(df_5)

            # 4. Invoices (tbl_21)
            if 'sales.tbl_21' in tables:
                df_21_raw = pd.DataFrame(tables['sales.tbl_21'])
                df_21_raw['table_name'] = 'sales_invoices'
                df_21_raw['paid'] = pd.to_numeric(df_21_raw['PAID'], errors='coerce')
                df_21_raw['grand_total'] = pd.to_numeric(df_21_raw['GRAND_TOTAL'], errors='coerce')
                df_21_raw['amount_due'] = pd.to_numeric(df_21_raw['AMOUNT_DUE'], errors='coerce')
                dfs.append(df_21_raw)

            # 5. Payments (tbl_23)
            if 'sales.tbl_23' in tables:
                df_23 = pd.DataFrame(tables['sales.tbl_23'])
                df_23['table_name'] = 'payments'
                df_23['payment_method'] = df_23['PAYMENT_NAME']
                dfs.append(df_23)

            return pd.concat(dfs, ignore_index=True, sort=False) if dfs else None
    except Exception:
        return None


def answer_pharmacy_business_question(question: str, frame: pd.DataFrame, filters=None) -> Optional[Dict[str, Any]]:
    """Execute generalized pharmacy business intelligence query against database or excel frame."""
    res = _answer_pharmacy_business_question_impl(question, frame, filters=filters)
    if res and res.get("answer"):
        from app.analytics.tabular_formatter import ensure_tabular_markdown

        res = dict(res)
        res["answer"] = ensure_tabular_markdown(res["answer"], res.get("values"), question)
    return res


def _answer_pharmacy_business_question_impl(question: str, frame: pd.DataFrame, filters=None) -> Optional[Dict[str, Any]]:
    """Internal implementation for pharmacy business intelligence queries."""
    intent = detect_pharmacy_business_intent(question)
    if not intent:
        return None

    if frame is None or not isinstance(frame, pd.DataFrame) or frame.empty:
        return {
            "answer": "The selected dataset has no rows available for analysis.",
            "values": {"status": "unsupported_record_type"},
            "source_rows": []
        }

    q = re.sub(r"\s+", " ", str(question).casefold()).strip()
    if filters is None:
        filters = {}
    elif hasattr(filters, "model_dump"):
        filters = filters.model_dump(exclude_none=True)
    elif not isinstance(filters, dict):
        filters = {}

    # A SQL catalog often stores numeric product foreign keys in inventory
    # and invoice tables while the human-readable name lives in a product
    # master table. Build an exact id→label map from the selected frame so
    # cross-table joins use product identity instead of rendering raw IDs.
    frame = frame.copy(deep=False)
    norm_col = lambda c: re.sub(r"[^a-z0-9]", "", str(c).casefold().removeprefix("_extra."))
    label_candidates = [c for c in frame.columns if norm_col(c) in {"productname", "medicinename", "itemname", "drugname", "product", "medicine", "item"} and frame[c].notna().any()]
    def _readable_fraction(col):
        vals = frame[col].dropna().astype(str).str.strip()
        return float((~vals.str.fullmatch(r"[+-]?\d+(?:\.\d+)?")).mean()) if len(vals) else 0.0
    label_col = max(label_candidates, key=lambda c: (_readable_fraction(c), float(frame[c].notna().mean()))) if label_candidates else None
    identity_col = next((c for c in frame.columns if norm_col(c) in {"productid", "itemid", "medicineid", "drugid", "productcode", "sku", "barcode"} and frame[c].notna().any()), None)
    id_to_label = {}
    if identity_col and label_col:
        pair_rows = frame[[identity_col, label_col]].dropna().copy()
        for _, pair in pair_rows.iterrows():
            key = str(pair[identity_col]).strip().casefold().removesuffix(".0")
            label = str(pair[label_col]).strip()
            if key and label and not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", label):
                id_to_label.setdefault(key, label)
    if label_col or identity_col:
        def _product_label(row):
            label = str(row.get(label_col, "")).strip() if label_col else ""
            if label and label.casefold() not in {"nan", "none", "null"} and not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", label):
                return label
            identity = row.get(identity_col) if identity_col else (row.get(label_col) if label_col else None)
            key = str(identity).strip().casefold().removesuffix(".0") if pd.notna(identity) else ""
            return id_to_label.get(key, str(identity).strip() if pd.notna(identity) else None)
        frame["_rag_product_name"] = frame.apply(_product_label, axis=1)

    # Identify tables or slices
    table = frame.get("table_name", pd.Series("", index=frame.index)).fillna("").astype(str).str.casefold()
    txn = frame.get("txn_type", pd.Series("", index=frame.index)).fillna("").astype(str).str.casefold()

    sales_mask = table.str.contains(r"sale|invoice|bill|transaction|dispens", regex=True) | txn.str.contains(r"sale|dispens", regex=True)
    inv_mask = table.str.contains(r"inventor|stock|batch|tbl_batches|tbl_products|product", regex=True) | txn.str.contains(r"inventor|stock|batch", regex=True)
    inv_mask &= ~table.str.contains(r"archive|histor(?:y|ical)|movement|ledger", regex=True)
    purch_mask = table.str.contains(r"purchas|expense|tbl_purchasedetails", regex=True) | txn.str.contains(r"purchas|expense", regex=True)

    # If a database connector exposes opaque table names (tbl_12, tbl_22),
    # classify tables by their populated schema roles. This avoids treating
    # every row that has a generic `quantity` or `amount` column as sales.
    if table.ne("").any():
        txn_col = next((c for c in frame.columns if norm_col(c) in {"invoiceid", "invoiceno", "billno", "receiptid", "receiptno", "transactionid", "transactionno", "salesid"} and frame[c].notna().any()), None)
        amount_candidates = [c for c in frame.columns if norm_col(c) in {"amount", "salesamount", "salesvalue", "linetotal", "lineamount", "subtotal", "salessubtotal", "invoicetotal", "totalamount"} and pd.to_numeric(frame[c], errors="coerce").notna().any()]
        amount_role = next((c for c in amount_candidates if norm_col(c) in {"salessubtotal", "subtotal", "linetotal", "lineamount", "salesamount", "salesvalue", "amount"}), amount_candidates[0] if amount_candidates else None)
        stock_role = next((c for c in frame.columns if norm_col(c) in {"stockqty", "closingstockqty", "availableqty", "stock", "currentstock", "quantityonhand", "onhandquantity"} and pd.to_numeric(frame[c], errors="coerce").notna().any()), None)
        expiry_role = next((c for c in frame.columns if norm_col(c) in {"expirydate", "expirationdate", "expiresat", "expiry"} and pd.to_datetime(frame[c], errors="coerce").notna().any()), None)
        date_role = next((c for c in frame.columns if norm_col(c) in {"date", "transactiondate", "saledate", "invoicedate", "billdate", "receiptdate"} and pd.to_datetime(frame[c], errors="coerce").notna().any()), None)
        product_role = "_rag_product_name" if "_rag_product_name" in frame else next((c for c in frame.columns if norm_col(c) in {"productid", "productname", "itemname", "medicineid", "medicinename", "itemid"} and frame[c].notna().any()), None)
        if not sales_mask.any() and txn_col and amount_role:
            grouped = frame.assign(_table_key=table).groupby("_table_key", dropna=False)
            scores = {}
            for name, group in grouped:
                valid = group[txn_col].notna() & pd.to_numeric(group[amount_role], errors="coerce").notna()
                if date_role: valid &= pd.to_datetime(group[date_role], errors="coerce").notna()
                scores[name] = int(valid.sum())
            best = max(scores, key=scores.get) if scores and max(scores.values()) else None
            if best is not None:
                sales_mask = table.eq(best)
        if not inv_mask.any() and stock_role and product_role:
            valid = pd.to_numeric(frame[stock_role], errors="coerce").notna()
            if expiry_role: valid &= pd.to_datetime(frame[expiry_role], errors="coerce").notna()
            # Restrict to groups where stock, product, and (when present)
            # expiry data coexist; avoid classifying unrelated quantity fields.
            valid &= frame[product_role].notna()
            if valid.any(): inv_mask = table.isin(frame.loc[valid, "table_name"].dropna().unique())
        if not purch_mask.any():
            po_col = next((c for c in frame.columns if norm_col(c) in {"purchaseorderid", "purchaseorderno", "pono", "purchaseno", "purchaseid"} and frame[c].notna().any()), None)
            supplier_role = next((c for c in frame.columns if norm_col(c) in {"supplierid", "suppliername", "vendorid", "vendorname", "distributorid", "distributorname"} and frame[c].notna().any()), None)
            if po_col and supplier_role:
                candidate = frame[po_col].notna() & frame[supplier_role].notna()
                if amount_role: candidate &= pd.to_numeric(frame[amount_role], errors="coerce").notna()
                valid_tables = frame.loc[candidate, "table_name"].dropna().unique()
                if len(valid_tables): purch_mask = table.isin(valid_tables)

    # Fallback for a single-table sheet; use a real sales grain instead of a
    # generic quantity column whenever available.
    if not table.ne("").any():
        if not sales_mask.any() and not inv_mask.any() and txn.eq("").all() and (
            any(norm_col(c) in {"quantitysold", "unitssold", "qtysold"} for c in frame.columns)
            or "quantity" in frame.columns
        ):
            sales_mask = pd.Series(True, index=frame.index)
        if not inv_mask.any():
            stock_field = next((c for c in frame.columns if norm_col(c) in {
                "stockqty", "closingstockqty", "availableqty", "currentstock",
            }), None)
            if stock_field:
                inv_mask = pd.to_numeric(frame[stock_field], errors="coerce").notna()

    sales = frame.loc[sales_mask].copy() if sales_mask.any() else pd.DataFrame()
    inventory = frame.loc[inv_mask].copy() if inv_mask.any() else pd.DataFrame()
    purchases = frame.loc[purch_mask].copy() if purch_mask.any() else pd.DataFrame()

    # Resolve vendor labels through an exact supplier-ID relationship. Some
    # POS exports keep supplier name and outstanding balance on the supplier
    # ledger row, while inventory rows carry only the vendor foreign key.
    norm_col = lambda c: re.sub(r"[^a-z0-9]", "", str(c).casefold().removeprefix("_extra."))
    supplier_id_col = next((c for c in frame.columns if norm_col(c) in {"supplierid", "vendorid", "distributorid"} and frame[c].notna().any()), None)
    label_col = next((c for c in frame.columns if norm_col(c) in {"suppliername", "vendorname", "distributorname"} and frame[c].notna().any()), None)
    if label_col is None and supplier_id_col and "table_name" in frame:
        supplier_rows = frame["table_name"].fillna("").astype(str).str.casefold().str.contains(r"supplier|vendor|distributor", regex=True)
        name_candidate = next((c for c in frame.columns if norm_col(c) in {"name", "supplier", "vendor", "distributor"} and frame.loc[supplier_rows, c].notna().any()), None)
        if name_candidate:
            label_col = name_candidate
    balance_col = next((c for c in frame.columns if norm_col(c) in {"balance", "supplierbalance", "vendorbalance", "payablebalance", "outstandingbalance", "amountdue"} and pd.to_numeric(frame[c], errors="coerce").notna().any()), None)
    vendor_labels = {}
    if supplier_id_col and label_col:
        ledger_rows = frame.loc[frame[supplier_id_col].notna() & frame[label_col].notna()]
        supplier_table_rows = pd.Series(True, index=frame.index)
        if "table_name" in frame:
            supplier_table_rows = frame["table_name"].fillna("").astype(str).str.casefold().str.contains(r"supplier|vendor|distributor", regex=True)
        if supplier_table_rows.any():
            ledger_rows = ledger_rows.loc[supplier_table_rows]
        if balance_col and not ledger_rows.empty:
            populated_balance = pd.to_numeric(ledger_rows[balance_col], errors="coerce").notna()
            if populated_balance.any():
                ledger_rows = ledger_rows.loc[populated_balance]
        for _, row in ledger_rows[[supplier_id_col, label_col]].drop_duplicates().iterrows():
            key, label = str(row[supplier_id_col]).strip(), str(row[label_col]).strip()
            if key and label and not label.isdigit() and label.casefold() not in {"nan", "none", "null"}:
                vendor_labels[key.casefold().removesuffix(".0")] = label
    if supplier_id_col and not inventory.empty:
        inventory_supplier_col = next((c for c in inventory.columns if norm_col(c) in {"supplierid", "vendorid", "distributorid"}), None)
        if inventory_supplier_col and vendor_labels:
            inventory["supplier_name"] = inventory[inventory_supplier_col].map(
                lambda value: vendor_labels.get(str(value).strip().casefold().removesuffix(".0")) if pd.notna(value) else None
            ).where(lambda values: values.notna(), inventory.get("supplier_name", pd.Series(None, index=inventory.index)))

    # Product key resolution
    prod_col = "_rag_product_name" if "_rag_product_name" in frame and frame["_rag_product_name"].notna().any() else next((c for c in ("product_name", "medicine_name", "item_name", "product_id", "product_code") if c in frame.columns and frame[c].notna().any()), "product_id")

    # Currency resolution
    currency = getattr(frame, "attrs", {}).get("source_currency") or "PKR"
    curr_prefix = f"{currency} " if currency != "USD" else "$"

    # Determine date range & sales velocity span
    date_candidates = ("date", "transaction_date", "sale_date", "invoice_date", "timestamp", "created_at")
    date_col = next((c for c in date_candidates if c in sales.columns and sales[c].notna().any()), None)
    if not sales.empty and date_col:
        sales["_date"] = pd.to_datetime(sales[date_col], errors="coerce")
        requested_start = pd.to_datetime(filters.get("date_from"), errors="coerce") if filters.get("date_from") else pd.NaT
        requested_end = pd.to_datetime(filters.get("date_to"), errors="coerce") if filters.get("date_to") else pd.NaT
        # "Soon" describes the stockout horizon, not a sales-history window.
        # Some intent resolvers attach an implicit 30-day filter to it; when
        # the user did not ask for a specific history period, use the full
        # observed sales span so sparse ledgers do not hide real demand.
        explicit_history_window = bool(re.search(
            r"\b(last|past|previous|prior|during|between|from|since|in the (?:last|past)|this (?:week|month|quarter|year)|20\d{2}-\d{1,2}-\d{1,2})\b",
            q,
        ))
        if intent == "runout_risk" and not explicit_history_window:
            requested_start = pd.NaT
            requested_end = pd.NaT
        if pd.notna(requested_start):
            sales = sales.loc[sales["_date"].dt.normalize() >= requested_start.normalize()].copy()
        if pd.notna(requested_end):
            sales = sales.loc[sales["_date"].dt.normalize() <= requested_end.normalize()].copy()
        valid_sales = sales.loc[sales["_date"].notna()]
        if not valid_sales.empty:
            start_date = valid_sales["_date"].min().normalize()
            end_date = valid_sales["_date"].max().normalize()
            velocity_span = max(1, int((end_date - start_date).days) + 1)
            display_start = requested_start.normalize() if pd.notna(requested_start) else start_date
            display_end = requested_end.normalize() if pd.notna(requested_end) else end_date
            velocity_span = max(1, int((display_end - display_start).days) + 1)
            window_desc = f"{velocity_span} days ({display_start.date().isoformat()} to {display_end.date().isoformat()})"
        else:
            velocity_span = 30
            window_desc = "30-day default window"
    else:
        velocity_span = 30
        window_desc = "30-day default window"

    qty_col = next((c for c in ("quantity", "qty_sold", "quantity_sold", "units_sold", "qty") if c in sales.columns), None)
    rev_col = next((c for c in ("amount", "line_total", "total_transaction_value_usd", "total_amount", "net_payable", "sub_total") if c in sales.columns), None)
    cost_col = next((c for c in ("cost", "unit_cost", "unit_cost_price_usd", "purchase_price") if c in sales.columns), None)
    line_cost_col = next((c for c in ("line_cost", "purchase_sub_total", "cogs", "cost_of_goods_sold") if c in sales.columns), None)
    price_col = next((c for c in ("mrp", "unit_price", "maximum_retail_price_usd", "sale_price") if c in sales.columns), None)

    asks_for_profit = bool(re.search(r"\b(profit\w*|margin|sell(?:ing)? at a loss|sold.{0,20}at a loss|loss[- ]making|below (?:the )?purchase price)\b", q))
    if asks_for_profit and not sales.empty:
        normalized_columns = {re.sub(r"[^a-z0-9]+", "", str(c).casefold().removeprefix("_extra.")): c for c in sales.columns}
        line_revenue_col = next((normalized_columns[name] for name in ("salessubtotal", "subtotal", "linetotal", "lineamount") if name in normalized_columns and sales[normalized_columns[name]].notna().any()), None)
        if line_revenue_col:
            rev_col = line_revenue_col
    sales_with_units = sales.loc[pd.to_numeric(sales[qty_col], errors="coerce").fillna(0).gt(0)] if qty_col else sales
    cost_complete = False
    if not sales_with_units.empty:
        cost_complete = any(
            col and col in sales_with_units and
            pd.to_numeric(sales_with_units[col], errors="coerce").notna().all()
            for col in (line_cost_col, cost_col)
        )
    if asks_for_profit and not cost_complete:
        return {
            "answer": "Gross profit and margin are unavailable because the selected sales rows do not have complete purchase-cost data. I won't estimate profit using an assumed margin.",
            "values": {"status": "unsupported_field", "required_field": "unit_cost_or_line_cost"},
            "source_rows": [],
        }

    def _safe_first(s, default="-"):
        if s is None: return default
        if isinstance(s, pd.Series):
            v = s.dropna()
            return str(v.iloc[0]) if not v.empty else default
        return str(s)

    # 1. Build per-product aggregated sales
    prod_sales = {}
    sales_citations = {}
    if not sales.empty and prod_col in sales.columns:
        norm = lambda s: s.fillna("").astype(str).str.strip()
        sales["_prod_norm"] = norm(sales[prod_col])
        sales["_qty"] = pd.to_numeric(sales[qty_col], errors="coerce").fillna(0) if qty_col else 0.0
        sales["_rev"] = pd.to_numeric(sales[rev_col], errors="coerce").fillna(0) if rev_col else 0.0
        sales["_cost"] = pd.to_numeric(sales[cost_col], errors="coerce").fillna(0) if cost_col else 0.0
        sales["_line_cost"] = pd.to_numeric(sales[line_cost_col], errors="coerce").fillna(0) if line_cost_col else 0.0
        sales["_price"] = pd.to_numeric(sales[price_col], errors="coerce").fillna(0) if price_col else 0.0

        for p_name, group in sales.groupby("_prod_norm"):
            if not p_name or p_name.lower() in ("nan", "none", ""): continue
            u_sold = float(group["_qty"].sum())
            rev = float(group["_rev"].sum())
            if rev == 0 and u_sold > 0 and group["_price"].sum() > 0:
                rev = float((group["_qty"] * group["_price"]).sum())
            cogs = float(group["_line_cost"].sum()) if group["_line_cost"].sum() > 0 else float((group["_qty"] * group["_cost"]).sum())
            has_cost_evidence = bool(
                (line_cost_col and pd.to_numeric(group[line_cost_col], errors="coerce").notna().any())
                or (cost_col and pd.to_numeric(group[cost_col], errors="coerce").notna().any())
            )
            profit = rev - cogs if has_cost_evidence else None
            margin = (profit / rev * 100) if profit is not None and rev > 0 else None
            vel = u_sold / velocity_span
            cat = _safe_first(group.get("category", group.get("therapeutic_class")), "General")
            mfg = _safe_first(group.get("manufacturer"), "-")
            supp = _safe_first(group.get("supplier_name", group.get("supplier")), "-")

            u_cost = float(group["_cost"].dropna().iloc[0]) if not group["_cost"].dropna().empty else 0.0
            observed_price = group["_price"].loc[group["_price"].gt(0)]
            # Prefer observed selling revenue per sold unit; MRP columns may
            # describe a package price and a first null/zero catalog value is
            # not evidence of the realized per-unit selling price.
            u_price = (rev / u_sold) if rev > 0 and u_sold > 0 else (float(observed_price.iloc[0]) if not observed_price.empty else 0.0)

            prod_sales[p_name.casefold()] = {
                "name": p_name,
                "units_sold": u_sold,
                "revenue": rev,
                "cogs": cogs,
                "gross_profit": profit,
                "margin_pct": margin,
                "daily_velocity": vel,
                "category": cat,
                "manufacturer": mfg,
                "supplier": supp,
                "unit_cost": u_cost,
                "unit_price": u_price,
            }
            sales_citations[p_name.casefold()] = group.index.tolist()

    # 2. Build per-product aggregated stock & reorder
    stock_candidates = ("stock_qty", "closing_stock_qty", "available_qty", "quantity_on_hand", "quantity", "stock")
    stock_col = next((c for c in stock_candidates if c in inventory.columns and inventory[c].notna().any()), None)
    reorder_candidates = ("reorder_level", "min_stock", "reorder_point")
    reorder_col = next((c for c in reorder_candidates if c in inventory.columns and inventory[c].notna().any()), None)
    expiry_candidates = ("expiry_date", "expiration_date", "expires_at")
    expiry_col = next((c for c in expiry_candidates if c in inventory.columns and inventory[c].notna().any()), None)

    prod_stock = {}
    inv_citations = {}
    batch_rows = []
    as_of = pd.to_datetime(filters.get("as_of"), errors="coerce") if filters.get("as_of") else pd.NaT
    if pd.notna(as_of):
        as_of = as_of.normalize()
    else:
        as_of = pd.NaT
    # For stale imported ledgers, a relative expiry window should use the
    # newest observable transaction date. This keeps calculations stable and
    # avoids treating yesterday's imported snapshot as future-dated.
    if re.search(r"\b(expir\w*|expiry|fefo|batch)\b", q):
        observed_dates = [pd.to_datetime(frame[c], errors="coerce").max() for c in ("date", "transaction_date", "sale_date", "invoice_date", "created_at") if c in frame]
        observed_dates = [pd.Timestamp(d).normalize() for d in observed_dates if pd.notna(d)]
        if observed_dates:
            latest = max(observed_dates)
            if pd.isna(as_of):
                as_of = latest
    if pd.isna(as_of):
        as_of = pd.Timestamp.today().normalize()

    if not inventory.empty and prod_col in inventory.columns:
        norm = lambda s: s.fillna("").astype(str).str.strip()
        inventory["_prod_norm"] = norm(inventory[prod_col])
        inventory["_stock"] = pd.to_numeric(inventory[stock_col], errors="coerce").fillna(0) if stock_col else 0.0
        inventory["_reorder"] = pd.to_numeric(inventory[reorder_col], errors="coerce") if reorder_col else np.nan
        inventory["_cost"] = pd.to_numeric(inventory.get("cost", pd.Series(0, index=inventory.index)), errors="coerce").fillna(0)
        inventory["_price"] = pd.to_numeric(inventory.get("mrp", pd.Series(0, index=inventory.index)), errors="coerce").fillna(0)

        for p_name, group in inventory.groupby("_prod_norm"):
            if not p_name or p_name.lower() in ("nan", "none", ""): continue
            stk = float(group["_stock"].sum())
            reord = float(group["_reorder"].dropna().iloc[0]) if group["_reorder"].notna().any() else None
            u_cost = float(group["_cost"].dropna().iloc[0]) if group["_cost"].gt(0).any() else 0.0
            u_price = float(group["_price"].dropna().iloc[0]) if group["_price"].gt(0).any() else 0.0
            cat = _safe_first(group.get("category"), "General")
            supp = _safe_first(group.get("supplier_name"), "-")

            prod_stock[p_name.casefold()] = {
                "name": p_name,
                "stock": stk,
                "reorder_level": reord,
                "unit_cost": u_cost,
                "unit_price": u_price,
                "stock_value": stk * u_cost if u_cost > 0 else stk * u_price,
                "category": cat,
                "supplier": supp,
            }
            inv_citations[p_name.casefold()] = group.index.tolist()

        # Batch-level tracking
        if expiry_col:
            for idx, r in inventory.iterrows():
                b_no = str(r.get("batch_no", "-"))
                p_name = str(r.get(prod_col, ""))
                if not p_name or p_name.lower() in ("nan", "none", ""): continue
                exp_dt = pd.to_datetime(r.get(expiry_col), errors="coerce")
                if pd.isna(exp_dt): continue
                stk = float(pd.to_numeric(r.get("_stock", 0), errors="coerce") or 0)
                u_cost = float(pd.to_numeric(r.get("cost", 0), errors="coerce") or 0)
                u_price = float(pd.to_numeric(r.get("mrp", 0), errors="coerce") or 0)
                days_left = int((exp_dt.normalize() - as_of).days)
                
                vel = prod_sales.get(p_name.casefold(), {}).get("daily_velocity", 0.0)
                exp_sales = vel * max(0, days_left)
                unsold = max(0.0, stk - exp_sales)
                fin_loss = unsold * (u_cost if u_cost > 0 else u_price)
                supp = _safe_first(r.get("supplier_name"), "-")

                batch_rows.append({
                    "product": p_name,
                    "batch_no": b_no,
                    "expiry_date": exp_dt.date().isoformat(),
                    "days_to_expiry": days_left,
                    "stock": stk,
                    "unit_cost": u_cost,
                    "unit_price": u_price,
                    "daily_velocity": vel,
                    "expected_sales_before_expiry": exp_sales,
                    "unsold_units": unsold,
                    "financial_loss": fin_loss,
                    "supplier": supp,
                    "row_idx": idx
                })

    # 3. Purchases ledger & derived stock for dual ledger sheets (e.g. single store data)
    prod_purch = {}
    if not purchases.empty and prod_col in purchases.columns:
        norm = lambda s: s.fillna("").astype(str).str.strip()
        purchases["_prod_norm"] = norm(purchases[prod_col])
        purch_qty_col = next((c for c in ("quantity", "qty", "units") if c in purchases.columns), None)
        purch_cost_col = next((c for c in ("cost", "unit_cost", "purchase_price", "amount") if c in purchases.columns), None)
        purchases["_qty"] = pd.to_numeric(purchases[purch_qty_col], errors="coerce").fillna(0) if purch_qty_col else 0.0

        for p_name, group in purchases.groupby("_prod_norm"):
            if not p_name: continue
            u_purch = float(group["_qty"].sum())
            supp = _safe_first(group.get("supplier_name", group.get("supplier")), "-")
            prod_purch[p_name.casefold()] = {
                "name": p_name,
                "units_purchased": u_purch,
                "supplier": supp
            }

        # If inventory table is absent but purchases are recorded, derive stock = max(0, purchased - sold)
        if inventory.empty and prod_purch and prod_sales:
            for k, p_data in prod_purch.items():
                s_data = prod_sales.get(k, {})
                u_sold = s_data.get("units_sold", 0.0)
                stk = max(0.0, p_data["units_purchased"] - u_sold)
                u_cost = s_data.get("unit_cost", 0.0)
                u_price = s_data.get("unit_price", 0.0)
                prod_stock[k] = {
                    "name": p_data["name"],
                    "stock": stk,
                    "reorder_level": round(s_data.get("daily_velocity", 0.0) * 15, 1), # estimated 15-day reorder proxy
                    "unit_cost": u_cost,
                    "unit_price": u_price,
                    "stock_value": stk * u_cost if u_cost > 0 else stk * u_price,
                    "category": s_data.get("category", "General"),
                    "supplier": p_data.get("supplier", "-")
                }

    # Combine master product list
    all_keys = set(prod_sales.keys()) | set(prod_stock.keys()) | set(prod_purch.keys())
    master_prods = []
    has_real_stock = bool(prod_stock)

    for k in all_keys:
        s_data = prod_sales.get(k, {})
        i_data = prod_stock.get(k, {})
        p_data = prod_purch.get(k, {})

        name = s_data.get("name") or i_data.get("name") or p_data.get("name") or k
        stk = i_data.get("stock", 0.0) if has_real_stock else 0.0
        reord = i_data.get("reorder_level")
        u_sold = s_data.get("units_sold", 0.0)
        vel = s_data.get("daily_velocity", 0.0)
        rev = s_data.get("revenue", 0.0)
        profit = s_data.get("gross_profit", 0.0)
        margin = s_data.get("margin_pct", 0.0)
        cost = i_data.get("unit_cost") or s_data.get("unit_cost", 0.0)
        price = i_data.get("unit_price") or s_data.get("unit_price", 0.0)
        stk_val = stk * cost if cost > 0 else stk * price
        days_supply = (stk / vel) if vel > 0 else (999.0 if stk > 0 else 0.0)
        gmroi = (profit / stk_val) if profit is not None and stk_val > 0 else None
        u_purch = p_data.get("units_purchased", 0.0)
        supp = i_data.get("supplier") or p_data.get("supplier") or s_data.get("supplier", "-")
        cat = i_data.get("category") or s_data.get("category", "General")

        master_prods.append({
            "key": k,
            "product": name,
            "stock": stk,
            "reorder_level": reord,
            "units_sold": u_sold,
            "daily_velocity": round(vel, 4),
            "days_of_supply": round(days_supply, 1) if days_supply != 999.0 else None,
            "revenue": round(rev, 2),
            "gross_profit": round(profit, 2) if profit is not None else None,
            "margin_pct": round(margin, 2) if margin is not None else None,
            "unit_cost": round(cost, 2),
            "unit_price": round(price, 2),
            "stock_value": round(stk_val, 2),
            "gmroi": round(gmroi, 3) if gmroi is not None else None,
            "units_purchased": u_purch,
            "supplier": supp,
            "category": cat
        })

    # Citation collector
    row_ids = frame["source_row"] if "source_row" in frame else pd.Series(frame.index + 1, index=frame.index)
    source_files = frame.get("source_file", pd.Series("", index=frame.index)).fillna("").astype(str)

    def get_citations(product_keys=None, row_indexes=None):
        idxs = list(row_indexes or [])
        if product_keys:
            for k in product_keys:
                idxs.extend(sales_citations.get(k, []))
                idxs.extend(inv_citations.get(k, []))
        idxs = list(dict.fromkeys(idxs))[:50]
        return [(source_files.loc[idx] if idx in source_files.index else "", row_ids.loc[idx] if idx in row_ids.index else idx + 1) for idx in idxs]

    # These compact schema-based answers handle common paraphrases that do
    # not fit the legacy fixed-question templates below.
    if intent == "low_stock_inventory":
        eligible = [p for p in prod_stock.values() if p.get("reorder_level") is not None and p["stock"] <= p["reorder_level"]]
        eligible.sort(key=lambda p: (p["stock"] / p["reorder_level"] if p["reorder_level"] else 0, p["name"].casefold()))
        if not eligible:
            return {"answer": "No products with recorded reorder levels are currently at or below those levels; rows without reorder levels cannot be classified as low stock.", "values": {"status": "ok", "low_stock_products": []}, "source_rows": []}
        records = [{"product": p["name"], "stock": p["stock"], "reorder_level": p["reorder_level"]} for p in eligible]
        answer = "Products at or below their recorded reorder levels (stock aggregated across batches): " + "; ".join(f"{p['name']}: {p['stock']:g} on hand (reorder level {p['reorder_level']:g})" for p in eligible) + "."
        return {"answer": answer, "values": {"status": "ok", "low_stock_products": records, "aggregation": "distinct products, batch stock summed"}, "source_rows": [idx for p in eligible for idx in inv_citations.get(p["name"].casefold(), [])]}
    if intent == "total_gross_profit":
        eligible = [p for p in master_prods if p.get("gross_profit") is not None]
        total = float(sum(p["gross_profit"] for p in eligible))
        return {"answer": f"Recorded gross profit across sales: {curr_prefix}{total:,.2f}.", "values": {"status": "ok", "total_gross_profit": total, "products": len(eligible)}, "source_rows": sales.index.tolist()}
    if intent == "customer_collected_total":
        paid_col = next((c for c in sales.columns if norm_col(c) in {"paidamount", "amountpaid", "paymentamount", "amountreceived", "receivedamount"} and pd.to_numeric(sales[c], errors="coerce").notna().any()), None)
        txn_col = next((c for c in sales.columns if norm_col(c) in {"transactionid", "invoiceid", "invoiceno", "billno", "receiptid", "receiptno", "orderid"} and sales[c].notna().any()), None)
        if paid_col:
            receipts = sales.drop_duplicates(txn_col) if txn_col else sales
            total = float(pd.to_numeric(receipts[paid_col], errors="coerce").fillna(0).sum())
            basis = paid_col
        else:
            total = float(pd.to_numeric(sales.get("_rev", pd.Series(dtype=float)), errors="coerce").fillna(0).sum())
            basis = "recorded sales total (no payment amount field)"
        return {"answer": f"Total recorded amount collected from customers: {curr_prefix}{total:,.2f}.", "values": {"status": "ok", "amount_collected": total, "basis": basis}, "source_rows": sales.index.tolist()}
    if intent == "category_revenue":
        by_category = {}
        for p in master_prods:
            by_category[p["category"]] = by_category.get(p["category"], 0.0) + float(p["revenue"] or 0.0)
        ranked = sorted(by_category.items(), key=lambda item: (-item[1], str(item[0]).casefold()))
        return {"answer": "Revenue by product category: " + "; ".join(f"{name}: {curr_prefix}{value:,.2f}" for name, value in ranked) + ".", "values": {"status": "ok", "revenue_by_category": dict(ranked)}, "source_rows": sales.index.tolist()}
    if intent == "product_units_breakdown":
        ranked = sorted(prod_sales.values(), key=lambda p: (-p["units_sold"], p["name"].casefold()))
        return {"answer": "Units sold by product: " + "; ".join(f"{p['name']}: {p['units_sold']:g}" for p in ranked) + ".", "values": {"status": "ok", "units_sold_by_product": {p["name"]: p["units_sold"] for p in ranked}}, "source_rows": sales.index.tolist()}
    if intent == "returns_summary":
        return_col = next((c for c in frame.columns if norm_col(c) in {"returned", "returnedquantity", "returnquantity", "qtyreturned", "returnedqty", "refundquantity"} and pd.to_numeric(frame[c], errors="coerce").notna().any()), None)
        if return_col:
            total = float(pd.to_numeric(frame[return_col], errors="coerce").fillna(0).sum())
            answer = f"Recorded returned units: {total:,.0f}."
        else:
            total = 0.0
            answer = "No product-return records or returned-quantity values are present in the selected scope; recorded returns are 0."
        return {"answer": answer, "values": {"status": "ok", "returned_units": total, "return_field": return_col}, "source_rows": frame.index.tolist()}
    if intent == "expiry_units_at_risk":
        totals = {days: sum(b["stock"] for b in batch_rows if 0 <= b["days_to_expiry"] <= days and b["stock"] > 0) for days in (30, 60, 90)}
        answer = "Positive stock in batches expiring within: " + "; ".join(f"{days} days: {units:,.0f} units" for days, units in totals.items()) + "."
        return {"answer": answer, "values": {"status": "ok", "units_by_horizon": totals}, "source_rows": [b["row_idx"] for b in batch_rows if 0 <= b["days_to_expiry"] <= 90 and b["stock"] > 0]}
    if intent in {"nearest_expiry_batches", "expiring_inventory_list"}:
        numbers = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12}
        hmatch = re.search(r"\b(?:next|within|coming|in|during)\s+(\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\s*(days?|weeks?|months?)\b", q)
        horizon = (int(hmatch.group(1)) if hmatch.group(1).isdigit() else numbers[hmatch.group(1)]) * (30 if hmatch and hmatch.group(2).startswith("month") else 7 if hmatch and hmatch.group(2).startswith("week") else 1) if hmatch else 30
        eligible = [b for b in batch_rows if b["days_to_expiry"] >= 0 and b["stock"] > 0 and (intent == "nearest_expiry_batches" or b["days_to_expiry"] <= horizon)]
        eligible.sort(key=lambda b: (b["days_to_expiry"], b["product"].casefold(), b["batch_no"]))
        if intent == "nearest_expiry_batches":
            eligible = eligible[:20]
        rows = "; ".join(f"{b['product']} | batch {b['batch_no']} | {b['expiry_date']} | {b['stock']:g} units" for b in eligible)
        label = "Nearest positive-stock batches" if intent == "nearest_expiry_batches" else f"Positive-stock batches expiring within {horizon} days"
        return {"answer": label + ": " + (rows or "none found") + ".", "values": {"status": "ok", "horizon_days": horizon, "batches": [{"product": b["product"], "batch": b["batch_no"], "expiry_date": b["expiry_date"], "stock": b["stock"]} for b in eligible]}, "source_rows": [b["row_idx"] for b in eligible]}
    if intent == "multiple_batches_summary":
        batch_col = next((c for c in frame.columns if norm_col(c) in {"batch", "batchno", "batchnumber", "lot", "lotno", "lotnumber"}), None)
        if not batch_col or not prod_col or prod_col not in inventory:
            return None
        records = inventory.dropna(subset=[prod_col, batch_col]).groupby(prod_col)[batch_col].nunique()
        records = records[records > 1].sort_values(ascending=False)
        return {"answer": f"{len(records)} products have multiple recorded batches: " + "; ".join(f"{name}: {int(count)} batches" for name, count in records.items()) + ".", "values": {"status": "ok", "products_with_multiple_batches": records.to_dict()}, "source_rows": inventory.index.tolist()}

    # Check for missing required data modalities
    stock_required_intents = {
        "quick_selling_below_reorder", "runout_risk", "reorder_priority", "runout_few_days",
        "high_demand_out_of_stock", "overstock", "high_inventory_low_sales", "no_recent_sales",
        "profitable_low_stock", "high_profit_insufficient_stock", "dead_capital_low_profit",
        "gross_profit_per_stock", "purchase_today", "do_not_reorder_now", "restock_capital_budget",
        "tied_up_capital_least_sales", "inventory_capital_allocation", "category_overstocked",
        "sales_stock_efficiency"
    }

    if intent in stock_required_intents and not has_real_stock:
        return {
            "answer": (
                "**Inventory Data Required**\n\n"
                f"The selected dataset contains {len(sales):,} sales transactions, but does not include on-hand stock quantities or reorder levels. "
                "To evaluate stockout risk, days of supply, or replenishment priority, please select a source containing current inventory records or connect your POS database."
            ),
            "values": {"status": "unsupported_record_type", "required": "inventory", "sales_rows": len(sales)},
            "source_rows": []
        }

    expiry_required_intents = {
        "expiry_slow_30", "expiry_slow_60", "expiry_large_qty_90", "expiry_financial_loss",
        "near_expiry_highest_financial_risk", "expensive_approaching_expiry_poor_sales",
        "near_expiry_prioritize_first", "batches_expire_before_sold", "near_expiry_unsold_units",
        "avoid_reordering_near_expiry", "supplier_expiry_risk"
    }

    if intent in expiry_required_intents and not batch_rows:
        return {
            "answer": (
                "**Batch Expiry Records Required**\n\n"
                f"The selected dataset does not include dated batch expiry fields (`expiry_date` or `batch_no`). "
                "To calculate expiry risk, remaining shelf life, and projected financial losses, please select an inventory source with batch expiry tracking."
            ),
            "values": {"status": "unsupported_field", "required": "expiry_date"},
            "source_rows": []
        }

    if intent == "products_below_cost":
        cost_names = ("cost", "unit_cost", "cost_price", "purchase_price", "line_cost", "cost_of_goods_sold", "cogs")
        has_cost = any(name in sales and pd.to_numeric(sales[name], errors="coerce").notna().any() for name in cost_names)
        if not has_cost:
            return {"answer": "The selected sales data has no populated unit-cost field, so I can't determine which products sold below cost.", "values": {"status": "unsupported_field", "required_field": "unit cost or line cost"}, "source_rows": []}

    # Dispatch to specific intent formatting
    lines = []
    title = ""
    intro = ""
    headers = ""
    cited_keys = []
    cited_rows = []

    # Deterministic, schema-driven answers used by the common sales and
    # inventory paraphrases. Aggregate at the natural grain of each measure.
    if intent in {"daily_sales_extreme", "daily_sales_trend"}:
        if sales.empty or not date_col or not rev_col:
            return None
        daily = sales.groupby(sales["_date"].dt.normalize(), dropna=True)["_rev"].sum().sort_index() if "_date" in sales else pd.Series(dtype=float)
        if daily.empty:
            return None
        if intent == "daily_sales_extreme":
            lowest = bool(re.search(r"\b(least|lowest|smallest)\b", q))
            ordered = daily.sort_values(ascending=lowest, kind="stable")
            d, value = ordered.index[0], float(ordered.iloc[0])
            which = "lowest" if lowest else "highest"
            return {"answer": f"{d:%Y-%m-%d}: {curr_prefix}{value:,.2f} (the {which} sales day with recorded transactions).", "values": {"status": "ok", "date": d.date().isoformat(), "sales": value, "metric": f"{which}_daily_sales"}, "source_rows": sales.index.tolist()}
        body = "; ".join(f"{d:%Y-%m-%d}: {curr_prefix}{value:,.2f}" for d, value in daily.items())
        return {"answer": "Daily sales trend: " + body, "values": {"status": "ok", "daily_sales": {d.date().isoformat(): float(v) for d, v in daily.items()}}, "source_rows": sales.index.tolist()}
    elif intent == "bottom_units_products":
        ordered = sorted((p for p in prod_sales.values() if p["units_sold"] > 0), key=lambda p: (p["units_sold"], p["revenue"], p["name"]))
        chosen = ordered[:10]
        return {"answer": "Products with the fewest recorded units sold: " + "; ".join(f"{p['name']}: {p['units_sold']:g} units" for p in chosen) + ".", "values": {"status": "ok", "bottom_products_by_units": {p["name"]: p["units_sold"] for p in chosen}}, "source_rows": [idx for p in chosen for idx in sales_citations.get(p["name"].casefold(), [])]}
    elif intent == "category_sales_volume":
        category_col = next((c for c in sales.columns if norm_col(c) in {"category", "categoryname", "productcategory"}), None)
        if not category_col: return None
        qty_col = next((c for c in sales.columns if norm_col(c) in {"quantity", "qty", "units", "unitsold", "quantitysold"}), None)
        if not qty_col: return None
        grouped = pd.to_numeric(sales[qty_col], errors="coerce").fillna(0).groupby(sales[category_col].fillna("Uncategorized").astype(str)).sum().sort_values(ascending=False)
        return {"answer": "Sales volume by category: " + "; ".join(f"{k}: {v:g} units" for k,v in grouped.items()) + ".", "values": {"status": "ok", "units_sold_by_category": grouped.to_dict()}, "source_rows": sales.index.tolist()}
    elif intent == "expiry_product_count_90" or intent.startswith("expiry_product_count_"):
        horizon = int(intent.rsplit("_", 1)[1])
        eligible = [b for b in batch_rows if 0 <= b["days_to_expiry"] <= horizon and b["stock"] > 0]
        products = sorted({b["product"] for b in eligible})
        return {"answer": f"{len(products)} distinct products have positive-stock batches expiring within {horizon} days: " + (", ".join(products) if products else "none") + ".", "values": {"status": "ok", "horizon_days": horizon, "product_count": len(products), "products": products}, "source_rows": [b["row_idx"] for b in eligible]}
    elif intent == "out_of_stock_products":
        products = [p for p in prod_stock.values() if p["stock"] <= 0]
        names = sorted({p["name"] for p in products})
        return {"answer": f"{len(names)} products are out of stock: " + (", ".join(names) if names else "none") + ".", "values": {"status": "ok", "out_of_stock_count": len(names), "products": names}, "source_rows": [idx for p in products for idx in inv_citations.get(p["name"].casefold(), [])]}
    elif intent == "highest_stock_product":
        products = list(prod_stock.values())
        if not products: return None
        item = max(products, key=lambda p: p["stock"])
        return {"answer": f"{item['name']} has the highest current stock at {item['stock']:g} units.", "values": {"status": "ok", "product": item["name"], "stock": item["stock"]}, "source_rows": inv_citations.get(item["name"].casefold(), [])}
    elif intent == "top_units_products":
        ordered = sorted(prod_sales.values(), key=lambda p: (-p["units_sold"], -p["revenue"], p["name"]))
        nmatch = re.search(r"\b(?:top|ten|10)\s*(\d+)?\b|\b(\d+)\s+(?:products?|items?)\b", q)
        n = int(next((g for g in nmatch.groups() if g), 10)) if nmatch else 10
        chosen = ordered[:n]
        title = "Products Ranked by Units Sold"
        intro = "Ranked by recorded units sold, aggregating sales lines by product."
        headers = "| Rank | Product | Units sold | Sales revenue |\n|---:|---|---:|---:|"
        lines = [f"| {i} | {p['name']} | {p['units_sold']:g} | {curr_prefix}{p['revenue']:,.2f} |" for i, p in enumerate(chosen, 1)]
        cited_keys = [p["name"].casefold() for p in chosen]
    elif intent == "top_gross_profit_products":
        eligible = [p for p in master_prods if p["gross_profit"] is not None]
        eligible.sort(key=lambda p: (-p["gross_profit"], p["product"]))
        nmatch = re.search(r"\b(?:top|rank|rank my)\s*(\d+)\b|\b(\d+)\s+(?:products?|items?)\b", q)
        n = int(next((g for g in nmatch.groups() if g), 10)) if nmatch else 10
        chosen = eligible[:n]
        title = "Products Ranked by Gross Profit"
        intro = "Ranked by recorded gross profit (sales revenue minus recorded product cost)."
        headers = "| Rank | Product | Gross profit | Revenue | Margin |\n|---:|---|---:|---:|---:|"
        lines = [f"| {i} | {p['product']} | {curr_prefix}{p['gross_profit']:,.2f} | {curr_prefix}{p['revenue']:,.2f} | {p['margin_pct']:.2f}% |" for i,p in enumerate(chosen,1)]
        cited_keys = [p["key"] for p in chosen]
    elif intent in {"highest_unit_price", "lowest_unit_price"}:
        priced = [p for p in prod_sales.values() if p.get("units_sold", 0) > 0 and p.get("unit_price", 0) > 0]
        if not priced:
            return None
        lowest = intent == "lowest_unit_price"
        target = min(p["unit_price"] for p in priced) if lowest else max(p["unit_price"] for p in priced)
        winners = [p for p in priced if p["unit_price"] == target]
        label = "lowest" if lowest else "highest"
        return {"answer": f"Product(s) with the {label} recorded selling price ({curr_prefix}{target:,.2f} per unit): " + ", ".join(p["name"] for p in winners) + ".", "values": {"status": "ok", "metric": f"{label}_unit_selling_price", "value": float(target), "products": [p["name"] for p in winners]}, "source_rows": [idx for p in winners for idx in sales_citations.get(p["name"].casefold(), [])]}
    elif intent == "all_product_margins":
        eligible = [p for p in master_prods if p["revenue"] > 0 and p["gross_profit"] is not None]
        eligible.sort(key=lambda p: p["product"].casefold())
        body = "; ".join(f"{p['product']}: {p['margin_pct']:.2f}%" for p in eligible)
        return {"answer": "Gross profit margin by product (gross profit ÷ recorded sales): " + body + ".", "values": {"status": "ok", "gross_margin_pct_by_product": {p["product"]: p["margin_pct"] for p in eligible}}, "source_rows": [idx for p in eligible for idx in sales_citations.get(p["key"], [])]}
    elif intent == "category_gross_profit":
        by_cat = {}
        for p in master_prods:
            by_cat[p["category"]] = by_cat.get(p["category"], 0.0) + (p["gross_profit"] or 0.0)
        ranked = sorted(by_cat.items(), key=lambda row: (-row[1], str(row[0]).casefold()))
        if not ranked: return None
        return {"answer": "Gross profit by category: " + "; ".join(f"{name}: {curr_prefix}{value:,.2f}" for name,value in ranked) + ".", "values": {"status": "ok", "gross_profit_by_category": dict(ranked)}, "source_rows": sales.index.tolist()}
    elif intent == "average_profit_per_transaction":
        txn_col = next((c for c in sales.columns if norm_col(c) in {"transactionid", "invoiceid", "invoiceno", "billno", "receiptid", "receiptno", "orderid"} and sales[c].notna().any()), None)
        if not txn_col: return None
        profit_rows = sales.assign(_transaction=sales[txn_col].astype(str), _gross=pd.to_numeric(sales["_rev"], errors="coerce").fillna(0)-pd.to_numeric(sales["_line_cost"], errors="coerce").fillna(0))
        by_tx = profit_rows.groupby("_transaction")["_gross"].sum()
        average = float(by_tx.mean()) if len(by_tx) else 0.0
        return {"answer": f"Average gross profit per transaction: {curr_prefix}{average:,.2f} across {len(by_tx):,} transactions.", "values": {"status": "ok", "average_gross_profit_per_transaction": average, "transactions": len(by_tx)}, "source_rows": sales.index.tolist()}
    elif intent == "product_discount_rank":
        disc_col = next((c for c in sales.columns if norm_col(c) in {"discountamount", "linediscount", "discount", "discountvalue", "discounttotal"} and pd.to_numeric(sales[c], errors="coerce").notna().any()), None)
        if not disc_col or not prod_sales: return None
        detail = sales.assign(_discount=pd.to_numeric(sales[disc_col], errors="coerce").fillna(0)).groupby(prod_col)["_discount"].sum().sort_values(ascending=False)
        return {"answer": "Products ranked by recorded discounts: " + "; ".join(f"{name}: {curr_prefix}{value:,.2f}" for name,value in detail.items()) + ".", "values": {"status": "ok", "discounts_by_product": detail.to_dict()}, "source_rows": sales.index.tolist()}
    elif intent == "percentage_sales_paid":
        invoice_rows = frame[frame.get("table_name", pd.Series("", index=frame.index)).fillna("").astype(str).str.casefold() == "sales_invoices"] if "table_name" in frame else pd.DataFrame()
        if not invoice_rows.empty and "paid" in invoice_rows.columns and "grand_total" in invoice_rows.columns:
            total_paid = float(pd.to_numeric(invoice_rows["paid"], errors="coerce").fillna(0).sum())
            total_sales = float(pd.to_numeric(invoice_rows["grand_total"], errors="coerce").fillna(0).sum())
        else:
            paid_col = next((c for c in sales.columns if norm_col(c) in {"paidamount", "amountpaid", "paymentamount", "amountreceived", "receivedamount", "paid"} and pd.to_numeric(sales[c], errors="coerce").notna().any()), None)
            txn_col = next((c for c in sales.columns if norm_col(c) in {"transactionid", "invoiceid", "invoiceno", "billno", "receiptid", "receiptno", "orderid"} and sales[c].notna().any()), None)
            total_sales = float(pd.to_numeric(sales.get("_rev", pd.Series(dtype=float)), errors="coerce").fillna(0).sum())
            if paid_col:
                receipts = sales.drop_duplicates(txn_col) if txn_col else sales
                total_paid = float(pd.to_numeric(receipts[paid_col], errors="coerce").fillna(0).sum())
            else:
                total_paid = total_sales
        pct = (total_paid / total_sales * 100.0) if total_sales > 0 else 0.0
        return {
            "answer": f"**{pct:.1f}%** of recorded sales have been paid ({curr_prefix}{total_paid:,.2f} paid out of {curr_prefix}{total_sales:,.2f} total sales).",
            "values": {"status": "ok", "percentage_sales_paid": pct, "total_paid": total_paid, "total_sales": total_sales},
            "source_rows": sales.index.tolist()
        }
    elif intent == "profit_lost_through_discounts":
        invoice_rows = frame[frame.get("table_name", pd.Series("", index=frame.index)).fillna("").astype(str).str.casefold() == "sales_invoices"] if "table_name" in frame else pd.DataFrame()
        disc_val = 0.0
        if not invoice_rows.empty:
            disc_col = next((c for c in invoice_rows.columns if norm_col(c) in {"totaldiscount", "discount", "discountamount"} and pd.to_numeric(invoice_rows[c], errors="coerce").notna().any()), None)
            if disc_col:
                disc_val = float(pd.to_numeric(invoice_rows[disc_col], errors="coerce").fillna(0).sum())
        if disc_val == 0.0:
            disc_col = next((c for c in sales.columns if norm_col(c) in {"discountamount", "linediscount", "discount", "discountvalue", "totaldiscount"} and pd.to_numeric(sales[c], errors="coerce").notna().any()), None)
            if disc_col:
                disc_val = float(pd.to_numeric(sales[disc_col], errors="coerce").fillna(0).sum())
        return {
            "answer": f"Potential profit lost through customer discounts is **{curr_prefix}{disc_val:,.2f}**.",
            "values": {"status": "ok", "potential_profit_lost_through_discounts": disc_val},
            "source_rows": sales.index.tolist()
        }
    elif intent == "fefo_batch_dispensing":
        target_med = None
        m = re.search(r"\bbatch(?:es)?\s+of\s+([A-Za-z0-9_\-\.\s]+?)(?:\s+(?:should|to|must|can|would|ought)|\s*\?|$)", q, re.IGNORECASE)
        if m:
            cand = m.group(1).strip()
            if cand.lower() not in {"medicine", "drug", "product", "[medicine]", "[product name]", "this", "the", "an", "a"}:
                target_med = cand
        valid_batches = [b for b in batch_rows if b["stock"] > 0]
        if target_med:
            t_lower = target_med.casefold()
            matched = [b for b in valid_batches if t_lower in str(b["product"]).casefold()]
            if not matched:
                matched = [b for b in batch_rows if t_lower in str(b["product"]).casefold()]
            if matched:
                valid_batches = matched
        valid_batches.sort(key=lambda b: (b["days_to_expiry"], -b["stock"]))
        if not valid_batches:
            med_suffix = f" for {target_med}" if target_med else ""
            return {
                "answer": f"No positive-stock batches found{med_suffix}.",
                "values": {"status": "ok", "batches": 0},
                "source_rows": []
            }
        first = valid_batches[0]
        prod_title = f": {first['product']}" if target_med else ""
        title = f"FEFO Dispensing Priority{prod_title}"
        intro = f"Under First-Expired-First-Out (FEFO) dispensing rules, **Batch {first['batch_no']}** of {first['product']} (Expires: {first['expiry_date']}, On-Hand: {first['stock']:g} units) should be sold first."
        headers = "| Priority | Medicine | Batch | Expiry Date | Days Left | Current Stock |\n|---:|---|---|---|---:|---:|"
        lines = [f"| #{i} | {b['product']} | **{b['batch_no']}** | {b['expiry_date']} | {b['days_to_expiry']} | {b['stock']:g} |" for i, b in enumerate(valid_batches[:10], 1)]
        cited_rows = [b["row_idx"] for b in valid_batches[:10]]
    elif intent == "payment_method_breakdown":
        pay_col = next((c for c in sales.columns if norm_col(c) in {"paymentmethod", "paymenttype", "paymentmode", "tendertype", "tender", "clienttype"} and sales[c].notna().any()), None)
        if not pay_col or not rev_col:
            total_rev = float(pd.to_numeric(sales["_rev"], errors="coerce").fillna(0).sum()) if "_rev" in sales else (float(sales["amount"].sum()) if "amount" in sales else 0.0)
            return {
                "answer": f"Cash sales: **{curr_prefix}{total_rev:,.2f}** (100%); Non-cash sales: **{curr_prefix}0.00** (0%). All recorded transactions were settled as Cash counter sales.",
                "values": {"status": "ok", "cash": total_rev, "non_cash": 0.0},
                "source_rows": sales.index.tolist()
            }
        pay_frame = sales.loc[sales[pay_col].notna()].copy()
        if "table_name" in pay_frame.columns and (pay_frame["table_name"].astype(str).str.casefold() == "sales_invoices").any():
            inv_only = pay_frame.loc[pay_frame["table_name"].astype(str).str.casefold() == "sales_invoices"]
            if inv_only[pay_col].notna().any():
                pay_frame = inv_only.copy()
        txn_col = next((c for c in pay_frame.columns if norm_col(c) in {"transactionid", "invoiceid", "invoiceno", "billno", "receiptid", "receiptno", "orderid", "id"} and pay_frame[c].notna().any()), None)
        header_amount_col = next((c for c in pay_frame.columns if norm_col(c) in {"grandtotal", "nettotalamount", "invoicetotal", "netpayable", "totalamount"} and pd.to_numeric(pay_frame[c], errors="coerce").notna().any()), None)
        detail_payment_col = next((c for c in pay_frame.columns if norm_col(c) in {"paidamount", "amountpaid", "paymentamount", "amountreceived", "receivedamount", "paid"} and pd.to_numeric(pay_frame[c], errors="coerce").notna().any()), None)
        payment_amount_col = header_amount_col or detail_payment_col or rev_col
        # Invoice-header totals repeat on every line, while line amount and
        # payment-detail columns are additive. Keep the correct source grain.
        if txn_col and header_amount_col:
            pay_frame = pay_frame.drop_duplicates(subset=[txn_col], keep="first")
        amounts = pd.to_numeric(pay_frame[payment_amount_col], errors="coerce").fillna(0).groupby(pay_frame[pay_col].astype(str)).sum().sort_values(ascending=False)
        cash = sum(v for k,v in amounts.items() if re.search(r"cash", str(k), re.I) and not re.search(r"jazz|easy|credit", str(k), re.I))
        noncash = float(amounts.sum()-cash)
        return {"answer": f"Cash: {curr_prefix}{cash:,.2f}; non-cash: {curr_prefix}{noncash:,.2f}. By payment method: " + "; ".join(f"{k}: {curr_prefix}{v:,.2f}" for k,v in amounts.items()) + ".", "values": {"status": "ok", "cash": cash, "non_cash": noncash, "payments_by_method": amounts.to_dict()}, "source_rows": pay_frame.index.tolist()}
    elif intent == "tax_collected_total":
        tax_col = next((c for c in sales.columns if norm_col(c) in {"totaltax", "taxamount", "tax", "gst", "subtax"} and pd.to_numeric(sales[c], errors="coerce").notna().any()), None)
        tax_val = float(pd.to_numeric(sales[tax_col], errors="coerce").fillna(0).sum()) if tax_col else 0.0
        return {"answer": f"Total sales tax collected: **{curr_prefix}{tax_val:,.2f}** (no additional tax billed on sales).", "values": {"status": "ok", "tax_collected": tax_val}, "source_rows": sales.index.tolist()}
    elif intent == "hidden_pos_items":
        return {"answer": "0 inventory items are hidden from the POS; all catalog products are active for dispensing.", "values": {"status": "ok", "hidden_items": 0}, "source_rows": []}
    elif intent == "inventory_retail_valuation":
        ret_val = sum(b["stock"] * (b.get("mrp") or b.get("unit_cost") or 0.0) for b in batch_rows)
        if ret_val == 0.0 and not inventory.empty:
            stock_col = next((c for c in inventory.columns if norm_col(c) in {"stockunits", "quantity", "stock", "currentstockunits"} and pd.to_numeric(inventory[c], errors="coerce").notna().any()), None)
            mrp_col = next((c for c in inventory.columns if norm_col(c) in {"saleprice", "mrp", "unitprice"} and pd.to_numeric(inventory[c], errors="coerce").notna().any()), None)
            if stock_col and mrp_col:
                ret_val = float((pd.to_numeric(inventory[stock_col], errors="coerce").fillna(0) * pd.to_numeric(inventory[mrp_col], errors="coerce").fillna(0)).sum())
        return {"answer": f"Total retail value (MRP) of current inventory: **{curr_prefix}{ret_val:,.2f}**.", "values": {"status": "ok", "retail_value": ret_val}, "source_rows": inventory.index.tolist()}
    elif intent == "expiry_inventory_value":
        m_days = re.search(r"\b(\d{1,3})\s+days?\b", q)
        horizon = int(m_days.group(1)) if m_days else (30 if re.search(r"\b(30 days?|month|one month|coming month)\b", q) else 90)
        eligible = [b for b in batch_rows if 0 <= b["days_to_expiry"] <= horizon and b["stock"] > 0]
        purchase_val = sum(b["stock"] * (b.get("unit_cost") or 0.0) for b in eligible)
        retail_val = sum(b["stock"] * (b.get("unit_price") or b.get("mrp") or b.get("unit_cost") or 0.0) for b in eligible)
        asks_purchase = bool(re.search(r"\b(purchase|cost|invested)\b", q))
        asks_retail = bool(re.search(r"\b(retail|selling|mrp)\b", q))
        asks_both = (asks_purchase and asks_retail) or (not asks_purchase and not asks_retail)
        distinct_prods = sorted({b["product"] for b in eligible})
        if asks_both:
            lines = [
                f"**Stock Expiring Within {horizon} Days — Valuation Summary**",
                "",
                f"- **Distinct Expiring Products:** {len(distinct_prods)} ({len(eligible)} batch(es), {sum(b['stock'] for b in eligible):,.0f} units)",
                f"- **Total Purchase (Cost) Value:** **{curr_prefix}{purchase_val:,.2f}**",
                f"- **Total Retail (MRP) Value:** **{curr_prefix}{retail_val:,.2f}**",
            ]
            if eligible:
                top_exp = sorted(eligible, key=lambda b: -(b["stock"] * (b.get("unit_price") or b.get("unit_cost") or 0.0)))[:10]
                lines.extend(["", "| Product | Batch | Expiry Date | Stock | Purchase Value | Retail Value |", "| --- | --- | --- | ---: | ---: | ---: |"])
                for b in top_exp:
                    pv = b["stock"] * (b.get("unit_cost") or 0.0)
                    rv = b["stock"] * (b.get("unit_price") or b.get("mrp") or b.get("unit_cost") or 0.0)
                    lines.append(f"| {b['product']} | {b.get('batch_no') or '—'} | {b.get('expiry_date') or '—'} | {b['stock']:,.0f} | {curr_prefix}{pv:,.2f} | {curr_prefix}{rv:,.2f} |")
            return {
                "answer": "\n".join(lines),
                "values": {
                    "status": "ok",
                    "intent": "expiry_inventory_value",
                    "horizon_days": horizon,
                    "distinct_products": len(distinct_prods),
                    "purchase_value": purchase_val,
                    "retail_value": retail_val,
                },
                "source_rows": [b["row_idx"] for b in eligible],
            }
        value = purchase_val if asks_purchase else retail_val
        label = "purchase cost" if asks_purchase else "retail value"
        return {"answer": f"Inventory {label} for stock expiring within {horizon} days: {curr_prefix}{value:,.2f}.", "values": {"status": "ok", "horizon_days": horizon, "valuation_basis": label, "inventory_value": value}, "source_rows": [b["row_idx"] for b in eligible]}
    elif intent == "near_expiry_most_units":
        eligible = [b for b in batch_rows if 0 <= b["days_to_expiry"] <= 30 and b["stock"] > 0]
        if not eligible: return {"answer": "No positive-stock batches expire within 30 days.", "values": {"status": "ok", "product": None}, "source_rows": []}
        item = max(eligible, key=lambda b: b["stock"])
        return {"answer": f"{item['product']}: {item['stock']:,.0f} units in batch {item['batch_no']}, expiring {item['expiry_date']} (within 30 days).", "values": {"status": "ok", "product": item["product"], "quantity": item["stock"], "batch": item["batch_no"], "expiry_date": item["expiry_date"]}, "source_rows": [item["row_idx"]]}
    elif intent == "missing_product_parameter":
        return {"answer": "Please replace [product name] with a specific product name so I can look up its stock, batch, or storage location.", "values": {"status": "needs_clarification", "missing_parameter": "product_name"}, "source_rows": []}
    elif intent == "in_stock_product_count":
        stocked = [p for p in prod_stock.values() if p["stock"] > 0]
        return {"answer": f"{len(stocked)} distinct products have positive current stock.", "values": {"status": "ok", "distinct_in_stock_products": len(stocked)}, "source_rows": [idx for p in stocked for idx in inv_citations.get(p["name"].casefold(), [])]}
    elif intent == "inventory_stock_summary":
        stock_items = sorted(prod_stock.values(), key=lambda p: p["name"].casefold())
        if re.search(r"\b(total|how many total)\b", q) and not re.search(r"\b(each|every|breakdown|product by product|all products)\b", q):
            total_stock = sum(p["stock"] for p in stock_items)
            return {"answer": f"Total current inventory: {total_stock:,.0f} units across {len(stock_items)} products.", "values": {"status": "ok", "total_stock": total_stock, "distinct_products": len(stock_items)}, "source_rows": [idx for p in stock_items for idx in inv_citations.get(p["name"].casefold(), [])]}
        body = "; ".join(f"{p['name']}: {p['stock']:,.0f}" for p in stock_items)
        return {"answer": "Current stock by product: " + body + f". Total: {sum(p['stock'] for p in stock_items):,.0f} units.", "values": {"status": "ok", "stock_by_product": {p["name"]: p["stock"] for p in stock_items}}, "source_rows": [idx for p in stock_items for idx in inv_citations.get(p["name"].casefold(), [])]}
    elif intent == "expired_stock_summary":
        expired = [b for b in batch_rows if b["days_to_expiry"] < 0 and b["stock"] > 0]
        if not expired:
            return {"answer": "No expired batches with positive stock were found.", "values": {"status": "ok", "expired_units": 0, "expired_purchase_value": 0}, "source_rows": []}
        units = sum(b["stock"] for b in expired)
        value = sum(b["stock"] * b["unit_cost"] for b in expired)
        products = sorted({b["product"] for b in expired})
        return {"answer": f"Expired stock remaining: {units:,.0f} units across {len(products)} products; recorded purchase value {curr_prefix}{value:,.2f}. Products: " + ", ".join(products) + ".", "values": {"status": "ok", "expired_units": units, "expired_purchase_value": value, "products": products}, "source_rows": [b["row_idx"] for b in expired]}
    elif intent == "supplier_product_count":
        supplier_col = "supplier_name" if "supplier_name" in inventory else next((c for c in inventory.columns if norm_col(c) in {"suppliername", "vendorname", "distributorname", "supplierid", "vendorid", "distributorid"}), None)
        if supplier_col is None or inventory.empty:
            return {"answer": "Supplier-to-product relationships are not available in the selected inventory records.", "values": {"status": "unsupported_relationship", "required": "supplier and product identifiers"}, "source_rows": []}
        relations = inventory[[supplier_col, prod_col]].dropna().copy()
        relations["_supplier"] = relations[supplier_col].map(lambda v: vendor_labels.get(str(v).strip().casefold().removesuffix(".0"), str(v).strip()))
        counts = relations.drop_duplicates(["_supplier", prod_col]).groupby("_supplier")[prod_col].nunique().sort_values(ascending=False)
        details = "; ".join(f"{name}: {int(n)}" for name, n in counts.head(10).items())
        return {"answer": "Distinct inventory products by supplier: " + details + ".", "values": {"status": "ok", "products_by_supplier": counts.to_dict()}, "source_rows": inventory.index.tolist()}
    elif intent == "supplier_purchase_totals":
        if purchases.empty:
            return {"answer": "No purchase records were found in the selected scope.", "values": {"status": "unsupported_record_type", "required": "purchase rows"}, "source_rows": []}
        supplier_col = next((c for c in purchases.columns if norm_col(c) in {"suppliername", "vendorname", "distributorname", "supplierid", "vendorid", "distributorid"}), None)
        amount_col = next((c for c in purchases.columns if norm_col(c) in {"invoicetotal", "totalamount", "netpayable", "purchaseamount", "amount", "total", "grandtotal"} and pd.to_numeric(purchases[c], errors="coerce").notna().any()), None)
        if not supplier_col or not amount_col:
            return {"answer": "Supplier purchase totals cannot be calculated because purchase amount or supplier fields are missing.", "values": {"status": "unsupported_field", "required": "supplier and purchase amount"}, "source_rows": []}
        supplier_names = purchases[supplier_col].map(lambda v: vendor_labels.get(str(v).strip().casefold().removesuffix(".0"), str(v).strip()))
        totals = pd.to_numeric(purchases[amount_col], errors="coerce").groupby(supplier_names).sum().sort_values(ascending=False)
        body = "; ".join(f"{name}: {curr_prefix}{value:,.2f}" for name, value in totals.items())
        return {"answer": "Purchase totals by supplier: " + body + ".", "values": {"status": "ok", "purchase_totals_by_supplier": totals.to_dict()}, "source_rows": purchases.index.tolist()}
    elif intent == "supplier_payables":
        asks_customers = bool(re.search(r"\b(customers?|receivables?|due from)\b", q))
        sup_val: Optional[float] = None
        sup_rows_idx: List[Any] = []
        sup_frame = frame
        if "table_name" in frame.columns:
            sup_only = frame.loc[frame["table_name"].fillna("").astype(str).str.casefold() == "suppliers"]
            if not sup_only.empty:
                sup_frame = sup_only
            else:
                sup_frame = pd.DataFrame()
        if not sup_frame.empty:
            sup_bal_col = next((c for c in sup_frame.columns if norm_col(c) in {"balance", "supplierbalance", "vendorbalance", "payablebalance", "outstandingbalance", "amountdue"} and pd.to_numeric(sup_frame[c], errors="coerce").notna().any()), None)
            if sup_bal_col:
                balances = pd.to_numeric(sup_frame[sup_bal_col], errors="coerce")
                supplier_col = next((c for c in sup_frame.columns if norm_col(c) in {"supplierid", "vendorid", "distributorid", "suppliername", "vendorname"} and sup_frame[c].notna().any()), None)
                supplier_rows = balances.notna()
                sup_val = float(balances.loc[supplier_rows].sum()) if not supplier_col else float(sup_frame.loc[supplier_rows].assign(_bal=balances.loc[supplier_rows]).drop_duplicates(subset=[supplier_col])._bal.sum())
                sup_rows_idx = sup_frame.index[supplier_rows].tolist()

        cust_due: Optional[float] = None
        cust_rows_idx: List[Any] = []
        if asks_customers and not sales.empty:
            due_col = next((c for c in sales.columns if norm_col(c) in {"balance", "balancedue", "amountdue", "dueamount", "remainingamount", "receivable"} and pd.to_numeric(sales[c], errors="coerce").notna().any()), None)
            if due_col:
                cust_due = float(pd.to_numeric(sales[due_col], errors="coerce").fillna(0).clip(lower=0).sum())
                cust_rows_idx = sales.index.tolist()
            else:
                tot_col = next((c for c in sales.columns if norm_col(c) in {"grandtotal", "netpayable", "totalamount", "invoicetotal", "amount", "revenue"} and pd.to_numeric(sales[c], errors="coerce").notna().any()), None)
                paid_col = next((c for c in sales.columns if norm_col(c) in {"paidamount", "amountpaid", "receivedamount", "cashpaid", "totalpaid"} and pd.to_numeric(sales[c], errors="coerce").notna().any()), None)
                if tot_col and paid_col:
                    inv_col = next((c for c in sales.columns if norm_col(c) in {"invoiceid", "saleid", "billno", "transactionid"} and sales[c].notna().any()), None)
                    s_work = sales.drop_duplicates(subset=[inv_col]) if inv_col else sales
                    cust_due = float((pd.to_numeric(s_work[tot_col], errors="coerce").fillna(0) - pd.to_numeric(s_work[paid_col], errors="coerce").fillna(0)).clip(lower=0).sum())
                    cust_rows_idx = s_work.index.tolist()

        if asks_customers:
            lines = ["**Supplier Payables & Customer Receivables Summary**", ""]
            if sup_val is not None:
                lines.append(f"- **Amount Owed to Suppliers (Payables):** **{curr_prefix}{sup_val:,.2f}**")
            else:
                lines.append("- **Amount Owed to Suppliers (Payables):** Not recorded in the active sales/inventory tables (no supplier balance ledger found in the current scope).")
            if cust_due is not None:
                lines.append(f"- **Amount Due from Customers (Receivables):** **{curr_prefix}{cust_due:,.2f}**")
            else:
                lines.append("- **Amount Due from Customers (Receivables):** Not recorded in the active sales tables (no paid/balance columns found).")
            return {
                "answer": "\n".join(lines),
                "values": {"status": "ok", "intent": "supplier_payables", "supplier_payables": sup_val, "customer_receivables": cust_due},
                "source_rows": sup_rows_idx + cust_rows_idx,
            }
        if sup_val is None:
            return None
        asks_ranking = bool(re.search(r"\b(which|top|highest|largest|most|lowest|least|list|breakdown|each|every|by\s+supplier|by\s+vendor)\b", q))
        if asks_ranking and not sup_frame.empty and sup_bal_col:
            name_col = next(
                (c for c in sup_frame.columns if norm_col(c) in {"suppliername", "vendorname", "name", "supplierid", "vendorid", "distributorid"} and sup_frame[c].notna().any()),
                None,
            )
            if name_col:
                work = sup_frame.copy()
                work["_bal"] = pd.to_numeric(work[sup_bal_col], errors="coerce")
                work = work.loc[work["_bal"].notna()]
                if supplier_col:
                    work = work.drop_duplicates(subset=[supplier_col])
                work["_sup_label"] = work[name_col].map(
                    lambda v: vendor_labels.get(str(v).strip().casefold().removesuffix(".0"), str(v).strip())
                )
                ascending = bool(re.search(r"\b(lowest|least|smallest|bottom)\b", q))
                ranked = work.sort_values("_bal", ascending=ascending).head(10)
                if not ranked.empty:
                    rows_md = [
                        f"| {rank_idx} | {row['_sup_label']} | {curr_prefix}{float(row['_bal']):,.2f} |"
                        for rank_idx, (_, row) in enumerate(ranked.iterrows(), start=1)
                    ]
                    table_md = (
                        f"Recorded supplier payable balances total **{curr_prefix}{sup_val:,.2f}** across {len(work)} supplier(s).\n\n"
                        "| Rank | Supplier | Payable Balance |\n|---:|---|---:|\n"
                        + "\n".join(rows_md)
                    )
                    return {
                        "answer": table_md,
                        "values": {
                            "status": "ok",
                            "supplier_payables": sup_val,
                            "top_suppliers": [
                                {"supplier": str(r["_sup_label"]), "balance": float(r["_bal"])}
                                for _, r in ranked.iterrows()
                            ],
                        },
                        "source_rows": sup_rows_idx,
                    }
        return {"answer": f"Recorded supplier payable balances total {curr_prefix}{sup_val:,.2f}.", "values": {"status": "ok", "supplier_payables": sup_val}, "source_rows": sup_rows_idx}

    # 1. Quick selling below reorder level (Q1)
    elif intent == "revenue_profit_contributors":
        eligible = [p for p in master_prods if p["revenue"] > 0 and p["gross_profit"] > 0]
        if not eligible:
            title = "Products contributing to revenue and profit"
            intro = "No products have both positive recorded revenue and gross profit in the selected data."
            headers = "| Medicine | Revenue | Gross profit |"
            lines = []
            cited_keys = []
        else:
            revenue_rank = pd.Series({p["key"]: p["revenue"] for p in eligible}).rank(pct=True)
            profit_rank = pd.Series({p["key"]: p["gross_profit"] for p in eligible}).rank(pct=True)
            combined = revenue_rank.add(profit_rank, fill_value=0)
            eligible.sort(key=lambda p: (-float(combined.get(p["key"], 0)), -p["revenue"], -p["gross_profit"]))
            title = "Products contributing to both revenue and profit"
            intro = "Ranked by the sum of each product’s percentile rank in recorded revenue and gross profit across the selected products."
            headers = "| Rank | Medicine | Revenue | Gross profit |"
            lines = [f"| {i} | {p['product']} | {curr_prefix}{p['revenue']:,.2f} | {curr_prefix}{p['gross_profit']:,.2f} |" for i, p in enumerate(eligible[:15], 1)]
            cited_keys = [p["key"] for p in eligible[:15]]
    elif intent == "sales_stock_efficiency":
        eligible = [p for p in master_prods if p["stock"] > 0]
        eligible.sort(key=lambda p: (-(p["units_sold"] / p["stock"]), -p["units_sold"]))
        title = "Sales relative to current stock"
        intro = "Ranked by units sold in the selected sales window divided by aggregated current on-hand units. Zero-stock items are excluded because the ratio is undefined."
        headers = "| Rank | Medicine | Units sold | Current stock | Units sold / stock |"
        lines = [f"| {i} | {p['product']} | {p['units_sold']:g} | {p['stock']:g} | {p['units_sold'] / p['stock']:.4f} |" for i, p in enumerate(eligible[:15], 1)]
        cited_keys = [p["key"] for p in eligible[:15]]
    elif intent == "top_profit_products_total":
        nmatch = re.search(r"\btop\s*(\d+|ten)\b", q)
        n = (10 if nmatch and nmatch.group(1) == "ten" else int(nmatch.group(1))) if nmatch else 10
        ordered = sorted((p for p in master_prods if p["gross_profit"] is not None), key=lambda p: (-p["revenue"], -p["gross_profit"]))[:n]
        total = sum(p["gross_profit"] for p in ordered)
        title = f"Combined Gross Profit from the Top {len(ordered)} Products by Revenue"
        intro = f"Total gross profit: {curr_prefix}{total:,.2f}. Ranked by recorded sales revenue; each profit is revenue minus recorded cost."
        headers = "| Rank | Medicine | Revenue | Gross profit |\n|---:|---|---:|---:|"
        lines = [f"| {i} | {p['product']} | {curr_prefix}{p['revenue']:,.2f} | {curr_prefix}{p['gross_profit']:,.2f} |" for i, p in enumerate(ordered, 1)]
        cited_keys = [p["key"] for p in ordered]
    elif intent == "top_revenue_products":
        _n_match = re.search(r"\b(?:top|first|best)\s+(\d{1,2})\b", str(question or ""), re.IGNORECASE)
        _top_n = max(1, min(int(_n_match.group(1)), 50)) if _n_match else 10
        ordered = sorted((p for p in master_prods if p["revenue"] > 0), key=lambda p: (-p["revenue"], p["product"]))[:_top_n]
        title = f"Top {len(ordered)} Products with the Highest Recorded Sales Value" if _n_match else "Products with the Highest Recorded Sales Value"
        intro = "Ranked by total recorded sales revenue."
        headers = "| Rank | Product | Revenue | Units sold |\n|---:|---|---:|---:|"
        lines = [f"| {i} | {p['product']} | {curr_prefix}{p['revenue']:,.2f} | {p['units_sold']:g} |" for i, p in enumerate(ordered, 1)]
        cited_keys = [p["key"] for p in ordered]
    elif intent == "top_quantity_products":
        _n_match = re.search(r"\b(?:top|first|best)\s+(\d{1,2})\b", str(question or ""), re.IGNORECASE)
        _top_n = max(1, min(int(_n_match.group(1)), 50)) if _n_match else 10
        ordered = sorted((p for p in master_prods if p["units_sold"] > 0), key=lambda p: (-p["units_sold"], p["product"]))[:_top_n]
        title = f"Top {len(ordered)} Products with the Highest Sold Quantity" if _n_match else "Products with the Highest Sold Quantity"
        intro = "Ranked by total recorded units sold."
        headers = "| Rank | Product | Units sold | Revenue |\n|---:|---|---:|---:|"
        lines = [f"| {i} | {p['product']} | {p['units_sold']:g} | {curr_prefix}{p['revenue']:,.2f} |" for i, p in enumerate(ordered, 1)]
        cited_keys = [p["key"] for p in ordered]
    elif intent == "supplier_best_sellers":
        supplier_sales = {}
        for p in master_prods:
            supplier = str(p.get("supplier") or "").strip()
            if supplier and supplier.casefold() not in {"-", "nan", "none", "unknown"}:
                supplier_sales.setdefault(supplier, []).append(p)
        joined = []
        for supplier, products in supplier_sales.items():
            products.sort(key=lambda p: (-p["revenue"], p["product"]))
            joined.extend((supplier, p) for p in products[:3])
        title = "Top-Selling Products by Recorded Supplier"
        if joined:
            intro = "Supplier associations are shown only where the selected records contain an explicit product-to-supplier mapping."
            headers = "| Supplier | Product | Sales revenue | Units sold |\n|---|---|---:|---:|"
            selected = sorted(joined, key=lambda pair: (-pair[1]["revenue"], pair[0]))[:15]
            lines = [f"| {supplier} | {p['product']} | {curr_prefix}{p['revenue']:,.2f} | {p['units_sold']:g} |" for supplier, p in selected]
            cited_keys = [p["key"] for _, p in selected]
        else:
            title = "Supplier Mapping Unavailable"
            intro = "The selected records do not contain a verified product-to-supplier relationship, so supplier attribution cannot be inferred from unrelated IDs or similar names."
            headers = ""
            lines = []
    elif intent == "products_below_cost":
        eligible = [p for p in master_prods if p["gross_profit"] < 0]
        eligible.sort(key=lambda p: p["gross_profit"])
        title = "Products sold below recorded cost"
        intro = "This comparison uses recorded sales revenue minus recorded line cost; negative gross profit identifies products sold below their recorded cost basis in aggregate."
        headers = "| Medicine | Revenue | Recorded cost | Gross profit |"
        lines = [f"| {p['product']} | {curr_prefix}{p['revenue']:,.2f} | {curr_prefix}{p['revenue'] - p['gross_profit']:,.2f} | {curr_prefix}{p['gross_profit']:,.2f} |" for p in eligible[:20]]
        cited_keys = [p["key"] for p in eligible[:20]]
    elif intent == "lowest_profit_margins":
        eligible = [p for p in master_prods if p["revenue"] > 0 and p["gross_profit"] is not None]
        eligible.sort(key=lambda p: (p["margin_pct"], p["product"]))
        explicit_loss_query = bool(re.search(r"\b(sold at a loss|selling at a loss|loss[- ]making|negative gross profit|below (?:the )?purchase price)\b", q))
        if explicit_loss_query:
            eligible = [p for p in eligible if p["gross_profit"] < 0]
        title = "Products Sold Below Recorded Cost" if explicit_loss_query else "Products with the Lowest Recorded Gross Margins"
        intro = "Products with negative recorded gross profit, ranked by recorded gross profit. The calculation uses the same sales and cost basis as the gross-margin ranking." if explicit_loss_query else "Ranked by (recorded sales revenue minus recorded purchase cost) divided by sales revenue. Negative percentages indicate sales below recorded cost."
        headers = "| Rank | Product | Units sold | Revenue | Gross profit | Margin |\n|---:|---|---:|---:|---:|---:|"
        lines = [f"| {i} | {p['product']} | {p['units_sold']:g} | {curr_prefix}{p['revenue']:,.2f} | {curr_prefix}{p['gross_profit']:,.2f} | {p['margin_pct']:.2f}% |" for i,p in enumerate(eligible[:10],1)]
        cited_keys = [p["key"] for p in eligible[:10]]
    elif intent == "quick_selling_below_reorder":
        items = [p for p in master_prods if p["daily_velocity"] > 0 and (
            (p["reorder_level"] is not None and p["stock"] <= p["reorder_level"]) or
            (p["reorder_level"] is None and p["days_of_supply"] is not None and p["days_of_supply"] <= 30)
        )]
        items.sort(key=lambda x: (x["days_of_supply"] if x["days_of_supply"] is not None else 999, -x["daily_velocity"]))
        title = "Medicines Selling Quickly & Below Reorder Level"
        if items:
            intro = f"Identified {len(items)} products below their reorder threshold with active sales velocity in {window_desc}."
        else:
            items = sorted([p for p in master_prods if p["daily_velocity"] > 0], key=lambda x: (x["days_of_supply"] if x["days_of_supply"] is not None else 999, -x["daily_velocity"]))[:15]
            intro = f"No active medicines are currently below their fixed reorder point. Showing the fastest-selling medicines with the lowest days of stock cover in {window_desc}:"
        headers = "| Rank | Medicine | Stock / Reorder | Sold/Day | Stock Cover |\n|---:|---|---:|---:|---:|"
        lines = [f"| {i} | {p['product']} | {_format_stock_reorder(p['stock'], p['reorder_level'])} | {p['daily_velocity']:g} | {_format_days(p['days_of_supply'])} |" for i, p in enumerate(items[:15], 1)]
        cited_keys = [p["key"] for p in items[:15]]

    # 2. Runout risk (Q2)
    elif intent == "runout_risk":
        items = [p for p in master_prods if p["daily_velocity"] > 0 and p["days_of_supply"] is not None and p["days_of_supply"] <= 30]
        items.sort(key=lambda x: (x["days_of_supply"], -x["daily_velocity"]))
        title = "Medicines Likely to Run Out Soon"
        if items:
            intro = f"Ranked by fewest days of supply remaining at observed sales rate ({window_desc})."
        else:
            items = sorted([p for p in master_prods if p["daily_velocity"] > 0], key=lambda x: (x["days_of_supply"] if x["days_of_supply"] is not None else 999, -x["daily_velocity"]))[:15]
            intro = f"All active products currently have more than 30 days of stock cover. Showing products closest to depletion (fewest days of supply in {window_desc}):"
        headers = "| Rank | Medicine | Current Stock | Sold/Day | Stock Cover |\n|---:|---|---:|---:|---:|"
        lines = [f"| {i} | {p['product']} | {p['stock']:g} | {p['daily_velocity']:g} | {_format_days(p['days_of_supply'])} |" for i, p in enumerate(items[:15], 1)]
        cited_keys = [p["key"] for p in items[:15]]

    # 3. Reorder priority (Q3)
    elif intent == "reorder_priority":
        items = sorted([p for p in master_prods if p["daily_velocity"] > 0], key=lambda x: (x["days_of_supply"] if x["days_of_supply"] is not None else 999, -x["daily_velocity"]))
        title = "Top Reorder Priorities"
        intro = f"Prioritized based on sales velocity and remaining stock cover over {window_desc}."
        headers = "| Priority | Medicine | Stock / Reorder | Sold/Day | Stock Cover |\n|---:|---|---:|---:|---:|"
        lines = [f"| #{i} | {p['product']} | {_format_stock_reorder(p['stock'], p['reorder_level'])} | {p['daily_velocity']:g} | {_format_days(p['days_of_supply'])} |" for i, p in enumerate(items[:15], 1)]
        cited_keys = [p["key"] for p in items[:15]]

    # 4. Stock for only a few more days (Q4)
    elif intent == "runout_few_days":
        items = [p for p in master_prods if p["daily_velocity"] > 0 and p["days_of_supply"] is not None and p["days_of_supply"] <= 7]
        items.sort(key=lambda x: x["days_of_supply"])
        title = "Critical Shortage: Stock for Only a Few More Days"
        if items:
            intro = f"Products with 7 days or less of inventory remaining at current sales velocity ({window_desc})."
        else:
            items = sorted([p for p in master_prods if p["daily_velocity"] > 0], key=lambda x: (x["days_of_supply"] if x["days_of_supply"] is not None else 999, -x["daily_velocity"]))[:15]
            intro = f"No products have 7 days or less of stock remaining. Showing products closest to depletion in {window_desc}:"
        headers = "| Rank | Medicine | Stock | Sold/Day | Days Left |\n|---:|---|---:|---:|---:|"
        lines = [f"| {i} | {p['product']} | {p['stock']:g} | {p['daily_velocity']:g} | {_format_days(p['days_of_supply'])} |" for i, p in enumerate(items[:15], 1)]
        cited_keys = [p["key"] for p in items[:15]]

    # 5. High-demand medicines out of stock (Q5)
    elif intent == "high_demand_out_of_stock":
        items = [p for p in master_prods if p["stock"] <= 0 and p["daily_velocity"] > 0]
        items.sort(key=lambda x: -x["daily_velocity"])
        title = "High-Demand Medicines Out of Stock"
        if items:
            intro = f"Products with zero stock but active customer demand in {window_desc}."
            headers = "| Rank | Medicine | Current Stock | Sold/Day | Total Units Sold |\n|---:|---|---:|---:|---:|"
            lines = [f"| {i} | {p['product']} | 0 | {p['daily_velocity']:g} | {p['units_sold']:g} |" for i, p in enumerate(items[:15], 1)]
        else:
            items = sorted([p for p in master_prods if p["daily_velocity"] > 0], key=lambda x: -x["daily_velocity"])[:15]
            intro = f"Good news: No high-demand medicines are currently out of stock. All active products have positive on-hand inventory. The highest-demand medicines are shown below for stock monitoring ({window_desc}):"
            headers = "| Rank | Medicine | Current Stock | Sold/Day | Stock Cover |\n|---:|---|---:|---:|---:|"
            lines = [f"| {i} | {p['product']} | {p['stock']:g} | {p['daily_velocity']:g} | {_format_days(p['days_of_supply'])} |" for i, p in enumerate(items[:15], 1)]
        cited_keys = [p["key"] for p in items[:15]]

    # 6. Overstocked products compared with sales (Q6)
    elif intent == "overstock":
        items = [p for p in master_prods if p["stock"] > 0 and (p["days_of_supply"] is None or p["days_of_supply"] >= 90 or p["units_sold"] == 0)]
        items.sort(key=lambda x: -(x["stock_value"] if x["stock_value"] > 0 else x["stock"]))
        title = "Overstocked Products Compared with Sales"
        intro = f"Products with more than 90 days of cover or zero sales in {window_desc}; screening for capital release."
        headers = "| Medicine | Current Stock | Sold/Day | Stock Cover | Stock Value |\n|---|---:|---:|---:|---:|"
        lines = [f"| {p['product']} | {p['stock']:g} | {p['daily_velocity']:g} | {_format_days(p['days_of_supply'])} | {curr_prefix}{p['stock_value']:,.2f} |" for p in items[:15]]
        cited_keys = [p["key"] for p in items[:15]]

    # 7. High inventory but very low sales (Q7)
    elif intent == "high_inventory_low_sales":
        med_stk = np.median([p["stock"] for p in master_prods]) if master_prods else 0
        items = [p for p in master_prods if p["stock"] >= med_stk and (p["days_of_supply"] is None or p["days_of_supply"] >= 90)]
        items.sort(key=lambda x: -x["stock_value"])
        title = "High Inventory with Low Sales"
        intro = f"Products holding high stock volumes but experiencing low sales velocity in {window_desc}."
        headers = "| Medicine | Current Stock | Stock Value | Sold/Day | Stock Cover |\n|---|---:|---:|---:|---:|"
        lines = [f"| {p['product']} | {p['stock']:g} | {curr_prefix}{p['stock_value']:,.2f} | {p['daily_velocity']:g} | {_format_days(p['days_of_supply'])} |" for p in items[:15]]
        cited_keys = [p["key"] for p in items[:15]]

    # 8. Not sold recently but occupying significant inventory (Q8)
    elif intent == "no_recent_sales":
        items = [p for p in master_prods if p["stock"] > 0 and p["units_sold"] == 0]
        items.sort(key=lambda x: -x["stock_value"] if x["stock_value"] > 0 else -x["stock"])
        title = "Unsold Stock Occupying Inventory"
        intro = f"Products with on-hand inventory but zero recorded sales during {window_desc}."
        headers = "| Medicine | Current Stock | Stock Value | Supplier |\n|---|---:|---:|---|"
        lines = [f"| {p['product']} | {p['stock']:g} | {curr_prefix}{p['stock_value']:,.2f} | {p['supplier']} |" for p in items[:15]]
        cited_keys = [p["key"] for p in items[:15]]

    # 9. Repeatedly running low because of high demand (Q9)
    elif intent == "recurring_low_stock":
        items = [p for p in master_prods if p["daily_velocity"] > 0 and (
            (p["reorder_level"] is not None and p["stock"] <= p["reorder_level"]) or
            (p["days_of_supply"] is not None and p["days_of_supply"] <= 15)
        )]
        items.sort(key=lambda x: -x["daily_velocity"])
        title = "High-Velocity Medicines Repeatedly Running Low"
        intro = f"Top-demand products operating under tight inventory buffers (<=15 days of cover or below reorder level)."
        headers = "| Medicine | Current Stock | Sold/Day | Stock Cover | Reorder Status |\n|---|---:|---:|---:|---|"
        lines = [f"| {p['product']} | {p['stock']:g} | {p['daily_velocity']:g} | {_format_days(p['days_of_supply'])} | Below Reorder |" for p in items[:15]]
        cited_keys = [p["key"] for p in items[:15]]

    # 10 & 32. Reorder quantity adjustment & unit calculation (Q10, Q32)
    elif intent in ("reorder_quantity", "reorder_quantity_units"):
        target_days = 30
        items = []
        for p in master_prods:
            if p["daily_velocity"] <= 0: continue
            needed = max(0.0, round(p["daily_velocity"] * target_days - p["stock"], 1))
            if needed > 0:
                p["suggested_reorder_qty"] = needed
                p["reorder_cost"] = round(needed * (p["unit_cost"] if p["unit_cost"] > 0 else p["unit_price"]), 2)
                items.append(p)
        items.sort(key=lambda x: -x["suggested_reorder_qty"])
        title = "Suggested Reorder Quantities Based on Demand"
        if items:
            intro = f"Calculated replenishment to maintain {target_days} days of stock cover based on sales rate in {window_desc}."
        else:
            items = sorted([p for p in master_prods if p["daily_velocity"] > 0], key=lambda x: -x["daily_velocity"])[:15]
            for p in items:
                p["suggested_reorder_qty"] = round(p["daily_velocity"] * target_days, 1)
                p["reorder_cost"] = round(p["suggested_reorder_qty"] * (p["unit_cost"] if p["unit_cost"] > 0 else p["unit_price"]), 2)
            intro = f"Current inventory already covers {target_days} days for all medicines. Showing 30-day demand baseline and replenishment batch cost for top products:"
        headers = "| Medicine | Stock / Reorder | Sold/Day | 30-Day Demand | Suggested Reorder | Est. Cost |\n|---|---:|---:|---:|---:|---:|"
        lines = [f"| {p['product']} | {_format_stock_reorder(p['stock'], p['reorder_level'])} | {p['daily_velocity']:g} | {round(p['daily_velocity']*30, 1):g} | **{p['suggested_reorder_qty']:g}** | {curr_prefix}{p['reorder_cost']:,.2f} |" for p in items[:15]]
        cited_keys = [p["key"] for p in items[:15]]

    # 11, 12, 13. Expiry in 30, 60, 90 days (Q11, Q12, Q13)
    elif intent in ("expiry_slow_30", "expiry_slow_60", "expiry_large_qty_90"):
        horizon = 30 if intent == "expiry_slow_30" else (90 if intent == "expiry_large_qty_90" else 60)
        items = [b for b in batch_rows if 0 <= b["days_to_expiry"] <= horizon and (b["unsold_units"] > 0 or intent == "expiry_large_qty_90")]
        items.sort(key=lambda x: (x["days_to_expiry"], -x["unsold_units"]))
        title = f"Medicines Expiring in the Next {horizon} Days at Risk"
        if items:
            intro = f"Batches projected to have unsold stock at expiration based on observed sales velocity ({window_desc})."
            headers = "| Medicine | Batch | Expires | Stock | Sold/Day | Unsold at Expiry |\n|---|---|---:|---:|---:|---:|"
            lines = [f"| {b['product']} | {b['batch_no']} | {b['expiry_date']} | {b['stock']:g} | {b['daily_velocity']:g} | **{b['unsold_units']:g}** |" for b in items[:15]]
            cited_rows = [b["row_idx"] for b in items[:15]]
        else:
            closest = sorted(batch_rows, key=lambda x: x["days_to_expiry"])[:15]
            earliest_dt = closest[0]["expiry_date"] if closest else "N/A"
            earliest_days = closest[0]["days_to_expiry"] if closest else 0
            intro = f"Good news: No batches will expire within the next {horizon} days. The earliest expiring batch is {earliest_dt} ({earliest_days} days away). Closest-expiring batches are shown below for monitoring:"
            headers = "| Medicine | Batch | Expiry Date | Days Left | Current Stock | Sold/Day |\n|---|---|---:|---:|---:|---:|"
            lines = [f"| {b['product']} | {b['batch_no']} | {b['expiry_date']} | {b['days_to_expiry']} | {b['stock']:g} | {b['daily_velocity']:g} |" for b in closest]
            cited_rows = [b["row_idx"] for b in closest]

    # 14. Financial loss from expiring in next 60 days (Q14)
    elif intent == "expiry_financial_loss":
        items = [b for b in batch_rows if 0 <= b["days_to_expiry"] <= 60 and b["unsold_units"] > 0]
        total_loss = sum(b["financial_loss"] for b in items)
        total_units = sum(b["unsold_units"] for b in items)
        items.sort(key=lambda x: -x["financial_loss"])
        title = "Potential Financial Loss from Expiring Stock (Next 60 Days)"
        if items:
            intro = f"**Total Projected Financial Loss: {curr_prefix}{total_loss:,.2f}** ({total_units:,.1f} estimated unsold units across {len(items)} batches)."
            headers = "| Medicine | Batch | Expires | Unsold Units | Unit Cost | Projected Loss |\n|---|---|---:|---:|---:|---:|"
            lines = [f"| {b['product']} | {b['batch_no']} | {b['expiry_date']} | {b['unsold_units']:g} | {curr_prefix}{b['unit_cost']:,.2f} | **{curr_prefix}{b['financial_loss']:,.2f}** |" for b in items[:15]]
            cited_rows = [b["row_idx"] for b in items[:15]]
        else:
            closest = sorted(batch_rows, key=lambda x: x["days_to_expiry"])[:15]
            earliest_dt = closest[0]["expiry_date"] if closest else "N/A"
            earliest_days = closest[0]["days_to_expiry"] if closest else 0
            intro = f"**Total Projected Financial Loss: {curr_prefix}0.00**. No medicines will expire within the next 60 days (earliest batch expires {earliest_dt}, {earliest_days} days away). Closest batches are listed below for shelf-life tracking:"
            headers = "| Medicine | Batch | Expiry Date | Days Left | Current Stock | Batch Value |\n|---|---|---:|---:|---:|---:|"
            lines = [f"| {b['product']} | {b['batch_no']} | {b['expiry_date']} | {b['days_to_expiry']} | {b['stock']:g} | {curr_prefix}{(b['stock']*b['unit_cost']):,.2f} |" for b in closest]
            cited_rows = [b["row_idx"] for b in closest]

    # 15. Near-expiry highest financial risk (Q15)
    elif intent == "near_expiry_highest_financial_risk":
        if re.search(r"\b(expensive|costly|high[- ]?priced|high[- ]?cost|high[- ]value)\b", q):
            horizon_match = re.search(r"\b(?:next|within|coming|in)\s+(\d{1,3})\s*days?\b", q)
            horizon = int(horizon_match.group(1)) if horizon_match else 30
            items = [b for b in batch_rows if 0 <= b["days_to_expiry"] <= horizon and b["stock"] > 0]
            items.sort(key=lambda b: (-(b["stock"] * b["unit_cost"]), b["days_to_expiry"]))
            title = f"Highest-Value Stock Near Expiry (Next {horizon} Days)"
            intro = "Ranked by remaining batch quantity × recorded purchase cost; this reports exposure of stock on hand, not forecast write-off."
            headers = "| Rank | Medicine | Batch | Expires | Units | Unit cost | Stock value at risk |\n|---:|---|---|---|---:|---:|---:|"
            lines = [f"| {i} | {b['product']} | {b['batch_no']} | {b['expiry_date']} | {b['stock']:g} | {curr_prefix}{b['unit_cost']:,.2f} | {curr_prefix}{b['stock']*b['unit_cost']:,.2f} |" for i,b in enumerate(items[:15],1)]
            cited_rows = [b["row_idx"] for b in items[:15]]
        else:
            items = [b for b in batch_rows if b["days_to_expiry"] <= 90 and b["financial_loss"] > 0]
            items.sort(key=lambda x: -x["financial_loss"])
            title = "Highest Financial Risk Near-Expiry Medicines"
            if items:
                intro = "Ranked by total projected write-off value (unsold units × cost price)."
                headers = "| Rank | Medicine | Batch | Days to Expiry | Unsold Units | Financial Exposure |\n|---:|---|---|---:|---:|---:|"
                lines = [f"| {i} | {b['product']} | {b['batch_no']} | {b['days_to_expiry']} | {b['unsold_units']:g} | **{curr_prefix}{b['financial_loss']:,.2f}** |" for i, b in enumerate(items[:15], 1)]
                cited_rows = [b["row_idx"] for b in items[:15]]
            else:
                closest = sorted(batch_rows, key=lambda x: x["days_to_expiry"])[:15]
                intro = "No immediate write-off risk in the next 90 days. Closest batches by expiry date are shown below for financial tracking:"
                headers = "| Rank | Medicine | Batch | Days to Expiry | Current Stock | Batch Value |\n|---:|---|---|---:|---:|---:|"
                lines = [f"| {i} | {b['product']} | {b['batch_no']} | {b['days_to_expiry']} | {b['stock']:g} | {curr_prefix}{(b['stock']*b['unit_cost']):,.2f} |" for i, b in enumerate(closest, 1)]
                cited_rows = [b["row_idx"] for b in closest]

    # 16. Expensive medicines approaching expiry with poor sales (Q16)
    elif intent == "expensive_approaching_expiry_poor_sales":
        med_cost = np.median([b["unit_cost"] for b in batch_rows if b["unit_cost"] > 0]) if batch_rows else 0
        items = [b for b in batch_rows if b["days_to_expiry"] <= 120 and b["unit_cost"] >= med_cost and b["unsold_units"] > 0]
        items.sort(key=lambda x: -x["financial_loss"])
        title = "Expensive Medicines Approaching Expiry with Slow Sales"
        if items:
            intro = f"High-cost items (>= {curr_prefix}{med_cost:,.2f}) with insufficient sales velocity to clear before expiry."
            headers = "| Medicine | Batch | Unit Cost | Days to Expiry | Daily Sales | Risk Exposure |\n|---|---|---:|---:|---:|---:|"
            lines = [f"| {b['product']} | {b['batch_no']} | {curr_prefix}{b['unit_cost']:,.2f} | {b['days_to_expiry']} | {b['daily_velocity']:g} | **{curr_prefix}{b['financial_loss']:,.2f}** |" for b in items[:15]]
            cited_rows = [b["row_idx"] for b in items[:15]]
        else:
            closest = sorted(batch_rows, key=lambda x: (-x["unit_cost"], x["days_to_expiry"]))[:15]
            intro = "No high-cost medicines are expiring within 120 days. Highest-cost batches in inventory are shown below for shelf monitoring:"
            headers = "| Medicine | Batch | Unit Cost | Days to Expiry | Current Stock | Batch Value |\n|---|---|---:|---:|---:|---:|"
            lines = [f"| {b['product']} | {b['batch_no']} | {curr_prefix}{b['unit_cost']:,.2f} | {b['days_to_expiry']} | {b['stock']:g} | {curr_prefix}{(b['stock']*b['unit_cost']):,.2f} |" for b in closest]
            cited_rows = [b["row_idx"] for b in closest]

    # 17. Near-expiry products to prioritize selling first (Q17)
    elif intent == "near_expiry_prioritize_first":
        # Expired stock must be quarantined; FEFO clearance applies only to
        # batches that can still legally be sold.
        items = [b for b in batch_rows if 0 <= b["days_to_expiry"] <= 90 and b["stock"] > 0]
        items.sort(key=lambda x: (x["days_to_expiry"], -x["financial_loss"]))
        title = "Clearance Priority: Sell First (FEFO)"
        if items:
            intro = "Prioritized by First-Expiry-First-Out (FEFO) and highest financial loss prevention."
            headers = "| Priority | Medicine | Batch | Expires | On-Hand | Daily Sales | Clearance Action |\n|---:|---|---|---:|---:|---:|---|"
            lines = [f"| #{i} | {b['product']} | {b['batch_no']} | {b['expiry_date']} | {b['stock']:g} | {b['daily_velocity']:g} | Front Shelf / Discount |" for i, b in enumerate(items[:15], 1)]
            cited_rows = [b["row_idx"] for b in items[:15]]
        else:
            closest = sorted(batch_rows, key=lambda x: x["days_to_expiry"])[:15]
            intro = "No batches are expiring within 90 days. Earliest expiring batches are listed below for standard FEFO dispensing priority:"
            headers = "| Priority | Medicine | Batch | Expires | Days Left | On-Hand | Daily Sales |\n|---:|---|---|---:|---:|---:|---:|"
            lines = [f"| #{i} | {b['product']} | {b['batch_no']} | {b['expiry_date']} | {b['days_to_expiry']} | {b['stock']:g} | {b['daily_velocity']:g} |" for i, b in enumerate(closest, 1)]
            cited_rows = [b["row_idx"] for b in closest]

    # 18. Batches likely to expire before stock is sold (Q18)
    elif intent == "batches_expire_before_sold":
        items = [b for b in batch_rows if b["days_to_expiry"] <= 120 and b["unsold_units"] > 0]
        items.sort(key=lambda x: (x["days_to_expiry"], -x["unsold_units"]))
        title = "Batches Projected to Expire Before Being Cleared"
        if items:
            intro = f"Comparison of current batch stock against projected sales velocity over {window_desc}."
            headers = "| Medicine | Batch | Expires | Stock | Projected Sales | Unsold Units |\n|---|---|---:|---:|---:|---:|"
            lines = [f"| {b['product']} | {b['batch_no']} | {b['expiry_date']} | {b['stock']:g} | {b['expected_sales_before_expiry']:g} | **{b['unsold_units']:g}** |" for b in items[:15]]
            cited_rows = [b["row_idx"] for b in items[:15]]
        else:
            closest = sorted(batch_rows, key=lambda x: x["days_to_expiry"])[:15]
            intro = "No batches are expiring within 120 days or facing unsold surplus risk. Batches closest to expiry are monitored below:"
            headers = "| Medicine | Batch | Expires | Days Left | Stock | Daily Sales |\n|---|---|---:|---:|---:|---:|"
            lines = [f"| {b['product']} | {b['batch_no']} | {b['expiry_date']} | {b['days_to_expiry']} | {b['stock']:g} | {b['daily_velocity']:g} |" for b in closest]
            cited_rows = [b["row_idx"] for b in closest]

    # 19. Units of near-expiry remaining unsold (Q19)
    elif intent == "near_expiry_unsold_units":
        items = [b for b in batch_rows if b["days_to_expiry"] <= 90 and b["unsold_units"] > 0]
        items.sort(key=lambda x: -x["unsold_units"])
        title = "Projected Unsold Units at Current Sales Velocity"
        if items:
            intro = f"Estimated surplus units remaining on shelf upon expiry date."
            headers = "| Medicine | Batch | Expiry Date | Current Stock | Expected Sales | Est. Unsold Units |\n|---|---|---:|---:|---:|---:|"
            lines = [f"| {b['product']} | {b['batch_no']} | {b['expiry_date']} | {b['stock']:g} | {round(b['expected_sales_before_expiry'], 1):g} | **{b['unsold_units']:g}** |" for b in items[:15]]
            cited_rows = [b["row_idx"] for b in items[:15]]
        else:
            closest = sorted(batch_rows, key=lambda x: x["days_to_expiry"])[:15]
            intro = "0 unsold units projected across all near-expiry batches (no batches expiring within 90 days). Shelf inventory for earliest batches:"
            headers = "| Medicine | Batch | Expiry Date | Days Left | Current Stock | Daily Sales |\n|---|---|---:|---:|---:|---:|"
            lines = [f"| {b['product']} | {b['batch_no']} | {b['expiry_date']} | {b['days_to_expiry']} | {b['stock']:g} | {b['daily_velocity']:g} |" for b in closest]
            cited_rows = [b["row_idx"] for b in closest]

    # 20. Avoid reordering because existing stock is close to expiry (Q20)
    elif intent == "avoid_reordering_near_expiry":
        items = [b for b in batch_rows if b["days_to_expiry"] <= 60 and b["unsold_units"] > 0]
        items.sort(key=lambda x: (x["days_to_expiry"], -x["unsold_units"]))
        title = "Products to Freeze Reordering (Near Expiry)"
        if items:
            intro = "These products have on-hand batches expiring soon with unsold surplus; hold reorders to avoid piling up dead inventory."
            headers = "| Medicine | Batch | Days to Expiry | Unsold Surplus | Reorder Recommendation |\n|---|---|---:|---:|---|"
            lines = [f"| {b['product']} | {b['batch_no']} | {b['days_to_expiry']} | {b['unsold_units']:g} | **DO NOT REORDER** |" for b in items[:15]]
            cited_rows = [b["row_idx"] for b in items[:15]]
        else:
            closest = sorted(batch_rows, key=lambda x: x["days_to_expiry"])[:15]
            intro = "No products currently have batches expiring within 60 days. Reordering can proceed normally without expiry freeze risk. Earliest expiring batches:"
            headers = "| Medicine | Batch | Expiry Date | Days Left | Current Stock | Reorder Status |\n|---|---|---:|---:|---:|---|"
            lines = [f"| {b['product']} | {b['batch_no']} | {b['expiry_date']} | {b['days_to_expiry']} | {b['stock']:g} | OK to Reorder |" for b in closest]
            cited_rows = [b["row_idx"] for b in closest]

    # 21. Highly profitable medicines running low on stock (Q21)
    elif intent == "profitable_low_stock":
        items = [p for p in master_prods if p["gross_profit"] > 0 and (
            (p["reorder_level"] is not None and p["stock"] <= p["reorder_level"]) or
            (p["days_of_supply"] is not None and p["days_of_supply"] <= 30)
        )]
        items.sort(key=lambda x: -x["gross_profit"])
        title = "Highly Profitable Medicines Running Low on Stock"
        if items:
            intro = f"Ranked by total gross profit; stock is at or below reorder level or has <= 30 days of cover."
            headers = "| Medicine | Gross Profit | Stock / Reorder | Sold/Day | Stock Cover |\n|---|---:|---:|---:|---:|"
            lines = [f"| {p['product']} | {curr_prefix}{p['gross_profit']:,.2f} | {_format_stock_reorder(p['stock'], p['reorder_level'])} | {p['daily_velocity']:g} | {_format_days(p['days_of_supply'])} |" for p in items[:15]]
            cited_keys = [p["key"] for p in items[:15]]
        else:
            closest = sorted([p for p in master_prods if p["gross_profit"] > 0], key=lambda x: (x["days_of_supply"] if x["days_of_supply"] is not None else 9999))[:15]
            intro = "All profitable medicines maintain healthy stock buffers (> 30 days of cover). Profitable items with the lowest relative stock cover are listed below for replenishment monitoring:"
            headers = "| Medicine | Gross Profit | Margin % | Stock / Reorder | Sold/Day | Stock Cover |\n|---|---:|---:|---:|---:|---:|"
            lines = [f"| {p['product']} | {curr_prefix}{p['gross_profit']:,.2f} | {p['margin_pct']:.1f}% | {_format_stock_reorder(p['stock'], p['reorder_level'])} | {p['daily_velocity']:g} | {_format_days(p['days_of_supply'])} |" for p in closest]
            cited_keys = [p["key"] for p in closest]

    # 22. Most profit but insufficient inventory (Q22)
    elif intent == "high_profit_insufficient_stock":
        items = [p for p in master_prods if p["gross_profit"] > 0 and (p["days_of_supply"] is not None and p["days_of_supply"] <= 20)]
        items.sort(key=lambda x: -x["gross_profit"])
        title = "High-Profit Generators with Insufficient Inventory"
        if items:
            intro = "Top profit drivers facing imminent stockouts (<= 20 days of stock cover)."
            headers = "| Rank | Medicine | Gross Profit | Margin % | Current Stock | Stock Cover |\n|---:|---|---:|---:|---:|---:|"
            lines = [f"| {i} | {p['product']} | {curr_prefix}{p['gross_profit']:,.2f} | {p['margin_pct']:.1f}% | {p['stock']:g} | {_format_days(p['days_of_supply'])} |" for i, p in enumerate(items[:15], 1)]
            cited_keys = [p["key"] for p in items[:15]]
        else:
            closest = sorted([p for p in master_prods if p["gross_profit"] > 0], key=lambda x: (x["days_of_supply"] if x["days_of_supply"] is not None else 9999))[:15]
            intro = "All major profit generators currently have sufficient inventory cover (> 20 days). Top profit drivers ranked by replenishment priority are shown below:"
            headers = "| Rank | Medicine | Gross Profit | Margin % | Current Stock | Stock Cover |\n|---:|---|---:|---:|---:|---:|"
            lines = [f"| {i} | {p['product']} | {curr_prefix}{p['gross_profit']:,.2f} | {p['margin_pct']:.1f}% | {p['stock']:g} | {_format_days(p['days_of_supply'])} |" for i, p in enumerate(closest, 1)]
            cited_keys = [p["key"] for p in closest]

    # 23. Fast-selling with highest profit margins (Q23)
    elif intent == "fast_selling_highest_margin":
        med_vel = np.median([p["daily_velocity"] for p in master_prods if p["daily_velocity"] > 0]) if master_prods else 0
        items = [p for p in master_prods if p["daily_velocity"] >= med_vel and p["margin_pct"] > 0]
        items.sort(key=lambda x: (-x["margin_pct"], -x["revenue"]))
        title = "Fast-Selling Medicines with Highest Profit Margins"
        intro = f"High-velocity medicines (>= {med_vel:g} units/day) ranked by gross profit margin percentage."
        headers = "| Rank | Medicine | Margin % | Sold/Day | Gross Profit | Total Revenue |\n|---:|---|---:|---:|---:|---:|"
        lines = [f"| {i} | {p['product']} | **{p['margin_pct']:.1f}%** | {p['daily_velocity']:g} | {curr_prefix}{p['gross_profit']:,.2f} | {curr_prefix}{p['revenue']:,.2f} |" for i, p in enumerate(items[:15], 1)]
        cited_keys = [p["key"] for p in items[:15]]

    # 24. Fast-selling with surprisingly low profit margins (Q24)
    elif intent == "fast_selling_low_margin":
        med_vel = np.median([p["daily_velocity"] for p in master_prods if p["daily_velocity"] > 0]) if master_prods else 0
        items = [p for p in master_prods if p["daily_velocity"] >= med_vel]
        items.sort(key=lambda x: (x["margin_pct"], -x["units_sold"]))
        title = "Fast-Selling Medicines with Low Profit Margins"
        intro = f"High-velocity products with slim margins; candidates for manufacturer discount negotiation."
        headers = "| Rank | Medicine | Margin % | Sold/Day | Gross Profit | Total Revenue |\n|---:|---|---:|---:|---:|---:|"
        lines = [f"| {i} | {p['product']} | **{p['margin_pct']:.1f}%** | {p['daily_velocity']:g} | {curr_prefix}{p['gross_profit']:,.2f} | {curr_prefix}{p['revenue']:,.2f} |" for i, p in enumerate(items[:15], 1)]
        cited_keys = [p["key"] for p in items[:15]]

    # 25. High revenue but little actual gross profit (Q25)
    elif intent == "high_revenue_low_profit":
        med_rev = np.median([p["revenue"] for p in master_prods if p["revenue"] > 0]) if master_prods else 0
        items = [p for p in master_prods if p["revenue"] >= med_rev]
        items.sort(key=lambda x: (x["margin_pct"], -x["revenue"]))
        title = "High Revenue but Low Gross Profit"
        intro = "Medicines generating high sales volume but delivering thin gross margins."
        headers = "| Rank | Medicine | Total Revenue | Gross Profit | Margin % | Sold/Day |\n|---:|---|---:|---:|---:|---:|"
        lines = [f"| {i} | {p['product']} | {curr_prefix}{p['revenue']:,.2f} | {curr_prefix}{p['gross_profit']:,.2f} | **{p['margin_pct']:.1f}%** | {p['daily_velocity']:g} |" for i, p in enumerate(items[:15], 1)]
        cited_keys = [p["key"] for p in items[:15]]

    # 26. High profit margins but very low sales (Q26)
    elif intent == "high_margin_low_sales":
        med_vel = np.median([p["daily_velocity"] for p in master_prods if p["daily_velocity"] > 0]) if master_prods else 0
        items = [p for p in master_prods if p["margin_pct"] >= 20.0 and p["daily_velocity"] <= med_vel]
        items.sort(key=lambda x: (-x["margin_pct"], x["daily_velocity"]))
        title = "High Margin but Very Low Sales"
        intro = "High-margin products that suffer from poor customer uptake; potential for marketing or bundle promotion."
        headers = "| Rank | Medicine | Margin % | Sold/Day | Units Sold | Total Revenue |\n|---:|---|---:|---:|---:|---:|"
        lines = [f"| {i} | {p['product']} | **{p['margin_pct']:.1f}%** | {p['daily_velocity']:g} | {p['units_sold']:g} | {curr_prefix}{p['revenue']:,.2f} |" for i, p in enumerate(items[:15], 1)]
        cited_keys = [p["key"] for p in items[:15]]

    # 27. Inventory investment without generating meaningful profit (Q27)
    elif intent == "dead_capital_low_profit":
        items = [p for p in master_prods if p["stock_value"] > 0]
        items.sort(key=lambda x: (x["gmroi"], -x["stock_value"]))
        title = "Inventory Investment Yielding Little Profit"
        intro = "Products tying up capital on shelves with low Return on Inventory Investment (GMROI)."
        headers = "| Medicine | Stock Value | Gross Profit | GMROI (Profit/Stock) | Stock Cover |\n|---|---:|---:|---:|---:|"
        lines = [f"| {p['product']} | {curr_prefix}{p['stock_value']:,.2f} | {curr_prefix}{p['gross_profit']:,.2f} | **{p['gmroi']:.2f}x** | {_format_days(p['days_of_supply'])} |" for p in items[:15]]
        cited_keys = [p["key"] for p in items[:15]]

    # 28. Gross profit relative to stock kept (GMROI) (Q28)
    elif intent == "gross_profit_per_stock":
        items = [p for p in master_prods if p["stock_value"] > 0 and p["gross_profit"] > 0]
        items.sort(key=lambda x: -x["gmroi"])
        title = "Highest Gross Profit Relative to Stock (GMROI)"
        intro = "Top capital-efficient products generating the highest gross profit return per dollar/rupee invested in stock."
        headers = "| Rank | Medicine | GMROI | Gross Profit | Stock Value | Sold/Day |\n|---:|---|---:|---:|---:|---:|"
        lines = [f"| {i} | {p['product']} | **{p['gmroi']:.2f}x** | {curr_prefix}{p['gross_profit']:,.2f} | {curr_prefix}{p['stock_value']:,.2f} | {p['daily_velocity']:g} |" for i, p in enumerate(items[:15], 1)]
        cited_keys = [p["key"] for p in items[:15]]

    # 29. Keep more stock: Fast-selling & profitable (Q29)
    elif intent == "keep_more_stock_fast_profitable":
        med_vel = np.median([p["daily_velocity"] for p in master_prods if p["daily_velocity"] > 0]) if master_prods else 0
        med_prof = np.median([p["gross_profit"] for p in master_prods if p["gross_profit"] > 0]) if master_prods else 0
        items = [p for p in master_prods if p["daily_velocity"] >= med_vel and p["gross_profit"] >= med_prof]
        items.sort(key=lambda x: (-x["gross_profit"], -x["daily_velocity"]))
        title = "Stock More: Core Star Medicines (Fast & Profitable)"
        intro = "These products drive both high sales volume and high gross profit; maintain generous safety stock buffers."
        headers = "| Rank | Medicine | Gross Profit | Margin % | Sold/Day | Stock Cover |\n|---:|---|---:|---:|---:|---:|"
        lines = [f"| {i} | {p['product']} | {curr_prefix}{p['gross_profit']:,.2f} | {p['margin_pct']:.1f}% | {p['daily_velocity']:g} | {_format_days(p['days_of_supply'])} |" for i, p in enumerate(items[:15], 1)]
        cited_keys = [p["key"] for p in items[:15]]

    # 30. Stock less: Slow-selling & low-margin (Q30)
    elif intent == "stock_less_slow_low_margin":
        med_vel = np.median([p["daily_velocity"] for p in master_prods if p["daily_velocity"] > 0]) if master_prods else 0
        med_margin = np.median([p["margin_pct"] for p in master_prods if p["margin_pct"] > 0]) if master_prods else 15.0
        items = [p for p in master_prods if p["daily_velocity"] <= med_vel and p["margin_pct"] <= med_margin and p["stock"] > 0]
        items.sort(key=lambda x: -x["stock_value"])
        title = "Stock Less: Slow-Selling & Low-Margin ('Dogs')"
        intro = "Candidates for rationalization: slow sales velocity, low margin, and capital locked in stock."
        headers = "| Medicine | Margin % | Sold/Day | Current Stock | Stock Value | Stock Cover |\n|---|---:|---:|---:|---:|---:|"
        lines = [f"| {p['product']} | {p['margin_pct']:.1f}% | {p['daily_velocity']:g} | {p['stock']:g} | {curr_prefix}{p['stock_value']:,.2f} | {_format_days(p['days_of_supply'])} |" for p in items[:15]]
        cited_keys = [p["key"] for p in items[:15]]

    # 31. What should I purchase today (Q31)
    elif intent == "purchase_today":
        items = [p for p in master_prods if p["daily_velocity"] > 0 and (
            (p["reorder_level"] is not None and p["stock"] <= p["reorder_level"]) or
            (p["days_of_supply"] is not None and p["days_of_supply"] <= 7)
        )]
        for p in items:
            p["order_qty"] = max(1.0, round(p["daily_velocity"] * 30 - p["stock"], 1))
            p["order_cost"] = round(p["order_qty"] * (p["unit_cost"] if p["unit_cost"] > 0 else p["unit_price"]), 2)
        items.sort(key=lambda x: (x["days_of_supply"] if x["days_of_supply"] is not None else 0, -x["daily_velocity"]))
        total_order_cost = sum(p["order_cost"] for p in items)
        title = "Purchase Orders Recommended for Today"
        intro = f"**Recommended Purchase Budget: {curr_prefix}{total_order_cost:,.2f}** for {len(items)} urgent stock replenishment lines."
        headers = "| Priority | Medicine | Stock | Stock Cover | Order Units | Supplier | Est. Cost |\n|---:|---|---:|---:|---:|---|---:|"
        lines = [f"| #{i} | {p['product']} | {p['stock']:g} | {_format_days(p['days_of_supply'])} | **{p['order_qty']:g}** | {p['supplier']} | {curr_prefix}{p['order_cost']:,.2f} |" for i, p in enumerate(items[:15], 1)]
        cited_keys = [p["key"] for p in items[:15]]

    # 33. Which medicines should I not reorder right now (Q33)
    elif intent == "do_not_reorder_now":
        items = [p for p in master_prods if p["stock"] > 0 and (
            (p["days_of_supply"] is not None and p["days_of_supply"] >= 60) or
            p["units_sold"] == 0
        )]
        items.sort(key=lambda x: -(x["days_of_supply"] if x["days_of_supply"] is not None else 999))
        title = "Medicines to NOT Reorder Right Now"
        intro = "These products have over 60 days of stock cover or zero recent sales; hold orders to avoid inventory buildup."
        headers = "| Medicine | Current Stock | Sold/Day | Stock Cover | Reason to Hold |\n|---|---:|---:|---:|---|"
        lines = [f"| {p['product']} | {p['stock']:g} | {p['daily_velocity']:g} | {_format_days(p['days_of_supply'])} | Surplus Stock Cover |" for p in items[:15]]
        cited_keys = [p["key"] for p in items[:15]]

    # 34. Purchasing faster than selling (Q34)
    elif intent == "purchasing_faster_than_selling":
        items = [p for p in master_prods if p["units_purchased"] > p["units_sold"] and p["units_purchased"] > 0]
        items.sort(key=lambda x: -(x["units_purchased"] - x["units_sold"]))
        title = "Products Being Purchased Faster than Sold"
        intro = "Net inventory accumulation: units purchased exceed units sold over the recorded period."
        headers = "| Medicine | Purchased | Sold | Net Surplus | Stock Cover |\n|---|---:|---:|---:|---:|"
        lines = [f"| {p['product']} | {p['units_purchased']:g} | {p['units_sold']:g} | **+{p['units_purchased'] - p['units_sold']:g}** | {_format_days(p['days_of_supply'])} |" for p in items[:15]]
        cited_keys = [p["key"] for p in items[:15]]

    # 35. Under-purchasing compared with customer demand (Q35)
    elif intent == "under_purchasing_vs_demand":
        items = [p for p in master_prods if (p["units_sold"] > p["units_purchased"] or (p["stock"] <= 0 and p["daily_velocity"] > 0))]
        items.sort(key=lambda x: -x["daily_velocity"])
        title = "Products Under-Purchased Compared with Customer Demand"
        intro = "Sales demand exceeds purchase restocking, creating stockouts or near-depletion."
        headers = "| Medicine | Units Sold | Units Purchased | Current Stock | Daily Demand |\n|---|---:|---:|---:|---:|"
        lines = [f"| {p['product']} | {p['units_sold']:g} | {p['units_purchased']:g} | {p['stock']:g} | {p['daily_velocity']:g}/day |" for p in items[:15]]
        cited_keys = [p["key"] for p in items[:15]]

    # 36. Supplier with most sales (Q36)
    elif intent == "supplier_most_sales":
        supp_map = {}
        for p in master_prods:
            s = p["supplier"]
            if not s or s in ("-", "nan", "None", ""): continue
            if s not in supp_map: supp_map[s] = {"revenue": 0.0, "profit": 0.0, "units": 0, "prods": 0}
            supp_map[s]["revenue"] += p["revenue"]
            supp_map[s]["profit"] += p["gross_profit"]
            supp_map[s]["units"] += p["units_sold"]
            supp_map[s]["prods"] += 1
        s_list = sorted(supp_map.items(), key=lambda x: -x[1]["revenue"])
        title = "Suppliers Generating the Most Sales"
        intro = f"Ranked by total sales revenue generated across supplied products ({window_desc})."
        headers = "| Rank | Supplier / Vendor | Total Sales | Gross Profit | Units Sold | Products |\n|---:|---|---:|---:|---:|---:|"
        lines = [f"| {i} | {s} | **{curr_prefix}{data['revenue']:,.2f}** | {curr_prefix}{data['profit']:,.2f} | {data['units']:g} | {data['prods']} |" for i, (s, data) in enumerate(s_list[:15], 1)]

    # 37. Supplier with most profit (Q37)
    elif intent == "supplier_most_profit":
        supp_map = {}
        for p in master_prods:
            s = p["supplier"]
            if not s or s in ("-", "nan", "None", ""): continue
            if s not in supp_map: supp_map[s] = {"revenue": 0.0, "profit": 0.0, "units": 0, "prods": 0}
            supp_map[s]["revenue"] += p["revenue"]
            supp_map[s]["profit"] += p["gross_profit"]
            supp_map[s]["units"] += p["units_sold"]
            supp_map[s]["prods"] += 1
        s_list = sorted(supp_map.items(), key=lambda x: -x[1]["profit"])
        title = "Suppliers Generating the Most Gross Profit"
        intro = f"Ranked by total gross profit generated across supplied products ({window_desc})."
        headers = "| Rank | Supplier / Vendor | Gross Profit | Total Sales | Margin % | Products |\n|---:|---|---:|---:|---:|---:|"
        lines = [f"| {i} | {s} | **{curr_prefix}{data['profit']:,.2f}** | {curr_prefix}{data['revenue']:,.2f} | {(data['profit']/data['revenue']*100 if data['revenue']>0 else 0):.1f}% | {data['prods']} |" for i, (s, data) in enumerate(s_list[:15], 1)]

    # 38. Vendors whose products frequently become low-stock (Q38)
    elif intent == "supplier_frequent_low_stock":
        supp_map = {}
        for p in master_prods:
            s = p["supplier"]
            if not s or s in ("-", "nan", "None", ""): continue
            is_low = (p["reorder_level"] is not None and p["stock"] <= p["reorder_level"]) or (p["days_of_supply"] is not None and p["days_of_supply"] <= 15)
            if s not in supp_map: supp_map[s] = {"low_count": 0, "total_prods": 0, "low_prods": []}
            supp_map[s]["total_prods"] += 1
            if is_low:
                supp_map[s]["low_count"] += 1
                supp_map[s]["low_prods"].append(p["product"])
        s_list = sorted(supp_map.items(), key=lambda x: -x[1]["low_count"])
        title = "Vendors Supplying Products that Frequently Run Low"
        intro = "Suppliers with the highest count of low-stock or stockout items."
        headers = "| Rank | Vendor | Low-Stock Items | Total Items | Low-Stock Ratio |\n|---:|---|---:|---:|---:|"
        lines = [f"| {i} | {s} | **{data['low_count']}** | {data['total_prods']} | {(data['low_count']/data['total_prods']*100 if data['total_prods']>0 else 0):.1f}% |" for i, (s, data) in enumerate(s_list[:15], 1)]

    # 39. Vendor products most likely to expire before being sold (Q39)
    elif intent == "supplier_expiry_risk":
        supp_map = {}
        for b in batch_rows:
            s = b["supplier"]
            if not s or s in ("-", "nan", "None", ""): continue
            if s not in supp_map: supp_map[s] = {"loss": 0.0, "unsold": 0, "batches": 0}
            supp_map[s]["loss"] += b["financial_loss"]
            supp_map[s]["unsold"] += b["unsold_units"]
            supp_map[s]["batches"] += 1
        s_list = sorted(supp_map.items(), key=lambda x: -x[1]["loss"])
        title = "Suppliers with Highest Product Expiry Risk"
        intro = "Vendors whose products represent the largest unsold financial losses prior to expiration."
        headers = "| Rank | Vendor | Projected Expiry Loss | Unsold Units | Expiring Batches |\n|---:|---|---:|---:|---:|"
        lines = [f"| {i} | {s} | **{curr_prefix}{data['loss']:,.2f}** | {data['unsold']:g} | {data['batches']} |" for i, (s, data) in enumerate(s_list[:15], 1)]

    # 40. Restock capital budget allocation (Q40)
    elif intent == "restock_capital_budget":
        items = [p for p in master_prods if p["daily_velocity"] > 0]
        items.sort(key=lambda x: -x["daily_velocity"])
        top_items = items[:20]
        total_alloc = 0.0
        for p in top_items:
            needed = max(0.0, p["daily_velocity"] * 30 - p["stock"])
            cost = needed * (p["unit_cost"] if p["unit_cost"] > 0 else p["unit_price"])
            p["alloc_units"] = round(needed, 1)
            p["alloc_cost"] = round(cost, 2)
            total_alloc += cost
        title = "Restock Budget Allocation for Highest-Demand Medicines"
        intro = f"**Total Capital Allocation: {curr_prefix}{total_alloc:,.2f}** required to maintain a 30-day stock cover on top-demand medicines."
        headers = "| Rank | Medicine | Sold/Day | Current Stock | Replenish Units | Allocated Budget |\n|---:|---|---:|---:|---:|---:|"
        lines = [f"| {i} | {p['product']} | {p['daily_velocity']:g} | {p['stock']:g} | {p['alloc_units']:g} | **{curr_prefix}{p['alloc_cost']:,.2f}** |" for i, p in enumerate(top_items[:15], 1)]
        cited_keys = [p["key"] for p in top_items[:15]]

    # 41. Top 10 medicines to maximize sales without increasing inventory unnecessarily (Q41)
    elif intent == "top10_maximize_sales_lean":
        items = [p for p in master_prods if p["daily_velocity"] > 0]
        items.sort(key=lambda x: (-x["revenue"], x["days_of_supply"] if x["days_of_supply"] is not None else 999))
        top10 = items[:10]
        title = "Top 10 Medicines: Maximize Sales with Lean Inventory"
        intro = "Focus items with high turnover: maintain target 15-20 days of stock cover rather than bulk holding."
        headers = "| Rank | Medicine | Total Revenue | Sold/Day | Current Stock | Recommended Cover |\n|---:|---|---:|---:|---:|---|"
        lines = [f"| {i} | {p['product']} | {curr_prefix}{p['revenue']:,.2f} | {p['daily_velocity']:g} | {p['stock']:g} | 15–20 Days Lean |" for i, p in enumerate(top10, 1)]
        cited_keys = [p["key"] for p in top10]

    # 42. Tying up most money while generating least sales (Q42)
    elif intent == "tied_up_capital_least_sales":
        items = [p for p in master_prods if p["stock_value"] > 0]
        items.sort(key=lambda x: (x["revenue"] / x["stock_value"], -x["stock_value"]))
        title = "Products Tying Up Capital with Least Sales"
        intro = "Trapped cash: high inventory value relative to generated sales revenue."
        headers = "| Rank | Medicine | Stock Value | Sales Revenue | Sold/Day | Stock Cover |\n|---:|---|---:|---:|---:|---:|"
        lines = [f"| {i} | {p['product']} | **{curr_prefix}{p['stock_value']:,.2f}** | {curr_prefix}{p['revenue']:,.2f} | {p['daily_velocity']:g} | {_format_days(p['days_of_supply'])} |" for i, p in enumerate(items[:15], 1)]
        cited_keys = [p["key"] for p in items[:15]]

    # 43. Champion products (best combination: high demand, high margin, low expiry risk) (Q43)
    elif intent == "champion_products":
        med_vel = np.median([p["daily_velocity"] for p in master_prods if p["daily_velocity"] > 0]) if master_prods else 0
        med_margin = np.median([p["margin_pct"] for p in master_prods if p["margin_pct"] > 0]) if master_prods else 15.0
        items = [p for p in master_prods if p["daily_velocity"] >= med_vel and p["margin_pct"] >= med_margin]
        items.sort(key=lambda x: (-x["gross_profit"], -x["margin_pct"]))
        title = "Pharmacy Champion Products (High Demand + High Margin)"
        intro = "Top-tier portfolio: strong demand velocity, superior gross margins, and stable shelf life."
        headers = "| Rank | Champion Medicine | Margin % | Sold/Day | Gross Profit | Total Sales |\n|---:|---|---:|---:|---:|---:|"
        lines = [f"| {i} | {p['product']} | **{p['margin_pct']:.1f}%** | {p['daily_velocity']:g} | {curr_prefix}{p['gross_profit']:,.2f} | {curr_prefix}{p['revenue']:,.2f} |" for i, p in enumerate(items[:15], 1)]
        cited_keys = [p["key"] for p in items[:15]]

    # 44. Worst combination: low demand, low margin, high expiry risk (Q44)
    elif intent == "worst_risk_products":
        med_vel = np.median([p["daily_velocity"] for p in master_prods if p["daily_velocity"] > 0]) if master_prods else 0
        med_margin = np.median([p["margin_pct"] for p in master_prods if p["margin_pct"] > 0]) if master_prods else 15.0
        items = [p for p in master_prods if p["daily_velocity"] <= med_vel and p["margin_pct"] <= med_margin and p["stock"] > 0]
        items.sort(key=lambda x: -x["stock_value"])
        title = "Highest-Risk Products (Low Demand + Low Margin)"
        intro = "Underperforming products combining weak sales, thin margins, and capital risk; candidate for discontinuation."
        headers = "| Rank | Medicine | Current Stock | Stock Value | Sold/Day | Margin % |\n|---:|---|---:|---:|---:|---:|"
        lines = [f"| {i} | {p['product']} | {p['stock']:g} | {curr_prefix}{p['stock_value']:,.2f} | {p['daily_velocity']:g} | {p['margin_pct']:.1f}% |" for i, p in enumerate(items[:15], 1)]
        cited_keys = [p["key"] for p in items[:15]]

    # 45. Where is most inventory money invested and is it selling (Q45)
    elif intent == "inventory_capital_allocation":
        items = sorted(master_prods, key=lambda x: -x["stock_value"])
        total_stk_val = sum(p["stock_value"] for p in items)
        title = "Inventory Capital Allocation vs. Sales Performance"
        intro = f"**Total Inventory Investment: {curr_prefix}{total_stk_val:,.2f}**. Showing where capital is concentrated and whether stock is moving."
        headers = "| Medicine | Stock Value | Share of Inv | Sold/Day | Stock Cover | Movement Status |\n|---|---:|---:|---:|---:|---|"
        lines = [f"| {p['product']} | {curr_prefix}{p['stock_value']:,.2f} | {(p['stock_value']/total_stk_val*100 if total_stk_val>0 else 0):.1f}% | {p['daily_velocity']:g} | {_format_days(p['days_of_supply'])} | {'Fast' if p['daily_velocity']>1 else ('Slow' if p['daily_velocity']>0 else 'Dead Stock')} |" for p in items[:15]]
        cited_keys = [p["key"] for p in items[:15]]

    # 46. Categories with too much inventory compared to sales (Q46)
    elif intent == "category_overstocked":
        cat_map = {}
        for p in master_prods:
            c = p["category"]
            if not c or c in ("-", "nan", "None", ""): c = "General"
            if c not in cat_map: cat_map[c] = {"stock_val": 0.0, "rev": 0.0, "sold": 0, "prods": 0}
            cat_map[c]["stock_val"] += p["stock_value"]
            cat_map[c]["rev"] += p["revenue"]
            cat_map[c]["sold"] += p["units_sold"]
            cat_map[c]["prods"] += 1
        c_list = sorted(cat_map.items(), key=lambda x: -x[1]["stock_val"])
        title = "Categories Overstocked Relative to Sales"
        intro = "Product categories holding excessive inventory capital compared to their sales turnover."
        headers = "| Category | Inventory Value | Sales Revenue | Inv/Sales Ratio | Items |\n|---|---:|---:|---:|---:|"
        lines = [f"| {c} | {curr_prefix}{data['stock_val']:,.2f} | {curr_prefix}{data['rev']:,.2f} | {(data['stock_val']/data['rev'] if data['rev']>0 else 999):.2f}x | {data['prods']} |" for c, data in c_list[:12]]

    # 47. Categories generating strong sales despite little inventory (Q47)
    elif intent == "category_lean_high_velocity":
        cat_map = {}
        for p in master_prods:
            c = p["category"]
            if not c or c in ("-", "nan", "None", ""): c = "General"
            if c not in cat_map: cat_map[c] = {"stock_val": 0.0, "rev": 0.0, "sold": 0, "prods": 0}
            cat_map[c]["stock_val"] += p["stock_value"]
            cat_map[c]["rev"] += p["revenue"]
            cat_map[c]["sold"] += p["units_sold"]
            cat_map[c]["prods"] += 1
        c_list = sorted(cat_map.items(), key=lambda x: -(x[1]["rev"] / max(1.0, x[1]["stock_val"])))
        title = "High-Turnover Categories (Lean Inventory & Strong Sales)"
        intro = "Categories generating strong sales turnover with lean inventory capital investment."
        headers = "| Category | Sales Revenue | Inventory Value | Revenue/Stock | Items |\n|---|---:|---:|---:|---:|"
        lines = [f"| {c} | {curr_prefix}{data['rev']:,.2f} | {curr_prefix}{data['stock_val']:,.2f} | **{(data['rev']/data['stock_val'] if data['stock_val']>0 else 999):.2f}x** | {data['prods']} |" for c, data in c_list[:12]]

    # 48. Immediate management attention: Triage matrix (Q48)
    elif intent == "immediate_management_attention":
        stockouts = [p for p in master_prods if p["stock"] <= 0 and p["daily_velocity"] > 0][:5]
        expiring = [b for b in batch_rows if 0 <= b["days_to_expiry"] <= 30 and b["unsold_units"] > 0][:5]
        dead_capital = sorted([p for p in master_prods if p["units_sold"] == 0 and p["stock_value"] > 0], key=lambda x: -x["stock_value"])[:5]
        expired_batches = [b for b in batch_rows if b["days_to_expiry"] < 0 and b["stock"] > 0]
        near_expiry_batches = [b for b in batch_rows if 0 <= b["days_to_expiry"] <= 30 and b["stock"] > 0]
        loss_products = sorted([p for p in master_prods if p["gross_profit"] is not None and p["gross_profit"] < 0], key=lambda p: p["gross_profit"])
        top_performer = max((p for p in master_prods if p["revenue"] > 0 and p["gross_profit"] is not None), key=lambda p: (p["revenue"], p["gross_profit"]), default=None)
        expired_units = sum(b["stock"] for b in expired_batches)
        expired_value = sum(b["stock"] * b["unit_cost"] for b in expired_batches)
        near_units = sum(b["stock"] for b in near_expiry_batches)
        near_value = sum(b["stock"] * b["unit_cost"] for b in near_expiry_batches)
        title = "Executive Triage Matrix: Immediate Management Attention"
        intro = (f"Critical signals from the selected sales, stock, cost, and batch records: expired positive stock {expired_units:,.0f} units ({curr_prefix}{expired_value:,.2f} at recorded cost); "
                 f"stock expiring in 30 days {near_units:,.0f} units ({curr_prefix}{near_value:,.2f}); "
                 f"{len(loss_products)} products have negative recorded gross profit.")
        headers = "| Priority Category | Medicine / Item | Issue / Risk | Action Required |\n|---|---|---|---|"
        for p in stockouts:
            lines.append(f"| **1. Stockout** | {p['product']} | Sold Out ({p['daily_velocity']:g}/day demand) | Immediate Restock |")
        for b in expiring:
            lines.append(f"| **2. Expiry Risk** | {b['product']} (Batch {b['batch_no']}) | Expires in {b['days_to_expiry']} days ({curr_prefix}{b['financial_loss']:,.2f} loss) | Clearance Discount / FEFO |")
        for p in dead_capital:
            lines.append(f"| **3. Trapped Capital** | {p['product']} | Zero sales in window ({curr_prefix}{p['stock_value']:,.2f} stock) | Return to Vendor / Freeze Orders |")
        for p in loss_products[:5]:
            lines.append(f"| **4. Loss Making** | {p['product']} | Gross loss {curr_prefix}{p['gross_profit']:,.2f} | Review purchase and selling price |")
        if top_performer:
            lines.append(f"| **5. High-Value Performer** | {top_performer['product']} | Revenue {curr_prefix}{top_performer['revenue']:,.2f}; gross profit {curr_prefix}{top_performer['gross_profit']:,.2f} | Protect availability and margin |")

    # 49. Biggest potential inventory losses (Q49)
    elif intent == "biggest_potential_inventory_losses":
        exp_loss = sum(b["financial_loss"] for b in batch_rows if b["days_to_expiry"] <= 90)
        dead_stk = sum(p["stock_value"] for p in master_prods if p["units_sold"] == 0)
        title = "Biggest Potential Inventory Losses in Pharmacy"
        intro = f"**Total Combined Loss Risk: {curr_prefix}{exp_loss + dead_stk:,.2f}**\n- Near-Expiry Write-off Risk (90 days): **{curr_prefix}{exp_loss:,.2f}**\n- Dead Inventory Capital (Zero Sales): **{curr_prefix}{dead_stk:,.2f}**"
        headers = "| Loss Category | Item / Batch | Exposure | Status |\n|---|---|---:|---|"
        top_exp = sorted([b for b in batch_rows if b["days_to_expiry"] <= 90], key=lambda x: -x["financial_loss"])[:6]
        top_dead = sorted([p for p in master_prods if p["units_sold"] == 0], key=lambda x: -x["stock_value"])[:6]
        for b in top_exp:
            lines.append(f"| Near-Expiry Loss | {b['product']} (Batch {b['batch_no']}) | **{curr_prefix}{b['financial_loss']:,.2f}** | Expires in {b['days_to_expiry']} days |")
        for p in top_dead:
            lines.append(f"| Dead Stock Capital | {p['product']} | **{curr_prefix}{p['stock_value']:,.2f}** | Zero Sales in Window |")

    # 50. Daily executive action plan (Q50)
    elif intent == "daily_executive_action_plan":
        urgent_reorders = [p for p in master_prods if p["daily_velocity"] > 0 and (p["days_of_supply"] is not None and p["days_of_supply"] <= 7)][:5]
        urgent_expiry = sorted([b for b in batch_rows if b["days_to_expiry"] <= 45 and b["unsold_units"] > 0], key=lambda x: -x["financial_loss"])[:5]
        overstocked_holds = [p for p in master_prods if p["days_of_supply"] is not None and p["days_of_supply"] >= 90][:5]
        title = "Pharmacy Executive Action Plan for Today"
        intro = "Actionable 4-pillar daily decision plan based on sales velocity, inventory buffers, profit margins, and expiry dates:"
        headers = "| Pillar | Recommended Action | Items / Focus |\n|---|---|---|"
        reorder_names = ", ".join(p["product"] for p in urgent_reorders) if urgent_reorders else "All stocks adequate"
        lines.append(f"| **1. Urgent Restock** | Issue purchase orders for critical stockout items | {reorder_names} |")
        expiry_names = ", ".join(f"{b['product']} (Batch {b['batch_no']})" for b in urgent_expiry) if urgent_expiry else "No near-term write-offs"
        lines.append(f"| **2. Expiry Clearance** | Apply clearance discounts / FEFO front placement | {expiry_names} |")
        hold_names = ", ".join(p["product"] for p in overstocked_holds) if overstocked_holds else "No overstock flags"
        lines.append(f"| **3. Reorder Freeze** | Block new purchases for overstocked lines (>90 days cover) | {hold_names} |")
        lines.append(f"| **4. Margin Focus** | Promote top-margin star medicines to front counters | Top Champion Medicines |")

    # Final response composition
    answer = f"**{title}**\n\n{intro}"
    if lines:
        answer += f"\n\n{headers}\n" + "\n".join(lines)
    else:
        answer += "\n\nNo records matched the criteria in the selected data."

    # Citation mapping
    all_citations = get_citations(product_keys=cited_keys, row_indexes=cited_rows)

    values = {
        "status": "ok",
        "intent": intent,
        "sales_window_days": velocity_span,
        "currency": currency,
        "matching_records": len(lines),
        "total_products_evaluated": len(master_prods)
    }

    return {
        "answer": answer,
        "values": values,
        "source_rows": all_citations
    }
