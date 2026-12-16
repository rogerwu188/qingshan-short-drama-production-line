"""Owner 2026-12-06 (焚骨宴 E05 cost review): a quality redo -- S3 identity card, S5 keyframe Q1, S6 Q2 / post-gen /
line-QA -- is resubmitted only with a prompt revised from the review's findings; an identical revision is
REDO_NO_PROMPT_CHANGE and is not submitted."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import redo_prompt_revision as rev  # noqa: E402
import nalu_pipeline as np_  # noqa: E402
import build_keyframe_manifest as bkm  # noqa: E402
import h3_provider_prompt_renderer as rend  # noqa: E402

CARD = "【人物】侯爷，四十岁，方脸。\n【服装】玄色直裰。\n皮肤光洁无瑕，完美无瑕的脸。\n【视觉文化档案】宋。\n"
ITEM = {"item_id": "CHAR-HOUYE", "verdict": "REJECT",
        "failed_answers": ["identity_consistent_across_views", "plate_is_photographic_not_illustrated"],
        "defects": [{"code": "P1_FACE_DRIFT", "severity": "P1", "question": "identity_consistent_across_views",
                     "description": "3/4 视图下巴变尖、像另一个人"},
                    {"code": "P1_WAXY", "severity": "P1", "description": "皮肤蜡质反光"}],
        "observation": "正脸可用，3/4 不是同一个人"}


class ReviseTest(unittest.TestCase):
    def test_corrections_name_what_failed_and_the_rule(self):
        corr = rev.review_corrections(ITEM, rev.IDENTITY_RULES_ZH)
        findings = [c["finding"] for c in corr]
        self.assertEqual(findings, ["identity_consistent_across_views", "plate_is_photographic_not_illustrated",
                                    "P1_WAXY"])
        self.assertIn("下巴变尖", corr[0]["sentence"])
        self.assertIn("脸型", corr[0]["sentence"])
        self.assertIn("皮肤蜡质反光", corr[2]["sentence"])

    def test_revision_is_targeted_recorded_and_not_repeated(self):
        corr = rev.review_corrections(ITEM, rev.IDENTITY_RULES_ZH)
        res = rev.revise(CARD, corr, head=rev.HEAD_ZH)
        self.assertEqual(res["status"], rev.CHANGED)
        self.assertNotIn("完美无瑕", res["text"])                       # contradicting phrasing removed
        self.assertIn("【人物】侯爷", res["text"])                        # the rest untouched
        self.assertTrue(any(c.get("removed") for c in res["changes"]))
        self.assertTrue(all(c["finding"] for c in res["changes"]))
        self.assertTrue(any(ln.startswith("+") for ln in res["diff"]))
        again = rev.revise(res["text"], corr, head=rev.HEAD_ZH)        # same findings again: nothing to submit
        self.assertEqual(again["status"], rev.NO_CHANGE)
        other = rev.revise(res["text"], corr[:1], head=rev.HEAD_ZH)    # a new round replaces the old block
        self.assertEqual(other["text"].count(rev.HEAD_ZH), 1)
        self.assertEqual(rev.revise(CARD, [], head=rev.HEAD_ZH)["status"], rev.NO_CHANGE)

    def test_dialogue_and_references_are_never_removed(self):
        text = "@Image1 shows her glossy hair.\nA <d>glossy</d> line.\nHer skin is glossy and dewy.\n"
        res = rev.revise(text, rev.q2_corrections(["skin_sheen"]), head=rev.HEAD_EN)
        self.assertIn("@Image1 shows her glossy hair.", res["text"])
        self.assertIn("<d>glossy</d>", res["text"])
        self.assertNotIn("Her skin is glossy", res["text"])

    def test_every_q2_failure_has_a_correction(self):
        import q2_auto_redo as q2
        for code in q2.FAILURE_PRIORITY:
            self.assertTrue(rev.en_sentence(code), code)

    def test_keyframe_gate_failures_become_corrections(self):
        row = {"failures": [], "gate_stdout": "required_registered_gate_not_pass:SCENE-AUTHORITY-LOCK"}
        corr = rev.keyframe_corrections(row, {"verdict": "REJECT", "failed_answers": ["shows_entry_state_only"],
                                              "defects": [{"question": "shows_entry_state_only", "severity": "P0",
                                                           "description": "药罐已经打碎"}]})
        self.assertEqual([c["finding"] for c in corr], ["shows_entry_state_only", "SCENE-AUTHORITY-LOCK"])
        self.assertIn("药罐已经打碎", corr[0]["sentence"])

    def test_line_qa_and_unit_revision_from_wave_state(self):
        state = {"s6_burn_retry": {"VU-006": {"attempts": [
            {"retry": 1, "line_qa_findings": ["LINE_WRONG_VOICE:E05-S03-02:CHAR-CHUNXING"]}]}},
            "q2_auto_redo": {"VU-007": {"prompt_revision": {"status": "CHANGED", "corrections": [
                {"finding": "skin_sheen", "sentence": rev.en_sentence("skin_sheen")}]}}}}
        self.assertEqual(rev.s6_unit_revision(state, "VU-006")["findings"], ["LINE_WRONG_VOICE"])
        self.assertEqual(rev.s6_unit_revision(state, "VU-007")["findings"], ["skin_sheen"])
        self.assertIsNone(rev.s6_unit_revision(state, "VU-001"))


class S6Test(unittest.TestCase):
    def _ctx(self, tmp: Path, prompt: str):
        pf = tmp / "VU-007.txt"
        pf.write_text(prompt, encoding="utf-8")
        tx = tmp / "tx.json"
        tx.write_text(json.dumps({"tasks": [{"unit_id": "VU-007", "prompt_file": str(pf)}]}), encoding="utf-8")
        return SimpleNamespace(p=SimpleNamespace(video_transaction=tx))

    def test_q2_redo_prompt_is_revised_or_not_submitted(self):
        with tempfile.TemporaryDirectory() as d:
            ctx = self._ctx(Path(d), "She talks. Her face is glossy.\n")
            out = np_.s6_q2_redo_revision(ctx, "VU-007", ["skin_sheen"],
                                          {"skin_sheen": {"observation": "额头油光", "status": "FAIL"}})
            self.assertEqual(out["status"], rev.CHANGED)
            self.assertEqual(out["corrections"][0]["observation"], "额头油光")
            self.assertTrue(any(c.get("removed") for c in out["changes"]))
            ctx = self._ctx(Path(d), "She talks.\n\n" + rev.HEAD_EN + "\n" + rev.en_sentence("skin_sheen") + "\n")
            out = np_.s6_q2_redo_revision(ctx, "VU-007", ["skin_sheen"], {})
            self.assertEqual(out["status"], rev.NO_CHANGE)

    def test_renderer_applies_the_revision_deterministically(self):
        revision = {"findings": ["wrong_face"], "sentences": [rev.en_sentence("wrong_face")]}
        a, note = rend.apply_redo_revision("Shot one. She turns.\n", revision)
        b, _ = rend.apply_redo_revision("Shot one. She turns.\n", revision)
        self.assertEqual(a, b)
        self.assertIn(rev.en_sentence("wrong_face"), a)
        self.assertEqual(note["status"], rev.CHANGED)
        self.assertEqual(rend.apply_redo_revision("x\n", None), ("x\n", None))


class S5Test(unittest.TestCase):
    def test_keyframe_prompt_carries_the_q1_findings(self):
        prompt = "竖屏，侯爷站在门口，药罐完好。\n"
        out = bkm.apply_redo_revision(prompt, {"corrections": [{"finding": "shows_entry_state_only",
                                                                "sentence": "上一版：药罐已碎。本版必须：只画开场状态。"}]})
        self.assertIn(rev.HEAD_ZH, out)
        self.assertEqual(bkm.apply_redo_revision(out, {"corrections": [{"finding": "shows_entry_state_only",
                                                                        "sentence": "上一版：药罐已碎。本版必须：只画开场状态。"}]}),
                         out)
        self.assertEqual(bkm.apply_redo_revision(prompt, None), prompt)

    def test_pipeline_writes_revisions_records_diff_and_skips_identical(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            pre, reports = tmp / "pre", tmp / "pre" / "reports"
            reports.mkdir(parents=True)
            img = tmp / "S01-keyframe-v1.png"
            img.write_bytes(b"x")
            pf = tmp / "S01.txt"
            pf.write_text("开场。\n", encoding="utf-8")
            pf2 = tmp / "S02.txt"
            pf2.write_text("第二镜。\n", encoding="utf-8")
            review = tmp / "review.json"
            review.write_text(json.dumps({"items": [{"item_id": "S01", "verdict": "REJECT",
                                                     "failed_answers": ["cast_exactly_as_declared"],
                                                     "defects": [{"question": "cast_exactly_as_declared",
                                                                  "severity": "P0", "description": "多了一个丫鬟"}]},
                                                    {"item_id": "S02", "verdict": "REJECT"}]}), encoding="utf-8")
            q1 = tmp / "q1.json"
            q1.write_text(json.dumps({"review_file": str(review), "results": [
                {"item_id": "S01", "unit_id": "VU-1", "status": "FAIL", "asset_sha256": "aa", "asset_path": str(img)},
                {"item_id": "S02", "unit_id": "VU-2", "status": "FAIL", "asset_sha256": "bb", "asset_path": str(img)},
                {"item_id": "S03", "status": "PASS"}]}), encoding="utf-8")
            manifest = tmp / "kf.json"
            manifest.write_text(json.dumps({"tasks": [{"shot_id": "S01", "task_key": "K1", "prompt_file": str(pf)},
                                                      {"shot_id": "S02", "task_key": "K2", "prompt_file": str(pf2)}]}),
                                encoding="utf-8")
            ctx = SimpleNamespace(p=SimpleNamespace(preprod=pre, keyframe_manifest=manifest, preprod_reports=reports),
                                  episode="E05", run_id="R1", say=lambda *_a: None)
            plan = np_.s5_keyframe_redo_revisions(ctx, q1)
            self.assertEqual(sorted(plan), ["S01", "S02"])
            saved = json.loads((pre / "keyframe_redo_revisions.json").read_text(encoding="utf-8"))
            self.assertIn("多了一个丫鬟", saved["shots"]["S01"]["corrections"][0]["sentence"])
            # the build: S01 revised by its findings, S02 (no findings) byte-identical
            revs = bkm.load_redo_revisions(pre)
            pf.write_text(bkm.apply_redo_revision("开场。\n", revs.get("S01")), encoding="utf-8")
            pf2.write_text(bkm.apply_redo_revision("第二镜。\n", revs.get("S02")), encoding="utf-8")
            tasks = json.loads(manifest.read_text(encoding="utf-8"))["tasks"]
            out = np_.s5_keyframe_redo_record(ctx, plan, tasks)
            self.assertEqual(out["rows"]["S01"]["status"], rev.CHANGED)
            self.assertEqual(out["no_change"], ["K2"])
            record = json.loads((reports / "E05_KEYFRAME_REDO_PROMPTS.json").read_text(encoding="utf-8"))
            self.assertTrue(any(ln.startswith("+") for ln in record["rows"]["S01"][0]["diff"]))
            self.assertEqual(record["rows"]["S02"][0]["status"], rev.NO_CHANGE)
            # REDO_STILL_OWED (0430 E01): the submit was refused, so the next run already reads the revised prompt as
            # "old"; the rejected image is still the one made before it and the redo is still due
            again = np_.s5_keyframe_redo_record(ctx, np_.s5_keyframe_redo_revisions(ctx, q1), tasks)
            self.assertEqual(again["rows"]["S01"]["status"], rev.NO_CHANGE)
            self.assertEqual(again["no_change"], ["K2"])
            # REDO_ROUND_RESTORE: the redone image is rejected again, then accepted as it is -> round 1 stays in force
            index = json.loads(q1.read_text(encoding="utf-8"))
            index["results"][0]["asset_sha256"] = "cc"
            q1.write_text(json.dumps(index), encoding="utf-8")
            np_.s5_keyframe_redo_revisions(ctx, q1)
            saved = json.loads((pre / "keyframe_redo_revisions.json").read_text(encoding="utf-8"))["shots"]["S01"]
            self.assertEqual((saved["round"], saved["made_with"]["round"]), (2, 1))
            index["results"][0]["status"] = "PASS"
            q1.write_text(json.dumps(index), encoding="utf-8")
            np_.s5_keyframe_redo_revisions(ctx, q1)
            saved = json.loads((pre / "keyframe_redo_revisions.json").read_text(encoding="utf-8"))["shots"]["S01"]
            self.assertEqual((saved["round"], saved["image_sha256"]), (1, "aa"))


class S3Test(unittest.TestCase):
    def test_rejected_card_gets_a_revised_prompt_policy_and_parked_plates(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            prompts = tmp / "pre" / "prompts"
            prompts.mkdir(parents=True)
            card = prompts / "E05-CHAR-HOUYE.txt"
            card.write_text(CARD, encoding="utf-8")
            plan = tmp / "plan.json"
            plan.write_text(json.dumps({"new_asset_groups": [{"id": "CHAR-HOUYE", "prompt_file": str(card)}]}),
                            encoding="utf-8")
            plates = tmp / "plates"
            plates.mkdir()
            (plates / "E05_CHAR-HOUYE_tsk_abcdefgh123.png").write_bytes(b"p")
            review = tmp / "review_submitted.json"
            review.write_text(json.dumps({"items": [ITEM]}), encoding="utf-8")
            ctx = SimpleNamespace(p=SimpleNamespace(prompt_dir=prompts, identity_plan=plan, identity=tmp,
                                                    identity_harvest_dir=plates),
                                  episode="E05", say=lambda *_a: None)
            with mock.patch.object(np_, "latest_submitted_review", return_value=(review, {"items": [ITEM]})), \
                    mock.patch.object(np_, "_identity_order_texts", return_value=[]):
                out = np_.s3_identity_redo_revisions(ctx, {})
                self.assertEqual(out["rows"], {"CHAR-HOUYE": rev.CHANGED})
                redo = rev.identity_redo_for(prompts, "CHAR-HOUYE")
                self.assertEqual((redo["round"], redo["suffix"], redo["dual_reference"]), (1, "__REDO_R1", True))
                self.assertFalse(any(plates.glob("*.png")))                 # the old face cannot come back
                record = json.loads((tmp / "E05_IDENTITY_REDO_PROMPTS.json").read_text(encoding="utf-8"))
                self.assertEqual(record["rows"]["CHAR-HOUYE"][0]["status"], rev.CHANGED)
                # the same review again: already revised, nothing happens
                self.assertEqual(np_.s3_identity_redo_revisions(ctx, {})["rows"], {})
            # an accepted subject (order names it) is never touched; unreadable orders: nothing touched
            with mock.patch.object(np_, "latest_submitted_review", return_value=(tmp / "r2.json", {"items": [ITEM]})), \
                    mock.patch.object(np_, "sha256_file", return_value="NEW"), \
                    mock.patch.object(np_, "_identity_order_texts", return_value=['{"DETECTORS": ["CHAR-HOUYE"]}']):
                self.assertEqual(np_.s3_identity_redo_revisions(ctx, {})["rows"], {})
            with mock.patch.object(np_, "latest_submitted_review", return_value=(tmp / "r2.json", {"items": [ITEM]})), \
                    mock.patch.object(np_, "_identity_order_texts", return_value=None):
                self.assertEqual(np_.s3_identity_redo_revisions(ctx, {})["skipped"], "LINE_OWNER_ORDERS_UNREADABLE")

    def test_bootstrap_derives_the_redo_prompt(self):
        import bootstrap_identity_cards as boot
        with tempfile.TemporaryDirectory() as d:
            prompts = Path(d) / "prompts"
            prompts.mkdir(parents=True)
            (prompts / "E05-CHAR-A.txt").write_text("【人物身份基准卡】甲\n构图：单人\n皮肤完美无瑕。\n", encoding="utf-8")
            subjects = [{"subject_id": "CHAR-A", "kind": "CHARACTER", "canonical_name": "甲",
                         "card_deliverables": ["FULL_BODY_STANDING"]}]
            kwargs = dict(episode="E05", prompt_dir=prompts, gate_report_path=Path(d) / "g.json",
                          authorization_ref="test", plates_dir=Path(d) / "plates", generation_contract={},
                          render_style="live_action")
            with mock.patch.object(boot, "apply_culture_lock"):
                before, _, _ = boot.build_plan(subjects, {}, **kwargs)
                rev.identity_policy_path(prompts).write_text(json.dumps({"subjects": {"CHAR-A": {
                    "status": rev.CHANGED, "round": 1, "suffix": "__REDO_R1",
                    "corrections": [{"finding": "plate_is_photographic_not_illustrated",
                                     "sentence": "上一版：蜡质皮肤。本版必须：真实照片质感。"}]}}}), encoding="utf-8")
                after, _, _ = boot.build_plan(subjects, {}, **kwargs)
            row0, row1 = before["new_asset_groups"][0], after["new_asset_groups"][0]
            self.assertNotEqual(row0["prompt_sha256"], row1["prompt_sha256"])
            self.assertTrue(row1["prompt_file"].endswith("E05-CHAR-A__REDO_R1.txt"), row1["prompt_file"])
            text = Path(row1["prompt_file"]).read_text(encoding="utf-8")
            self.assertIn(rev.HEAD_ZH, text)
            self.assertIn("蜡质皮肤", text)
            self.assertNotIn("完美无瑕", text)


if __name__ == "__main__":
    unittest.main()
