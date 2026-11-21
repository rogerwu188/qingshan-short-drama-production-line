"""A failed lifecycle alone must never release the video's pending cost."""
import copy
import hashlib
import importlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'lines/nalu/runtime/tools'))
B = importlib.import_module('nalu_budget_ledger')

class VerifiedRefundTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.credit = {'results':[{'task_id':'task-a','status':'PASS_ZERO_REFUNDED','net_charged_credits':0,'statement_rows':[{'project_id':'task-a','event_description':'SingleGenerateVideo','event_type':kind,'credit':value} for kind,value in [('Pay','-12'),('Refund','12')]]}]}
        self.remote = {'results':[{'task_id':'task-a','code':200,'status':'failed'}]}
    def payload(self):
        out = {'state':'TERMINAL_FAILED_REFUNDED','task_id':'task-a','net_charged_credits':0}
        for key,data in [('credit_evidence',self.credit),('provider_status_evidence',self.remote)]:
            p=self.root/(key+'.json');p.write_text(json.dumps(data));out[key]={'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
        return out
    def test_exact_refund_is_settled(self):
        p=self.payload();self.assertTrue(B.verified_terminal_refund(p))
        dest=self.root/'workflow/tasks/giggle_video_submit_transactions/E01/a.json';dest.parent.mkdir(parents=True);dest.write_text(json.dumps(p))
        with mock.patch.object(B,'ENGINE_ROOT',self.root), mock.patch.object(B,'scan_speech_spend',return_value={'unresolved_transactions':[]}):
            self.assertEqual(B.scan_transaction_states('E01')['unresolved_transactions'],[])
    def test_no_evidence_stays_blocked(self):
        self.assertFalse(B.verified_terminal_refund({'state':'TERMINAL_FAILED_REFUNDED','task_id':'task-a'}))
    def test_stale_sha_stays_blocked(self):
        p=self.payload();Path(p['credit_evidence']['path']).write_text('{}');self.assertFalse(B.verified_terminal_refund(p))
    def test_partial_refund_stays_blocked(self):
        self.credit['results'][0]['statement_rows'][1]['credit']='6';self.assertFalse(B.verified_terminal_refund(self.payload()))
    def test_other_task_cannot_cover_refund(self):
        self.credit['results'][0]['statement_rows'][1]['project_id']='task-b';self.assertFalse(B.verified_terminal_refund(self.payload()))
    def test_running_task_not_settled(self):
        self.remote['results'][0]['status']='running';self.assertFalse(B.verified_terminal_refund(self.payload()))
    def test_no_pay_not_settled(self):
        self.credit['results'][0]['statement_rows']=[];self.assertFalse(B.verified_terminal_refund(self.payload()))
    def test_nonfinite_amount_not_settled(self):
        for r in self.credit['results'][0]['statement_rows']:r['credit']='Infinity'
        self.assertFalse(B.verified_terminal_refund(self.payload()))
if __name__=='__main__':unittest.main()
