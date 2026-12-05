#!/usr/bin/env python3
"""Release hold for burned text, owner decision 2026-11-30 (0899 焚骨宴 E20 held RELEASE_HELD:BURN_UNRESOLVED).

A) H3 burned a correct, verbatim contiguous PART of the unit's own line (>= 4 CJK chars / >= 2 English words, after
   T->S, punctuation / case folding and English contraction expansion) next to our full subtitle (E20 VU-014:
   「佛珠还在我手里」 above 「佛珠还在我手里，谁也拿不走。」): not a hold, our full cue KEPT, recorded as an accepted
   cosmetic defect (ACCEPT_PARTIAL).  The exact whole line keeps today's ACCEPT_CORRECT (our duplicate dropped).
B) Writing on a PROP (E20 VU-024: garbled characters on the household-register book the heroine holds): not burned
   text for the hold, decided from the detection hits (not screen-aligned + declared text prop / vertical) and the
   reviewers' class (``text_class`` PROP_TEXT, or their words); a caption-band hit or a line match still holds, and
   unsure stays burned.

Offline: the E20 evidence is the device's own review / contract / timeline (fixtures/burn_policy_e20); no OCR, no
provider, no credits.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
TOOLS = REPO / "lines" / "nalu" / "runtime" / "tools"
for _p in (TOOLS, REPO / "tools", REPO):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import build_burnin_subtitles as bbs  # noqa: E402
import final_fix_round as ffr  # noqa: E402
import gemini_review_passes as grp  # noqa: E402
import nalu_pipeline as P  # noqa: E402
import subtitle_text_match as stm  # noqa: E402

E20 = json.loads((Path(__file__).resolve().parent / "fixtures" / "burn_policy_e20" / "E20_evidence.json")
                 .read_text(encoding="utf-8"))
LINE14 = "佛珠还在我手里，谁也拿不走。"
LINE24 = "钱在你手边，人情也到此为止。"
U14, U24 = "E20-VU-014", "E20-VU-024"
LINES = {U14: [LINE14], U24: [LINE24]}


def frame(t, text, *, score=0.97, h=54.0, yc=0.74, w=720, H=1280):
    if text is None:
        return {"t": t, "w": w, "h": H, "boxes": []}
    y0 = yc * H - h / 2
    return {"t": t, "w": w, "h": H, "boxes": [{"text": text, "score": score,
                                               "box": [160, round(y0, 1), 560, round(y0 + h, 1)]}]}


def burned(text, start=1.0, end=3.5, fps=12.0):
    n = int(round(end * fps)) + 6
    return [frame(i / fps, text if start <= i / fps <= end else None) for i in range(n)]


def checks(*ids):
    rows = [dict(r) for r in E20["suspect_checks"]]
    return [r for r in rows if not ids or r["id"] in ids]


def e20_record():
    """The held E20 final-fix record's burn rows (second review: G12 at VU-014 persists, VU-024 burn of the redo)."""
    g12 = E20["findings"][0]
    first = {"source": "GEMINI_CONFIRMED", "item": "QA-BURNED-TEXT", "kind": "BURNED_TEXT", "unit_id": U14,
             "window": [g12["start"], g12["end"]], "text": f"{g12['description']} | {g12['evidence']}"}
    book = {"source": "QA_CHECKLIST_REVIEWER", "item": "QA-BURNED-TEXT", "kind": "BURNED_TEXT", "unit_id": U24,
            "window": [81.5, 83.0], "text": "VU-024 画面中有乱码字"}
    return {"findings": [first, book], "second_review": {"findings": [first, book]},
            "unresolved": [{"kind": "BURNED_TEXT", "unit_id": U14, "window": first["window"], "state": "PERSISTS"},
                           {"kind": "BURNED_TEXT", "unit_id": U24, "window": book["window"], "state": "NEW"}]}


BOOK_HITS = [  # whole-frame reads of the vertical columns on the book cover (small glyphs, off the centre line)
    {"t": 1.0, "text": "林县除粮", "score": 0.52, "pass": "WHOLE_FRAME", "kind": "GARBLED", "vertical": True,
     "glyph_px_at_720": 18.0, "y_centre": 0.62, "x_centre": 0.78},
    {"t": 2.25, "text": "张务人免会", "score": 0.47, "pass": "WHOLE_FRAME", "kind": "LOW_SCORE", "vertical": True,
     "glyph_px_at_720": 17.0, "y_centre": 0.63, "x_centre": 0.79}]


class PartialMatchTest(unittest.TestCase):
    def test_zh_partial_traditional_punctuation(self):
        hit = stm.partial_line_piece("佛珠还在我手里", [LINE14])
        self.assertEqual((hit["piece"], hit["whole"], hit["chars"]), ("佛珠还在我手里", False, 7))
        self.assertIsNotNone(stm.partial_line_piece("佛珠還在我手裡", [LINE14]))          # T -> S
        self.assertIsNotNone(stm.partial_line_piece("谁也拿不走。", [LINE14]))             # a later part
        self.assertTrue(stm.partial_line_piece("佛珠还在我手里，谁也拿不走", [LINE14])["whole"])
        self.assertIsNone(stm.partial_line_piece("佛珠还", [LINE14]))                     # < 4 characters
        self.assertIsNone(stm.partial_line_piece("佛珠还在我手理", [LINE14]))              # a wrong character
        self.assertIsNone(stm.partial_line_piece("珠还我手里", [LINE14]))                  # not contiguous
        self.assertIsNone(stm.partial_line_piece("佛珠还在我手里啊", [LINE14]))            # an extra character

    def test_en_words_contractions_case(self):
        line = "I won't let you take it, Chen."
        self.assertEqual(stm.partial_line_piece("WILL NOT LET", [line])["words"], 3)
        self.assertIsNotNone(stm.partial_line_piece("let you", [line]))
        self.assertIsNotNone(stm.partial_line_piece("letyoutake", [line]))                # OCR without spaces
        self.assertIsNotNone(stm.partial_line_piece("I will not", ["I won’t go"]))         # curly apostrophe
        self.assertIsNone(stm.partial_line_piece("take", [line]))                         # one word
        self.assertIsNone(stm.partial_line_piece("let yuo", [line]))
        self.assertIsNone(stm.partial_line_piece("ll no", [line]))                        # word fragments

    def test_upgrade_stored_row(self):
        row = {"unit_id": U14, "line": LINE14, "verdict": "REJECT_WRONG", "segments": ["佛珠还在我手里"],
               "reasons": ["TEXT_MISMATCH read='佛珠还在我手里' expected='佛珠还在我手里谁也拿不走'"]}
        self.assertEqual(stm.upgrade_partial_row(row, [LINE14]), stm.ACCEPT_PARTIAL)
        self.assertEqual(stm.upgrade_partial_row({**row, "segments": ["佛珠还在我手里", "乱码字"]}, [LINE14]),
                         "REJECT_WRONG")
        self.assertEqual(stm.upgrade_partial_row({**row, "segments": []}, [LINE14]), "REJECT_WRONG")
        self.assertEqual(stm.upgrade_partial_row({**row, "verdict": "ACCEPT_CORRECT"}, [LINE14]), "ACCEPT_CORRECT")


class StrictCheckTest(unittest.TestCase):
    def test_partial_burn_is_accept_partial_and_keeps_our_cue(self):
        out = stm.strict_burned_line_check(burned("佛珠还在我手里"), LINE14, "zh", spoken_window=(0.8, 3.8))
        self.assertEqual((out["verdict"], out["strict_verdict"]), (stm.ACCEPT_PARTIAL, stm.REJECT_WRONG))
        self.assertEqual(out["partial_of"][0]["piece"], "佛珠还在我手里")
        exact = stm.strict_burned_line_check(burned(LINE14), LINE14, "zh", spoken_window=(0.8, 3.8))
        self.assertEqual(exact["verdict"], stm.ACCEPT_CORRECT)                  # whole line: unchanged
        wrong = stm.strict_burned_line_check(burned("佛珠还在我手理"), LINE14, "zh", spoken_window=(0.8, 3.8))
        self.assertEqual(wrong["verdict"], stm.REJECT_WRONG)
        garbled = stm.strict_burned_line_check(burned("佛姒还在我手"), LINE14, "zh", spoken_window=(0.8, 3.8))
        self.assertEqual(garbled["verdict"], stm.REJECT_WRONG)
        shaky = burned("佛珠还在我手里")
        for f in shaky[14:40:2]:  # every other frame of the burn reads garbage: not a verbatim part, still held
            f["boxes"][0]["text"] = "佛珠还姒我手"
        self.assertNotEqual(stm.strict_burned_line_check(shaky, LINE14, "zh", spoken_window=(0.8, 3.8))["verdict"],
                            stm.ACCEPT_PARTIAL)

    def test_burnin_drops_the_cue_on_partial(self):
        events = [{"text": LINE14}]
        report = [{"unit_id": U14, "shot_id": "E20-S03-01", "text": LINE14, "line_text": LINE14,
                   "source_start": 0.8, "source_end": 3.8, "start": 46.6, "end": 49.4}]
        ocr = {U14: {"frames": burned("佛珠还在我手里"), "sample_fps": 12.0, "source": "S7_REOCR", "model": "zh"}}
        keep_e, keep_r, gone, rows = bbs.suppress_already_burned(events, report, ocr, "zh")
        # owner 2026-12-02 (0899 E23): a correct partial burn of the line drops our cue too (was: kept)
        self.assertEqual((len(keep_e), [g["reason"] for g in gone]), (0, [bbs.LINE_CAPTIONS_OFF]))
        # owner 2026-12-05: every cue of a burned unit is off (``suppressed``), the verdict says why
        self.assertEqual((rows[0]["verdict"], rows[0]["suppressed"]), (stm.ACCEPT_PARTIAL, True))
        self.assertEqual(rows[0]["partial_of"][0]["piece"], "佛珠还在我手里")
        ocr[U14]["frames"] = burned(LINE14)
        keep_e, _r, gone, rows = bbs.suppress_already_burned(events, report, ocr, "zh")
        self.assertEqual((keep_e, rows[0]["verdict"]), ([], stm.ACCEPT_CORRECT))   # exact line: ours dropped


class ReleaseHoldTest(unittest.TestCase):
    def test_e20_before(self):
        """The old inputs (no rule A / B evidence) still hold -- the regression the owner decided away."""
        obj = ffr.objective_defects(e20_record(), suspect_checks=checks(), burn_verdicts={U14: ["REJECT_WRONG"]})
        self.assertEqual(obj["blocking_classes"], ["BURN_UNRESOLVED"])

    def test_e20_case_a_band_verdict(self):
        obj = ffr.objective_defects(e20_record(), suspect_checks=checks("S25", "S30"),
                                    burn_verdicts={U14: [stm.ACCEPT_PARTIAL]}, segments=E20["segments"],
                                    unit_lines=LINES)
        burns = {b.get("unit_id"): b for b in obj["unresolved_burns"]}
        self.assertEqual((burns[U14]["blocking"], burns[U14]["accepted"]), (False, "ACCEPT_PARTIAL"))
        self.assertTrue(burns[U24]["blocking"])                                  # B not evidenced here: held
        self.assertIn(U14, [a["unit_id"] for a in obj["accepted_cosmetic"]])

    def test_e20_case_a_from_the_stacked_band_suspect_alone(self):
        """No strict verdict (older engine): S25 -- two stacked rows in our band, the burned one a part of the line
        and the other our full line -- accepts the unit; S30 (the same text, read 'in the picture') follows it."""
        record = e20_record()
        record["unresolved"] = record["unresolved"][:1]
        obj = ffr.objective_defects(record, suspect_checks=checks("S25", "S30"), segments=E20["segments"],
                                    unit_lines=LINES)
        self.assertEqual(obj["blocking_classes"], [])
        alone = ffr.objective_defects({}, suspect_checks=checks("S25", "S30"), segments=E20["segments"],
                                      unit_lines=LINES)
        self.assertEqual([b["accepted"] for b in alone["unresolved_burns"]], ["ACCEPT_PARTIAL"])  # S30 = S25's run
        self.assertEqual(alone["blocking_classes"], [])
        follows = ffr.objective_defects({}, suspect_checks=checks("S30"), segments=E20["segments"], unit_lines=LINES,
                                        burn_verdicts={U14: [stm.ACCEPT_PARTIAL]})
        self.assertEqual([b["accepted"] for b in follows["unresolved_burns"]], ["ACCEPT_PARTIAL"])
        # without the band row, text elsewhere in the picture that is a verbatim part of the line: held before;
        # accepted since owner 2026-12-02 (0899 E23: correct burned subtitles, per unit, wherever they sit)
        mid = ffr.objective_defects({}, suspect_checks=checks("S30"), segments=E20["segments"], unit_lines=LINES)
        self.assertEqual(mid["blocking_classes"], [])
        garbled = [dict(r, suspect={**r["suspect"], "text": "佛珠还在我手理"}) for r in checks("S30")]
        held = ffr.objective_defects({}, suspect_checks=garbled, segments=E20["segments"], unit_lines=LINES)
        self.assertEqual(held["blocking_classes"], ["BURN_UNRESOLVED"])

    def test_e20_case_b_prop_by_reviewer_and_by_geometry(self):
        record = e20_record()
        record["unresolved"] = record["unresolved"][1:]
        # the second review dismissed S31 / S32 as writing on the prop book (「这是道具书上的字」)
        obj = ffr.objective_defects(record, suspect_checks=checks(), segments=E20["segments"], unit_lines=LINES,
                                    burn_verdicts={U14: [stm.ACCEPT_PARTIAL]})
        burns = {b.get("unit_id"): b for b in obj["unresolved_burns"] if b["source"] == "FINAL_FIX_UNRESOLVED"}
        self.assertEqual((burns[U24]["blocking"], burns[U24]["accepted"]), (False, "PROP_TEXT"))
        # geometry alone: vertical, small, off-centre reads + the unit's plan declares the register book
        geo = ffr.objective_defects(record, segments=E20["segments"],
                                    burn_evidence={U24: {"hits": BOOK_HITS, "declared_prop": True}})
        self.assertEqual(geo["unresolved_burns"][0]["accepted"], "PROP_TEXT")
        # unsure (no geometry, no reviewer class): stays burned
        self.assertEqual(ffr.objective_defects(record)["blocking_classes"], ["BURN_UNRESOLVED"])

    def test_caption_evidence_overrides_prop(self):
        record = e20_record()
        record["unresolved"] = record["unresolved"][1:]
        band = [{"t": 1.0, "text": "钱在你手边", "score": 0.95, "glyph_px_at_720": 52, "y_centre": 0.75}]
        for hits in (band, [{**BOOK_HITS[0], "kind": "LINE_MATCH"}]):
            obj = ffr.objective_defects(record, suspect_checks=checks(), segments=E20["segments"],
                                        burn_evidence={U24: {"hits": hits, "declared_prop": True}})
            self.assertEqual(obj["blocking_classes"], ["BURN_UNRESOLVED"])
        # a reviewer who calls it a caption wins over a prop-looking geometry
        said = [{**c, "text_class": "CAPTION"} if c["id"] == "S31" else c for c in checks()]
        obj = ffr.objective_defects(record, suspect_checks=said, segments=E20["segments"],
                                    burn_evidence={U24: {"hits": BOOK_HITS, "declared_prop": True}})
        self.assertEqual(obj["blocking_classes"], ["BURN_UNRESOLVED"])
        # a confirmed, unclassified burn in the unit with unknown geometry: held
        conf = [{**c, "decision": "CONFIRMED", "reason": "画面里有乱码字"} if c["id"] == "S31" else c
                for c in checks()]
        self.assertEqual(ffr.objective_defects(record, suspect_checks=conf, segments=E20["segments"])
                         ["blocking_classes"], ["BURN_UNRESOLVED"])
        # horizontal, centred, caption-sized whole-frame garble mid-frame: no deterministic prop
        mid = [{**BOOK_HITS[0], "vertical": False, "glyph_px_at_720": 60.0, "x_centre": 0.5}]
        self.assertEqual(ffr.hits_text_class(mid, declared_prop=True), "")

    def test_e20_whole_episode_releases(self):
        obj = ffr.objective_defects(e20_record(), runtime_s=E20["content_runtime_seconds"], target_s=110.0,
                                    suspect_checks=checks(), burn_verdicts={U14: [stm.ACCEPT_PARTIAL]},
                                    segments=E20["segments"], unit_lines=LINES)
        policy = ffr.release_policy(obj, env={})
        self.assertEqual((policy["blocks"], policy["action"]), (False, "RELEASE"))
        self.assertEqual(sorted(a["accepted"] for a in obj["accepted_cosmetic"]),
                         ["ACCEPT_PARTIAL", "PROP_TEXT"])
        self.assertTrue(all(not b["blocking"] for b in obj["unresolved_burns"]))

    def test_burn_acceptance(self):
        self.assertEqual(ffr.burn_acceptance({"strict_burn_verdicts": ["ACCEPT_PARTIAL", "NO_BURN"]}),
                         "ACCEPT_PARTIAL")
        self.assertEqual(ffr.burn_acceptance({"strict_burn_verdicts": ["ACCEPT_CORRECT"]}), "ACCEPT_CORRECT")
        self.assertEqual(ffr.burn_acceptance({"strict_burn_verdicts": ["ACCEPT_PARTIAL", "REJECT_WRONG"]}), "")
        self.assertEqual(ffr.burn_acceptance({"strict_burn_verdicts": ["NO_BURN"]}), "")
        self.assertEqual(ffr.reviewer_text_class({"reason": "这是道具书上的字，不是烧进去的字幕"}), "PROP_TEXT")
        self.assertEqual(ffr.reviewer_text_class({"reason": "画面底部确实有烧进去的台词，压在我方字幕下面"}), "")
        self.assertEqual(ffr.reviewer_text_class({"text_class": "caption", "reason": "书上"}), "CAPTION")


class ReviewPromptTest(unittest.TestCase):
    def test_text_class_is_asked_and_parsed(self):
        self.assertIn("道具表面上的字", grp.CLASS_TEXT["QA-BURNED-TEXT"][1])
        self.assertEqual(grp.TEXT_CLASSES, ffr.TEXT_CLASSES)


class PipelineEvidenceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.p = SimpleNamespace(video_media=root / "video", preprod_reports=root / "reports", assembly=root / "asm",
                                 grouping_plan=root / "g.json", contract=root / "c.json",
                                 final_mp4=root / "deliver" / "E20_final_9x16.mp4")
        for d in (self.p.video_media, self.p.preprod_reports, self.p.assembly / "final_qa"):
            d.mkdir(parents=True, exist_ok=True)
        P.write_json(self.p.grouping_plan, {"units": [{"unit_id": U14, "editorial_shot_ids": ["E20-S03-01"]},
                                                      {"unit_id": U24, "editorial_shot_ids": ["E20-S04-08"]}]})
        P.write_json(self.p.contract, {"shots": E20["shots"], "props": {"reference_cards": E20["props"]},
                                       "audio_contract": {"dialogue_units": E20["dialogue_units"]}})
        for uid in (U14, U24):
            (self.p.video_media / f"{uid}.mp4").write_text(f"kept-{uid}")
        sha = {uid: P.sha256_file(self.p.video_media / f"{uid}.mp4") for uid in (U14, U24)}
        P.write_json(self.p.preprod_reports / "E20_FINAL_FIX_REDO.json", {"units": {
            U14: {"kinds": ["BURNED_TEXT"], "burn_status": "UNRESOLVED", "kept_take_sha256": sha[U14],
                  "residual_text_band": {"y0": 0.7, "y1": 0.78},
                  "burn_checks": {sha[U14]: {"hits": [{"t": 1.0, "text": "佛珠还在我手里", "y_centre": 0.74,
                                                       "glyph_px_at_720": 54}]}}},
            U24: {"kinds": ["BURNED_TEXT"], "burn_status": "UNRESOLVED", "kept_take_sha256": sha[U24],
                  "burn_checks": {sha[U24]: {"hits": BOOK_HITS}}}}})
        P.write_json(self.p.assembly / "E20_BURNIN_SUBTITLES.json", {"burned_line_checks": [
            {"unit_id": U14, "line": LINE14, "verdict": "REJECT_WRONG", "segments": ["佛珠还在我手里"]}]})
        P.write_json(self.p.assembly / "E20_release_timeline.json",
                     {"segments": E20["segments"], "content_runtime_seconds": E20["content_runtime_seconds"]})
        self.said: list[str] = []
        self.ctx = SimpleNamespace(episode="E20", p=self.p, say=self.said.append)
        self.runtime = root / "runtime"
        (self.runtime / "series").mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_evidence_helpers(self):
        self.assertEqual(P.final_fix_band_verdicts(self.ctx), {U14: ["ACCEPT_PARTIAL"]})   # stored row upgraded
        self.assertTrue(P.unit_declares_text_prop(self.ctx, U24))   # 「户籍卷册」 in the plan + the register card
        self.assertFalse(P.unit_declares_text_prop(self.ctx, U14))
        ev = P.final_fix_burn_evidence(self.ctx, [U24])
        self.assertEqual((ev[U24]["source"], len(ev[U24]["hits"]), ev[U24]["declared_prop"]),
                         ("FINAL_FIX_REDO", 2, True))
        inputs = P.release_objective_inputs(self.ctx, e20_record(), checks(), E20["segments"])
        self.assertEqual(inputs["unit_lines"][U14], [LINE14])
        self.assertTrue({U14, U24} <= set(inputs["burn_evidence"]))

    def test_release_reevaluate_lifts_the_e20_hold(self):
        record = {**e20_record(), "status": "DONE",
                  "second_review": {**e20_record()["second_review"], "report": str(self.p.assembly / "r.json")},
                  "objective_defects": {"blocking_classes": ["BURN_UNRESOLVED"]},
                  "release_hold": {"status": "RELEASE_HELD", "hold": "RELEASE_HELD:BURN_UNRESOLVED",
                                   "final_video_sha256": E20["final_video_sha256"]}}
        path = self.p.assembly / "final_qa" / ffr.RECORD_NAME
        ffr.write_record(path, record)
        review = self.p.assembly / "gemini_review.json"
        P.write_json(review, {"final_video_sha256": E20["final_video_sha256"], "suspect_checks": checks()})
        P.write_json(self.runtime / "series" / P.REDO_BACKLOG_NAME,
                     {"episodes": {"E20": {"status": "REDO_CANDIDATE"}, "E17": {"status": "REDO_CANDIDATE"}}})
        import final_audience_review as far
        with mock.patch.object(P, "RUNTIME", self.runtime), \
                mock.patch.object(P, "s7_text_removed_in_cut", lambda _c: []), \
                mock.patch.object(far, "gemini_review_path", lambda _e: review):
            dry = P.release_reevaluate(self.ctx)
            self.assertEqual((dry["status"], dry["decision"]), ("WOULD_RELEASE", "RELEASE"))
            self.assertEqual(json.loads(path.read_text())["release_hold"]["status"], "RELEASE_HELD")   # unchanged
            out = P.release_reevaluate(self.ctx, apply=True)
            self.assertEqual(out["status"], "RELEASED")
            again = P.release_reevaluate(self.ctx, apply=True)
        self.assertEqual(again["status"], "NOT_HELD")
        rec = json.loads(path.read_text())
        self.assertNotIn("release_hold", rec)
        self.assertEqual(ffr.release_hold(rec), "")
        self.assertEqual(sorted(a["accepted"] for a in rec["accepted_cosmetic_defects"]),
                         ["ACCEPT_PARTIAL", "PROP_TEXT"])
        self.assertEqual(rec["release_reevaluation"]["previous_hold"]["hold"], "RELEASE_HELD:BURN_UNRESOLVED")
        backlog = json.loads((self.runtime / "series" / P.REDO_BACKLOG_NAME).read_text())
        self.assertEqual(sorted(backlog["episodes"]), ["E17"])                # other held episodes untouched
        self.assertEqual(backlog["released"]["E20"]["status"], "RELEASED_ON_REEVALUATION")
        self.assertIn("RELEASE_REEVALUATED E20", (self.runtime / "series" / "STATUS.md").read_text())

    def test_release_reevaluate_keeps_a_real_hold(self):
        record = {**e20_record(), "release_hold": {"status": "RELEASE_HELD", "hold": "RELEASE_HELD:BURN_UNRESOLVED",
                                                   "final_video_sha256": "other"}}
        path = self.p.assembly / "final_qa" / ffr.RECORD_NAME
        ffr.write_record(path, record)
        (self.p.assembly / "E20_BURNIN_SUBTITLES.json").write_text(json.dumps({"burned_line_checks": [
            {"unit_id": U14, "line": LINE14, "verdict": "REJECT_WRONG", "segments": ["佛珠还在我手理"]}]}))
        P.write_json(self.p.preprod_reports / "E20_FINAL_FIX_REDO.json", {"units": {}})
        import final_audience_review as far
        with mock.patch.object(P, "RUNTIME", self.runtime), \
                mock.patch.object(P, "s7_text_removed_in_cut", lambda _c: []), \
                mock.patch.object(far, "gemini_review_path", lambda _e: self.p.assembly / "missing.json"):
            out = P.release_reevaluate(self.ctx, apply=True)
        self.assertEqual(out["status"], "STILL_HELD")
        self.assertEqual(json.loads(path.read_text())["release_hold"]["status"], "RELEASE_HELD")


if __name__ == "__main__":
    unittest.main()
