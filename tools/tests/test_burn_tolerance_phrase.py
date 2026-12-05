"""Owner 2026-12-05 (焚骨宴 E03 14-25 s on device ...0301): H3 burns its captions phrase by phrase with brief
cross-fades; small look-alike glyph errors are tolerated; H3's caption and ours are never on screen together."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import build_burnin_subtitles as bbs  # noqa: E402
import final_fix_round as ffr  # noqa: E402
import subtitle_text_match as stm  # noqa: E402

FPS = 12.0
# E03 VU-003 (the PLAN_MISMATCH / SKIN_SHEEN redo take), its three lines and the phrases H3 burned (device OCR)
L1 = "药温而不烫。你端这么烫，是要伤公子？"
L2 = "奴婢知错。"
L3 = "按府规——记下。下回不必在这院里待了。"
LINES = [L1, L2, L3]
PHRASES = [(0.79, 1.75, "药温而不烫"), (2.87, 3.75, "你端这么烫"), (4.04, 5.1, "是要伤公子"), (6.04, 7.0, "奴婢知错"),
           (8.12, 9.0, "按府规"), (9.29, 9.85, "记下"), (10.45, 12.25, "下回不必在这院里待了")]
# the cross-fade frames between two phrases: both phrases' glyphs overlap for a frame or two
MORPHS = [(1.76, 1.92, "药温而不你端"), (9.0, 9.12, "按府规记下"), (9.86, 10.0, "记下回不必"),
          (10.3, 10.44, "下回按府规在这记下里待了")]


def frame(t, text, score=0.99, h=54.0, yc=0.71):
    if text is None:
        return {"t": t, "w": 768, "h": 1344, "boxes": []}
    y0 = yc * 1344 - h / 2
    return {"t": t, "w": 768, "h": 1344, "boxes": [{"text": text, "score": score,
                                                    "box": [160, round(y0, 1), 600, round(y0 + h, 1)]}]}


def burn(plan, seconds=13.0, score=None):
    out = []
    for i in range(int(seconds * FPS)):
        t = round(i / FPS, 3)
        hit = next(((x, sc) for a, b, x, *sc in plan if a <= t < b), None)
        text, sc = (hit[0], (hit[1][0] if hit[1] else 0.99)) if hit else (None, 0.99)
        out.append(frame(t, text, score if score is not None else sc))
    return out


class PhraseByPhraseTest(unittest.TestCase):
    def test_e03_vu003_phrases_with_crossfades_are_a_correct_burn(self):
        frames = burn([*MORPHS, *PHRASES])
        v = stm.unit_burn_verdict(frames, LINES, "zh", FPS)
        self.assertEqual(v["verdict"], stm.UNIT_BURN_OK, v)
        windows = {L1: (0.96, 4.84), L2: (5.76, 6.72), L3: (7.88, 12.08)}
        for line in LINES:
            r = stm.strict_burned_line_check(frames, line, "zh", spoken_window=windows[line], unit_lines=LINES,
                                             sample_fps=FPS)
            self.assertIn(r["verdict"], stm.ACCEPT_VERDICTS, (line, r))
            self.assertGreater(r.get("crossfade_frames", 0), 0)

    def test_a_steady_wrong_phrase_is_still_wrong(self):
        frames = burn([*MORPHS, *PHRASES[:-1], (10.45, 12.25, "下回不必在这屋里待了")])
        self.assertEqual(stm.unit_burn_verdict(frames, LINES, "zh", FPS)["verdict"], stm.UNIT_BURN_WRONG)

    def test_warping_glyphs_are_deformed_text(self):
        frames = burn(PHRASES)
        for k, f in enumerate(frames):  # 「下回不必在这院里待了」 grows and shrinks while shown
            if 10.45 <= f["t"] < 12.25 and f["boxes"]:
                h = 54.0 * (1.0 + 0.3 * (k % 4) / 3.0)
                y0 = 0.71 * 1344 - h / 2
                f["boxes"][0]["box"] = [160, round(y0, 1), 600, round(y0 + h, 1)]
        v = stm.unit_burn_verdict(frames, LINES, "zh", FPS)
        self.assertEqual(v["verdict"], stm.UNIT_BURN_WRONG)
        self.assertTrue(any("warped" in r for r in v["lines"]), v)


class ToleranceTest(unittest.TestCase):
    LINE = "公子，这是从阿拾褥子里搜出来的。"

    def test_e03_vu008_flickering_lookalike_is_within_tolerance(self):
        # device OCR of E03 VU-008: 褥 read as 补 / 礼 / 福 / nothing from frame to frame, conf 0.90 vs 0.99
        reads = ["这是从阿拾子里", "这是从阿拾补子里", "这是从阿拾福子里", "这是从阿拾补子里", "这是从阿拾礼子里"]
        plan = [(2.6, 3.3, "公子")]
        t = 3.6
        for k in range(12):
            r = reads[k % len(reads)]
            plan.append((t, t + 1 / FPS, r, 0.99 if len(r) == 7 else 0.90))
            t += 1 / FPS
        plan.append((t + 0.3, t + 1.2, "搜出来的"))
        r = stm.strict_burned_line_check(burn(plan), self.LINE, "zh", spoken_window=(2.5, 5.9),
                                         unit_lines=[self.LINE], sample_fps=FPS)
        self.assertEqual(r["verdict"], stm.ACCEPT_PARTIAL, r)
        self.assertEqual([t["piece"] for t in r["tolerated"]], ["这是从阿拾褥子里"])

    def test_error_budget_and_a_common_word_swap(self):
        self.assertEqual([stm.error_budget(n) for n in (3, 4, 8, 15, 16)], [0, 1, 1, 1, 2])
        line = "替我捎句话给他。"
        steady = burn([(1.0, 2.0, "替我销句话"), (2.2, 3.0, "给他")])
        self.assertEqual(stm.strict_burned_line_check(steady, line, "zh", spoken_window=(0.8, 3.2),
                                                      unit_lines=[line], sample_fps=FPS)["verdict"], stm.REJECT_WRONG)
        unsure = burn([(1.0, 2.0, "替我销句话", 0.91), (2.2, 3.0, "给他")])
        self.assertIn(stm.strict_burned_line_check(unsure, line, "zh", spoken_window=(0.8, 3.2), unit_lines=[line],
                                                   sample_fps=FPS)["verdict"], stm.ACCEPT_VERDICTS)

    def test_dash_read_as_yi_is_free(self):
        line = "笨手笨脚——公子偏留你。"
        frames = burn([(1.0, 3.0, "笨手笨脚一一公子偏留你")])
        r = stm.strict_burned_line_check(frames, line, "zh", spoken_window=(0.9, 3.1), unit_lines=[line],
                                         sample_fps=FPS)
        self.assertEqual(r["verdict"], stm.ACCEPT_CORRECT, r)


class NeverBothTest(unittest.TestCase):
    def test_s7_drops_every_cue_of_a_burned_unit_and_keeps_the_rest(self):
        report = [{"unit_id": "VU-003", "shot_id": f"S{i}", "text": t, "start": 13.0 + i, "end": 13.9 + i,
                   "source_start": w[0], "source_end": w[1]}
                  for i, (t, w) in enumerate(zip(LINES, [(0.96, 4.84), (5.76, 6.72), (7.88, 12.08)]))]
        report.append({"unit_id": "VU-006", "shot_id": "S9", "text": "都来看哪", "start": 45.0, "end": 46.0})
        events = [(r["start"], r["end"], {"text": r["text"]}) for r in report]
        ocr = {"VU-003": {"source": "S7_REOCR", "sample_fps": FPS, "frames": burn([*MORPHS, *PHRASES])}}
        _e, kept, gone, checks = bbs.suppress_already_burned(events, report, ocr, "zh", chunk_units={"VU-003"})
        self.assertEqual([r["unit_id"] for r in kept], ["VU-006"])
        self.assertEqual({(g["verdict"], g["reason"]) for g in gone},
                         {("SCENE_CHUNK_CAPTIONS_OFF", bbs.CHUNK_CAPTIONS_OFF)})
        self.assertTrue(all(c["suppressed"] for c in checks))


class FinalFixTest(unittest.TestCase):
    SEGMENTS = [{"unit_id": "E03-VU-003", "output_start": 12.9, "output_end": 25.0}]

    def test_reviewer_garble_on_an_accepted_unit_is_a_crossfade_record(self):
        mapped = ffr.dedupe(ffr.map_findings(ffr.collect_findings({"problems": []}, {
            "items": {}, "s6_burn_unresolved": [{"unit_id": "E03-VU-003", "retries": 0, "burned_text": True,
                                                 "residual_in_subtitle_band": True,
                                                 "strict_burn_verdicts": ["ACCEPT_PARTIAL", "ACCEPT_CORRECT"]}],
            "video_review": {"findings": [{"status": "CONFIRMED", "item": "QA-BURNED-TEXT", "start": 17.8,
                                           "end": 25.0, "severity": "P1", "note": "字幕发生形变并出现乱码"}]}}),
            self.SEGMENTS))
        out = ffr.mark_owner_redo(mapped)
        self.assertFalse([f for f in out if f.get("owner_redo")])
        self.assertFalse(ffr.plan_paid(out, budget=45, headroom=500, unit_cost=lambda _u: 10)["selected"])

    def test_beyond_tolerance_is_the_owner_burn_redo(self):
        mapped = ffr.dedupe(ffr.map_findings(ffr.collect_findings({"problems": []}, {
            "items": {}, "s6_burn_unresolved": [{"unit_id": "E03-VU-003", "retries": 1, "burned_text": True,
                                                 "residual_in_subtitle_band": True,
                                                 "strict_burn_verdicts": ["REJECT_WRONG", "ACCEPT_CORRECT"]}]}),
            self.SEGMENTS))
        out = ffr.mark_owner_redo(mapped)
        row = next(f for f in out if f.get("unit_id") == "E03-VU-003")
        self.assertEqual((row["owner_redo"], row["severity"], row["trigger"]), ("WRONG_BURN", "P1", True))
        plan = ffr.plan_paid(out, budget=0, headroom=500, unit_cost=lambda _u: 10, owner_budget=60)
        self.assertEqual([r["unit_id"] for r in plan["selected"]], ["E03-VU-003"])


if __name__ == "__main__":
    unittest.main()
