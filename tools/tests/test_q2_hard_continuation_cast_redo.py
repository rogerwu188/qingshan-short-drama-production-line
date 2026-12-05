"""Q2 cast/identity redo of a hard continuation (cluster-2 焚骨宴 E02 VU-002/003, 2026-12-05).

Two engine defects blocked S6:

A. A line-owner acceptance of ANOTHER review kind bound to the clip (seq66, POST-GENERATION-QA-ADMISSION plot
   acceptance) made the Q2 VLM auto redo skip the units as LINE_OWNER_ACCEPTED_THIS_CLIP.  Acceptances are now
   scoped by review kind: only a Q2-kind acceptance suppresses the mandatory first Q2 redo.
B. Both units are SCENE_CHUNK hard continuations (start frame = PREVIOUS_UNIT_REAL_FINAL_FRAME).  The redo could not
   leave the inherited wrong-cast tail (redo_switch_start_frames skipped hard continuations, the line-owner CLI
   only took continuity-derived units), so the redo request was byte-identical to the parked take.  A cast /
   identity failure the inherited tail carries now switches the unit to its own keyframe.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lines" / "nalu" / "runtime" / "tools"))
sys.path.insert(0, str(ROOT))

import nalu_pipeline as npl  # noqa: E402
import q2_auto_redo  # noqa: E402

STAMPED = {"episode": "E02", "camera_grammar_policy": "CAMERA_GRAMMAR_V1"}
ACCEPT = {"verdict": "ACCEPT", "status": "MEASURED", "reasons": []}
REJECT = {"verdict": "REJECT", "status": "MEASURED",
          "reasons": ["TAIL_SHOWS_OFF_UNIT_CHARACTER:CHAR-LIUMAMA", "TAIL_SHOWS_A_DIFFERENT_CAST"]}


def _fixture(tmp: Path):
    """VU-001 (own keyframe) -> VU-002 (hard continuation) -> VU-003 (hard continuation), SCENE_CHUNK-like."""
    preprod = tmp / "preproduction"
    for sub in ("keyframes", "real_final_frames", "reports", "prompts/keyframes"):
        (preprod / sub).mkdir(parents=True, exist_ok=True)
    (tmp / "video").mkdir()
    (tmp / "contract.json").write_text(json.dumps(STAMPED))
    (preprod / "E02_VIDEO_UNIT_GROUPING_PLAN_V1.json").write_text(json.dumps({"units": [
        {"unit_id": "E02-VU-001", "editorial_shot_ids": ["E02-S01-01", "E02-S01-02"]},
        {"unit_id": "E02-VU-002", "editorial_shot_ids": ["E02-S01-03", "E02-S01-04"]},
        {"unit_id": "E02-VU-003", "editorial_shot_ids": ["E02-S01-05", "E02-S01-06"]}]}))
    (preprod / "E02_VIDEO_UNIT_ANCHOR_PLAN_V1.json").write_text(json.dumps({"units": [
        {"unit_id": "E02-VU-001", "opening_anchor_contract": {"source": "NEW_EVENT_GENERATED_KEYFRAME"}},
        {"unit_id": "E02-VU-002", "opening_anchor_contract": {"source": "PREVIOUS_UNIT_REAL_FINAL_FRAME",
                                                              "previous_unit_id": "E02-VU-001"}},
        {"unit_id": "E02-VU-003", "opening_anchor_contract": {"source": "PREVIOUS_UNIT_REAL_FINAL_FRAME",
                                                              "previous_unit_id": "E02-VU-002"}}]}))
    ctx = SimpleNamespace(
        episode="E02", dry=False, run_id="RUN1", say=lambda *_a, **_k: None,
        p=SimpleNamespace(preprod=preprod, preprod_reports=preprod / "reports", contract=tmp / "contract.json",
                          video_media=tmp / "video", keyframes=preprod / "keyframes",
                          q2_dir=preprod / "reports" / "qa" / "q2"))
    return ctx


class _Case(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self._engine = mock.patch.object(npl, "ENGINE", self.tmp / "engine")
        self._engine.start()
        self.ctx = _fixture(self.tmp)
        self.preprod = self.ctx.p.preprod
        self.tail1 = self.preprod / "real_final_frames" / "E02-VU-001.png"
        self.tail1.write_bytes(b"VU-001 tail: Liu Mama + Ashi, no Qiuyan")
        self.kf2 = self.preprod / "keyframes" / "E02-S01-03-keyframe-v1.png"
        self.kf3 = self.preprod / "keyframes" / "E02-S01-05-keyframe-v1.png"

    def tearDown(self):
        self._engine.stop()
        self._tmp.cleanup()

    # -- helpers -------------------------------------------------------------------------------------------------
    def materialised_start_frame(self, kf: Path, tail: Path, *, risk: bool, age: float = 3600.0) -> None:
        kf.write_bytes(tail.read_bytes())
        side = {"schema": "nalu.continuity_derived_keyframe.v1", "source_sha256": npl.sha256_file(tail),
                "sha256": npl.sha256_file(kf)}
        if risk:
            side["identity_swap_risk"] = {"method": "DECLARED_CAST_TAIL_VS_FIRST_SHOT",
                                          "reasons": ["TAIL_SHOWS_OFF_UNIT_CHARACTER:CHAR-ASHI"]}
        kf.with_suffix(".derived.json").write_text(json.dumps(side))
        old = time.time() - age
        os.utime(kf, (old, old))

    def parked_for_q2_redo(self, uid: str, failures: list[str], prepare: dict | None = None) -> None:
        """The engine's VLM auto redo parked the clip (wave-state q2_auto_redo record), clip not on disk."""
        path = self.ctx.p.q2_dir / uid / "prepare.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"media_sha256": "c" * 64, **(prepare or {})}))
        state_path = npl._wave_state_path(self.ctx)
        state = npl.read_json(state_path, {}) or {"schema": "nalu.s6_wave_state.v1", "waves": []}
        state.setdefault(q2_auto_redo.STATE_KEY, {})[uid] = {
            "unit_id": uid, "failures": failures, "failed_clip_sha256": "c" * 64, "recorded_at": npl.now()}
        npl.write_json(state_path, state)

    def decision(self, uid: str) -> dict:
        return npl.start_frame_source_decisions(self.ctx).get(uid) or {}


class OwnerAcceptanceScopeTest(_Case):
    """Bug A: an acceptance of one review kind never suppresses the first redo of another, visible failure kind."""

    def orders(self, clip_sha: str):
        def order(seq, gate):
            return {"seq": seq, "issued_by": "owner", "status": "active",
                    "decision": {"kind": "GATE_FAIL_ACCEPTANCE", "episode": "E02", "gate_id": gate,
                                 "media_sha256_by_item": {"E02-VU-002": clip_sha}}}
        return [order(66, "POST-GENERATION-QA-ADMISSION")], [order(70, "VIDEO-Q2-ASSEMBLY-ADMISSION")]

    def accepted(self, orders, gates):
        (self.ctx.p.video_media / "E02-VU-002.mp4").write_bytes(b"clip")
        self.ctx.authority = {"orders_path": self.tmp / "orders.json", "line_owner_id": "owner",
                              "latest_order_seq": 70}
        self.ctx.authority_blockers = []
        with mock.patch.object(npl._rga, "_orders", return_value=orders), \
                mock.patch.object(npl._rga, "_receipt_valid", return_value=True):
            return npl._owner_accepted_clips(self.ctx, {"E02-VU-002": {}}, gates=gates)

    def test_postgen_acceptance_does_not_count_as_q2_acceptance(self):
        (self.ctx.p.video_media / "E02-VU-002.mp4").write_bytes(b"clip")
        clip_sha = npl.sha256_file(self.ctx.p.video_media / "E02-VU-002.mp4")
        postgen, q2 = self.orders(clip_sha)
        self.assertEqual(self.accepted(postgen, None), {"E02-VU-002": 66}, "unscoped (burn retry): any gate")
        self.assertEqual(self.accepted(postgen, q2_auto_redo.Q2_ACCEPTANCE_GATES), {},
                         "a post-generation plot acceptance is not a Q2 acceptance")
        self.assertEqual(self.accepted(postgen + q2, q2_auto_redo.Q2_ACCEPTANCE_GATES), {"E02-VU-002": 70},
                         "a Q2 acceptance of this exact clip still keeps it (field device 1324 rule)")

    def test_plan_redoes_the_unit_when_only_another_kind_accepted_it(self):
        rows = {"E02-VU-002": {"invented_person": {"status": "FAIL"}, "media_sha256": "a" * 64}}
        out = q2_auto_redo.plan(rows, {}, headroom=500, unit_cost=lambda _u: 150, owner_accepted={})
        self.assertEqual([r["unit_id"] for r in out["selected"]], ["E02-VU-002"])

    def test_q2_gates_match_the_video_q2_builder(self):
        import video_q2_builder as vqb
        self.assertEqual(set(q2_auto_redo.Q2_ACCEPTANCE_GATES),
                         {vqb.Q2_ACCEPTANCE_GATE_ID, *vqb.REQUIRED_GATES})
        self.assertNotIn("POST-GENERATION-QA-ADMISSION", q2_auto_redo.Q2_ACCEPTANCE_GATES)

    def test_q2_auto_redo_passes_the_q2_scope(self):
        src = (ROOT / "lines" / "nalu" / "runtime" / "tools" / "nalu_pipeline.py").read_text(encoding="utf-8")
        self.assertIn("owner_accepted=_owner_accepted_clips(ctx, rows, gates=_redo.Q2_ACCEPTANCE_GATES)", src)


class HardContinuationCastRedoTest(_Case):
    """Bug B: the paid redo of a chained unit's cast failure can leave the inherited wrong-cast tail."""

    def test_inherited_wrong_cast_tail_switches_to_own_keyframe(self):
        self.materialised_start_frame(self.kf2, self.tail1, risk=True)
        self.parked_for_q2_redo("E02-VU-002", ["invented_person"])
        with mock.patch.object(npl, "ctx_tail_cast_mismatch", return_value=ACCEPT):
            out = npl.redo_switch_start_frames(self.ctx)
        self.assertEqual([r["unit_id"] for r in out], ["E02-VU-002"])
        row = self.decision("E02-VU-002")
        self.assertEqual(row["start_frame_source"], npl.START_FRAME_OWN)
        self.assertEqual(row["reason"], "Q2_REDO_CAST_INVENTED_PERSON")
        self.assertEqual(row["evidence_scope"], npl.CAST_SCOPE_TAIL_IMAGE)
        self.assertEqual(row["tail_sha256"], npl.sha256_file(self.tail1))
        self.assertEqual(row["tail_carries_failure"][0]["source"], "DERIVED_SIDECAR_IDENTITY_SWAP_RISK")
        self.assertFalse(self.kf2.exists(), "the inherited start frame is parked, not deleted")
        self.assertTrue(Path(row["parked_to"], self.kf2.name).is_file())
        # the tail is not copied back while it is the same image; the unit needs its own keyframe
        with mock.patch.object(npl, "ctx_tail_cast_mismatch", return_value=ACCEPT):
            rows = {r["unit_id"]: r for r in npl.materialise_derived_keyframes(self.ctx)}
        self.assertEqual(rows["E02-VU-002"]["status"], "OWN_KEYFRAME_REQUIRED")
        self.assertFalse(self.kf2.exists())
        self.assertIn("E02-VU-002", npl.own_keyframes_needed(self.ctx))
        # the compile re-plans the chunk on its own keyframe (build_nalu_preproduction reads the same row)
        import build_nalu_preproduction as bnp
        self.assertIn("E02-VU-002", bnp.tail_rejected_start_frame_units(self.preprod, "E02", STAMPED))
        # never switched twice
        with mock.patch.object(npl, "ctx_tail_cast_mismatch", return_value=REJECT):
            self.assertEqual(npl.redo_switch_start_frames(self.ctx), [])

    def test_q1_identity_failure_of_the_exact_start_frame_is_evidence(self):
        self.materialised_start_frame(self.kf2, self.tail1, risk=False)
        q1 = self.ctx.p.preprod_reports / "qa" / "q1" / "E02-VU-002" / "admission_result.json"
        q1.parent.mkdir(parents=True)
        q1.write_text(json.dumps({"asset_sha256": npl.sha256_file(self.kf2), "failures": [],
                                  "engine_failures": ["required_registered_gate_not_pass:CHARACTER-IDENTITY-ADMISSION"]}))
        self.parked_for_q2_redo("E02-VU-002", [], prepare={"face_count": {"status": "FAIL"}})
        with mock.patch.object(npl, "ctx_tail_cast_mismatch", return_value=ACCEPT):
            out = npl.redo_switch_start_frames(self.ctx)
        self.assertEqual(out[0]["reason"], "Q2_REDO_CAST_FACE_COUNT")
        self.assertEqual(out[0]["tail_carries_failure"][0]["source"], "Q1_START_FRAME_IDENTITY_FAILURES")

    def test_no_evidence_or_non_cast_failure_keeps_the_tail(self):
        self.materialised_start_frame(self.kf2, self.tail1, risk=False)
        self.parked_for_q2_redo("E02-VU-002", ["invented_person"])
        with mock.patch.object(npl, "ctx_tail_cast_mismatch", return_value=ACCEPT):
            self.assertEqual(npl.redo_switch_start_frames(self.ctx), [], "nothing says the tail carries it")
        self.assertTrue(self.kf2.exists())
        self.materialised_start_frame(self.kf2, self.tail1, risk=True)
        self.parked_for_q2_redo("E02-VU-002", ["skin_sheen"], prepare={"push_in": {"status": "FAIL"}})
        with mock.patch.object(npl, "ctx_tail_cast_mismatch", return_value=REJECT):
            self.assertEqual(npl.redo_switch_start_frames(self.ctx), [], "not a cast / identity failure")
        self.assertTrue(self.kf2.exists())
        self.assertEqual(self.decision("E02-VU-002"), {})

    def test_a_unit_with_its_clip_on_disk_is_never_touched(self):
        # PR #425: an already-generated unit keeps its as-submitted start frame
        self.materialised_start_frame(self.kf2, self.tail1, risk=True)
        self.parked_for_q2_redo("E02-VU-002", ["invented_person"])
        (self.ctx.p.video_media / "E02-VU-002.mp4").write_bytes(b"kept clip")
        with mock.patch.object(npl, "ctx_tail_cast_mismatch", return_value=REJECT):
            self.assertEqual(npl.redo_switch_start_frames(self.ctx), [])
        self.assertTrue(self.kf2.exists())

    def test_successor_chains_onto_the_new_tail_when_only_the_old_image_carried_it(self):
        # VU-003's failed take opened on VU-002's old tail; VU-002 was redone, so VU-003 gets a NEW tail
        self.parked_for_q2_redo("E02-VU-003", ["invented_person"])
        tail2 = self.preprod / "real_final_frames" / "E02-VU-002.png"
        tail2.write_bytes(b"NEW VU-002 tail after its redo")
        with mock.patch.object(npl, "ctx_tail_cast_mismatch", return_value=ACCEPT):
            self.assertEqual(npl.redo_switch_start_frames(self.ctx), [], "no start frame yet: wait for the tail")
            rows = {r["unit_id"]: r for r in npl.materialise_derived_keyframes(self.ctx)}
            self.assertEqual(rows["E02-VU-003"]["status"], "MATERIALISED")
            self.assertEqual(self.kf3.read_bytes(), tail2.read_bytes())
            self.assertEqual(npl.redo_switch_start_frames(self.ctx), [],
                             "the new tail landed after the failure: the redo runs on it")
        self.assertTrue(self.kf3.exists())

    def test_image_bound_switch_is_retracted_when_the_tail_changes(self):
        self.materialised_start_frame(self.kf2, self.tail1, risk=True)
        self.parked_for_q2_redo("E02-VU-002", ["invented_person"])
        with mock.patch.object(npl, "ctx_tail_cast_mismatch", return_value=ACCEPT):
            npl.redo_switch_start_frames(self.ctx)
            self.tail1.write_bytes(b"VU-001 was redone too: a different tail")
            rows = {r["unit_id"]: r for r in npl.materialise_derived_keyframes(self.ctx)}
        self.assertEqual(rows["E02-VU-002"]["status"], "MATERIALISED")
        self.assertEqual(self.kf2.read_bytes(), self.tail1.read_bytes())
        row = self.decision("E02-VU-002")
        self.assertEqual((row["start_frame_source"], row["reason"]),
                         (npl.START_FRAME_TAIL, "Q2_CAST_SWITCH_RETRACTED_NEW_TAIL"))
        import build_nalu_preproduction as bnp
        self.assertNotIn("E02-VU-002", bnp.tail_rejected_start_frame_units(self.preprod, "E02", STAMPED))

    def test_declared_cast_change_switches_without_waiting_for_the_predecessor(self):
        # VU-003: the plan puts Liu Mama + Qiuyan in VU-002's last shot and Ashi alone in VU-003's first; VU-002 is
        # being redone itself, so there is no tail yet -- and every VU-002 tail would carry the same cast
        self.parked_for_q2_redo("E02-VU-003", ["invented_person"])
        with mock.patch.object(npl, "ctx_tail_cast_mismatch", return_value=REJECT):
            out = npl.redo_switch_start_frames(self.ctx)
        self.assertEqual([r["unit_id"] for r in out], ["E02-VU-003"])
        row = self.decision("E02-VU-003")
        self.assertEqual((row["evidence_scope"], row["tail_sha256"], row["parked"]),
                         (npl.CAST_SCOPE_DECLARED, None, []))
        self.assertIn("E02-VU-003", npl.own_keyframes_needed(self.ctx))
        (self.preprod / "real_final_frames" / "E02-VU-002.png").write_bytes(b"NEW VU-002 tail")
        with mock.patch.object(npl, "ctx_tail_cast_mismatch", return_value=REJECT):
            rows = {r["unit_id"]: r for r in npl.materialise_derived_keyframes(self.ctx)}
        self.assertEqual(rows["E02-VU-003"]["status"], "OWN_KEYFRAME_REQUIRED", "holds for any tail")
        self.assertFalse(self.kf3.exists())

    def test_line_owner_cli_accepts_a_hard_continuation(self):
        self.materialised_start_frame(self.kf2, self.tail1, risk=False)
        row = npl.record_line_owner_start_frame_decision(self.ctx, "E02-VU-002", authority="owner 2026-12-05",
                                                         reason="Q2 CAST_REPLACED")
        self.assertEqual((row["decided_by"], row["previous_unit_id"]), ("LINE_OWNER", "E02-VU-001"))
        self.assertFalse(self.kf2.exists())
        with mock.patch.object(npl, "ctx_tail_cast_mismatch", return_value=ACCEPT):
            rows = {r["unit_id"]: r for r in npl.materialise_derived_keyframes(self.ctx)}
        self.assertEqual(rows["E02-VU-002"]["status"], "OWN_KEYFRAME_REQUIRED")
        with self.assertRaises(SystemExit):  # VU-001 opens on its own keyframe already
            npl.record_line_owner_start_frame_decision(self.ctx, "E02-VU-001", authority="x", reason="x")

    def test_s6_loop_replans_switched_hard_continuations_before_s5(self):
        # the anchor plan still says "opens on the previous tail" until a compile, so S5 had no keyframe task
        src = (ROOT / "lines" / "nalu" / "runtime" / "tools" / "nalu_pipeline.py").read_text(encoding="utf-8")
        loop = src[src.index("def stage_s6(ctx: Ctx)"):]
        replan = loop.index("replan = sorted(set(own_needed) & set(hard_continuation_units(ctx)))")
        self.assertLess(replan, loop.index("r5 = stage_s5(ctx)"))
        self.assertIn("s6_compile(ctx, ready_units=replan)", loop[replan:replan + 600])


class OnePaidRedoPerChunkTest(unittest.TestCase):
    def test_landing_retries_do_not_spend_a_second_redo_on_a_q2_redone_chunk(self):
        # s6_q2_auto_redo counts a chunk's burn retry; the landing checks (burned text, line QA, wobble) now count
        # the chunk's Q2 redo the other way round, so a chunk is never paid for twice
        src = (ROOT / "lines" / "nalu" / "runtime" / "tools" / "nalu_pipeline.py").read_text(encoding="utf-8")
        body = src[src.index("unit_retry_max = min(retry_max, SCENE_CHUNK_REDO_MAX) if chunk else retry_max"):]
        body = body[:body.index("decision = _br.plan(rec, det, retry_max=retry_max, headroom=0, cost=0)")]
        self.assertIn('if chunk and uid in (state.get("q2_auto_redo") or {}):', body)
        self.assertIn("unit_retry_max = 0", body)
        self.assertIn("if wob_max > 0 and len(attempts) < unit_retry_max:", body)
        self.assertIn("total_max=unit_retry_max", body)
        self.assertNotIn("total_max=retry_max", body)


if __name__ == "__main__":
    unittest.main()
