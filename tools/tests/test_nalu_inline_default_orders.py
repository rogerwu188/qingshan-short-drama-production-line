"""INLINE_DEFAULT_ORDERS_V1 (ROAN job_da7519b5, 2026-12-23): the §5 default-terms orders the heartbeat records after
a mechanical S6 / S7 stop are recorded by the engine at the stop itself, and the run goes on.

On that episode the tick recorded seq 8-16 one stop at a time and re-ran the stage after each: S7 seven times
(7.5-14.5 min each), S6 twice (4 min each).  The decision, the tool, the order text and the refusals are the tick's
own (``codex_production.stop_default_plan`` is ``mechanical_plan`` without the state-file read), so the orders are
the same; only the re-run is gone.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "skills" / "nalu-claude-code" / "scripts"
TOOLS = ROOT / "lines" / "nalu" / "runtime" / "tools"
for _p in (SCRIPTS, TOOLS, ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import codex_production as cp  # noqa: E402
import nalu_pipeline as npl  # noqa: E402

# the stops of job_da7519b5 E01, as the run logs show them
LOUDNESS_FAIL = "UNIT_LOUDNESS_OUT_OF_ROLE_RANGE:E01-VU-002:-12.1:DIALOGUE"
CAMERA_STOP = "FINAL_CUT_CAMERA_MOTION_FAIL:CAMERA_LOCKED_OFF_SHARE_BELOW_55PCT:0.125,CAMERA_UNSTABLE_UNITS:1"
AUDIENCE_STOP = 'FINAL_CUT_AUDIENCE_DETECTORS_FAIL:"emotion_dynamics": "UNVERIFIED"'


class _Roots(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.runtime, self.engine = root / "runtime", root / "engine"
        (self.runtime / "runtime").mkdir(parents=True)
        self.engine.mkdir()
        self.saved = dict(os.environ)
        os.environ.update(NALU_RUNTIME_ROOT=str(self.runtime), NALU_ENGINE_ROOT=str(self.engine))
        os.environ.pop("NALU_INLINE_DEFAULT_ORDERS", None)
        self.cand = self.runtime / "E01_final_candidate_9x16.mp4"
        self.cand.write_bytes(b"cut")
        self.sha = hashlib.sha256(b"cut").hexdigest()
        self.recorded: list = []
        self._patch("record_default_order",
                    lambda *a: self.recorded.append(a) or {"status": "RECORDED", "seq": 8 + len(self.recorded)})

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved)
        self.tmp.cleanup()

    def _patch(self, name, fn):
        saved = getattr(cp, name)
        setattr(cp, name, fn)
        self.addCleanup(setattr, cp, name, saved)

    def session(self):
        (cp.run_dir("E01") / "session.json").write_text(json.dumps({"log": "x"}), encoding="utf-8")

    def loudness_stop(self):
        lev = self.runtime / "E01_final_levelled_9x16.mp4"
        lev.write_bytes(b"lev")
        return ["RELEASE_AUDIO_LEVELLING_FAILED"], {"release_audio_loudness_acceptance_lookup": {
            "gate_id": "RELEASE-AUDIO-LOUDNESS", "failing": [LOUDNESS_FAIL], "media": str(lev)}}

    def gate_stop(self):
        needed = [{"gate_id": "FINAL-CUT-CAMERA-MOTION",
                   "detectors": ["CAMERA_LOCKED_OFF_SHARE_BELOW_55PCT:0.125", "CAMERA_UNSTABLE_UNITS:1"],
                   "media": [f"camera_motion={self.cand}", f"CAMERA_LOCKED_OFF_SHARE_BELOW_55PCT={self.cand}",
                             f"CAMERA_UNSTABLE_UNITS={self.cand}"], "media_sha256": self.sha, "acceptable": True},
                  {"gate_id": "FINAL-CUT-AUDIENCE-DETECTORS", "detectors": ["emotion_dynamics"],
                   "media": [f"loudness={self.cand}", f"emotion_dynamics={self.cand}"], "media_sha256": self.sha,
                   "acceptable": True}]
        return [CAMERA_STOP, AUDIENCE_STOP], {"s7_gate_orders_needed": needed}


class SamePlanAsTheTick(_Roots):
    def test_stop_default_plan_is_mechanical_plan_on_the_same_stop(self):
        for blockers, details in (self.loudness_stop(), self.gate_stop()):
            path = self.runtime / "runtime" / "pipeline_state" / "E01.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"stages": {"S7": {"status": "BLOCKED", "blockers": blockers,
                                                          "details": details}}}), encoding="utf-8")
            self.assertEqual(cp.stop_default_plan("E01", "S7", blockers, details), cp.mechanical_plan("E01", "S7"))
            self.assertIsNotNone(cp.mechanical_plan("E01", "S7"))

    def test_inline_records_exactly_what_the_tick_records(self):
        self.session()
        blockers, details = self.gate_stop()
        out = cp.inline_default_orders("E01", "S7", blockers, details)
        self.assertEqual((out["status"], out["seqs"], out["kind"]), ("RECORDED", [9, 10], "S7_GATE_DEFAULTS"))
        inline = list(self.recorded)
        self.recorded.clear()
        plan = cp.mechanical_plan  # the tick's path, on the same stop written to the state file
        path = self.runtime / "runtime" / "pipeline_state" / "E01.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"stages": {"S7": {"status": "BLOCKED", "blockers": blockers,
                                                      "details": details}}}), encoding="utf-8")
        for o in plan("E01", "S7")["orders"]:
            cp.record_default_order("E01", o["gate_id"], o["detectors"], o["media"], o["context"])
        self.assertEqual(inline, self.recorded)
        status = (self.runtime / "series" / "STATUS.md").read_text(encoding="utf-8")
        self.assertIn("机械停点在运行中处理（不重跑）", status)

    def test_once_per_stop(self):
        self.session()
        blockers, details = self.loudness_stop()
        self.assertEqual(cp.inline_default_orders("E01", "S7", blockers, details)["status"], "RECORDED")
        self.assertEqual(cp.inline_default_orders("E01", "S7", blockers, details)["status"], "ALREADY_TRIED")
        self.assertEqual(len(self.recorded), 1)


class OnlyWhereTheTickWouldAnswer(_Roots):
    def test_no_producer_session_records_nothing(self):
        self.assertEqual(cp.inline_default_orders("E01", "S7", *self.loudness_stop())["status"], "NO_PRODUCER_SESSION")
        self.assertEqual(self.recorded, [])

    def test_switch_off(self):
        self.session()
        os.environ["NALU_INLINE_DEFAULT_ORDERS"] = "0"
        self.assertEqual(cp.inline_default_orders("E01", "S7", *self.loudness_stop())["status"], "OFF")
        self.assertEqual(self.recorded, [])

    def test_owner_review_line_waits(self):
        self.session()
        (self.runtime / "qingshan.json").write_text(json.dumps({"project": {"owner_review_required": True}}))
        self.assertEqual(cp.inline_default_orders("E01", "S7", *self.loudness_stop())["status"],
                         "OWNER_REVIEW_REQUIRED")
        self.assertEqual(self.recorded, [])

    def test_a_stop_with_another_blocker_is_not_answered(self):
        self.session()
        blockers, details = self.gate_stop()
        out = cp.inline_default_orders("E01", "S7", blockers + ["H3_BURNED_TEXT_STILL_VISIBLE"], details)
        self.assertEqual(out["status"], "NO_PLAN")
        self.assertEqual(self.recorded, [])

    def test_postgen_content_orders_stay_with_the_tick(self):
        # POST-GENERATION-QA-ADMISSION decides between a redo and an order: not an inline kind
        self.assertNotIn("POST_GENERATION_QA", cp.INLINE_KINDS)

    def test_unpaid_or_dry_pipeline_run_never_asks(self):
        self.session()
        for ctx in (SimpleNamespace(episode="E01", dry=True, paid_enabled=True, say=print),
                    SimpleNamespace(episode="E01", dry=False, paid_enabled=False, say=print)):
            self.assertIsNone(npl.inline_default_orders(ctx, "S7", *self.loudness_stop()))
        self.assertEqual(self.recorded, [])


class NotAProductionRun(_Roots):
    def test_pipeline_of_another_runtime_never_records(self):
        self.session()   # a producer session in the env's runtime, but this pipeline runs on another one
        ctx = type("C", (), {"episode": "E01", "dry": False, "paid_enabled": True, "say": staticmethod(print)})()
        self.assertIsNone(npl.inline_default_orders(ctx, "S7", *self.loudness_stop()))
        self.assertEqual(self.recorded, [])
        os.environ.pop("NALU_RUNTIME_ROOT")
        self.assertIsNone(npl.inline_default_orders(ctx, "S7", *self.loudness_stop()))
        self.assertNotIn("NALU_RUNTIME_ROOT", os.environ)


class RealRecorderRoundTrip(unittest.TestCase):
    """The real record_supervisor_order.py writes the order; the S7 release lookup reads it in the same run."""

    def test_final_release_order_recorded_inline_releases_the_cut(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            runtime = tmp / "runtime"
            (runtime / "runtime").mkdir(parents=True)
            inbox = tmp / "private" / "SUPERVISOR_ORDERS.json"
            inbox.parent.mkdir()
            saved = dict(os.environ)
            try:
                os.environ.update(NALU_RUNTIME_ROOT=str(runtime), NALU_ENGINE_ROOT=str(ROOT),
                                  NALU_SUPERVISOR_ORDERS_PATH=str(inbox), NALU_LINE_OWNER_ID="owner")
                (cp.run_dir("E01") / "session.json").write_text("{}", encoding="utf-8")
                (cp.run_dir("E01") / cp.INLINE_ORDERS_LEDGER).unlink(missing_ok=True)
                cand = tmp / "E01_final_candidate_9x16.mp4"
                cand.write_bytes(b"cut")
                (tmp / "final_qa").mkdir()
                ctx = SimpleNamespace(episode="E01", dry=False, paid_enabled=True, say=lambda *_a: None,
                                      p=SimpleNamespace(final_candidate=cand, assembly=tmp),
                                      authority={"orders_path": str(inbox), "line_owner_id": "owner",
                                                 "latest_order_seq": 0}, authority_blockers=[])
                qa = {"stage_gate_rows": [{"gate_id": "FINAL-CUT-QUALITY", "status": "REJECT_RECUT"}],
                      "stage_gate_summary": ""}
                first = npl.s7_default_release_acceptance(ctx, qa, True)
                self.assertEqual(first["status"], npl.BLOCKED)
                saved_runtime = npl.RUNTIME
                npl.RUNTIME = runtime          # the pipeline of this runtime (paid_stage.sh exports the same roots)
                try:
                    seqs = npl.inline_default_orders(ctx, "S7", first["blockers"],
                                                     {"final_release_acceptance": first})
                finally:
                    npl.RUNTIME = saved_runtime
                self.assertTrue(seqs, json.dumps(first, default=str))
                again = npl.s7_default_release_acceptance(ctx, qa, True)
                self.assertEqual((again["status"], again["order_seq"]), (npl.PASS, seqs[0]))
                row = [r for r in json.loads(inbox.read_text())["orders"] if r["seq"] == seqs[0]][0]
                self.assertEqual(row["order"], cp.DEFAULT_TERMS_ORDER)
            finally:
                os.environ.clear()
                os.environ.update(saved)


if __name__ == "__main__":
    unittest.main()
