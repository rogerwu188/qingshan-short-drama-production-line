"""Codex cost cut (owner 2026-12-10, 「都ok」): still-image reviews as one direct sol call, engine-recorded §5 orders
for Q2 / postgen, no producer wake-ups for relays or a submitted final review, and per-call model tagging in the LLM spend."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "lines" / "nalu" / "runtime" / "tools"
SCRIPTS = ROOT / "skills" / "nalu-claude-code" / "scripts"
for _p in (TOOLS, SCRIPTS, ROOT / "tools", ROOT, Path(__file__).resolve().parent):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import direct_llm  # noqa: E402
import paid_run_status as prs  # noqa: E402
import vlm_direct_review as vdr  # noqa: E402
import vlm_review_protocol as vrp  # noqa: E402

from test_nalu_llm_cost_cuts import TickCostCutTests as _TickBase  # noqa: E402


def _keyframe_request(tmp: Path, n: int = 1) -> Path:
    items = []
    for i in range(n):
        img = tmp / f"S01-0{i}-keyframe-v1.png"
        img.write_bytes(b"\x89PNG fake " + bytes([i]))
        items.append({"item_id": f"E09-S01-0{i}", "unit_id": f"E09-VU-00{i}",
                      "media": [{"role": "KEYFRAME", "path": str(img)}],
                      "closed_vocabulary": {"characters": ["CHAR-A"], "props": ["P-TICKET"], "space_anchors": ["DOOR"]}})
    req = {"schema": vrp.SCHEMA_REQUEST, "request_id": "r1", "episode": "E09", "kind": "keyframe",
           "questionnaire": {"identity_ok": {"enum": ["PASS", "FAIL", "UNCERTAIN"]},
                             "props_ok": {"enum": ["PASS", "FAIL", "UNCERTAIN"]}},
           "items": items, "next_commands": ["x"]}
    path = tmp / "E09-keyframe-20261210T000000Z_request.json"
    path.write_text(json.dumps(req), encoding="utf-8")
    return path


class FakeClient:
    """direct_llm.Client with canned replies instead of HTTP."""

    def __init__(self, replies: list[str]):
        self.replies = list(replies)
        self.client = direct_llm.Client("k", base_url="https://x/v1", post=self._post)
        self.sent: list[dict] = []

    def _post(self, url, body, headers, timeout):
        self.sent.append(json.loads(body))
        text = self.replies.pop(0)
        return 200, json.dumps({"id": "c1", "choices": [{"message": {"content": text}}],
                                "usage": {"prompt_tokens": 40000, "completion_tokens": 2000,
                                          "prompt_tokens_details": {"cached_tokens": 10000}}}).encode()


def _answer(item_ids, **over):
    rows = []
    for iid in item_ids:
        row = {"item_id": iid, "answers": {"identity_ok": "PASS", "props_ok": "FAIL"},
               "observed": {"observed_visible_characters": "CHAR-A", "observed_visible_props": ["P-TICKET"],
                            "observed_space_anchors": ["DOOR"], "observed_text_strings": []},
               "observation": "画面中阿拾右手持旧票站在门口，脸朝镜头，门框清楚可见。",
               "defects": [{"code": "PROP_HAND", "severity": "P1", "description": "旧票在右手而不是计划的左手，和下一镜衔接不上。"}]}
        row.update(over)
        rows.append(row)
    return json.dumps({"items": rows}, ensure_ascii=False)


class DirectReviewTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        os.environ["NALU_LLM_SPEND"] = "off"

    def tearDown(self):
        os.environ.pop("NALU_LLM_SPEND", None)
        self.tmp.cleanup()

    def test_engine_fills_the_binding_and_the_protocol_validates(self):
        req = _keyframe_request(self.dir, 2)
        fake = FakeClient([_answer(["E09-S01-00", "E09-S01-01"])])
        out = vdr.review(req, self.dir / "a.json", client=fake.client)
        self.assertEqual(out["status"], "VALID", out)
        ans = json.loads((self.dir / "a.json").read_text())
        self.assertEqual(ans["request_sha256"], hashlib.sha256(req.read_bytes()).hexdigest())
        self.assertEqual(ans["reviewer"], vrp.REVIEWER_ID)
        self.assertTrue(ans["reviewed_at"])
        self.assertEqual(ans["items"][0]["media_reviewed"], [json.loads(req.read_text())["items"][0]["media"][0]["path"]])
        self.assertEqual(ans["items"][0]["observed"]["observed_visible_characters"], ["CHAR-A"])   # scalar -> list
        self.assertEqual(out["verdicts"], {"E09-S01-00": "REJECT", "E09-S01-01": "REJECT"})
        # one call, the images went with it, the next_commands did not; sol price incl. the cached share
        self.assertEqual(len(fake.sent), 1)
        user = fake.sent[0]["messages"][1]["content"]
        self.assertEqual(sum(1 for p in user if p["type"] == "image_url"), 2)
        self.assertNotIn("next_commands", user[0]["text"])
        self.assertEqual(fake.sent[0]["model"], "gpt-6.1-sol")
        self.assertAlmostEqual(out["credits"], (30000 * 12 + 10000 * 0.6 + 2000 * 60) / 1e6, places=4)

    def test_repair_turn_then_valid_and_invalid_is_never_written(self):
        req = _keyframe_request(self.dir)
        bad = _answer(["E09-S01-00"], observation="太短")
        fake = FakeClient([bad, _answer(["E09-S01-00"])])
        out = vdr.review(req, self.dir / "a.json", client=fake.client)
        self.assertEqual((out["status"], out["first_try_valid"]), ("VALID", False))
        self.assertIn("observation_too_short", json.dumps(fake.sent[1]["messages"][-1], ensure_ascii=False))
        fake = FakeClient([bad, bad, bad])
        out = vdr.review(req, self.dir / "b.json", client=fake.client)
        self.assertEqual(out["status"], "INVALID")
        self.assertFalse((self.dir / "b.json").exists())

    def test_only_still_kinds_and_only_sol_models(self):
        req = json.loads(_keyframe_request(self.dir).read_text())
        self.assertEqual(vdr.unsupported(req), "")
        req["kind"] = "video_q2"
        self.assertTrue(vdr.unsupported(req).startswith("KIND_NOT_DIRECT"))
        self.assertEqual(vdr.review_model("gpt-6-luna"), "gpt-6.1-sol")
        self.assertEqual(vdr.review_model("gpt-6.2-sol"), "gpt-6.2-sol")

    def test_action_role_self_contradiction_gets_a_repair_turn(self):
        req = {"kind": "action_role"}
        ans = {"items": [{"item_id": "VU-9", "observed": {"observed_initiator": ["UNDECLARED:纸签"]},
                          "answers": {"initiator_is_expected_entity": "PASS"}}]}
        self.assertEqual(len(vdr.consistency_failures(req, ans)), 1)
        ans["items"][0]["answers"]["initiator_is_expected_entity"] = "UNCERTAIN"
        self.assertEqual(vdr.consistency_failures(req, ans), [])
        ans["items"][0]["observed"]["observed_initiator"] = ["PROP-CANQIAN"]
        ans["items"][0]["answers"]["initiator_is_expected_entity"] = "PASS"
        self.assertEqual(vdr.consistency_failures(req, ans), [])

    def test_http_413_is_reported_as_too_large(self):
        client = direct_llm.Client("k", base_url="https://x/v1",
                                   post=lambda *a: (413, b'{"error":"payload too large"}'))
        out = client.ask_json("gpt-6.1-sol", [{"role": "user", "content": "x"}], lambda a: [])
        self.assertEqual(out["status"], "TOO_LARGE")

    def test_direct_kinds_default_and_off(self):
        import review_subthread as rs  # noqa: PLC0415
        os.environ.pop(rs.DIRECT_ENV, None)
        os.environ.pop(rs.DIRECT_KINDS_ENV, None)
        self.assertEqual(rs.direct_kinds(), {"keyframe", "start_frame", "action_role"})
        os.environ[rs.DIRECT_KINDS_ENV] = "keyframe,video_q2,post_gen_plot"
        self.assertEqual(rs.direct_kinds(), {"keyframe"})      # video kinds never go direct
        os.environ[rs.DIRECT_ENV] = "off"
        self.assertEqual(rs.direct_kinds(), set())
        os.environ.pop(rs.DIRECT_ENV)
        os.environ.pop(rs.DIRECT_KINDS_ENV)


class StatusParadoxTest(unittest.TestCase):
    def test_a_finished_runs_fresh_log_is_not_work_in_flight(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp)
            st = runtime / "runtime/pipeline_state/E09.json"
            st.parent.mkdir(parents=True)
            st.write_text(json.dumps({"stages": {"S7": {"status": "BLOCKED", "blockers": ["FINAL_CUT_CAMERA_MOTION_FAIL:X"]}}}))
            logs = runtime / "runtime/pipeline_logs/E09"
            logs.mkdir(parents=True)
            (logs / "run_1.log").write_text("!! S7 did not pass\n")
            prs.record(runtime, "E09", "S7", "S8", 2, "/x.log", time.time() - 30)
            lines = prs.status_lines(runtime, "E09")
            self.assertTrue(lines[-1].startswith("NEXT: ACT"), lines)
            # a log written after the record (a new run) is still in flight
            later = time.time() + 5
            os.utime(logs / "run_1.log", (later, later))
            self.assertTrue(prs.status_lines(runtime, "E09")[-1].startswith("NEXT: END_TURN_WAIT_FOR_TICK"))


class TickDirectCostCutTests(_TickBase):
    """The tick harness of test_nalu_llm_cost_cuts (fake codex, patched resume / launch_paid_rerun)."""

    def setUp(self):
        super().setUp()
        self.models = []
        self._patch("resume", lambda ep, msg, model=None: (self.resumed.append(msg), self.models.append(model))
                    and {"status": "STARTED"} or {"status": "STARTED"})
        self.work = self.runtime / "work"
        os.environ["NALU_WORK_ROOT"] = str(self.work)

    def _clip(self, uid, data=b"clip"):
        path = self.work / "E08" / "video" / f"{uid}.mp4"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data + uid.encode())
        return path, hashlib.sha256(path.read_bytes()).hexdigest()

    def _q2(self, units, answers=None, codes=None, superseded=()):
        review = self.runtime / "review.json"
        items = []
        for uid in units:
            clip, sha = self._clip(uid)
            res = self.work / "E08/preproduction/reports/qa/q2" / uid / "admission_result.json"
            res.parent.mkdir(parents=True, exist_ok=True)
            res.write_text(json.dumps({"failures": [
                "evidence_3:ACTION-SHOT-DESIGN-AND-STATE-HANDOFF:registered_gate_not_pass:FAIL_NOT_ADMITTED:P0",
                "required_registered_gate_not_pass:DEFECT-TIER-TOLERANCE"], "asset_path": str(clip), "asset_sha256": sha}))
            items.append({"item_id": uid, "request_item": {"unit_id": uid},
                          "answers": (answers or {}).get(uid, {"props_present_and_end_state_as_declared": "FAIL"}),
                          "defects": [{"code": c} for c in (codes or {}).get(uid, ["PROP_END_STATE"])]})
        for uid in superseded:
            old = self.work / "E08/video/_superseded_20261210T1_codex_redo" / f"{uid}.mp4"
            old.parent.mkdir(parents=True, exist_ok=True)
            old.write_bytes(b"old")
        review.write_text(json.dumps({"items": items}))
        blockers = [f"Q2_PARTIAL_{11 - len(units)}_OF_11_ADMITTED"] + [
            f"{u}:evidence_3:ACTION-SHOT-DESIGN-AND-STATE-HANDOFF:registered_gate_not_pass:FAIL_NOT_ADMITTED:P0" for u in units]
        return {"status": "BLOCKED", "blockers": blockers, "details": {"q2_admission": {
            "review_file": str(review), "rejected_unit_ids": list(units),
            "owner_deferral": {"units": [], "held_for_redo": {}}, "oily_redo_owed_to_final_fix": []}}}

    def test_q2_detail_failures_and_spent_redos_are_recorded_by_the_engine(self):
        s6 = self._q2(["E08-VU-009", "E08-VU-005"],
                      answers={"E08-VU-005": {"each_visible_character_identity_recognisable": "FAIL"}},
                      superseded=["E08-VU-005"])
        self.waiting(stage="S6", stages={"S6": s6})
        orders = []
        self._patch("record_default_order", lambda *a: orders.append(a) or {"status": "RECORDED", "seq": 7})
        t = self.cp.tick(system=True)
        self.assertEqual(t["reason"], "REMOTE_WAIT_MECHANICAL_RERUN", t)
        self.assertEqual(self.resumed, [])
        ep, gate, detectors, media, ctx = orders[0]
        self.assertEqual(gate, "VIDEO-Q2-ASSEMBLY-ADMISSION")
        self.assertEqual(detectors, sorted(f"{u}:{g}" for u in ("E08-VU-005", "E08-VU-009")
                                           for g in ("ACTION-SHOT-DESIGN-AND-STATE-HANDOFF", "DEFECT-TIER-TOLERANCE")))
        self.assertEqual(len(media), 2)
        self.assertIn("已付费重做一次", ctx)

    def test_q2_never_for_oily_burn_or_an_unspent_redo_first_failure(self):
        for kw in ({"answers": {"E08-VU-009": {"skin_finish_natural": "FAIL"}}},
                   {"codes": {"E08-VU-009": ["OILY_SKIN"]}},
                   {"codes": {"E08-VU-009": ["BURNED_IN_SUBTITLE"]}},
                   {"answers": {"E08-VU-009": {"cast_exactly_as_declared": "FAIL"}}}):
            s6 = self._q2(["E08-VU-009"], **kw)
            self.assertIsNone(self.cp.q2_default_plan("E08", s6["blockers"], s6["details"]), kw)
        s6 = self._q2(["E08-VU-009"], answers={"E08-VU-009": {"cast_exactly_as_declared": "FAIL"}},
                      superseded=["E08-VU-009"])
        self.assertIsNotNone(self.cp.q2_default_plan("E08", s6["blockers"], s6["details"]))
        s6["blockers"].append("VIDEO_NOT_ALL_COMPLETED")       # anything else in the stop: the producer decides
        self.assertIsNone(self.cp.q2_default_plan("E08", s6["blockers"], s6["details"]))

    def test_q2_mild_oily_is_recorded_with_the_units_other_failures(self):
        """MILD_OILY_DEFAULT_V1 (焚骨宴 E11-VU-009): skin FAIL with only P2 skin defects (OILY_BAR_V1 mild) after the
        unit's one redo -- the engine neither redoes nor defers it, so the tick records it; P1 skin still refused."""
        mild = {"answers": {"E08-VU-009": {"skin_finish_natural": "FAIL", "declared_state_handoff_completes": "FAIL"}},
                "codes": {"E08-VU-009": ["DECLARED_STATE_HANDOFF_MISSING", "UNMOTIVATED_SHINY_SKIN"]},
                "superseded": ["E08-VU-009"]}
        s6 = self._q2(["E08-VU-009"], **mild)
        review = json.loads(Path(s6["details"]["q2_admission"]["review_file"]).read_text())
        for item in review["items"]:
            item["defects"] = [{"code": "DECLARED_STATE_HANDOFF_MISSING", "severity": "P1"},
                               {"code": "UNMOTIVATED_SHINY_SKIN", "severity": "P2",
                                "description": "主母额头鼻梁油亮反光"}]
        Path(s6["details"]["q2_admission"]["review_file"]).write_text(json.dumps(review))
        plan = self.cp.q2_default_plan("E08", s6["blockers"], s6["details"])
        self.assertIsNotNone(plan)
        self.assertIn("OILY_BAR_V1", plan["orders"][0]["context"])
        self.assertFalse(any("SKIN" in d or "OIL" in d for d in plan["orders"][0]["detectors"]))
        for item in review["items"]:
            item["defects"][1]["severity"] = "P1"
        Path(s6["details"]["q2_admission"]["review_file"]).write_text(json.dumps(review))
        self.assertIsNone(self.cp.q2_default_plan("E08", s6["blockers"], s6["details"]))

    def test_owner_excluded_detectors_are_refused_at_record_time(self):
        out = self.cp.record_default_order("E08", "VIDEO-Q2-ASSEMBLY-ADMISSION", ["E08-VU-1:OILY_FACE"], [], "x")
        self.assertEqual(out["status"], "REFUSED")
        out = self.cp.record_default_order("E08", "FINAL-RELEASE-DEFAULT-ACCEPTANCE", ["final:OWNER_REDO_UNFUNDED"], [], "x")
        self.assertEqual(out["status"], "REFUSED")

    def test_postgen_redo_available_content_only_is_recorded_technical_is_not(self):
        clip, _ = self._clip("VU-3")
        qa = self.work / "E08/preproduction/reports/qa/post_generation/VU-3/VU-3_POST_GENERATION_QA.json"
        qa.parent.mkdir(parents=True, exist_ok=True)
        qa.write_text(json.dumps({"technical_qa": {"status": "TECHNICAL_PASS_CONTENT_UNREVIEWED"}}))
        needed = [{"unit_id": "VU-3", "reroll": "AVAILABLE_ONCE: controlled redo or record",
                   "detectors": ["VU-3:voice:VOICE_OUT_OF_BAND:CHAR-A"], "media": str(clip)}]
        s6 = {"status": "BLOCKED", "blockers": ["POST_GENERATION_QA_PARTIAL_9_OF_10", "VU-3:NO_ORDER:REROLL_AVAILABLE_ONCE"],
              "details": {"post_generation_qa": {"postgen_orders_needed": needed}}}
        self.waiting(stage="S6", stages={"S6": s6})
        self.assertEqual(self.cp.mechanical_plan("E08", "S6")["kind"], "POST_GENERATION_QA")
        qa.write_text(json.dumps({"technical_qa": {"status": "TECHNICAL_FAIL"}}))
        self.assertIsNone(self.cp.mechanical_plan("E08", "S6"))

    def test_s7_gate_stop_after_a_skipped_s6_is_answered(self):
        cand = self.runtime / "E08_final_candidate_9x16.mp4"
        cand.write_bytes(b"cut")
        need = {"gate_id": "FINAL-CUT-CAMERA-MOTION", "detectors": ["CAMERA_UNSTABLE_UNITS:1"],
                "media": [f"camera_motion={cand}"], "media_sha256": hashlib.sha256(b"cut").hexdigest(),
                "acceptable": True}
        stages = {"S6": {"status": "SKIPPED_ALREADY_PASS"}, "S7": {
            "status": "BLOCKED", "blockers": ["FINAL_CUT_CAMERA_MOTION_FAIL:CAMERA_UNSTABLE_UNITS:1"],
            "details": {"s7_gate_orders_needed": [need]}}}
        self.waiting(stage="S6", stages=stages, record=False)
        path = self.runtime / "runtime/pipeline_state/E08.json"
        started = time.time() - 2
        os.utime(path, (time.time(), time.time()))
        prs.record(self.runtime, "E08", "S6", "S8", 2, "/x.log", started)
        orders = []
        self._patch("record_default_order", lambda *a: orders.append(a) or {"status": "RECORDED", "seq": 5})
        t = self.cp.tick(system=True)
        self.assertEqual(t["reason"], "REMOTE_WAIT_MECHANICAL_RERUN", t)
        self.assertEqual((self.resumed, self.reruns), ([], [("E08", "S6", "S8")]))
        self.assertEqual(orders[0][1], "FINAL-CUT-CAMERA-MOTION")

    def test_finished_episode_relay_runs_on_luna_other_wakes_on_sol(self):
        self.waiting(stage="S8", stages={"S7": {"status": "PASS"}, "S8": {"status": "PASS"}}, record=False)
        prs.record(self.runtime, "E08", "S7", "S8", 0, "/x.log", time.time() - 2)
        self.cp.tick(system=True)
        self.assertEqual(self.models, ["gpt-6-luna"])
        rows = [json.loads(x) for x in (self.cp.run_dir("E08") / "heartbeat_handled.jsonl").read_text().splitlines()]
        self.assertEqual(rows[-1]["kind"], "RELAY_ON_CHEAP_MODEL")
        os.environ["NALU_RELAY_MODEL"] = "off"
        self.addCleanup(os.environ.pop, "NALU_RELAY_MODEL", None)
        self.assertIsNone(self.cp.relay_model())

    def test_no_record_resumes_back_off(self):
        # 焚骨宴 E09: Codex waits on its own background job; "继续" every follow-up tick was 9 wake-ups in 4 min
        self.waiting(stage="S1", stages={"S1": {"status": "BLOCKED", "blockers": ["X"]}}, record=False)
        self.cp.tick(system=True)
        self.assertEqual(self.resumed, ["继续"])
        t = self.cp.tick(system=True)
        self.assertTrue(t["reason"].startswith("REMOTE_WAIT_NO_RECORD_BACKOFF:"), t)
        self.assertEqual(len(self.resumed), 1)
        session = self.cp.read_json(self.cp.run_dir("E08") / "session.json")
        session["no_record_streak"]["at"] = time.time() - 200
        self.cp.write_json(self.cp.run_dir("E08") / "session.json", session)
        self.cp.tick(system=True)
        self.assertEqual(len(self.resumed), 2)
        self.assertGreater(self.cp.no_record_backoff_due("E08"), 300)    # next one waits 6 min

    def test_submitted_final_review_is_continued_by_the_engine(self):
        stages = {"S6": {"status": "PASS"}, "S7": {"status": "BLOCKED", "blockers": ["FINAL_AUDIENCE_REVIEW_REQUIRED"]}}
        self.waiting(stage="S7", stages=stages, record=False)
        prs.record(self.runtime, "E08", "S7", "S8", 2, "/x.log", time.time() - 2)
        self._patch("final_review_step", lambda ep: {"status": "RESUME_PRODUCER"})
        t = self.cp.tick(system=True)
        self.assertEqual(t["reason"], "REMOTE_WAIT_FINAL_REVIEW_RERUN", t)
        self.assertEqual((self.resumed, self.reruns), ([], [("E08", "S7", "S8")]))


class SpendModelTagTest(unittest.TestCase):
    def test_a_luna_relay_turn_is_priced_and_tagged_as_luna(self):
        import llm_spend  # noqa: PLC0415
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = root / "claude_code" / "E09"
            base.mkdir(parents=True)
            (base / "run_1.jsonl").write_text(
                '{"type":"thread.started","thread_id":"th-1"}\n'
                '{"type":"turn.completed","usage":{"input_tokens":1000000,"cached_input_tokens":900000,"output_tokens":10000}}\n')
            (base / "wakeups.jsonl").write_text(json.dumps(
                {"thread": "th-1", "model": "gpt-6-luna", "requests": 2, "credits": 0.01,
                 "tokens": {"input_tokens": 200000, "cached_input_tokens": 100000, "output_tokens": 2000}}) + "\n")
            out = llm_spend.codex_spend("E09", root, use_rollouts=False)
            self.assertIn("gpt-6-luna", out["by_model"])
            luna = llm_spend.codex_credits({"input_tokens": 200000, "cached_input_tokens": 100000,
                                            "output_tokens": 2000}, "gpt-6-luna")
            self.assertAlmostEqual(out["by_model"]["gpt-6-luna"], luna, places=4)
            ctx = llm_spend.codex_context("E09", root)
            self.assertEqual(ctx["by_model"]["gpt-6-luna"]["wakeups"], 1)


del _TickBase   # imported for its harness only: not collected twice here

if __name__ == "__main__":
    unittest.main()
