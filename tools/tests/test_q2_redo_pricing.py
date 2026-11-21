"""Repair selection must budget the same validated quote as actual submission."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'lines/nalu/runtime/tools'))
import nalu_pipeline as n

class RedoPriceTest(unittest.TestCase):
    def run_plan(self, quote):
        with tempfile.TemporaryDirectory() as td:
            p=Path(td); video=p/'video'; video.mkdir(); q2=p/'q2'; q2.mkdir()
            uid='E01-VU-001'; (video/(uid+'.mp4')).write_bytes(b'only test fixture')
            (q2/uid).mkdir(); (q2/uid/'prepare.json').write_text(json.dumps({'push_in':{'status':'FAIL'},'media_sha256':'a'*64}))
            (p/'E01_VIDEO_UNIT_GROUPING_PLAN_V1.json').write_text(json.dumps({'units':[{'unit_id':uid}]}))
            task={'unit_id':uid,'episode':'E01','model':'MiniMax-H3','duration_seconds':4,'resolution':'768p'}
            manifest=p/'transactions.json';manifest.write_text(json.dumps({'tasks':[task]}))
            ctx=SimpleNamespace(episode='E01',dry=False,run_id='test',p=SimpleNamespace(preprod=p,video_media=video,q2_dir=q2,video_transaction=manifest),budget_check=lambda *a,**k:{'budget_verdict':{'headroom_credits':10}},say=lambda *a:None)
            with patch.object(n,'_camera_grammar_on',return_value=True),patch.object(n,'ctx_render_style',return_value='live_action'),patch.object(n,'_wave_state_path',return_value=p/'state.json'),patch.object(n,'_owner_accepted_clips',return_value={}),patch.object(n,'episode_video_model',return_value='MiniMax-H3'),patch.object(n,'episode_video_resolution',return_value='768p'),patch('tools.video_pricing_policy.quote',side_effect=quote) as quoted:
                result=n.s6_q2_auto_redo(ctx)
                quoted.assert_called_once_with(task)
                return result
    def test_affordable_repair_uses_submission_reservation(self):
        result=self.run_plan(lambda task:{'reserved_credits':8})
        self.assertEqual(result['planned_credits'],8)
        self.assertEqual(result['status'],'PARKED_FOR_REDO')
    def test_expensive_quote_is_not_replaced_with_cheaper_guess(self):
        result=self.run_plan(lambda task:{'reserved_credits':62})
        self.assertEqual(result['selected'],[])
        self.assertEqual(result['skipped'][0]['reason'],'BUDGET_HEADROOM_SHORT')
    def test_invalid_policy_stops_before_parking(self):
        def invalid(task):raise ValueError('VIDEO_PRICE_POLICY_EXPIRED')
        with self.assertRaisesRegex(ValueError,'VIDEO_PRICE_POLICY_EXPIRED'):self.run_plan(invalid)
if __name__=='__main__':unittest.main()
