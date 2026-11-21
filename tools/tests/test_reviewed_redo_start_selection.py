"""Reselected originals survive resume only with current, clean review evidence."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from tools.tests.test_camera_grammar_start_frames import npl as n, PipelineFixture, STAMPED, RedoSwitchTests

class SelectedStartTest(unittest.TestCase):
    def fixture(self, root):
        uid='E03-VU-001'; root.mkdir(exist_ok=True)
        key=root/'key.png'; key.write_bytes(b'clean reviewed frame')
        reports=root/'reports'; q1=reports/'qa/q1'/uid/'admission_result.json'; q1.parent.mkdir(parents=True)
        q1.write_text(json.dumps({'asset_sha256':n.sha256_file(key),'downstream_status':'ADMITTED_FOR_VIDEO_SUBMIT'}))
        sfe=root/'sfe.json';sfe.write_text(json.dumps({'reference_sha256':n.sha256_file(key),'status':'PASS'}))
        tx=root/'tx.json';tx.write_text(json.dumps({'tasks':[{'unit_id':uid,'provider_scope_projection':{'population_scope_verification_required':True}}]}))
        contract=root/'contract.json';contract.write_text('{}')
        row={'decision':'REUSE_REVIEWED_CURRENT_START_FRAME','selected_by':n.REVIEWER_ID,'reason':'newly reviewed original is clean; candidate is worse','selected_at':'2026-11-21T00:00:00Z','failed_clip_sha256':'failed-video-sha','reference_sha256':n.sha256_file(key),'q1_admission_sha256':n.sha256_file(q1),'sfe_evidence_sha256':n.sha256_file(sfe)}
        selection=reports/'E03_REVIEWED_REDO_START_FRAME_SELECTIONS.json';selection.write_text(json.dumps({'schema':'nalu.reviewed_redo_start_frame_selections.v1','episode':'E03','units':{uid:row}}))
        ctx=SimpleNamespace(episode='E03',p=SimpleNamespace(preprod_reports=reports,video_transaction=tx,contract=contract))
        return ctx,uid,key,q1,sfe,selection
    def test_current_review_can_reuse_old_file_without_touching_timestamp(self):
        with tempfile.TemporaryDirectory() as td:
            ctx,uid,key,q1,sfe,selection=self.fixture(Path(td));before=key.stat().st_mtime_ns
            with patch.object(n,'start_frame_receipt_path',return_value=sfe),patch.object(n,'s6_population_readiness',return_value={'status':'PASS'}):
                self.assertTrue(n.reviewed_redo_start_frame_reuse(ctx,uid,key,{'media_sha256':'failed-video-sha'}))
            self.assertEqual(before,key.stat().st_mtime_ns)
    def test_stale_image_q1_or_sfe_cannot_reuse(self):
        for what in ('image','q1','sfe','selection'):
            with self.subTest(what=what),tempfile.TemporaryDirectory() as td:
                ctx,uid,key,q1,sfe,selection=self.fixture(Path(td));{'image':key,'q1':q1,'sfe':sfe,'selection':selection}[what].write_bytes(b'changed')
                with patch.object(n,'start_frame_receipt_path',return_value=sfe),patch.object(n,'s6_population_readiness',return_value={'status':'PASS'}):
                    self.assertFalse(n.reviewed_redo_start_frame_reuse(ctx,uid,key,{'media_sha256':'failed-video-sha'}))
    def test_failed_population_and_different_failed_clip_still_require_repair(self):
        with tempfile.TemporaryDirectory() as td:
            ctx,uid,key,q1,sfe,selection=self.fixture(Path(td))
            for status in ('FAIL','UNCERTAIN',None):
                with self.subTest(status=status),patch.object(n,'start_frame_receipt_path',return_value=sfe),patch.object(n,'s6_population_readiness',return_value={'status':status}):
                    self.assertFalse(n.reviewed_redo_start_frame_reuse(ctx,uid,key,{'media_sha256':'failed-video-sha'}))
            with patch.object(n,'start_frame_receipt_path',return_value=sfe),patch.object(n,'s6_population_readiness',return_value={'status':'PASS'}):
                self.assertFalse(n.reviewed_redo_start_frame_reuse(ctx,uid,key,{'media_sha256':'different-clip'}))
    def test_filtered_wave_uses_full_plan_only_when_declarations_match(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);ctx,uid,key,q1,sfe,selection=self.fixture(root);ctx.p.preprod=root
            ctx.p.video_transaction.write_text('{"tasks": []}')
            candidate={'unit_id':uid,'editorial_shot_ids':['S1'],'ordered_prompt_specs':[{'cast':['one'],'props':[]}],'provider_scope_projection':{'population_scope_verification_required':True}}
            (root/'E03_GROUPED_SEEDANCE_MANIFEST_PLANNING_V1.json').write_text(json.dumps({'units':[candidate]}))
            (root/'E03_VIDEO_UNIT_GROUPING_PLAN_V1.json').write_text(json.dumps({'units':[{'unit_id':uid,'editorial_shot_ids':['S1']}]}))
            editorial=root/'E03_EDITORIAL_SEEDANCE_MANIFEST_V1.json'
            with patch.object(n,'start_frame_receipt_path',return_value=sfe),patch.object(n,'s6_population_readiness',return_value={'status':'PASS'}):
                for cast,want in [(['one'],True),(['different'],False)]:
                    editorial.write_text(json.dumps({'shots':[{'shot_id':'S1','prompt_spec':{'cast':cast,'props':[]}}]}))
                    self.assertEqual(n.reviewed_redo_start_frame_reuse(ctx,uid,key,{'media_sha256':'failed-video-sha'}),want)

    def test_scheduler_keeps_explicit_selection_and_does_not_park(self):
        import os,time
        with tempfile.TemporaryDirectory() as td,PipelineFixture(Path(td),STAMPED) as fx:
            kf=fx.ctx.p.keyframes/'E03-S01-01-keyframe-v1.png';kf.write_bytes(b'clean');os.utime(kf,(time.time()-60,time.time()-60));RedoSwitchTests()._failed_q2(fx,'E03-VU-001')
            with patch.object(n,'reviewed_redo_start_frame_reuse',return_value=True):
                self.assertEqual(n.redo_switch_start_frames(fx.ctx),[])
            self.assertTrue(kf.exists())
if __name__=='__main__':unittest.main()
