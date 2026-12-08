"""Focused second Gemini review after the fix round (owner 2026-12-07, 焚骨宴 E06 on device ...0301).

The second review re-watches only the redone / re-rendered units (one montage), the ending (pass E) and the sound (C)
where the round changed it; the first review is unchanged.  Offline: Gemini is a fake ``post``, no ffmpeg / network."""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "lines/nalu/runtime/tools"
for entry in (str(TOOLS), str(ROOT / "tools"), str(ROOT)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import final_fix_round as ffr  # noqa: E402
import gemini_review_passes as mp  # noqa: E402
import gemini_video_review as gvr  # noqa: E402

# E06 (焚骨宴, device ...0301) second cut: ten units of ~12 s, 121.3 s with the end card
E06_SEGMENTS = [{"unit_id": f"E06-VU-{i:03d}", "output_start": a, "output_end": b} for i, (a, b) in enumerate(
    [(0.0, 12.2), (12.2, 25.925), (25.925, 39.72), (39.72, 53.285), (53.285, 65.11), (65.11, 75.972),
     (75.972, 90.765), (90.765, 99.315), (99.315, 108.182), (108.182, 118.307)], start=1)]


def _e06_record(**extra):
    selected = [{"unit_id": f"E06-VU-{n}", "kind": k, "owner_redo": o} for n, k, o in (
        ("001", "BURNED_TEXT", ["WRONG_BURN"]), ("010", "BURNED_TEXT", ["OILY_FACE", "DRIFTING_TEXT"]),
        ("009", "BURNED_TEXT", ["WRONG_BURN"]), ("005", "SILENT_MOUTH", ["OILY_FACE"]),
        ("003", "SKIN_SHEEN", ["OILY_FACE_MEASURED"]), ("006", "SKIN_SHEEN", ["OILY_FACE_MEASURED"]))]
    rec = {"status": "S6_REDO_PENDING", "first_review": {"verdict": "REJECT_RECUT", "final_video_sha256": "first"},
           "findings": [{"kind": r["kind"], "unit_id": r["unit_id"], "class": ffr.PAID} for r in selected],
           "paid": {"selected": selected},
           "free_actions": [{"kind": "AUDIO_SMOOTHING", "status": "APPLIED_ON_S7_RERUN"},
                            {"kind": "DIALOGUE_TAIL_GUARD", "status": "APPLIED_ON_S7_RERUN"}]}
    rec.update(extra)
    return rec


class ScopeTest(unittest.TestCase):
    def test_e06_round_reviews_the_redone_units_the_ending_and_the_sound(self):
        scope = ffr.second_review_scope(_e06_record(), E06_SEGMENTS, 121.34, environ={})
        self.assertEqual(scope["mode"], "FOCUSED")
        self.assertEqual(sorted(scope["units"]), [f"E06-VU-{n}" for n in ("001", "003", "005", "006", "009", "010")])
        # padded by 0.5 s, 005+006 joined, 009+010 joined
        self.assertEqual(scope["windows"], [[0.0, 12.7], [25.43, 40.22], [52.78, 76.47], [98.81, 118.81]])
        self.assertEqual(scope["passes"], {"montage": ["A"], "full": ["C"], "tail": ["E"]})
        self.assertLess(scope["montage_seconds"], 0.85 * 121.34)
        self.assertEqual(scope["tail_window"], [93.34, 121.34])
        self.assertEqual(scope["tail_units"], ["E06-VU-008", "E06-VU-009", "E06-VU-010"])
        self.assertIn("PACING", scope["unit_kinds_not_rewatched"])
        self.assertIn("FACE_DRIFT", scope["unit_kinds_not_rewatched"])

    def test_identity_and_plan_redos_bring_b_and_d_into_the_montage(self):
        rec = _e06_record()
        # a record-only continuity finding on a redone unit (E06 VU-003) does not bring B back
        rec["findings"] += [{"kind": "CONTINUITY", "unit_id": "E06-VU-003", "class": ffr.RECORD}]
        self.assertEqual(ffr.second_review_scope(rec, E06_SEGMENTS, 121.34, environ={})["passes"]["montage"], ["A"])
        rec["paid"]["selected"][4]["kinds"] = ["SKIN_SHEEN", "COSTUME_IDENTITY"]
        rec["paid"]["selected"][3]["kinds"] = ["PLAN_MISMATCH"]
        scope = ffr.second_review_scope(rec, E06_SEGMENTS, 121.34, environ={})
        self.assertEqual(scope["passes"]["montage"], ["A", "B", "D"])
        self.assertEqual(scope["unit_kinds_not_rewatched"], [])

    def test_whole_cut_fixes_full_mode_and_near_whole_montages_keep_the_full_review(self):
        rec = _e06_record()
        rec["free_actions"].append({"kind": "SUBTITLE_WRAP", "status": "APPLIED_ON_S7_RERUN"})
        self.assertIsNone(ffr.second_review_scope(rec, E06_SEGMENTS, 121.34, environ={}))
        self.assertIsNone(ffr.second_review_scope(_e06_record(), E06_SEGMENTS, 121.34,
                                                  environ={ffr.SECOND_REVIEW_ENV: "full"}))
        many = _e06_record(paid={"selected": [{"unit_id": s["unit_id"]} for s in E06_SEGMENTS[:9]]})
        self.assertIsNone(ffr.second_review_scope(many, E06_SEGMENTS, 121.34, environ={}))
        missing = _e06_record(paid={"selected": [{"unit_id": "E06-VU-099"}]})
        self.assertIsNone(ffr.second_review_scope(missing, E06_SEGMENTS, 121.34, environ={}))

    def test_a_free_re_edit_keeps_the_review_focused_with_the_sound_pass(self):
        # 焚骨宴 E07 (device ...0301, 2026-12-08): 8 of 13 units redone + EDIT_FRAGMENT re-edit -> the whole 117 s
        # episode was re-reviewed (54.5 credits); the montage was 84.7 s (72 %)
        segs = [{"unit_id": f"E07-VU-{i:03d}", "output_start": a, "output_end": b} for i, (a, b) in enumerate(
            [(0.0, 3.0), (3.0, 10.292), (10.292, 18.292), (18.292, 29.422), (29.422, 38.737), (38.737, 44.737),
             (44.737, 56.16), (56.16, 68.36), (68.36, 80.22), (80.22, 91.762), (91.762, 100.352),
             (100.352, 108.352), (108.352, 117.349)], start=1)]
        redone = ("007", "005", "011", "013", "002", "008", "009", "010")
        rec = {"status": "S7_RERUN", "first_review": {"final_video_sha256": "first"},
               "paid": {"selected": [{"unit_id": f"E07-VU-{n}", "kinds": ["SKIN_SHEEN"]} for n in redone]},
               "free_actions": [{"kind": k, "status": "APPLIED_ON_S7_RERUN"}
                                for k in ("BGM_FADES", "DIALOGUE_TAIL_GUARD", "EDIT_FRAGMENT")]}
        scope = ffr.second_review_scope(rec, segs, 117.349, environ={})
        self.assertEqual(scope["mode"], "FOCUSED")
        self.assertEqual(scope["montage_seconds"], 84.72)
        self.assertEqual(scope["passes"], {"montage": ["A"], "full": ["C"], "tail": ["E"]})
        self.assertEqual(scope["recut_kinds"], ["EDIT_FRAGMENT"])
        # a re-edit alone (nothing re-rendered) still runs the sound and tail passes only
        only = {**rec, "paid": {"selected": []}, "free_actions": [{"kind": "EDIT_FRAGMENT", "status": "PLANNED"}]}
        self.assertEqual(ffr.second_review_scope(only, segs, 117.349, environ={})["passes"],
                         {"montage": [], "full": ["C"], "tail": ["E"]})
        # a first-review fragment on an unchanged unit was re-edited away: covered, not carried as PERSISTS
        first = [{"kind": "EDIT_FRAGMENT", "unit_id": "E07-VU-004", "window": [20.0, 20.8]},
                 {"kind": "BURNED_TEXT", "unit_id": "E07-VU-004", "window": [22.0, 23.0]}]
        rows = ffr.reconcile(first, [], scope=scope)["rows"]
        self.assertEqual([(r["kind"], r["status"]) for r in rows],
                         [("EDIT_FRAGMENT", ffr.RESOLVED), ("BURNED_TEXT", ffr.PERSISTS)])

    def test_free_reprocessing_and_static_splits_count_as_redone_units(self):
        rec = _e06_record(paid={"selected": []}, free_actions=[
            {"kind": "STATIC_SHOT_SPLIT", "status": "PLANNED", "unit_id": "E06-VU-004"}])
        rec["findings"] = [{"kind": "PROCESSING_ARTIFACT", "unit_id": "E06-VU-002"}]
        split = [*E06_SEGMENTS[:3], {"unit_id": "E06-VU-004", "output_start": 39.72, "output_end": 45.0},
                 {"unit_id": "E06-VU-001", "output_start": 45.0, "output_end": 46.5},
                 {"unit_id": "E06-VU-004", "output_start": 46.5, "output_end": 53.285}, *E06_SEGMENTS[4:]]
        scope = ffr.second_review_scope(rec, split, 121.34, environ={})
        self.assertEqual(scope["units"], ["E06-VU-002", "E06-VU-004"])
        self.assertEqual(scope["passes"]["full"], ["C"])
        self.assertEqual(scope["windows"], [[11.7, 26.43], [39.22, 53.78]])   # both pieces of the split unit

    def test_sound_only_round_runs_the_sound_and_tail_passes(self):
        rec = _e06_record(paid={"selected": []}, findings=[])
        scope = ffr.second_review_scope(rec, E06_SEGMENTS, 121.34, environ={})
        self.assertEqual(scope["passes"], {"montage": [], "full": ["C"], "tail": ["E"]})
        self.assertEqual(scope["windows"], [])


class ReconcileTest(unittest.TestCase):
    def test_unchanged_units_persist_instead_of_resolving_by_absence(self):
        scope = ffr.second_review_scope(_e06_record(), E06_SEGMENTS, 121.34, environ={})
        first = [{"kind": "BURNED_TEXT", "unit_id": "E06-VU-004", "window": [45.0, 46.0]},      # not redone, not tail
                 {"kind": "SKIN_SHEEN", "unit_id": "E06-VU-003", "window": [30.0, 31.0]},       # redone (owner redo)
                 {"kind": "DIALOGUE_TAIL_GUARD", "unit_id": "E06-VU-007", "window": [80.0, 80.0]},  # sound pass
                 {"kind": "SKIN_SHEEN", "unit_id": "E06-VU-008", "window": [95.0, 96.0]},       # tail: E has no sheen
                 {"kind": "FACE_DRIFT", "unit_id": "E06-VU-008", "window": [95.0, 96.0]},       # tail: E checks faces
                 {"kind": "PACING", "unit_id": "E06-VU-005", "window": [55.0, 60.0]}]          # D did not run
        out = ffr.reconcile(first, [], scope=scope)
        status = [(r["kind"], r["unit_id"], r["status"], r.get("carried")) for r in out["rows"]]
        self.assertEqual(status, [
            ("BURNED_TEXT", "E06-VU-004", ffr.PERSISTS, ffr.NOT_RE_REVIEWED),
            ("SKIN_SHEEN", "E06-VU-003", ffr.RESOLVED, None),
            ("DIALOGUE_TAIL_GUARD", "E06-VU-007", ffr.RESOLVED, None),
            ("SKIN_SHEEN", "E06-VU-008", ffr.PERSISTS, ffr.NOT_RE_REVIEWED),
            ("FACE_DRIFT", "E06-VU-008", ffr.RESOLVED, None),
            ("PACING", "E06-VU-005", ffr.PERSISTS, ffr.NOT_RE_REVIEWED)])
        self.assertEqual(len(ffr.unresolved({"reconciliation": out})), 3)
        # without a scope (a whole-episode second review) the old rule holds
        self.assertTrue(all(r["status"] == ffr.RESOLVED for r in ffr.reconcile(first, [])["rows"]))


class MontageTest(unittest.TestCase):
    def test_times_round_trip_between_the_episode_and_the_montage(self):
        pieces = mp.montage_pieces([[40.0, 50.0], [10.0, 20.0]])
        self.assertEqual(pieces, [{"start": 10.0, "end": 20.0, "at": 0.0}, {"start": 40.0, "end": 50.0, "at": 10.0}])
        self.assertEqual(mp.montage_length(pieces), 20.0)
        self.assertEqual(mp.to_montage(42.0, pieces), 12.0)
        self.assertIsNone(mp.to_montage(30.0, pieces))
        self.assertEqual(mp.from_montage(12.0, pieces), 42.0)
        self.assertEqual(mp.from_montage(3.0, pieces), 13.0)
        rows = mp.montage_rows([{"start": 5.0, "end": 12.0}, {"start": 25.0, "end": 30.0}, {"window": [44.0, 46.0]},
                                {"at": 41.0}, {"text": "no time"}], pieces)
        self.assertEqual(rows, [{"start": 0.0, "end": 2.0}, {"window": [14.0, 16.0]}, {"at": 11.0}])
        parsed = mp.unmontage_parsed({"findings": [{"start": 12.0, "end": 13.5}],
                                      "shot_log": [{"start": 9.0, "end": 11.0}],
                                      "cast_compare": [{"a_at": [1.0], "b_at": [15.0]}]}, pieces)
        self.assertEqual((parsed["findings"][0]["start"], parsed["findings"][0]["end"]), (42.0, 43.5))
        self.assertEqual((parsed["shot_log"][0]["start"], parsed["shot_log"][0]["end"]), (19.0, 41.0))
        self.assertEqual(parsed["cast_compare"][0]["b_at"], [45.0])

    def test_plan_parity_and_suspect_decisions_of_unchanged_units_are_carried(self):
        first = {"status": "OK", "final_video_sha256": "first",
                 "plan_parity": {"status": "OK", "units": [
                     {"unit_id": "E06-VU-001", "unit": "VU-001", "start": 0.0, "end": 12.0, "delivered": "YES"},
                     {"unit_id": "E06-VU-002", "unit": "VU-002", "start": 12.0, "end": 25.0, "delivered": "PARTIAL",
                      "reasons": ["MISSING_PROP"]}]},
                 "suspect_checks": [{"id": "S4", "decision": "DISMISSED", "reason": "道具上的字",
                                     "suspect": {"kind": "burned_text", "window": [20.0, 21.0]}}]}
        now = [{"unit_id": "E06-VU-001", "unit": "VU-001", "start": 0.0, "end": 12.5},
               {"unit_id": "E06-VU-002", "unit": "VU-002", "start": 12.5, "end": 25.5}]
        parity = mp.carried_plan_parity(first["plan_parity"],
                                        [{"unit": "VU-001", "delivered": "NO", "reasons": ["WRONG_LOCATION"]}], now)
        self.assertEqual([u["delivered"] for u in parity["units"]], ["NO", "PARTIAL"])
        self.assertEqual(parity["carried_from_first_review"], ["VU-002"])
        self.assertEqual((parity["units"][1]["start"], parity["status"]), (12.5, "OK"))
        checks = mp.carry_suspect_checks(
            [{"id": "S2", "decision": "NOT_ANSWERED", "suspect": {"kind": "burned_text", "window": [20.5, 21.5]}},
             {"id": "S3", "decision": "NOT_ANSWERED", "suspect": {"kind": "bgm", "window": [5.0, 6.0]}},
             {"id": "S5", "decision": "CONFIRMED", "suspect": {"kind": "burned_text", "window": [1.0, 2.0]}}],
            first, now)
        self.assertEqual((checks[0]["decision"], checks[0]["carried"]), ("DISMISSED", "FIRST_REVIEW"))
        self.assertEqual((checks[1]["decision"], checks[1]["reason"]), ("NOT_ANSWERED", "OUTSIDE_SECOND_REVIEW_FOCUS"))
        self.assertEqual(checks[2]["decision"], "CONFIRMED")


ANSWERS = {
    "PICTURE_AI_ARTEFACTS": {"findings": [{"class": "QA-SKIN-SHEEN-DRIFT", "start": 12.0, "end": 13.0,
                                           "severity": "P1", "description": "脸还是油亮"}],
                             "shot_log": [{"shot": 1, "start": 0.0, "end": 4.0, "fail": []}]},
    "SOUND": {"findings": [{"class": "QA-LIPSYNC", "start": 70.0, "end": 71.0, "severity": "P2"}]},
    "TAIL_HIGH_FPS": {"findings": []},
    "IDENTITY_CONTINUITY": {"findings": []},
    "DIRECTOR_CRAFT": {"findings": []},
}


def _post(captured):
    def post(url, body, headers, timeout):
        data = json.loads(body)
        prompt = data["contents"][0]["parts"][-1]["text"]
        name = next(k for k in ANSWERS if f"（{k}）" in prompt)
        captured.append({"name": name, "prompt": prompt})
        payload = {"candidates": [{"content": {"parts": [{"text": json.dumps(ANSWERS[name], ensure_ascii=False)}]}}],
                   "usageMetadata": {"promptTokenCount": 20000, "candidatesTokenCount": 800,
                                     "thoughtsTokenCount": 1200, "totalTokenCount": 22000}}
        return 200, json.dumps(payload).encode()
    return post


class FocusedRunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        video = self.root / "E06_final.mp4"
        video.write_bytes(b"second-cut")
        self.request = self.root / "final_audience_request.json"
        self.request.write_text(json.dumps({
            "episode": "E06", "media": {"path": str(video), "sha256": hashlib.sha256(b"second-cut").hexdigest()},
            "objective_summary": {"duration_seconds": 100.0},
            "shots": [{"start_seconds": 0.0, "end_seconds": 10.0}, {"start_seconds": 10.0, "end_seconds": 20.0}],
            "evidence": {}, "qa_defect_checklist_request": {"measurements": {}}}), encoding="utf-8")
        self.made: list = []
        self.joined: list = []

    def _tc(self, video, out, **kw):
        self.made.append((out.name, kw.get("start"), kw.get("length")))
        out.write_bytes(b"x" * 10)
        return out

    def _concat(self, parts, out):
        self.joined.append([p.name for p in parts])
        out.write_bytes(b"montage")
        return out

    def test_only_the_focused_passes_run_and_times_come_back_on_the_episode_clock(self):
        scope = {"mode": "FOCUSED", "units": ["E06-VU-002", "E06-VU-005"], "windows": [[10.0, 20.0], [40.0, 50.0]],
                 "montage_seconds": 20.0, "passes": {"montage": ["A"], "full": ["C"], "tail": ["E"]},
                 "tail_window": [72.0, 100.0], "tail_units": [], "sound_full": True}
        first = {"status": "OK", "final_video_sha256": "first", "plan_parity": {"status": "OK", "units": [
            {"unit_id": "E06-VU-001", "unit": "VU-001", "start": 0.0, "end": 10.0, "delivered": "YES"}]}}
        context = {"cards": [], "cuts": [{"start": 0.0, "end": 10.0}, {"start": 10.0, "end": 20.0}],
                   "plan_units": [{"unit_id": "E06-VU-001", "unit": "VU-001", "start": 0.0, "end": 10.0},
                                  {"unit_id": "E06-VU-002", "unit": "VU-002", "start": 10.0, "end": 20.0}]}
        captured: list = []
        out = self.root / "final_reviewer" / "gemini_review.json"
        record = gvr.run(request_path=self.request, out=out, post=_post(captured), transcoder=self._tc,
                         environ={"HOPSAPI_API_KEY": "k"}, context=context, focus=(scope, first), concat=self._concat)
        self.assertEqual(record["status"], "OK")
        self.assertEqual(sorted(c["name"] for c in captured), ["PICTURE_AI_ARTEFACTS", "SOUND", "TAIL_HIGH_FPS"])
        a = next(c for c in captured if c["name"] == "PICTURE_AI_ARTEFACTS")
        self.assertIn("修片后的二审", a["prompt"])
        self.assertIn("QA-SKIN-SHEEN-DRIFT", a["prompt"])          # owner redo class re-checked on the redone units
        self.assertIn("[0.0,10.0]", a["prompt"])                   # the 10-20 s cut on the montage clock
        # the montage: each window cut at pass A's scale, then joined
        self.assertEqual([m[1:] for m in self.made if "montage" in m[0]], [(10.0, 10.0), (40.0, 10.0)])
        self.assertEqual(len(self.joined), 1)
        sheen = next(f for f in record["findings"] if f["item"] == "QA-SKIN-SHEEN-DRIFT")
        self.assertEqual((sheen["start"], sheen["end"]), (42.0, 43.0))
        self.assertEqual({p: v["status"] for p, v in record["passes"].items()},
                         {"A": "OK", "B": "SKIPPED", "C": "OK", "D": "SKIPPED", "E": "OK"})
        self.assertEqual(record["passes"]["B"]["reason"], "SECOND_REVIEW_FOCUSED")
        self.assertEqual(record["passes"]["A"]["montage_seconds"], 20.0)
        focus = record["second_review_focus"]
        self.assertEqual((focus["passes_run"], focus["passes_skipped"]), (["A", "C", "E"], ["B", "D"]))
        self.assertEqual(record["plan_parity"]["carried_from_first_review"], ["VU-001"])
        self.assertTrue(any("修片后二审只复查返工单元" in line for line in gvr.summary_lines(record)))

    def test_auto_focus_reads_the_fix_round_and_keeps_the_first_record_aside(self):
        assembly = self.root / "assembly"
        (assembly / "final_qa").mkdir(parents=True)
        (assembly / "final_qa" / ffr.RECORD_NAME).write_text(json.dumps(_e06_record()), encoding="utf-8")
        (assembly / "E06_release_timeline.json").write_text(json.dumps({"segments": E06_SEGMENTS}), encoding="utf-8")
        out = self.root / "final_reviewer" / "gemini_review.json"
        out.parent.mkdir(parents=True)
        out.write_text(json.dumps({"status": "OK", "final_video_sha256": "first", "findings": []}), encoding="utf-8")
        request = json.loads(self.request.read_text(encoding="utf-8"))
        fake_paths = mock.Mock(return_value=mock.Mock(assembly=str(assembly)))
        with mock.patch.dict(sys.modules, {"nalu_qa_common": mock.Mock(QaPaths=fake_paths)}):
            got = gvr.second_review_focus(request, out, {}, 121.34)
            self.assertIsNotNone(got)
            scope, first = got
            self.assertEqual(scope["passes"]["montage"], ["A"])
            self.assertEqual(first["final_video_sha256"], "first")
            self.assertTrue((out.parent / gvr.FIRST_RECORD_NAME).is_file())
            # the first review itself (same cut as the round's first review) is never focused
            same = {**request, "media": {"sha256": "first"}}
            self.assertIsNone(gvr.second_review_focus(same, out, {}, 121.34))
            self.assertIsNone(gvr.second_review_focus(request, out, {ffr.SECOND_REVIEW_ENV: "full"}, 121.34))
        # no fix round on record: the whole episode, as before
        self.assertIsNone(gvr.second_review_focus({"episode": "E99", "media": {"sha256": "x"}}, out, {}, 100.0))


if __name__ == "__main__":
    unittest.main()
