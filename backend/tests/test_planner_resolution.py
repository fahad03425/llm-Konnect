import copy
from dataclasses import replace
import importlib.util
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import unittest

BACKEND=Path(__file__).resolve().parents[1]
ROOT=BACKEND/'training/roman_urdu_planner/project_shadow_v1'
sys.path.insert(0,str(BACKEND))
spec=importlib.util.spec_from_file_location('resolution_test_harness',ROOT/'run.py')
h=importlib.util.module_from_spec(spec);spec.loader.exec_module(h)
from app.analytics.planner_shadow import Context,file_sha
from app.analytics.planner_resolution import resolve,Policy
TEMP=ROOT/'.test_tmp';TEMP.mkdir(exist_ok=True)

class ResolutionTests(unittest.TestCase):
    def setUp(self):
        self.ctx=Context(ROOT/'snapshot.sqlite',file_sha(ROOT/'snapshot.sqlite'),'A','2026-10-20')
        self.policy=Policy('relational',('invoices.net_amount_cents','sales_lines.net_amount_cents'),(('tablets','tablet'),),self.ctx.snapshot_sha256)
        self.plan=dict(metric='stock_quantity',operation='sum',time='now',group=[],filters={'product':'Panadol'},scope='own',needs=['entity'])

    def go(self,p=None,ctx=None,policy=None):return resolve(p or self.plan,ctx or self.ctx,policy or self.policy,h.valid_contract)

    def test_unique_entity_resolves_without_plan_mutation(self):
        original=copy.deepcopy(self.plan);r=self.go()
        self.assertEqual(self.plan,original)
        self.assertEqual(r['execution']['result']['value'],18)
        self.assertEqual(r['resolved_plan']['needs'],[])
        self.assertTrue(any(e['kind']=='unique_catalog_match' for e in r['evidence']))

    def test_unseen_catalog_names_and_quantities(self):
        for name,quantity in [('Aster XR 11',9),('Βήτα-42',23),('Generic saline 0.9%',4)]:
            with self.subTest(name=name),tempfile.TemporaryDirectory(dir=TEMP) as t:
                path=Path(t)/'snapshot.sqlite';shutil.copyfile(self.ctx.snapshot,path)
                db=sqlite3.connect(path);db.execute("UPDATE products SET name=? WHERE tenant='A' AND id='p1'",(name,));db.execute("UPDATE stock_batches SET quantity=? WHERE tenant='A' AND product_id='p1'",(quantity,));db.commit();db.close()
                ctx=replace(self.ctx,snapshot=path,snapshot_sha256=file_sha(path))
                p=copy.deepcopy(self.plan);p['filters']['product']=name.swapcase()
                result=self.go(p,ctx,replace(self.policy,snapshot_sha256=ctx.snapshot_sha256))
                self.assertEqual(result['execution']['result']['value'],quantity*4)

    def test_duplicate_name_does_not_clear_entity(self):
        with tempfile.TemporaryDirectory(dir=TEMP) as t:
            path=Path(t)/'snapshot.sqlite';shutil.copyfile(self.ctx.snapshot,path)
            db=sqlite3.connect(path);db.execute("INSERT INTO products VALUES('A','duplicate','PANADOL')");db.commit();db.close()
            ctx=replace(self.ctx,snapshot=path,snapshot_sha256=file_sha(path))
            self.assertEqual(self.go(ctx=ctx,policy=replace(self.policy,snapshot_sha256=ctx.snapshot_sha256))['execution']['reasons'],['entity'])

    def test_other_tenant_does_not_satisfy_entity(self):
        p=copy.deepcopy(self.plan);p['filters']['product']='not in this tenant'
        self.assertEqual(self.go(p)['execution']['reasons'],['entity'])
        r=self.go(ctx=replace(self.ctx,tenant='B'))
        self.assertEqual(r['execution']['result']['value'],999)

    def test_independent_requirement_survives_catalog_match(self):
        r=self.go(ctx=replace(self.ctx,unresolved=('entity',)))
        self.assertEqual(r['execution']['reasons'],['entity'])

    def test_policy_binding_required(self):
        self.assertEqual(self.go(policy=replace(self.policy,snapshot_sha256='bad'))['execution']['status'],'blocked')

    def test_snapshot_binding_required(self):
        ctx=replace(self.ctx,snapshot_sha256='0'*64)
        self.assertEqual(self.go(ctx=ctx,policy=replace(self.policy,snapshot_sha256=ctx.snapshot_sha256))['execution']['status'],'blocked')

    def test_capability_precedes_model_clarification(self):
        p=dict(metric='profit',operation='sum',time='today',group=[],filters={},scope='own',needs=['definition'])
        self.assertEqual(self.go(p)['execution']['status'],'unsupported')

    def test_missing_schema_capability_is_not_invented(self):
        ctx=replace(self.ctx,snapshot=ROOT/'sample_project/snapshot.sqlite',snapshot_sha256=file_sha(ROOT/'sample_project/snapshot.sqlite'))
        p=dict(metric='invoice_amount',operation='sum',time='today',group=[],filters={},scope='own',needs=[])
        self.assertEqual(self.go(p,ctx,replace(self.policy,snapshot_sha256=ctx.snapshot_sha256))['execution']['reasons'],['dataset_missing_capability'])

    def test_net_definition_requires_explicit_policy(self):
        p=dict(metric='invoice_amount',operation='sum',time='today',group=[],filters={'net':'requested'},scope='own',needs=['definition'])
        self.assertEqual(self.go(p)['execution']['result']['value'],80000)
        self.assertEqual(self.go(p,policy=replace(self.policy,recorded_net_columns=()))['execution']['reasons'],['definition'])

    def test_does_not_clear_unrelated_definition(self):
        p=dict(metric='invoice_amount',operation='sum',time='today',group=[],filters={},scope='own',needs=['definition'])
        self.assertEqual(self.go(p)['execution']['reasons'],['definition'])

    def test_units_require_explicit_alias_and_catalog(self):
        p=dict(metric='sold_quantity',operation='sum',time='today',group=[],filters={'unit':'tablets'},scope='own',needs=['unit'])
        self.assertEqual(self.go(p)['execution']['result']['value'],5)
        self.assertEqual(self.go(p,policy=replace(self.policy,unit_aliases=()))['execution']['reasons'],['unit'])
        p['filters']['unit']='pack'
        self.assertEqual(self.go(p)['execution']['reasons'],['unit'])

    def test_unknown_classification_not_cleared_by_unit(self):
        p=dict(metric='sold_quantity',operation='sum',time='today',group=[],filters={'unit':'tablets'},scope='own',needs=['classification','unit'])
        self.assertEqual(self.go(p)['execution']['reasons'],['classification'])

    def test_contradictions_block_even_without_needs(self):
        for filters in [{'stock':'zero','positive_stock':True},{'stock':'zero','expiry':'expired'}]:
            p=copy.deepcopy(self.plan);p['filters']=filters;p['needs']=[]
            self.assertEqual(self.go(p)['execution']['status'],'invalid')

    def test_intrinsic_threshold_and_horizon(self):
        p=copy.deepcopy(self.plan);p['filters']={'stock':'low'};p['needs']=[]
        self.assertEqual(self.go(p)['execution']['reasons'],['threshold','unit'])
        p['metric']='expiry_batches';p['operation']='list';p['filters']={'expiry':'near'}
        self.assertEqual(self.go(p)['execution']['reasons'],['time_boundary'])

    def test_does_not_rewrite_intent_fields(self):
        p=copy.deepcopy(self.plan);p['operation']='list';p['group']=['product']
        result=self.go(p)
        for field in ['metric','operation','time','group','scope']:
            self.assertEqual(result['resolved_plan'][field],p[field])
        self.assertEqual(result['execution']['status'],'unsupported')

    def test_malformed_and_missing_context(self):
        self.assertEqual(resolve(None,self.ctx,self.policy,h.valid_contract)['execution']['status'],'invalid')
        self.assertEqual(resolve(self.plan,None,self.policy,h.valid_contract)['execution']['status'],'blocked')

if __name__=='__main__':unittest.main()
