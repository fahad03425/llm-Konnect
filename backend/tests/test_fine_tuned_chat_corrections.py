import copy
from datetime import date
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.analytics import fine_tuned_chat as f
from app.analytics.planner_request_constraints import expiry_constraints,is_pure_greeting


class Corrections(unittest.TestCase):
    def plan(self,**kw):return dict(dict(metric='sales_line_amount',operation='sum',time='yesterday',group=[],filters={},scope='own',needs=[]),**kw)
    def tables(self):
        return {'sales.tbl_21':[dict(ID=11,TIME_STAMP='2026-10-20 10:00',GRAND_TOTAL=999),dict(ID=12,TIME_STAMP='2026-10-21',GRAND_TOTAL=888)],
            'sales.tbl_22':[dict(ID=1,TRANSACTION_ID=11,SUB_TOTAL='12.35',PRODUCT_NAME='Medicine A',UNIT_NAME='pack',source_file='sql://sales/tbl_22',source_row=1),
                            dict(ID=2,TRANSACTION_ID=11,SUB_TOTAL='7.65',PRODUCT_NAME='Medicine B',UNIT_NAME='tablet',source_file='sql://sales/tbl_22',source_row=2),
                            dict(ID=3,TRANSACTION_ID=12,SUB_TOTAL='500',PRODUCT_NAME='Medicine A',UNIT_NAME='pack',source_file='sql://sales/tbl_22',source_row=3)]}
    def inventory(self):
        return {'inventory.tbl_3':[dict(ID=n,NAME='Medicine '+str(n)) for n in range(1,16)],
            'inventory.tbl_10':[dict(ID=n,PRODUCT_ID=n if n<15 else 1,QUANTITY=1,SUB_ITEMS=0,EXPIRY_DATE='2026-11-'+str(20-n).zfill(2),BATCH_NUMBER='B'+str(n),source_file='sql://inventory/tbl_10',source_row=n) for n in range(1,16)]}
    def test_greetings_are_full_utterances(self):
        for q in ['hi','Hello!','Salam','thank you','kese ho']:self.assertTrue(is_pure_greeting(q))
        for q in ['hi, yesterday sales?','salam aj stock batao','highlight low stock']:self.assertFalse(is_pure_greeting(q))
    def test_sales_lines_are_not_invoice_totals(self):
        result=f.execute_plan(self.plan(),self.tables(),date(2026,10,21))
        self.assertEqual(result['result']['value'],20.0)
        self.assertEqual(result['source_count'],2)
    def test_group_and_literal_product_filter(self):
        p=self.plan(group=['product'])
        result=f.execute_plan(p,self.tables(),date(2026,10,21))
        self.assertEqual(result['result']['rows'],[['Medicine A',12.35],['Medicine B',7.65]])
        self.assertEqual(f.execute_plan(self.plan(filters={'product':'medicine a'}),self.tables(),date(2026,10,21))['result']['value'],12.35)
    def test_joins_reject_duplicates_orphans_and_nonfinite(self):
        for mutation,reason in [('duplicate','invoice_identity_not_unique'),('orphan','orphan_sales_line'),('amount','invalid_sales_line_amount')]:
            tables=self.tables()
            if mutation=='duplicate':tables['sales.tbl_21'].append(tables['sales.tbl_21'][0])
            elif mutation=='orphan':tables['sales.tbl_22'][0]['TRANSACTION_ID']=999
            else:tables['sales.tbl_22'][0]['SUB_TOTAL']='NaN'
            self.assertEqual(f.execute_plan(self.plan(),tables,date(2026,10,21))['reasons'],[reason])
    def test_selected_table_scope_and_filters_enforced(self):
        self.assertEqual(f.execute_plan(self.plan(),{'sales.tbl_21':[]},date(2026,10,21))['status'],'unsupported')
        self.assertEqual(f.execute_plan(self.plan(filters={'payment_method':'cash'}),self.tables(),date(2026,10,21))['status'],'unsupported')
    def test_forecast_has_specific_capability_reason(self):
        p=self.plan(scope='forecast',time='next_month',needs=['definition'])
        self.assertEqual(f.execute_plan(p,{},date(2026,10,21))['reasons'],['forecast_not_available_in_adapter'])
    def test_arbitrary_explicit_limit_preserved_without_mutation(self):
        p=self.plan(metric='expiry_batches',operation='list',time='now',filters={'expiry':'near'},needs=['definition']);old=copy.deepcopy(p)
        for n in [3,10,17]:
            lowered,details,changes,error=expiry_constraints(f'konsi {n} dawaiyan expire hone wali hain?',p)
            self.assertIsNone(error);self.assertEqual(lowered['filters']['limit'],n)
            result=f.execute_inventory(lowered,self.inventory(),date(2026,10,21),details)
            self.assertEqual(result['reasons'],['time_boundary']);self.assertEqual(result['request_details']['requested_limit'],n)
        self.assertEqual(p,old)
    def test_horizon_limit_and_earliest_order(self):
        p=self.plan(metric='expiry_batches',operation='list',time='now',filters={'expiry':'near'},needs=['definition'])
        p,details,_,error=expiry_constraints('next 30 days top 3 medicines expiring',p)
        self.assertIsNone(error);self.assertEqual(p['needs'],[])
        result=f.execute_inventory(p,self.inventory(),date(2026,10,21),details)
        rows=result['result']['rows'];self.assertEqual(len({r[1] for r in rows}),3)
        self.assertEqual([r[6] for r in rows],sorted(r[6] for r in rows))
        self.assertEqual(result['provenance']['requested_limit'],3)
    def test_product_limit_keeps_matching_batches(self):
        p=self.plan(metric='expiry_batches',operation='list',time='now',filters={'expiry':'near'},needs=[])
        p,details,_,_=expiry_constraints('top 1 medicines expiring next 30 days',p)
        result=f.execute_inventory(p,self.inventory(),date(2026,10,21),details)
        self.assertEqual(len(result['result']['rows']),2)
        self.assertEqual({row[1] for row in result['result']['rows']},{1})
    def test_limit_and_window_conflicts_not_overwritten(self):
        p=self.plan(metric='expiry_batches',filters={'expiry':'near','limit':5,'expiry_within_days':20},needs=[])
        self.assertEqual(expiry_constraints('top 7 medicines expiring',p)[3],'request_limit_conflict')
        self.assertEqual(expiry_constraints('next 30 days expiring',p)[3],'request_horizon_conflict')
    def test_days_are_not_item_limit_and_months_not_days(self):
        p=self.plan(metric='expiry_batches',filters={'expiry':'near'},needs=[])
        lowered,details,_,_=expiry_constraints('next 30 days expiry',p)
        self.assertNotIn('limit',lowered['filters'])
        self.assertNotIn('expiry_within_days',expiry_constraints('next 2 months expiry',p)[0]['filters'])
    def test_model_omission_keeps_requested_limit_but_never_clears_filters(self):
        p=self.plan(metric='expiry_batches',filters={'positive_stock':True,'sort':'descending'},needs=['definition'])
        lowered,details,_,error=expiry_constraints('konsi 10 dawaiyan expire hone wali hen?',p)
        self.assertEqual(details['requested_limit'],10)
        self.assertEqual(lowered['filters']['sort'],'descending')
        self.assertEqual(error,'expiry_predicate_requires_review')
    def test_pending_window_is_session_and_scope_bound(self):
        f.PENDING.clear();request=SimpleNamespace(session_id='test-scope',file_ids=['one'],source_files=[],domain='pharmacy')
        question,binding=f.followup_request('top 7 medicines expiring',request)
        f.remember_expiry_window(question,request,binding,dict(status='clarify',reasons=['time_boundary']))
        enriched,_=f.followup_request('30 din',request);self.assertIn('top 7',enriched);self.assertIn('30 din',enriched)
        f.remember_expiry_window(question,request,binding,dict(status='clarify',reasons=['time_boundary']))
        request.file_ids=['two'];self.assertEqual(f.followup_request('30 din',request)[0],'30 din')
    def test_product_sales_definition_clarification_and_options_followup(self):
        f.PENDING.clear()
        req=SimpleNamespace(session_id='sess_ps_test',file_ids=['db_sales_tbl_21','db_sales_tbl_22'],source_files=[],domain='pharmacy')
        binding=(tuple(sorted(req.file_ids)),(),'pharmacy')
        pred=dict(repaired_plan=dict(metric='sold_quantity',operation='sum',time='current_month',group=['product'],filters={},scope='own',needs=['definition']))
        f.remember_expiry_window('is mahine kon kon se products biky hen?',req,binding,dict(status='clarify',reasons=['product_sales_definition']),pred)
        self.assertIn('sess_ps_test',f.PENDING)
        # Test Option 1 (Quantity)
        q,_,ret=f.followup_request('Quantity Sold',req,with_prediction=True)
        self.assertEqual(ret['execution_context']['product_sales_basis'],'quantity')
        # Test Option 2 (Amount)
        f.remember_expiry_window('is mahine kon kon se products biky hen?',req,binding,dict(status='clarify',reasons=['product_sales_definition']),pred)
        q,_,ret=f.followup_request('2',req,with_prediction=True)
        self.assertEqual(ret['execution_context']['product_sales_basis'],'amount')

    def test_all_record_variants_keep_the_pending_revenue_plan(self):
        request = SimpleNamespace(session_id='all-record-variants', file_ids=['sales'], source_files=[], domain='pharmacy')
        binding = (('sales',), (), 'pharmacy')
        question = 'calculate my revenue'
        prediction = {'repaired_plan': self.plan(metric='invoice_amount', needs=['time'])}
        for choice in ('all record', 'all records', 'For all selected records!'):
            with self.subTest(choice=choice):
                f.remember_expiry_window(question, request, binding, {'status': 'clarify', 'reasons': ['time']}, prediction)
                original, _, retained = f.followup_request(choice, request, with_prediction=True)
                self.assertEqual(original, question)
                self.assertEqual(retained['repaired_plan']['metric'], 'invoice_amount')
                self.assertEqual(retained['execution_context']['reporting_period'], 'all')

    def test_connected_db_cannot_infer_unselected_tables(self):
        from app.analytics.generic_source import load_connected_db_tables
        from unittest.mock import MagicMock,patch
        registry=MagicMock()
        with patch('app.analytics.generic_source.SQLConnector'):
            with self.assertRaisesRegex(ValueError,'outside selected scope'):
                load_connected_db_tables(('AnyDB',[],registry),self.plan())


if __name__=='__main__':unittest.main()


