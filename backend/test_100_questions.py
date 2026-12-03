"""Comprehensive test runner for the 100 pharmacy questions on Asaan POS consolidated database."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

BACKEND_DIR = Path(r"c:\Users\User\Downloads\llm-Konnect-3\llm-Konnect\backend")
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.ingestion.registry import file_registry
from app.analytics.fine_tuned_chat import answer

QUESTIONS = [
    # Sales and revenue (1-15)
    (1, "Sales and revenue", "What are my total sales?"),
    (2, "Sales and revenue", "What were my total sales today?"),
    (3, "Sales and revenue", "What were my total sales this week?"),
    (4, "Sales and revenue", "What were my total sales this month?"),
    (5, "Sales and revenue", "How many transactions have been made?"),
    (6, "Sales and revenue", "What is my average transaction value?"),
    (7, "Sales and revenue", "Which day had the highest sales?"),
    (8, "Sales and revenue", "Which day had the lowest sales?"),
    (9, "Sales and revenue", "Show my daily sales trend."),
    (10, "Sales and revenue", "How much money have I received from customers?"),
    (11, "Sales and revenue", "How much money is still due from customers?"),
    (12, "Sales and revenue", "What percentage of sales has been paid?"),
    (13, "Sales and revenue", "How much discount have I given in total?"),
    (14, "Sales and revenue", "How much tax have I collected?"),
    (15, "Sales and revenue", "What are my cash sales versus non-cash sales?"),

    # Product performance (16-30)
    (16, "Product performance", "Which product generated the most revenue?"),
    (17, "Product performance", "Which product sold the most units?"),
    (18, "Product performance", "What are my top 10 best-selling products?"),
    (19, "Product performance", "What are my 10 worst-selling products?"),
    (20, "Product performance", "Which products have never been sold?"),
    (21, "Product performance", "Which products sell frequently?"),
    (22, "Product performance", "Which products generate the highest sales value?"),
    (23, "Product performance", "Which product has the highest selling price?"),
    (24, "Product performance", "Which product has the lowest selling price?"),
    (25, "Product performance", "How many units of each product have been sold?"),
    (26, "Product performance", "Which category sells the most?"),
    (27, "Product performance", "Which category generates the most revenue?"),
    (28, "Product performance", "Which products are being returned most often?"),
    (29, "Product performance", "How many returned items do I have?"),
    (30, "Product performance", "Which products receive the largest discounts?"),

    # Profit and margins (31-45)
    (31, "Profit and margins", "What is my estimated gross profit?"),
    (32, "Profit and margins", "Which product generated the highest gross profit?"),
    (33, "Profit and margins", "What are my top 10 most profitable products?"),
    (34, "Profit and margins", "Which products have the lowest profit margins?"),
    (35, "Profit and margins", "Which products are being sold at a loss?"),
    (36, "Profit and margins", "What is the profit margin for each product?"),
    (37, "Profit and margins", "How much profit did I make today?"),
    (38, "Profit and margins", "How much profit did I make this month?"),
    (39, "Profit and margins", "Which category generates the highest profit?"),
    (40, "Profit and margins", "How much potential profit am I losing through discounts?"),
    (41, "Profit and margins", "Which high-revenue products have low profit margins?"),
    (42, "Profit and margins", "Which low-volume products have high profit margins?"),
    (43, "Profit and margins", "What is my average profit per transaction?"),
    (44, "Profit and margins", "How much gross profit did my top 10 products generate?"),
    (45, "Profit and margins", "Are any products selling below their purchase price?"),

    # Current inventory (46-60)
    (46, "Current inventory", "How many products are currently in stock?"),
    (47, "Current inventory", "What is the total quantity of inventory available?"),
    (48, "Current inventory", "Which products are currently out of stock?"),
    (49, "Current inventory", "Which products have low stock?"),
    (50, "Current inventory", "Which products are below their reorder level?"),
    (51, "Current inventory", "Which products need to be reordered now?"),
    (52, "Current inventory", "How much should I reorder for each low-stock product?"),
    (53, "Current inventory", "Which product has the highest stock quantity?"),
    (54, "Current inventory", "Show me the current stock of each product."),
    (55, "Current inventory", "What is the current stock of Panadol?"),
    (56, "Current inventory", "What batches are available for Panadol?"),
    (57, "Current inventory", "Where is Panadol stored?"),
    (58, "Current inventory", "Which inventory items are hidden from the POS?"),
    (59, "Current inventory", "What is the total purchase value of my current inventory?"),
    (60, "Current inventory", "What is the total retail value of my current inventory?"),

    # Expiry and batch management (61-75)
    (61, "Expiry and batch management", "Which medicines have already expired?"),
    (62, "Expiry and batch management", "Which medicines will expire in the next 30 days?"),
    (63, "Expiry and batch management", "Which medicines will expire in the next 60 days?"),
    (64, "Expiry and batch management", "Which medicines will expire in the next 90 days?"),
    (65, "Expiry and batch management", "Which batches are expiring soon?"),
    (66, "Expiry and batch management", "How many units are at risk of expiring?"),
    (67, "Expiry and batch management", "What is the purchase value of stock expiring in the next 30 days?"),
    (68, "Expiry and batch management", "What is the retail value of stock expiring in the next 30 days?"),
    (69, "Expiry and batch management", "Which product has the largest quantity of near-expiry stock?"),
    (70, "Expiry and batch management", "Which expensive medicines are close to expiry?"),
    (71, "Expiry and batch management", "Which near-expiry products are selling slowly?"),
    (72, "Expiry and batch management", "Which near-expiry products should I prioritize selling?"),
    (73, "Expiry and batch management", "Do I have multiple batches of the same medicine with different expiry dates?"),
    (74, "Expiry and batch management", "Which batch of Panadol should be sold first?"),
    (75, "Expiry and batch management", "Show me products that have expired but still have positive stock."),

    # Sales + inventory intelligence (76-95)
    (76, "Sales + inventory intelligence", "Which best-selling products are currently low in stock?"),
    (77, "Sales + inventory intelligence", "Which high-demand medicines should I reorder?"),
    (78, "Sales + inventory intelligence", "Which products have high stock but low sales?"),
    (79, "Sales + inventory intelligence", "Which products have low stock but high sales?"),
    (80, "Sales + inventory intelligence", "Which products are overstocked?"),
    (81, "Sales + inventory intelligence", "Which products are understocked?"),
    (82, "Sales + inventory intelligence", "Which products are not selling but occupying inventory?"),
    (83, "Sales + inventory intelligence", "Which products are selling quickly enough that they may run out soon?"),
    (84, "Sales + inventory intelligence", "Based on recent sales, which products should I reorder first?"),
    (85, "Sales + inventory intelligence", "Which products have the highest sales relative to their current stock?"),
    (86, "Sales + inventory intelligence", "Which products have large inventory quantities but very little sales activity?"),
    (87, "Sales + inventory intelligence", "Which products should I avoid ordering more of?"),
    (88, "Sales + inventory intelligence", "Which near-expiry products also have poor sales?"),
    (89, "Sales + inventory intelligence", "Which products are both profitable and fast-selling?"),
    (90, "Sales + inventory intelligence", "Which products are fast-selling but have low profit margins?"),
    (91, "Sales + inventory intelligence", "Which products have high margins but poor sales?"),
    (92, "Sales + inventory intelligence", "Which products contribute most to both revenue and profit?"),
    (93, "Sales + inventory intelligence", "Which products have stock available but no recorded sales?"),
    (94, "Sales + inventory intelligence", "Which categories are tying up the most money in inventory?"),
    (95, "Sales + inventory intelligence", "Which products have the greatest risk of stockout based on sales and available quantity?"),

    # Vendor, purchasing and business decisions (96-100)
    (96, "Vendor, purchasing and business decisions", "Which vendor supplies the most products?"),
    (97, "Vendor, purchasing and business decisions", "How much have I purchased from each vendor?"),
    (98, "Vendor, purchasing and business decisions", "How much do I owe my vendors?"),
    (99, "Vendor, purchasing and business decisions", "Which vendor supplies my best-selling products?"),
    (100, "Vendor, purchasing and business decisions", "Based on sales, inventory, expiry, and profitability, which products need my attention right now?"),

    # Prioritized FYP Demo Multi-table Intelligence Questions
    (101, "FYP Priority Multi-Table", "Which medicines are selling quickly, are currently below their reorder level, and should be reordered first?"),
    (102, "FYP Priority Multi-Table", "Which medicines will expire in the next 60 days and are selling too slowly to clear the remaining stock?"),
    (103, "FYP Priority Multi-Table", "Which products are my most profitable but are at risk of going out of stock?"),
]

def main():
    files = file_registry.list_files()
    asaan_fids = [f.file_id for f in files if (f.file_path or '').startswith('sql://inventory/') or (f.file_path or '').startswith('sql://sales/')]
    print(f"Loaded {len(asaan_fids)} Asaan POS consolidated tables.")

    results = []
    out_file = Path(r"c:\Users\User\Downloads\llm-Konnect-3\model-data\v12_training_package\100_questions_test_results.json")

    for qid, cat, q in QUESTIONS:
        req = SimpleNamespace(file_ids=asaan_fids, source_files=None, domain='pharmacy', session_id=f'test-100-{qid}')
        try:
            res = answer(q, req)
            ans = res.get('answer', '')
            val = res.get('values', {})
            status = val.get('status', 'unknown')
            raw_plan = val.get('raw_plan')
            rep_plan = val.get('repaired_plan')
            exe_plan = val.get('execution_plan')

            results.append({
                "id": qid,
                "category": cat,
                "question": q,
                "status": status,
                "answer_snippet": ans[:200] if ans else "",
                "raw_plan": raw_plan,
                "repaired_plan": rep_plan,
                "execution_plan": exe_plan,
                "values": {k: v for k, v in val.items() if k not in {'raw_plan', 'repaired_plan', 'execution_plan', 'sources', 'provenance'}}
            })
            print(f"[{qid:03d}/103] [{cat}] {status.upper()}: {q[:50]}", flush=True)
        except Exception as e:
            results.append({
                "id": qid,
                "category": cat,
                "question": q,
                "status": "exception",
                "error": str(e),
            })
            print(f"[{qid:03d}/103] [{cat}] EXCEPTION: {q[:50]} -> {e}")

    out_file.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nWrote full benchmark results to {out_file}")

if __name__ == "__main__":
    main()
