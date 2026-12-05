"""Start-frame-bound reviews are asked about the start frame the video task actually opens on.

Cluster-2 焚骨宴 E03, 2026-12-05: VU-002's bound take had opened on its OWN keyframe.  Its predecessor VU-001 was
redone (Q2 beat_missing), which parked VU-001's tail; ``record_start_frames_as_submitted`` then dropped VU-002's row
(no tail on disk), so the compiles of that window bound the predecessor's NEXT tail as VU-002's start frame.  The ARE
start-frame rebuild ran before 6.1 re-recorded the row, the action-role review was requested and receipted against
that tail, S6.are reported PASS, and the 6.1 compile (own keyframe again) embedded no receipt: the preflight failed
``Q1_ACTION_ROLE_VERIFICATION_MISSING``.

Fixed: the as-submitted row survives a parked predecessor tail; every S6 compile records the as-submitted start
frames first; S6.are only writes receipts from answers about the bytes the contract binds now; and after the 6.1
rebuild the ARE verdict is re-checked against the rebuilt contract and the selected image is asked about.  The SHA
gate in build_nalu_preproduction is untouched (fail closed).
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "lines" / "nalu" / "runtime" / "tools"
for _p in (TOOLS, ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import nalu_pipeline as npl  # noqa: E402
from tools.tests.test_camera_grammar_start_frames import STAMPED, PipelineFixture  # noqa: E402
from tools.tests.test_successor_start_frame_after_predecessor_redo import Case  # noqa: E402


class AsSubmittedRowSurvivesParkedPredecessorTail(unittest.TestCase):

    def test_row_kept_while_predecessor_tail_is_parked(self):
        import build_nalu_preproduction as bnp
        with tempfile.TemporaryDirectory() as d, PipelineFixture(Path(d), STAMPED) as fx:
            case = Case(fx)
            self.addCleanup(case.close)
            case.write_retry_record()
            first = npl.record_start_frames_as_submitted(fx.ctx)["E03-VU-002"]
            self.assertFalse(first["predecessor_tail_submitted"])
            fx.tail.unlink()  # the predecessor is redone: its clip and tail are parked
            rows = npl.record_start_frames_as_submitted(fx.ctx)
            self.assertEqual(rows.get("E03-VU-002"), first)
            pre = fx.ctx.p.preprod
            # every compile of that window keeps the unit on the image its take opened on
            self.assertEqual(bnp.submitted_without_tail_units(pre, "E03", STAMPED), {"E03-VU-002"})
            # the predecessor's new tail lands: the row is still the same submission
            fx.tail.write_bytes(b"tail of the redone VU-001")
            again = npl.record_start_frames_as_submitted(fx.ctx)["E03-VU-002"]
            self.assertEqual(again["reference_sha256"], first["reference_sha256"])
            self.assertFalse(again["predecessor_tail_submitted"])

    def test_parked_successor_still_decides_afresh(self):
        with tempfile.TemporaryDirectory() as d, PipelineFixture(Path(d), STAMPED) as fx:
            case = Case(fx)
            self.addCleanup(case.close)
            npl.record_start_frames_as_submitted(fx.ctx)
            fx.tail.unlink()
            case.clip.unlink()
            self.assertNotIn("E03-VU-002", npl.record_start_frames_as_submitted(fx.ctx))

    def test_other_clip_is_not_kept(self):
        with tempfile.TemporaryDirectory() as d, PipelineFixture(Path(d), STAMPED) as fx:
            case = Case(fx)
            self.addCleanup(case.close)
            npl.record_start_frames_as_submitted(fx.ctx)
            fx.tail.unlink()
            case.clip.write_bytes(b"a different take")
            self.assertNotIn("E03-VU-002", npl.record_start_frames_as_submitted(fx.ctx))


class EveryS6CompileRecordsAsSubmittedFirst(unittest.TestCase):

    def test_record_runs_before_the_compile(self):
        calls: list[str] = []
        ctx = SimpleNamespace(p=SimpleNamespace(logs=None), say=lambda *_a, **_k: None)
        with mock.patch.object(npl, "record_start_frames_as_submitted", lambda _c: calls.append("record") or {}), \
                mock.patch.object(npl, "s2_argv", lambda *_a, **_k: ["argv"]), \
                mock.patch.object(npl, "stage_s2",
                                  lambda *_a, **_k: calls.append("compile") or npl.StageResult(npl.PASS)):
            npl.s6_compile(ctx, ready_units=["E03-VU-002"])
        self.assertEqual(calls, ["record", "compile"])


def _anchor_plan(pre: Path, unit: str, ref: Path) -> None:
    (pre / "E03_VIDEO_UNIT_ANCHOR_PLAN_V1.json").write_text(json.dumps({"units": [
        {"unit_id": unit, "start_frame_semantic_contract": {"reference_path": str(ref)}}]}))


def _submitted(reviews: Path, name: str, unit: str, media: Path) -> Path:
    path = reviews / f"E03-action_role-{name}_submitted.json"
    path.write_text(json.dumps({
        "kind": "action_role", "validation": {"status": "PASS"}, "reviewer": npl.REVIEWER_ID,
        "items": [{"item_id": unit, "verdict": "PASS", "request_item": {"media": [
            {"role": "START_FRAME_KEYFRAME", "path": str(media), "sha256": npl.sha256_file(media)}]}}]}))
    return path


class AreUsesOnlyAnswersAboutTheSelectedStartFrame(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.pre = root / "preproduction"
        (self.pre / "keyframes").mkdir(parents=True)
        (self.pre / "real_final_frames").mkdir()
        self.own = self.pre / "keyframes" / "E03-S01-03-keyframe-v1.png"
        self.own.write_bytes(b"own keyframe")
        self.tail = self.pre / "real_final_frames" / "E03-VU-001.png"
        self.tail.write_bytes(b"predecessor tail")
        self.reviews = root / "reviews"
        (self.reviews / "E03").mkdir(parents=True)
        _anchor_plan(self.pre, "E03-VU-002", self.own)  # the task opens on its own keyframe
        self.ctx = SimpleNamespace(episode="E03", dry=False, say=lambda *_a, **_k: None,
                                   p=SimpleNamespace(preprod=self.pre, keyframes=self.pre / "keyframes"))
        self.written: list[list] = []
        self.requested: list[list] = []
        verify = {"missing": [], "failing": ["E03-VU-002"]}

        def qa_run(_ctx, argv, *, name, **_k):
            if "write" in [str(a) for a in argv]:
                self.written.append([str(a) for a in argv])
            return {"name": name}

        def request_review(_ctx, res, kind, *, sub_stage, items=None, **_k):
            self.requested.append(list(items or []))
            res.status = npl.REVIEW_REQUIRED
            return {"status": npl.REVIEW_REQUIRED, "items": len(items or [])}

        for patch in (mock.patch.object(npl, "REVIEWS_ROOT", self.reviews),
                      mock.patch.object(npl, "qa_run", qa_run),
                      mock.patch.object(npl, "qa_json", lambda _s: dict(verify)),
                      mock.patch.object(npl, "request_review", request_review)):
            patch.start()
            self.addCleanup(patch.stop)

    def test_answer_about_the_tail_is_not_used_and_the_keyframe_is_asked(self):
        _submitted(self.reviews / "E03", "20261205T151922Z", "E03-VU-002", self.tail)
        res = npl.StageResult(npl.PASS)
        detail = npl.s6_action_role_evidence(self.ctx, res, ["E03-VU-002"])
        self.assertEqual(self.written, [])  # no receipt from an answer about other bytes
        self.assertEqual(self.requested, [["E03-VU-002"]])
        self.assertEqual(detail["answers_for_current_start_frame"]["missing"], ["E03-VU-002"])
        self.assertNotEqual(detail.get("status"), npl.PASS)

    def test_older_answer_about_the_selected_keyframe_is_used(self):
        _submitted(self.reviews / "E03", "20261205T040000Z", "E03-VU-002", self.own)
        _submitted(self.reviews / "E03", "20261205T151922Z", "E03-VU-002", self.tail)  # newer, other bytes
        res = npl.StageResult(npl.PASS)
        npl.s6_action_role_evidence(self.ctx, res, ["E03-VU-002"])
        self.assertEqual(len(self.written), 1)
        merged = json.loads(Path(self.written[0][self.written[0].index("--review") + 1]).read_text())
        media = merged["items"][0]["request_item"]["media"][0]
        self.assertEqual(media["sha256"], npl.sha256_file(self.own))

    def test_start_frame_shas_follow_the_contract(self):
        self.assertEqual(npl.are_start_frame_shas(self.ctx, ["E03-VU-002", "E03-VU-404"]),
                         {"E03-VU-002": npl.sha256_file(self.own)})


class ReCheckAfterTheRebuild(unittest.TestCase):
    """6.0 PASS against the old contract must not survive a rebuild that selected another start frame."""

    def test_rebuild_changing_the_start_frame_asks_again_instead_of_failing_preflight(self):
        are_calls: list = []

        def are(_ctx, res, units):
            are_calls.append(units)
            if len(are_calls) == 1:
                return {"status": npl.PASS}
            res.status = npl.REVIEW_REQUIRED
            res.blockers.append("S6.are:REVIEW_REQUIRED:action_role")
            return {"status": npl.REVIEW_REQUIRED}

        ctx = SimpleNamespace(episode="E03", dry=False, say=lambda *_a, **_k: None,
                              p=SimpleNamespace(preprod_report=Path("/nonexistent/report.json")))
        rebuilt = npl.StageResult(npl.PASS)
        with mock.patch.object(npl, "s6_action_role_evidence", are), \
                mock.patch.object(npl, "record_start_frames_as_submitted", lambda _c: {}), \
                mock.patch.object(npl, "s6_compile", lambda *_a, **_k: rebuilt), \
                mock.patch.object(npl, "qa_run", lambda *_a, **_k: {}), \
                mock.patch.object(npl, "qa_json", lambda _s: {"missing": [], "failing": ["E03-VU-002"]}):
            res = npl._stage_s6_body(ctx, ready_units=["E03-VU-001", "E03-VU-002"], final_pass=True)
        self.assertEqual(are_calls, [["E03-VU-001", "E03-VU-002"], ["E03-VU-002"]])
        self.assertEqual(res.status, npl.REVIEW_REQUIRED)
        self.assertEqual(res.details["action_role_evidence"]["start_frame_changed_by_rebuild"], ["E03-VU-002"])
        self.assertNotIn("video_preflight_pass", res.details)

    def test_unchanged_start_frames_go_on_to_the_preflight(self):
        ctx = SimpleNamespace(episode="E03", dry=False, say=lambda *_a, **_k: None,
                              p=SimpleNamespace(preprod_report=Path("/nonexistent/report.json"),
                                                video_transaction="vt", grouped_seedance="gs",
                                                video_preflight="vp", keyframes=Path("/nonexistent/kf")))
        are_calls: list = []
        with mock.patch.object(npl, "s6_action_role_evidence",
                               lambda _c, _r, u: are_calls.append(u) or {"status": npl.PASS}), \
                mock.patch.object(npl, "record_start_frames_as_submitted", lambda _c: {}), \
                mock.patch.object(npl, "s6_compile", lambda *_a, **_k: npl.StageResult(npl.PASS)), \
                mock.patch.object(npl, "qa_run", lambda *_a, **_k: {}), \
                mock.patch.object(npl, "qa_json", lambda _s: {"missing": [], "failing": []}):
            res = npl._stage_s6_body(ctx, ready_units=["E03-VU-002"], final_pass=True)
        self.assertEqual(are_calls, [["E03-VU-002"]])
        self.assertIn("video_preflight_pass", res.details)  # reached the preflight check (no report -> BLOCKED)
        self.assertFalse(res.details["video_preflight_pass"])


class ShaGateIsKept(unittest.TestCase):
    def test_build_embeds_only_a_receipt_about_the_first_reference(self):
        src = (TOOLS / "build_nalu_preproduction.py").read_text(encoding="utf-8")
        self.assertIn('and ar.get("reviewed_asset_sha256") == first_ref.get("sha256"))', src)


if __name__ == "__main__":
    unittest.main()
