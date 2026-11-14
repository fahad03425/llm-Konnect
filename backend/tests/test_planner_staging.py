import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from dataclasses import replace
from fastapi.testclient import TestClient

BACKEND=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(BACKEND))
ROOT=BACKEND/'training/roman_urdu_planner/project_shadow_v5_selection'
spec=importlib.util.spec_from_file_location('staging_replay',ROOT/'replay.py')
r=importlib.util.module_from_spec(spec);spec.loader.exec_module(r)
from app.analytics.staging_service import Configuration,create_app
spec=importlib.util.spec_from_file_location('staging_scores',ROOT/'score_tracks.py')
s=importlib.util.module_from_spec(spec);spec.loader.exec_module(s)


class StagingTests(unittest.TestCase):
    def setUp(self):
        temp=ROOT/'.test_tmp';temp.mkdir(exist_ok=True)
        self.tmp=tempfile.TemporaryDirectory(dir=temp)
        self.token='a'*48
        self.cfg=Configuration(r.h.V3/'snapshot.sqlite',r.h.sha(r.h.V3/'snapshot.sqlite'),r.h.read(r.h.V3/'policy.json'),
            r.h.read(r.V4/'resolution_profile.json'),r.h.v.valid_contract,r.h.repair,Path(self.tmp.name),self.token)
        self.client=TestClient(create_app(self.cfg));self.auth={'Authorization':'Bearer '+self.token}
        self.body=dict(question='Total sales amount',plan=dict(metric='invoice_amount',operation='sum',time='unspecified',
            group=[],filters={},scope='own',needs=['time']),origin='operator_diagnostic')
    def tearDown(self):self.tmp.cleanup()
    def post(self,**updates):return self.client.post('/staging/evaluate',json=dict(self.body,**updates),headers=self.auth)
    def test_authentication(self):
        self.assertEqual(self.client.post('/staging/evaluate',json=self.body).status_code,401)
        self.assertEqual(list(Path(self.tmp.name).iterdir()),[])
    def test_explicit_confirmation_and_provenance(self):
        self.assertEqual(self.post(scope='all_selected_records').status_code,422)
        result=self.post(scope='all_selected_records',confirmed=True)
        self.assertEqual(result.status_code,200)
        row=result.json();self.assertFalse(row['live_answer_replacement'])
        self.assertEqual(row['pipelines']['raw']['execution']['status'],'answer')
        self.assertEqual(row['submission']['origin'],'operator_diagnostic')
        self.assertFalse(row['independent_review'])
        self.assertEqual(len(list(Path(self.tmp.name).glob('*.json'))),1)
    def test_absent_scope_retains_missing_time(self):
        self.assertEqual(self.post().json()['pipelines']['raw']['execution']['status'],'clarify')
    def test_model_date_alone_does_not_authorize_population(self):
        plan=dict(self.body['plan'],time='current_month',needs=[])
        row=self.post(plan=plan).json()
        self.assertEqual(row['pipelines']['raw']['execution']['reasons'],['selection_scope'])
        self.assertNotIn('result',row['responses']['raw'])
        self.assertIn('withheld_execution',row['pipelines']['raw'])
    def test_conflicting_date_not_overwritten(self):
        plan=dict(self.body['plan'],time='today',needs=[])
        row=self.post(plan=plan,scope='all_selected_records',confirmed=True).json()
        self.assertEqual(row['pipelines']['raw']['execution']['status'],'replan_required')
        self.assertEqual(row['pipelines']['raw']['original_plan']['time'],'today')
    def test_invalid_context_and_client_configuration_rejected(self):
        self.assertEqual(self.post(start='2026-01-01').status_code,422)
        self.assertEqual(self.post(scope='date_range',start='2026-02-30',end='2026-03-02',confirmed=True).status_code,422)
        self.assertEqual(self.post(snapshot='/arbitrary/db').status_code,422)
        self.assertEqual(self.post(plan={}).status_code,422)
    def test_range_reaches_executor_and_no_database_mutation(self):
        before=r.h.sha(self.cfg.snapshot)
        result=self.post(scope='date_range',start='2026-01-01',end='2026-02-01',confirmed=True)
        self.assertEqual(result.status_code,200)
        self.assertEqual(result.json()['pipelines']['raw']['execution']['status'],'answer')
        self.assertEqual(r.h.sha(self.cfg.snapshot),before)
    def test_track_missing_stays_in_denominator(self):
        cases=[dict(id='x',expected=dict(status='answer')),dict(id='y',expected=dict(status='unsupported'))]
        result=s.score(dict(cases=[]),cases)['tracks']['raw']
        self.assertEqual(result['answer']['denominator'],1)
        self.assertEqual(result['answer']['missing'],1)
        self.assertEqual(result['unsupported']['correct'],0)
    def test_cached_case_remains_operator_diagnostic(self):
        cfg=replace(self.cfg,cached_requests={'opaque-id':dict(question=self.body['question'],plan=self.body['plan'])})
        client=TestClient(create_app(cfg))
        result=client.post('/staging/cached/opaque-id',json=dict(scope='all_selected_records',confirmed=True),headers=self.auth)
        self.assertEqual(result.status_code,200)
        self.assertEqual(result.json()['submission']['origin'],'operator_diagnostic')
        self.assertEqual(client.post('/staging/cached/missing',json={},headers=self.auth).status_code,404)


if __name__=='__main__':unittest.main()
