"""A generated successor keeps the start frame it was submitted with after its predecessor is redone.

Cluster-2 焚骨宴 E01, 2026-12-04: VU-006 was redone once (Q2 duplicate limbs) and its new tail became the
recompiled opening reference of VU-007.  VU-007 was already generated (its burn retry had kept the ORIGINAL take,
which re-parks both clips, so no binding looked live any more) and the wave state had no
``start_frame_as_submitted`` row for it.  The final compile bound VU-007 to the new tail:
Q1_ASSET_SHA_MISMATCH -> SEMANTIC_ANCHOR_EVIDENCE_INVALID, S6 BLOCKED.

The submission is recovered from the durable transaction history, the row is sticky while the same clip is on
disk, and the old tail is found again (parked under real_final_frames/_superseded_*/).  The Q1 SHA gate itself is
untouched: the recompiled reference simply IS the reviewed image again.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "lines" / "nalu" / "runtime" / "tools"
for _p in (TOOLS, ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import nalu_pipeline as npl  # noqa: E402
from tools.tests.test_camera_grammar_start_frames import STAMPED, PipelineFixture  # noqa: E402


def _iso(epoch: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(epoch)) + ".000000Z"


class Case:
    """E03-VU-001 (predecessor, redone) -> E03-VU-002 (generated on VU-001's OLD tail, retry kept the original)."""

    def __init__(self, fx: PipelineFixture):
        self.fx = fx
        pre = fx.ctx.p.preprod
        now = time.time()
        # the old tail VU-002 was submitted with, parked by the predecessor redo; the new tail is live
        self.old_tail = pre / "real_final_frames" / "_superseded_RUNX_q2_controlled_once" / "E03-VU-001.png"
        self.old_tail.parent.mkdir(parents=True)
        self.old_tail.write_bytes(b"OLD tail of VU-001")
        fx.tail.write_bytes(b"NEW tail of VU-001 after its redo")
        self.old_sha = npl.sha256_file(self.old_tail)
        # this module's nalu_pipeline may be another module object than the fixture's (full-suite import order):
        # point ITS engine root at the temp dir too
        self._engine = mock.patch.object(npl, "ENGINE", fx.tmp / "engine")
        self._engine.start()
        self.store = npl.ENGINE / "workflow/tasks/giggle_video_submit_transactions/E03"
        self.store.mkdir(parents=True)
        refs = [self.old_sha, "identity", "prop"]
        for name, task_id, bound in (("orig", "T-ORIG", now - 3600), ("retry", "T-RETRY", now - 1800)):
            (self.store / f"E03-VU-002__{name}.json").write_text(json.dumps({
                "state": "SUBMITTED_TASK_ID_BOUND", "task_id": task_id, "task_key": "E03-VU-002",
                "submission_fingerprint": name, "response_recorded_at": _iso(bound),
                "prompt_sha256": "p-" + name, "reference_sha256": refs, "provider_remote_status": "completed"}))
        # the burn retry's final decision restored the original take: both clips were re-parked just now
        video = fx.ctx.p.video_media
        self.clip = video / "E03-VU-002.mp4"
        self.clip.write_bytes(b"original take")
        os.utime(self.clip, (now - 3000, now - 3000))  # landed after T-ORIG was bound, before T-RETRY
        park = video / "_superseded_RUNY_burn_retry_final"
        park.mkdir()
        (park / "E03-VU-002.mp4").write_bytes(b"retry take")
        self.retry_take = park / "E03-VU-002.mp4"

    def close(self):
        self._engine.stop()

    def write_retry_record(self):
        state_path = self.fx.ctx.p.preprod_reports / "E03_S6_WAVE_STATE.json"
        state = json.loads(state_path.read_text()) if state_path.is_file() else {}
        state["s6_burn_retry"] = {"E03-VU-002": {"status": "UNRESOLVED", "takes": [
            {"sha256": npl.sha256_file(self.clip), "retry": 0, "request": {"task_id": "T-ORIG"}},
            {"sha256": npl.sha256_file(self.retry_take), "retry": 1, "request": {"task_id": "T-RETRY"}}]}}
        state_path.write_text(json.dumps(state))


class SuccessorKeepsSubmittedStartFrame(unittest.TestCase):

    def test_no_live_binding_after_restore_but_history_names_the_take(self):
        with tempfile.TemporaryDirectory() as d, PipelineFixture(Path(d), STAMPED) as fx:
            case = Case(fx)
            self.addCleanup(case.close)
            self.assertEqual(npl.s6_live_bindings(fx.ctx, "E03-VU-002"), [])  # the 焚骨宴 precondition
            take = npl.bound_take_on_disk(fx.ctx, "E03-VU-002")
            self.assertEqual(take["task_id"], "T-ORIG")
            self.assertEqual(take["recovered_from"], "TRANSACTION_BOUND_BEFORE_CLIP_LANDED")
            case.write_retry_record()
            take = npl.bound_take_on_disk(fx.ctx, "E03-VU-002")
            self.assertEqual((take["task_id"], take["recovered_from"]), ("T-ORIG", "S6_RETRY_TAKE_RECORD"))

    def test_row_is_recorded_and_the_compile_finds_the_old_tail(self):
        import build_nalu_preproduction as bnp
        with tempfile.TemporaryDirectory() as d, PipelineFixture(Path(d), STAMPED) as fx:
            case = Case(fx)
            self.addCleanup(case.close)
            case.write_retry_record()
            rows = npl.record_start_frames_as_submitted(fx.ctx)
            row = rows["E03-VU-002"]
            self.assertFalse(row["predecessor_tail_submitted"])  # the NEW tail was never submitted
            self.assertEqual(row["reference_sha256"][0], case.old_sha)
            self.assertEqual(row["task_id"], "T-ORIG")
            pre = fx.ctx.p.preprod
            self.assertEqual(bnp.submitted_without_tail_units(pre, "E03", STAMPED), {"E03-VU-002"})
            got = bnp.as_submitted_start_frame(pre, "E03", "E03-VU-002",
                                               [pre / "keyframes", pre / "real_final_frames"])
            self.assertEqual((got["path"], got["sha256"]), (str(case.old_tail), case.old_sha))

    def test_a_later_predecessor_redo_never_rebinds_the_same_clip(self):
        with tempfile.TemporaryDirectory() as d, PipelineFixture(Path(d), STAMPED) as fx:
            case = Case(fx)
            self.addCleanup(case.close)
            first = npl.record_start_frames_as_submitted(fx.ctx)["E03-VU-002"]
            # the history becomes unreadable (store moved) and the predecessor is redone once more
            for path in case.store.glob("*.json"):
                path.unlink()
            fx.tail.write_bytes(b"THIRD tail of VU-001")
            again = npl.record_start_frames_as_submitted(fx.ctx)["E03-VU-002"]
            self.assertEqual(again["reference_sha256"], first["reference_sha256"])
            self.assertEqual(again["task_id"], "T-ORIG")
            self.assertFalse(again["predecessor_tail_submitted"])
            self.assertEqual(again["tail_sha256"], npl.sha256_file(fx.tail))

    def test_a_new_clip_decides_afresh(self):
        with tempfile.TemporaryDirectory() as d, PipelineFixture(Path(d), STAMPED) as fx:
            case = Case(fx)
            self.addCleanup(case.close)
            npl.record_start_frames_as_submitted(fx.ctx)
            case.clip.unlink()  # the successor itself is parked for a redo
            self.assertNotIn("E03-VU-002", npl.record_start_frames_as_submitted(fx.ctx))

    def test_terminally_failed_or_later_bindings_are_not_the_take(self):
        with tempfile.TemporaryDirectory() as d, PipelineFixture(Path(d), STAMPED) as fx:
            case = Case(fx)
            self.addCleanup(case.close)
            orig = case.store / "E03-VU-002__orig.json"
            row = json.loads(orig.read_text())
            orig.write_text(json.dumps({**row, "remote_terminal_state": "failed"}))
            # only T-RETRY is left and it was bound after the clip landed: no guess
            self.assertIsNone(npl.bound_take_on_disk(fx.ctx, "E03-VU-002"))


class Q1ShaGateIsKept(unittest.TestCase):
    def test_gate_source_still_compares_q1_sha_with_the_first_reference(self):
        src = (TOOLS / "build_nalu_preproduction.py").read_text(encoding="utf-8")
        self.assertIn('q1_payload.get("asset_sha256") == first_ref.get("sha256")', src)
        self.assertIn('admission["status"] = "Q1_ASSET_SHA_MISMATCH"', src)


if __name__ == "__main__":
    unittest.main()
