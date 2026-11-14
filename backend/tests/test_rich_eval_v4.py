import contextlib,copy,hashlib,importlib.util,io,json
from pathlib import Path
import sys,tempfile,unittest,zipfile
BACKEND=Path(__file__).resolve().parents[1]
ROOT=BACKEND/'training/roman_urdu_planner/project_shadow_v4_eval'
sys.path.insert(0,str(BACKEND))
def module(name,path):
    spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
h=module('rich_local_v4',ROOT/'run_local.py')
cloud=module('rich_cloud_v4',ROOT/'cloud/infer.py')
from app.analytics.rich_source_resolution import resolve
TEMP=ROOT/'.test_tmp';TEMP.mkdir(exist_ok=True)

class RichEvalTests(unittest.TestCase):
    def setUp(self):self.cases={c['id']:c for c in h.read(ROOT/'reviewed_cases_LOCAL_ONLY.json')}

    def mock_backup(self,path,id='sales_today',wrong_hash=False,raw=None):
        # Test fixture only, never saved as a real run or used in reported results.
        job=cloud.identity({'simulation_fixture':True})
        row=self.cases[id]
        record=dict(kind='model_inference',job=job,id=id,question_sha256='bad' if wrong_hash else hashlib.sha256(row['question'].encode()).hexdigest(),raw=raw or row['plan'],response_text='SIMULATION FIXTURE')
        with zipfile.ZipFile(path,'w',zipfile.ZIP_STORED) as z:
            for p in (ROOT/'cloud').rglob('*'):
                if p.is_file() and '__pycache__' not in p.parts:z.write(p,'cloud_code/'+p.relative_to(ROOT/'cloud').as_posix())
            z.writestr('run/identity.json',json.dumps(job));z.writestr('run/answers/'+id+'.json',json.dumps(record))

    def test_all_reviewed_gold_executes(self):
        h.verify()
        for c in self.cases.values():
            with self.subTest(id=c['id']):self.assertTrue(h.matches(h.execute(c['plan'])['execution'],c))

    def test_review_denominator_and_provenance(self):
        self.assertEqual(len(self.cases),41)
        self.assertNotIn('contradictory_stock',self.cases)
        self.assertTrue(all(not c['review']['independent_human_review'] for c in self.cases.values()))
        self.assertEqual(h.read(ROOT/'POLICY_REVIEW.json')['reference_date'],'2026-10-20')

    def test_cloud_allowlist_and_no_source_data(self):
        cloud.verify()
        expected={'infer.py','manifest.json','requirements.txt','README.md','questions.json','evaluation_context.json',
            'reference/adapter_config.json','reference/adapter_model.safetensors','reference/schema.json','reference/system.txt','reference/decoder_compat.py'}
        actual={p.relative_to(ROOT/'cloud').as_posix() for p in (ROOT/'cloud').rglob('*') if p.is_file() and '__pycache__' not in p.parts}
        self.assertEqual(actual,expected)
        self.assertTrue(all(set(c)=={'id','question'} for c in h.read(ROOT/'cloud/questions.json')))

    def test_original_prompt_effective_hash(self):
        self.assertEqual(h.sha(ROOT/'cloud/reference/system.txt'),'1b3d20ec1bbf046b668b96222fc6e4d89b0b329b8a37bd0a54bce9a8f284af0b')

    def test_no_predictions_are_not_accuracy(self):
        with tempfile.TemporaryDirectory(dir=TEMP) as t,contextlib.redirect_stdout(io.StringIO()):
            r=h.evaluate(output=Path(t)/'report.json')
            self.assertFalse(r['model_accuracy_measured']);self.assertFalse(r['complete'])
            self.assertEqual(r['gold_execution_pass'],41)
            self.assertEqual(r['pipelines']['raw']['denominator'],41)

    def test_wrong_period_equal_zero_not_qualified(self):
        p=copy.deepcopy(self.cases['sales_today']['plan']);p['time']='current_month'
        with tempfile.TemporaryDirectory(dir=TEMP) as t,contextlib.redirect_stdout(io.StringIO()):
            path=Path(t)/'simulation.zip';self.mock_backup(path,raw=p)
            r=h.evaluate(path,Path(t)/'report.json')
            row=next(c for c in r['cases'] if c['id']=='sales_today')
            self.assertTrue(row['raw']['execution_correct'])
            self.assertFalse(row['raw']['intent_exact']);self.assertFalse(row['raw']['qualified_correct'])
            self.assertEqual(r['saved'],1);self.assertEqual(r['pipelines']['raw']['denominator'],41)

    def test_wrong_question_cache_rejected(self):
        with tempfile.TemporaryDirectory(dir=TEMP) as t:
            p=Path(t)/'simulation.zip';self.mock_backup(p,wrong_hash=True)
            with self.assertRaisesRegex(AssertionError,'Wrong question'):h.load_predictions(p)

    def test_status_cache_identity_guard(self):
        with tempfile.TemporaryDirectory(dir=TEMP) as t,contextlib.redirect_stdout(io.StringIO()):
            p=Path(t);cloud.write(p/'identity.json',{'fixture':True})
            cloud.write(p/'answers/sales_today.json',{'id':'sales_today','job':{'fixture':False}})
            with self.assertRaisesRegex(AssertionError,'Mixed cache'):cloud.status(p)

    def test_cloud_backup_includes_weights_and_excludes_source(self):
        with tempfile.TemporaryDirectory(dir=TEMP) as t,contextlib.redirect_stdout(io.StringIO()):
            run=Path(t)/'run';run.mkdir();cloud.status(run);path=cloud.backup(run)
            with zipfile.ZipFile(path) as z:
                self.assertIsNone(z.testzip())
                self.assertIn('cloud_code/reference/adapter_model.safetensors',z.namelist())
                self.assertFalse(any(n.endswith(('.sqlite','oracle_records.json','reviewed_cases_LOCAL_ONLY.json')) for n in z.namelist()))

    def test_resolver_preserves_meaning_and_input(self):
        p=copy.deepcopy(self.cases['sales_total']['plan']);p['filters']={'net':'requested'};p['needs']=['definition']
        original=copy.deepcopy(p);r=h.execute(p)
        self.assertEqual(p,original)
        for k in ['metric','operation','time','group','scope']:self.assertEqual(r['resolved_plan'][k],p[k])
        self.assertTrue(r['evidence']);self.assertEqual(r['execution']['status'],'answer')

    def test_unproven_definition_not_removed(self):
        p=copy.deepcopy(self.cases['sales_total']['plan']);p['needs']=['definition']
        self.assertEqual(h.execute(p)['execution']['reasons'],['definition'])

    def test_contradiction_stays_structural(self):
        p=copy.deepcopy(self.cases['zero_stock_list']['plan']);p['filters']['positive_stock']=True
        self.assertEqual(h.execute(p)['execution']['status'],'invalid')

if __name__=='__main__':unittest.main()
