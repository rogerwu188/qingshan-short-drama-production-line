"""Rule F (owner 2026-12-03, 0899 E24 SCENE_CHUNK): H3 burned lines progressively, phrase by phrase in sync with the
speech (「写」「写」「将来出了事」「别说我知情」 for 「写，写。将来出了事，别说我知情。」).  Every piece was verbatim, but the
unit-wide partition failed on the 1-character piece / a garbled line elsewhere in the chunk, so S7 drew our subtitle
under the correct burned line (two subtitles on screen).  The line's own fragments inside its spoken window now
count together; a wrong / garbled piece during the line still rejects it."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import build_burnin_subtitles as bbs  # noqa: E402
import subtitle_text_match as stm  # noqa: E402
from tools.tests.test_strict_burned_line_check import frame  # noqa: E402

FPS = 12.0
L1 = "衙门里的事，我可不掺和。"
L2 = "我这一行，从不问来路，也不留话柄。"
L3 = "写，写。将来出了事，别说我知情。"
LINES = [L1, L2, L3]
WINDOWS = {L1: (0.6, 3.2), L2: (3.5, 6.5), L3: (9.3, 13.8)}   # spoken windows in clip seconds (E24 VU-002)


def burn(plan):
    """[(start, end, text|None)] -> 12 fps engine-shaped OCR frames over 0..15 s."""
    out = []
    for i in range(int(15 * FPS)):
        t = round(i / FPS, 3)
        text = next((x for a, b, x in plan if a <= t < b), None)
        out.append(frame(t, text))
    return out


#: what the device's kept take of E24-VU-002 burned (offline OCR of the released cut, 2026-12-03)
VU002 = [(0.55, 1.8, "衙门里的事"), (2.2, 3.4, "我可不掺和"), (3.45, 4.45, "我这一行"), (4.55, 5.55, "从不问来路"),
         (5.65, 6.7, "也不留话柄"), (9.1, 9.8, "写"), (10.1, 10.6, "写"), (11.3, 12.5, "将来出了事"),
         (12.55, 13.7, "别说我知情")]


def check(frames, line, lines=LINES):
    return stm.strict_burned_line_check(frames, line, "zh", spoken_window=WINDOWS.get(line), unit_lines=lines,
                                        sample_fps=FPS)


class RuleFTest(unittest.TestCase):
    def test_e24_vu002_every_line_is_accepted_from_its_fragments(self):
        frames = burn(VU002)
        for line in LINES:
            v = check(frames, line)
            self.assertEqual(v["verdict"], stm.ACCEPT_PARTIAL, (line, v))
            self.assertEqual(v["strict_verdict"], stm.REJECT_WRONG)  # the unit-wide partition still fails
            self.assertTrue(all(p["line"] == line for p in v["partial_of"]))
        v3 = check(frames, L3)
        self.assertEqual(v3["fragments"], ["写", "将来出了事", "别说我知情"])
        self.assertEqual(v3["fragment_cover"], round(11 / 12, 3))  # one of the two 「写」 burned

    def test_one_character_piece_alone_is_not_enough(self):
        v = check(burn([(9.5, 10.5, "写")]), L3)
        self.assertNotIn(v["verdict"], stm.ACCEPT_VERDICTS, v)

    def test_wrong_character_during_the_line_still_rejects(self):
        # 「销」 for 「捎」 (owner: a wrong burn stays wrong), and a garbled glyph inside an otherwise right line
        line = "替我捎句话给他。"
        frames = burn([(1.0, 2.0, "替我销句话"), (2.2, 3.0, "给他")])
        v = stm.strict_burned_line_check(frames, line, "zh", spoken_window=(0.8, 3.2), unit_lines=[line],
                                         sample_fps=FPS)
        self.assertEqual(v["verdict"], stm.REJECT_WRONG, v)
        v = check(burn([(9.1, 9.8, "写"), (11.3, 12.5, "将来出了是"), (12.55, 13.7, "别说我知情")]), L3)
        self.assertEqual(v["verdict"], stm.REJECT_WRONG, v)

    def test_out_of_order_pieces_or_no_window_count_under_rule_p(self):
        # owner 2026-12-05 (焚骨宴 E03, rule P): every stable segment a verbatim piece of the unit's lines is a correct
        # burn, whatever the order and with no spoken window (S6 / final-fix takes have none)
        v = check(burn([(9.4, 10.6, "别说我知情"), (11.0, 11.8, "写")]), L3)
        self.assertEqual(v["verdict"], stm.ACCEPT_PARTIAL, v)
        self.assertTrue(any(r.startswith("PHRASES_OF_LINES") for r in v["reasons"]), v)
        frames = burn(VU002)
        v = stm.strict_burned_line_check(frames, L3, "zh", spoken_window=None, unit_lines=LINES, sample_fps=FPS)
        self.assertEqual(v["verdict"], stm.ACCEPT_PARTIAL, v)
        # one piece of no line keeps it wrong
        v = stm.strict_burned_line_check(burn([*VU002[:-1], (12.55, 13.7, "别说他知情")]), L3, "zh",
                                         spoken_window=None, unit_lines=LINES, sample_fps=FPS)
        self.assertNotIn(v["verdict"], stm.ACCEPT_VERDICTS, v)

    def test_traditional_glyphs_fold(self):
        v = check(burn([(0.55, 1.8, "衙門裡的事"), (2.2, 3.4, "我可不摻和")]), L1)
        self.assertEqual(v["verdict"], stm.ACCEPT_PARTIAL, v)


class ChunkDecisionTest(unittest.TestCase):
    def _rows(self, lines, uid="E24-VU-005"):
        report = [{"unit_id": uid, "shot_id": f"S{i}", "text": t, "line_text": t, "start": 0.0, "end": 1.0,
                   "source_start": w[0], "source_end": w[1]} for i, (t, w) in enumerate(lines, 1)]
        return [dict(r) for r in report], report

    def test_e24_vu005_fragments_and_a_rare_lookalike_drop_the_chunk(self):
        lines = [("衙门的人，咱们接不接？", (0.6, 2.5)), ("别让他们等，缺几文也先拿走。", (3.4, 6.1)),
                 ("周小吏欠了三个月酒钱，咱们还让他赊？", (7.8, 11.0)), ("记着。别落纸。", (12.6, 14.9))]
        frames = burn([(0.45, 1.5, "衙门的人"), (1.7, 2.6, "咱们接不接"), (3.45, 4.45, "别让他们等"),
                       (4.7, 6.1, "缺几文也先拿走"), (7.9, 9.8, "周小吏欠了三个月酒钱"),
                       (10.1, 11.0, "咱们还让他险"), (12.6, 13.4, "记着"), (14.1, 14.9, "别落纸")])
        events, report = self._rows(lines)
        ocr = {"E24-VU-005": {"source": "S7_REOCR", "sample_fps": FPS, "frames": frames}}
        _e, kept, gone, checks = bbs.suppress_already_burned(events, report, ocr, "zh", chunk_units={"E24-VU-005"})
        verdicts = {c["shot_id"]: c["verdict"] for c in checks}
        # the look-alike is read as its line, so the unit's segments now spell its lines: exact lines are CORRECT,
        # the look-alike line is accepted as a cosmetic defect
        self.assertEqual(verdicts, {"S1": stm.ACCEPT_CORRECT, "S2": stm.ACCEPT_CORRECT, "S3": stm.ACCEPT_PARTIAL,
                                    "S4": stm.ACCEPT_CORRECT})
        # owner 2026-12-05 (焚骨宴 E03, overrides #446's RARE_CHAR_MISBURN keep-ours rule): 「险」 for the flagged rare
        # 「赊」 is a one-character look-alike within tolerance -- an accepted burn; the chunk's captions are H3's, none
        # of ours is drawn; the swap stays annotated
        self.assertEqual(kept, [])
        s3 = next(c for c in checks if c["shot_id"] == "S3")
        self.assertEqual(s3["rare_char_misburn"]["swaps"], [["赊", "险"]])
        self.assertEqual([(t["piece"], t["evidence"]) for t in s3["tolerated"]], [("咱们还让他赊", "RARE_CHARACTER")])
        self.assertTrue(all(g["reason"] == bbs.CHUNK_CAPTIONS_OFF for g in gone))

    def test_line_unit_drops_the_fragmented_line(self):
        events, report = self._rows([(L3, WINDOWS[L3])], uid="U9")
        ocr = {"U9": {"sample_fps": FPS, "frames": burn([(9.1, 9.8, "写"), (11.3, 12.5, "将来出了事"),
                                                         (12.55, 13.7, "别说我知情")])}}
        _e, kept, gone, _c = bbs.suppress_already_burned(events, report, ocr, "zh")
        self.assertEqual((kept, [g["reason"] for g in gone]), ([], [bbs.LINE_CAPTIONS_OFF]))


if __name__ == "__main__":
    unittest.main()
