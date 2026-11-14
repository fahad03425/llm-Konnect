"""Independent SQL checks on the original read-only databases. No model SQL."""
import argparse,hashlib,json,sys,math
from datetime import date
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
from app.analytics.asaan_pos import read_snapshot
from training.roman_urdu_planner.asaan_pos.executor import execute

def verify(paths,today):
    checks=[]
    with read_snapshot(paths) as (tables,conn,aliases):
        def check(name,calc,sql,params=(),extract=lambda x:x,**kwargs):
            actual=extract(execute(calc,tables,today=today,**kwargs))
            rows=conn.execute(sql,params).fetchall()
            expected=rows[0][0] if len(rows)==1 and len(rows[0])==1 else {str(r[0]):r[1] for r in rows}
            if isinstance(actual,dict): passed=set(actual)==set(expected) and all(math.isclose(actual[k],expected[k],rel_tol=1e-10,abs_tol=.005) for k in actual)
            else: passed=math.isclose(actual,expected,rel_tol=1e-10,abs_tol=.005)
            checks.append(dict(name=name,passed=passed,actual=actual,expected=expected,reference_sql=sql))
        s=aliases['sales'];i=aliases['inventory']
        for period,condition,params in [
            ('all_available','1=1',()),('today','date(TIME_STAMP)=?',(today.isoformat(),)),
            ('current_month',"date(TIME_STAMP) BETWEEN date(?,'start of month') AND date(?)",(today.isoformat(),today.isoformat())),
            ('previous_calendar_month',"date(TIME_STAMP) BETWEEN date(?,'start of month','-1 month') AND date(?,'start of month','-1 day')",(today.isoformat(),today.isoformat())),
            ('last_n_days',"date(TIME_STAMP) BETWEEN date(?,'-29 days') AND date(?)",(today.isoformat(),today.isoformat()))]:
            for calc,expr in [('sales.invoice_total','COALESCE(SUM(GRAND_TOTAL),0)'),('sales.invoice_count','COUNT(DISTINCT ID)')]:
                check(calc+':'+period,calc,f'SELECT {expr} FROM {s}.tbl_21 WHERE {condition}',params,period=period,days=30 if period=='last_n_days' else None)
        check('daily invoice totals','sales.invoice_total',f'SELECT date(TIME_STAMP),SUM(GRAND_TOTAL) FROM {s}.tbl_21 GROUP BY date(TIME_STAMP)',group_by=[dict(table='sales.tbl_21',field='TIME_STAMP')],extract=lambda rows:{r['TIME_STAMP']:r['value'] for r in rows})
        for calc,table,field in [('balances.customer','tbl_8','BALANCE'),('balances.supplier','tbl_5','BALANCE'),('expenses.total','tbl_17','AMOUNT'),('purchases.order_total','tbl_14','TOTAL')]:
            check(calc,calc,f'SELECT COALESCE(SUM({field}),0) FROM {i}.{table}')
        for calc,op in [('inventory.below_reorder_batch_count','<'),('inventory.at_or_below_reorder_batch_count','<=')]:
            check(calc,calc,f'SELECT COUNT(DISTINCT ID) FROM {i}.tbl_10 WHERE QUANTITY {op} REORDER_LEVEL')
            check(calc+':product',calc,f'SELECT p.NAME,COUNT(DISTINCT b.ID) FROM {i}.tbl_10 b JOIN {i}.tbl_3 p ON p.ID=b.PRODUCT_ID WHERE b.QUANTITY {op} b.REORDER_LEVEL GROUP BY p.NAME',group_by=[dict(table='inventory.tbl_3',field='NAME')],extract=lambda rows:{r['NAME']:r['count'] for r in rows})
        check('expired batches','inventory.expired_batch_count',f'SELECT COUNT(DISTINCT ID) FROM {i}.tbl_10 WHERE date(EXPIRY_DATE)<date(?)',(today.isoformat(),))
        check('expiry next 30 days','inventory.near_expiry_batch_count',f"SELECT COUNT(DISTINCT ID) FROM {i}.tbl_10 WHERE date(EXPIRY_DATE) BETWEEN date(?) AND date(?,'+30 days')",(today.isoformat(),today.isoformat()),period='next_n_days',days=30)
        check('expiry next calendar month','inventory.near_expiry_batch_count',f"SELECT COUNT(DISTINCT ID) FROM {i}.tbl_10 WHERE date(EXPIRY_DATE) BETWEEN date(?,'start of month','+1 month') AND date(?,'start of month','+2 months','-1 day')",(today.isoformat(),today.isoformat()),period='next_calendar_month')
        for calc,price in [('inventory.value_at_purchase_cost','PURCHASE_PRICE'),('inventory.estimated_sale_value','SALE_PRICE')]:
            check(calc,calc,f'SELECT SUM(b.QUANTITY*b.{price}+b.SUB_ITEMS*b.{price}/p.ITEMS_PER_UNIT) FROM {i}.tbl_10 b JOIN {i}.tbl_3 p ON p.ID=b.PRODUCT_ID WHERE COALESCE(p.SERVICE_ITEM,0)=0',extract=lambda r:r['total'])
        for calc,price in [('inventory.value_at_purchase_cost','PURCHASE_PRICE'),('inventory.estimated_sale_value','SALE_PRICE')]:
            check(calc+':category',calc,f'SELECT c.NAME,SUM(b.QUANTITY*b.{price}+b.SUB_ITEMS*b.{price}/p.ITEMS_PER_UNIT) FROM {i}.tbl_10 b JOIN {i}.tbl_3 p ON p.ID=b.PRODUCT_ID JOIN {i}.tbl_2 c ON c.ID=p.CATEGORY_ID WHERE COALESCE(p.SERVICE_ITEM,0)=0 GROUP BY c.NAME',group_by=[dict(table='inventory.tbl_2',field='NAME')],extract=lambda r:{x['NAME']:x['value'] for x in r['details']})
        check('sales line subtotal','sales.line_subtotal',f'SELECT SUM(l.SUB_TOTAL) FROM {s}.tbl_22 l JOIN {s}.tbl_21 h ON h.ID=l.TRANSACTION_ID')
    return dict(as_of=today.isoformat(),checks=checks,passed=sum(c['passed'] for c in checks),total=len(checks))

def main():
    a=argparse.ArgumentParser();a.add_argument('--sales',required=True);a.add_argument('--inventory',required=True);a.add_argument('--as-of',default=date.today().isoformat());a.add_argument('--output',required=True);args=a.parse_args()
    paths=dict(sales=args.sales,inventory=args.inventory)
    before={k:hashlib.sha256(Path(v).read_bytes()).hexdigest() for k,v in paths.items()}
    report=verify(paths,date.fromisoformat(args.as_of));after={k:hashlib.sha256(Path(v).read_bytes()).hexdigest() for k,v in paths.items()}
    report['database_hashes']=after;report['databases_unchanged']=before==after
    Path(args.output).write_text(json.dumps(report,indent=2),encoding='utf-8');print(f"Independent SQL checks: {report['passed']}/{report['total']}; databases unchanged: {before==after}")
    for c in report['checks']:
        if not c['passed']: print(c)
    if report['passed']!=report['total'] or before!=after:raise SystemExit(1)
if __name__=='__main__':main()
