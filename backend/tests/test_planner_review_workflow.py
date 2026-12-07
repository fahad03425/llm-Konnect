import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

BACKEND=Path(__file__).resolve().parents[1];sys.path.insert(0,str(BACKEND))
ROOT=BACKEND/'training/roman_urdu_planner/project_shadow_v5_selection'
from app.analytics.planner_contracts import response


def load_review_tool(filename):
    path = ROOT / filename
    if not path.is_file():
        raise unittest.SkipTest(f"Optional planner research tool is absent: {filename}")
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
    def tearDown(self):self.tmp.cleanup()
    def reviews(self):
        return {k:dict(id=k,rationale='independently supplied rationale',expected=dict(status='clarify',reasons=['unit']))
                for k in ['reviewer_1','reviewer_2','adjudicator']}
    def test_exact_wording_duplicate_and_freeze(self):
        q = load_review_tool("qualification_collection.py")
        question='  Test wording  '
        event=q.collect(question,'contributor-a','session-a',self.root)
        self.assertEqual(json.loads((self.root/(event+'.json')).read_text())['question'],question)
        with self.assertRaises(ValueError):q.collect(question,'other','other',self.root)
        reviews=self.root/'reviews.json';reviews.write_text(json.dumps({event:self.reviews()}))
        self.assertEqual(q.seal(self.root,reviews,'a'*64),1)
        self.assertTrue((self.root/'FROZEN.json').exists())
        with self.assertRaises(ValueError):q.collect('Another question','a','b',self.root)
        with self.assertRaises(FileExistsError):q.seal(self.root,reviews,'a'*64)
    def test_no_empty_qualification(self):
        q = load_review_tool("qualification_collection.py")
        p=self.root/'reviews.json';p.write_text('{}')
        with self.assertRaises(ValueError):q.seal(self.root,p,'a'*64)
    def test_independent_review_and_numeric_evidence_required(self):
        q = load_review_tool("qualification_collection.py")
        event=q.collect('Test wording','a','b',self.root)
        reviews=self.reviews();reviews['reviewer_2']['id']=reviews['reviewer_1']['id']
        p=self.root/'reviews.json';p.write_text(json.dumps({event:reviews}))
        with self.assertRaises(ValueError):q.seal(self.root,p,'a'*64)
        reviews=self.reviews();reviews['adjudicator']['expected']=dict(status='answer',result=dict(value=1))
        p.write_text(json.dumps({event:reviews}))
        with self.assertRaises(ValueError):q.seal(self.root,p,'a'*64)
    def test_operator_observation_cannot_become_real_user_gold(self):
        rev = load_review_tool("review_observations.py")
        event='a'*32
        (self.root/(event+'.json')).write_text(json.dumps(dict(submission=dict(origin='operator_diagnostic'))))
        p=self.root/'reviews.json';p.write_text(json.dumps({event:self.reviews()}))
        with self.assertRaises(ValueError):rev.freeze(self.root,p,self.root/'gold.json')
    def test_clarification_contains_each_required_question(self):
        result=response(dict(status='clarify',reasons=['threshold','unit','time_boundary']))
        self.assertEqual([r['requirement'] for r in result['questions']],['threshold','unit','time_boundary'])
        self.assertNotIn('result',result)
    def test_unsupported_does_not_claim_calculation(self):
        result=response(dict(status='unsupported',reasons=['batch_identity_missing']))
        self.assertEqual(result['action'],'unsupported');self.assertNotIn('result',result)


if __name__=='__main__':unittest.main()
