from pathlib import Path
import copy
import importlib.util
import json
import sqlite3
import sys
import unittest
from decimal import Decimal

BACKEND=Path(__file__).resolve().parents[1]
ROOT=BACKEND/'training/roman_urdu_planner/project_shadow_v3_data'
sys.path.insert(0,str(BACKEND))
def module(name,path):
    spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
b=module('rich_etl',ROOT/'build.py')
v=module('rich_oracle',ROOT/'verify_answers.py')
from app.analytics.rich_source_shadow import execute

class RichSourceTests(unittest.TestCase):
    def setUp(self):
        self.policy=v.read(ROOT/'policy.json');self.manifest=v.read(ROOT/'manifest.json')
        self.plan=dict(metric='invoice_amount',operation='sum',time='all',group=[],filters={},scope='own',needs=[])

    def call(self,p=None,**kwargs):
        return execute(self.plan if p is None else p,ROOT/'snapshot.sqlite',self.manifest['sha256']['snapshot.sqlite'],self.policy,v.valid_contract,**kwargs)

    def test_source_basis_not_assumed(self):
        self.assertEqual(self.call()['reasons'],['source_basis_not_confirmed'])

    def test_source_files_still_encrypted_and_unchanged(self):
        uploads=BACKEND.parent/'data/uploads'
        for name,h in self.manifest['source_encrypted_sha256'].items():
            p=uploads/name
            self.assertEqual(b.sha(p),h)
            self.assertEqual(p.read_bytes()[:8],b'LLMENC01')

    def test_all_frozen_files_match(self):
        for n,h in self.manifest['sha256'].items():self.assertEqual(b.sha(ROOT/n),h)

    def test_strict_numeric_parsing(self):
        self.assertEqual(b.cents('12.34'),1234)
        for s in ['NaN','Infinity','-1','0.001','not money']:
            with self.subTest(value=s),self.assertRaises(ValueError):b.cents(s)
        for s in ['1.2','-2','Infinity','unknown']:
            with self.subTest(value=s),self.assertRaises(ValueError):b.quantity(s)

    def test_keyed_domain_separated_pseudonyms(self):
        key=b'x'*32
        a=b.pseudonym(key,'customer','Private Person')
        self.assertEqual(a,b.pseudonym(key,'customer','Private Person'))
        self.assertNotEqual(a,b.pseudonym(key,'supplier','Private Person'))
        self.assertNotEqual(a,b.pseudonym(b'y'*32,'customer','Private Person'))
        self.assertNotIn('Private',a)

    def test_no_names_or_contact_columns_exported(self):
        db=sqlite3.connect((ROOT/'snapshot.sqlite').as_uri()+'?mode=ro',uri=True)
        try:
            tables=[r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            for table in tables:
                for col in db.execute('PRAGMA table_info('+table+')'):
                    self.assertFalse(any(word in col[1] for word in ['name','phone','address','email']))
            for (customer,) in db.execute('SELECT DISTINCT customer_id FROM invoices'):
                self.assertRegex(customer,r'^customer_[0-9a-f]{24}$')
            for (supplier,) in db.execute('SELECT DISTINCT supplier_id FROM purchases'):
                self.assertRegex(supplier,r'^purchase_supplier_[0-9a-f]{24}$')
        finally:db.close()

    def test_record_counts_and_lineage(self):
        db=sqlite3.connect((ROOT/'snapshot.sqlite').as_uri()+'?mode=ro',uri=True)
        try:
            for table,n in [('invoices',1200),('sale_lines',1200),('inventory_records',2162),('purchases',1982)]:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM '+table).fetchone()[0],n)
                self.assertEqual(db.execute('SELECT COUNT(*) FROM lineage WHERE target_table=?',(table,)).fetchone()[0],n)
            self.assertFalse(db.execute('PRAGMA foreign_key_check').fetchall())
        finally:db.close()

    def test_manual_three_invoice_anchor(self):
        data=v.read(ROOT/'oracle_records.json')['invoices'][:3]
        self.assertEqual(sum(r[4] for r in data),215000)
        self.assertEqual(sum(r[5] for r in data),97500)
        self.assertEqual(sum(r[6] for r in data),117500)

    def test_direct_source_totals_match_mapped_snapshot(self):
        # Decrypt in memory only; independently recompute from original fields,
        # not the normalized oracle. Never log original rows or identifiers.
        source=BACKEND.parent/'data/uploads/pharmacy_dataset_1.csv'
        rows=b.load(source)
        expected=[sum(Decimal(r[field]) for r in rows)*100 for field in ['Total_Amount','Paid_Amount','Balance']]
        db=sqlite3.connect((ROOT/'snapshot.sqlite').as_uri()+'?mode=ro',uri=True)
        try:actual=db.execute('SELECT SUM(amount_cents),SUM(paid_cents),SUM(balance_cents) FROM invoices').fetchone()
        finally:db.close()
        self.assertEqual(tuple(map(int,expected)),actual)

    def test_expected_source_queries(self):
        for case in v.cases():
            with self.subTest(case=case['id']):
                actual=self.call(case['plan'],request_basis='supplied_extract')
                self.assertEqual(actual['status'],case['expected']['status'])
                if actual['status']=='answer':
                    self.assertEqual(actual['result'],case['expected']['result'])
                    self.assertEqual(sorted(actual['source_ids']),sorted(case['source_ids']))
                else:self.assertEqual(sorted(actual['reasons']),sorted(case['expected']['reasons']))

    def test_no_historical_debt_from_current_balances(self):
        p=copy.deepcopy(self.plan);p['metric']='customer_balance';p['time']='previous_month'
        self.assertEqual(self.call(p,request_basis='supplied_extract')['status'],'unsupported')

    def test_no_supplier_debt_inference_from_status(self):
        p=copy.deepcopy(self.plan);p['metric']='supplier_balance'
        self.assertEqual(self.call(p,request_basis='supplied_extract')['reasons'],['supplier_paid_and_balance_amounts_missing'])

    def test_no_dated_payments_from_invoice_paid_field(self):
        p=copy.deepcopy(self.plan);p['metric']='payment_amount'
        self.assertEqual(self.call(p,request_basis='supplied_extract')['reasons'],['dated_payment_ledger_missing'])

    def test_does_not_infer_units_from_drug_names(self):
        p=copy.deepcopy(self.plan);p.update(metric='stock_quantity',time='now')
        self.assertEqual(self.call(p,request_basis='supplied_extract')['reasons'],['unit'])

    def test_source_data_not_modified_by_execution(self):
        before=b.sha(ROOT/'snapshot.sqlite');self.call(request_basis='supplied_extract')
        self.assertEqual(b.sha(ROOT/'snapshot.sqlite'),before)

    def test_unmapped_conditions_not_dropped(self):
        p=copy.deepcopy(self.plan);p['filters']={'payment_method':'cash'}
        self.assertEqual(self.call(p,request_basis='supplied_extract')['status'],'unsupported')

if __name__=='__main__':unittest.main()
