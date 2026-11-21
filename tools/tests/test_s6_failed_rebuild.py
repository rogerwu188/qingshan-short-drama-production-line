"""A crashed compiler cannot authorize submission from an older PASS report."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'lines/nalu/runtime/tools'))
import nalu_pipeline as pipeline

class FailedRebuildTest(unittest.TestCase):
    def test_nonzero_rebuild_never_reads_stale_pass_report_or_submits(self):
        ctx = SimpleNamespace(p=SimpleNamespace(), run=mock.Mock())
        rebuilt = pipeline.StageResult(pipeline.BLOCKED)
        rebuilt.steps = [{'name':'s2_build_nalu_preproduction_with_keyframes','exit_code':1}]
        with mock.patch.object(pipeline,'s6_action_role_evidence',return_value={'status':'PASS'}), \
             mock.patch.object(pipeline,'record_start_frames_as_submitted',return_value={}), \
             mock.patch.object(pipeline,'s6_compile',return_value=rebuilt), \
             mock.patch.object(pipeline,'read_json') as read:
            result = pipeline._stage_s6_body(ctx,ready_units=['E67-VU-027'])
        self.assertEqual(result.status,pipeline.BLOCKED)
        self.assertIn('VIDEO_COMPILE_FAILED_CURRENT_RUN', result.blockers)
        read.assert_not_called()
        ctx.run.assert_not_called()
