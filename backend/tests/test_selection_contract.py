import copy
from dataclasses import replace
import hashlib,importlib.util
from pathlib import Path
import shutil,sqlite3,sys,tempfile,unittest
BACKEND=Path(__file__).resolve().parents[1]
ROOT=BACKEND/'training/roman_urdu_planner/project_shadow_v5_selection'
sys.path.insert(0,str(BACKEND))
spec=importlib.util.spec_from_file_location('selection_test_replay',ROOT/'replay.py')
r=importlib.util.module_from_spec(spec);spec.loader.exec_module(r)
from app.analytics.selection_contract import resolve,RequestSelection,TimeSelection,GrainSelection,inventory_capabilities
TEMP=ROOT/'.test_tmp';TEMP.mkdir(exist_ok=True)

class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.snapshot=r.h.V3/'snapshot.sqlite';self.sha=r.h.sha(self.snapshot)
        self.policy=r.h.read(r.h.V3/'policy.json');self.profile=r.h.read(r.V4/'resolution_profile.json')
        self.req=hashlib.sha256(b'An independently supplied request').hexdigest()
        self.p=dict(metric='invoice_amount',operation='sum',time='unspecified',group=[],filters={},scope='own',needs=['time'])

    def time(self,kind='all_selected_records',**kw):return TimeSelection(kind,self.policy['reference_date'],self.policy['timezone'],'explicit_ui_selection','fixture-ui-proof',**kw)
    def selection(self,time=None,grain=None):return RequestSelection(self.req,self.sha,time,grain)
    def call(self,p=None,selection=None,**kw):return resolve(self.p if p is None else p,self.snapshot,self.sha,self.policy,self.profile,r.h.v.valid_contract,request_basis='supplied_extract',selection=selection,request_sha256=self.req,**kw)
    def stock(self,op='list',filters=None):return dict(metric='stock_quantity',operation=op,time='now',group=[],filters=filters or {},scope='own',needs=[])

    def test_absent_selection_does_not_infer_all(self):
        result=self.call();self.assertEqual(result['execution']['status'],'clarify');self.assertEqual(result['resolved_plan']['time'],'unspecified')

    def test_explicit_all_resolves_time_only(self):
        original=copy.deepcopy(self.p);result=self.call(selection=self.selection(self.time()))
        self.assertEqual(result['execution']['result']['value'],96556500)
        self.assertEqual(result['resolved_plan']['time'],'all');self.assertEqual(self.p,original)

    def test_explicit_other_period_conflicts(self):
        for token in ['today','current_month','previous_month','current_quarter']:
            p=copy.deepcopy(self.p);p['time']=token;p['needs']=[]
            with self.subTest(token=token):
                result=self.call(p,self.selection(self.time()))
                self.assertEqual(result['execution']['status'],'replan_required');self.assertEqual(result['resolved_plan']['time'],token)

    def test_wrong_request_and_snapshot_evidence(self):
        scope=self.selection(self.time())
        for bad in [replace(scope,request_sha256='f'*64),replace(scope,snapshot_sha256='e'*64)]:
            self.assertEqual(self.call(selection=bad)['execution']['status'],'blocked')

    def test_calendar_binding(self):
        for t in [replace(self.time(),reference_date='2026-10-21'),replace(self.time(),timezone='UTC')]:
            self.assertEqual(self.call(selection=self.selection(t))['execution']['reasons'],['calendar_binding'])

    def test_fixture_context_cannot_enter_normal_runtime(self):
        t=replace(self.time(),source='simulation_fixture');scope=self.selection(t)
        self.assertEqual(self.call(selection=scope)['execution']['status'],'blocked')
        self.assertEqual(self.call(selection=scope,allow_simulated_context=True)['execution']['status'],'answer')

    def test_malformed_evidence_fails_closed(self):
        bad=[self.selection({'kind':'all_selected_records'}),self.selection(replace(self.time(),source=[])),self.selection(replace(self.time(),evidence_id='   '))]
        for s in bad:self.assertEqual(self.call(selection=s)['execution']['status'],'blocked')

    def test_arbitrary_range_from_context_has_exact_boundaries(self):
        scope=self.selection(self.time('date_range',start='2026-02-03',end='2026-02-17'))
        result=self.call(selection=scope)
        data=r.h.read(r.h.V3/'oracle_records.json')['invoices']
        selected=[row for row in data if '2026-02-03'<=row[1]<'2026-02-17']
        self.assertEqual(result['execution']['result']['value'],sum(x[4] for x in selected))
        self.assertEqual(sorted(result['execution']['source_ids']),sorted(x[0] for x in selected))
        self.assertEqual(result['resolved_plan']['time'],'unspecified')
        self.assertEqual(result['execution_ir']['date_interval'],['2026-02-03','2026-02-17'])

    def test_range_matches_model_relative_period(self):
        p=copy.deepcopy(self.p);p['time']='current_month';p['needs']=[]
        scope=self.selection(self.time('date_range',start='2026-10-01',end='2026-10-21'))
        self.assertEqual(self.call(p,scope)['execution']['result']['value'],0)

    def test_range_cannot_replace_explicit_all(self):
        p=copy.deepcopy(self.p);p['time']='all';p['needs']=[]
        scope=self.selection(self.time('date_range',start='2026-01-01',end='2026-02-01'))
        self.assertEqual(self.call(p,scope)['execution']['reasons'],['time_scope_conflict'])

    def test_range_validation(self):
        for start,end in [('2026-02-30','2026-03-01'),('2026-02-03','2026-02-03'),('20260203','2026-02-17')]:
            scope=self.selection(self.time('date_range',start=start,end=end))
            self.assertEqual(self.call(selection=scope)['execution']['status'],'blocked')

    def test_extra_filters_not_removed(self):
        for t in [self.time(),self.time('date_range',start='2026-02-03',end='2026-02-17')]:
            p=copy.deepcopy(self.p);p['filters']={'payment_method':'cash'}
            result=self.call(p,self.selection(t))
            self.assertEqual(result['execution']['status'],'unsupported');self.assertEqual(result['resolved_plan']['filters'],p['filters'])

    def test_other_needs_not_removed(self):
        p=copy.deepcopy(self.p);p['needs']=['classification','time']
        result=self.call(p,self.selection(self.time()))
        self.assertEqual(result['execution']['reasons'],['classification'])

    def test_scope_not_applicable_to_snapshot_time(self):
        self.assertEqual(self.call(self.stock(),self.selection(self.time()))['execution']['status'],'replan_required')

    def test_record_grain_preserves_count_operation(self):
        grain=GrainSelection('inventory_record','user_confirmed','record-selection')
        result=self.call(self.stock('count'),self.selection(grain=grain))
        self.assertEqual(result['execution']['result']['value'],2162)
        self.assertEqual(result['resolved_plan']['operation'],'count')

    def test_sum_does_not_become_count(self):
        grain=GrainSelection('inventory_record','user_confirmed','record-selection')
        result=self.call(self.stock('sum'),self.selection(grain=grain))
        self.assertEqual(result['execution']['reasons'],['unit']);self.assertEqual(result['resolved_plan']['operation'],'sum')

    def test_event_and_batch_metrics_not_aliased_to_records(self):
        grain=GrainSelection('inventory_record','user_confirmed','record-selection')
        for metric in ['stock_events','stock_movement','expiry_batches']:
            p=self.stock();p['metric']=metric
            self.assertEqual(self.call(p,self.selection(grain=grain))['execution']['reasons'],['metric_grain_conflict'])

    def test_missing_batch_identity_is_real_capability_failure(self):
        grain=GrainSelection('batch','user_confirmed','batch-selection')
        self.assertEqual(self.call(self.stock(),self.selection(grain=grain))['execution']['reasons'],['batch_identity_missing'])
        self.assertFalse(inventory_capabilities(self.snapshot,self.sha)['batch'])

    def test_product_distinct_must_be_explicit_in_both_plan_and_context(self):
        grain=GrainSelection('source_product_identifier','user_confirmed','product-selection')
        self.assertEqual(self.call(self.stock('count'),self.selection(grain=grain))['execution']['status'],'replan_required')
        result=self.call(self.stock('count',{'distinct':'product'}),self.selection(grain=grain))
        self.assertEqual(result['execution']['result']['value'],2162)
        self.assertEqual(result['resolved_plan']['filters'],{'distinct':'product'})

    def test_product_count_differs_from_record_count_on_duplicate_id(self):
        with tempfile.TemporaryDirectory(dir=TEMP) as t:
            p=Path(t)/'source.sqlite';shutil.copyfile(self.snapshot,p)
            db=sqlite3.connect(p);ids=db.execute('SELECT id,product_id FROM inventory_records ORDER BY id LIMIT 2').fetchall()
            db.execute('UPDATE inventory_records SET product_id=? WHERE id=?',(ids[0][1],ids[1][0]));db.commit();db.close()
            sha=r.h.sha(p);profile=dict(self.profile,snapshot_sha256=sha)
            scope=RequestSelection(self.req,sha,grain=GrainSelection('source_product_identifier','user_confirmed','product-selection'))
            result=resolve(self.stock('count',{'distinct':'product'}),p,sha,self.policy,profile,r.h.v.valid_contract,request_basis='supplied_extract',selection=scope,request_sha256=self.req)
            self.assertEqual(result['execution']['result']['value'],2161)
            self.assertEqual(len(result['execution']['source_ids']),2162)

    def test_record_selection_rejects_distinct_product_plan(self):
        grain=GrainSelection('inventory_record','user_confirmed','record-selection')
        self.assertEqual(self.call(self.stock('count',{'distinct':'product'}),self.selection(grain=grain))['execution']['status'],'replan_required')

    def test_no_database_writes(self):
        self.call(selection=self.selection(self.time()))
        self.assertEqual(r.h.sha(self.snapshot),self.sha)

if __name__=='__main__':unittest.main()
