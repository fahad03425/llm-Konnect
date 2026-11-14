"""Standalone CPU tests: python -m unittest discover -s tests -p test_planner_shadow_sidecar.py."""
import contextlib
import copy
import importlib.util
import io
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import unittest

BACKEND=Path(__file__).resolve().parents[1]
HARNESS=BACKEND/'training/roman_urdu_planner/project_shadow_v1'
TEMP=HARNESS/'.test_tmp'
TEMP.mkdir(exist_ok=True)
sys.path.insert(0,str(BACKEND))
spec=importlib.util.spec_from_file_location('shadow_harness',HARNESS/'run.py')
runner=importlib.util.module_from_spec(spec);spec.loader.exec_module(runner)
from app.analytics.planner_shadow import Context,execute,execute_inventory_sample,file_sha,bounds


class ShadowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _,cls.policy=runner.verify()
        cls.cases={r['id']:r for r in runner.read(HARNESS/'cases.json')}

    def case(self,id):return copy.deepcopy(self.cases[id])
    def run_case(self,c,context=None):return execute(c['gold_plan'],context or runner.context(c,self.policy),runner.contract.valid)

    def test_authored_gold_answers(self):
        for c in self.cases.values():
            with self.subTest(id=c['id']): self.assertTrue(runner.matches(self.run_case(c),c['expected']))

    def test_invalid_contract_blocks(self):
        c=self.case('sales_today');c['gold_plan']['extra']='SELECT *'
        self.assertEqual(self.run_case(c)['status'],'invalid')

    def test_unmapped_filter_not_dropped(self):
        c=self.case('sales_today');c['gold_plan']['filters']={'currency':'USD'}
        self.assertEqual(self.run_case(c)['status'],'unsupported')

    def test_injected_product_is_bound_parameter(self):
        c=self.case('product_qty');c['gold_plan']['filters']['product']="Panadol' OR 1=1 --"
        self.assertEqual(self.run_case(c)['reasons'],['entity'])

    def test_independent_missing_entity_blocks_empty_model_needs(self):
        c=self.case('stock_product');ctx=runner.context(c,self.policy)
        ctx=Context(ctx.snapshot,ctx.snapshot_sha256,ctx.tenant,ctx.reference_date,unresolved=('entity',))
        self.assertEqual(self.run_case(c,ctx)['reasons'],['entity'])

    def test_snapshot_fingerprint_required(self):
        c=self.case('sales_today');ctx=runner.context(c,self.policy)
        ctx=Context(ctx.snapshot,'0'*64,ctx.tenant,ctx.reference_date)
        self.assertEqual(self.run_case(c,ctx)['reasons'],['snapshot_identity'])

    def test_quantity_unit_conflict(self):
        c=self.case('unit_context');c['gold_plan']['filters']={'unit':'bottle'}
        self.assertEqual(self.run_case(c)['reasons'],['unit_context_conflict'])

    def test_unknown_unit_does_not_become_zero(self):
        c=self.case('product_qty');c['context']={'unit':'pack'}
        self.assertEqual(self.run_case(c)['reasons'],['unit'])

    def test_duplicate_entity_requires_resolution(self):
        with tempfile.TemporaryDirectory(dir=TEMP) as t:
            p=Path(t)/'copy.sqlite';shutil.copyfile(HARNESS/'snapshot.sqlite',p)
            db=sqlite3.connect(p);db.execute("INSERT INTO products VALUES('A','p99','Panadol')");db.commit();db.close()
            c=self.case('stock_product');ctx=Context(p,file_sha(p),'A','2026-10-20')
            self.assertEqual(self.run_case(c,ctx)['reasons'],['entity'])

    def test_tenant_scope_on_joins(self):
        c=self.case('product_sales');ctx=Context(HARNESS/'snapshot.sqlite',file_sha(HARNESS/'snapshot.sqlite'),'B','2026-10-20')
        self.assertEqual(self.run_case(c,ctx)['result']['value'],999999)
        self.assertEqual(self.run_case(c)['result']['value'],50000)

    def test_database_not_modified(self):
        before=file_sha(HARNESS/'snapshot.sqlite')
        self.run_case(self.case('expired'))
        self.assertEqual(before,file_sha(HARNESS/'snapshot.sqlite'))

    def test_header_amount_not_multiplied_by_lines(self):
        self.assertEqual(self.run_case(self.case('sales_today'))['result']['value'],80000)
        self.assertEqual(self.run_case(self.case('invoice_count'))['result']['value'],2)

    def test_date_boundaries(self):
        self.assertEqual(bounds('yesterday','2026-01-01'),('2025-12-31','2026-01-01'))
        self.assertEqual(bounds('previous_month','2026-01-20'),('2025-12-01','2026-01-01'))
        self.assertEqual(bounds('previous_week','2026-10-20'),('2026-10-12','2026-10-19'))

    def test_expiry_ties_and_zero_stock(self):
        self.assertEqual(self.run_case(self.case('earliest_ties'))['source_ids'],['B6','B7'])
        self.assertEqual(self.run_case(self.case('expired'))['source_ids'],['B1','B8'])
        self.assertFalse(self.run_case(self.case('zero_available'))['result']['value'])

    def test_missing_predictions_stay_in_denominator(self):
        with tempfile.TemporaryDirectory(dir=TEMP) as t,contextlib.redirect_stdout(io.StringIO()):
            report=runner.evaluate('replay',Path(t)/'cache',Path(t)/'report.json')
            self.assertEqual(report['predictions_present'],0)
            self.assertEqual(report['pipelines']['repaired']['denominator'],32)
            self.assertEqual(report['pipelines']['repaired']['correct'],0)
            self.assertFalse(report['model_accuracy_measured'])

    def test_cross_question_cache_rejected(self):
        c=self.case('sales_today')
        with tempfile.TemporaryDirectory(dir=TEMP) as t,contextlib.redirect_stdout(io.StringIO()):
            p=Path(t)
            identity=runner.identity(c);identity['question_sha256']='bad'
            runner.write(p/(c['id']+'.json'),dict(identity=identity,raw=c['gold_plan']))
            with self.assertRaisesRegex(AssertionError,'Prediction identity mismatch'):
                runner.evaluate('replay',p,p/'report.json')

    def test_project_sample_gold(self):
        previous=runner.ACTIVE
        try:
            runner.ACTIVE='sample';_,policy=runner.verify()
            for case in runner.read(HARNESS/'sample_project/cases.json'):
                with self.subTest(id=case['id']):
                    result=execute_inventory_sample(case['gold_plan'],runner.context(case,policy),runner.contract.valid)
                    self.assertTrue(runner.matches(result,case['expected']))
        finally:runner.ACTIVE=previous

    def test_source_sample_not_modified(self):
        audit=runner.read(HARNESS/'sample_project/schema_audit.json')
        if not Path(audit['source']).is_file():self.skipTest('Original source is not mounted; frozen snapshot integrity is checked separately')
        self.assertEqual(file_sha(Path(audit['source'])),audit['source_sha256'])

    def test_inventory_profile_does_not_accept_relational_scope(self):
        c=self.case('available')
        result=execute_inventory_sample(c['gold_plan'],runner.context(c,self.policy),runner.contract.valid)
        self.assertEqual(result['status'],'blocked')

    def test_shadow_record_never_replaces_current_answer(self):
        case=self.case('sales_today')
        with tempfile.TemporaryDirectory(dir=TEMP) as t:
            r=runner.record_shadow(case['question'],case['gold_plan'],runner.context(case,self.policy),Path(t)/'shadow.json',current_answer='Existing pipeline answer')
            self.assertFalse(r['user_answer_replaced'])
            self.assertEqual(r['current_answer'],'Existing pipeline answer')


if __name__=='__main__':unittest.main()
