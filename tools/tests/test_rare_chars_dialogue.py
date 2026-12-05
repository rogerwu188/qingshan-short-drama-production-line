"""Rare characters in dialogue (owner review 2026-12-05, 焚骨宴 E03 「被褥里」 spoken as 「被入离」, burned as 「补子」 /
「礼子」): an advisory compile report + writer note (never a gate, never a round of its own, ROAN dialogue untouched),
and S7 keeps our subtitle when H3 burned a line differing only on its rare character -- also inside a SCENE_CHUNK."""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import build_burnin_subtitles as bbs  # noqa: E402
import ocr_lang_models as olm  # noqa: E402
import opus_screenplay_writer as osw  # noqa: E402
import rare_chars as rc  # noqa: E402
import screenplay_compile as spc  # noqa: E402
import subtitle_text_match as stm  # noqa: E402
from tools.tests.test_strict_burned_line_check import clip  # noqa: E402

FIXTURE = ROOT / "tools" / "tests" / "fixtures" / "screenplay_e25"
RARE_LINE = "可东西在她褥子里，总不能没个交代！"
OTHER_LINE = "柜子的钥匙在你手上。你先说清。"


class RankTest(unittest.TestCase):
    def test_bundled_list_and_tiers(self):
        self.assertEqual(len(rc.ranks()), 8000)
        self.assertEqual((len(rc.levels()), sum(v == 1 for v in rc.levels().values())), (6500, 3500))
        for ch in "被子铺盖偷柜":
            self.assertIsNone(rc.char_tier(ch), ch)
        self.assertEqual((rc.char_level("褥"), rc.char_tier("褥")), (1, rc.UNCOMMON))   # level 1, rank 4036
        for ch in "婢赊嬷衾":                                                         # level 2
            self.assertEqual((rc.char_level(ch), rc.char_tier(ch)), (2, rc.UNCOMMON), ch)
        self.assertEqual(rc.char_tier("𠀋"), rc.RARE)            # unlisted (extension B)
        self.assertIsNone(rc.char_tier("，"))
        self.assertIsNone(rc.char_tier("a"))
        self.assertEqual(rc.char_rank("嬤"), rc.char_rank("嬷"))  # Traditional ranked as Simplified

    def test_threshold_is_tunable(self):
        self.assertEqual(rc.common_rank({}), 3500)
        self.assertEqual(rc.common_rank({rc.ENV_COMMON_RANK: "5000"}), 5000)
        self.assertEqual(rc.common_rank({rc.ENV_COMMON_RANK: "x"}), 3500)
        self.assertIsNone(rc.char_tier("褥", threshold=5000))


class ScanTest(unittest.TestCase):
    def test_lines_names_and_note(self):
        rows = [{"shot_id": "S1", "text": "都来看哪——从她被褥里滚出来的，是谁的东西？"},
                {"shot_id": "S2", "text": "刘嬷嬷说了，今天不许吃饭。"},
                {"shot_id": "S3", "text": "我知错了。"}]
        rep = rc.scan_lines(rows, ["刘嬷嬷", "嬷嬷"])
        self.assertEqual((rep["status"], rep["lines"], rep["flagged_lines"]), ("FLAGGED", 3, 2))
        self.assertEqual((rep["rewrite_lines"], rep["name_only_lines"]), (1, 1))
        self.assertEqual(rep["chars"]["褥"]["count"], 1)
        self.assertTrue(rep["chars"]["嬷"]["in_name"])
        self.assertEqual(rc.warning(rep), "DIALOGUE_RARE_CHARS:2:嬷褥")
        note = rc.writer_note(rep)
        self.assertIn("被褥→被子", note[0])
        self.assertTrue(any("S1" in x and "褥" in x for x in note))
        self.assertFalse(any("S2「" in x for x in note))           # a name is never rewritten ...
        self.assertIn("嬷", note[-1])                              # ... only noted
        self.assertEqual(rc.writer_note(rep, faithful=True), [])   # ROAN: customer dialogue untouched

    def test_clean_and_non_chinese(self):
        self.assertEqual(rc.scan_lines([{"text": "我这就换热茶。"}])["status"], "PASS")
        self.assertEqual(rc.writer_note(rc.scan_lines([{"text": "我这就换热茶。"}])), [])
        self.assertEqual(rc.scan_lines([{"text": "奴婢知错。"}])["chars"]["婢"]["level"], 2)  # E03 「奴嫂知错」
        self.assertEqual(rc.scan_lines([{"text": "褥"}], language="en")["status"], "NOT_APPLICABLE")
        self.assertEqual(rc.warning({}), "")


class MisburnTest(unittest.TestCase):
    def test_substitution_only_at_a_rare_position(self):
        hit = stm.rare_only_misburn(RARE_LINE, ["可东西在她礼子里", "总不能没个交代"], {"褥"})
        self.assertEqual(hit["swaps"], [["褥", "礼"]])
        self.assertEqual(hit["expected"], "可东西在她褥子里")
        # E03 VU-008: the burned piece starts mid-line
        self.assertIsNotNone(stm.rare_only_misburn("公子，这是从阿拾褥子里搜出来的。", ["公子", "这是从阿拾补子里"], {"褥"}))

    def test_other_differences_are_left_to_the_strict_check(self):
        self.assertIsNone(stm.rare_only_misburn(RARE_LINE, ["可东西在她褥子里"], {"褥"}))      # correct
        self.assertIsNone(stm.rare_only_misburn(RARE_LINE, ["可东面在她礼子里"], {"褥"}))      # a common char too
        self.assertIsNone(stm.rare_only_misburn(RARE_LINE, ["可东西在她礼子里"], set()))       # no rare char
        self.assertIsNone(stm.rare_only_misburn(RARE_LINE, ["礼子"], {"褥"}))                  # too short


def _rows(line_a: str, line_b: str):
    events = [(10.0, 13.0, {"text": line_a}), (13.0, 16.0, {"text": line_b})]
    report = [{"unit_id": "U9", "shot_id": "S1", "text": line_a, "start": 10.0, "end": 13.0,
               "source_start": 0.9, "source_end": 3.4},
              {"unit_id": "U9", "shot_id": "S2", "text": line_b, "start": 13.0, "end": 16.0,
               "source_start": 3.6, "source_end": 6.0}]
    return events, report


class S7Test(unittest.TestCase):
    def ocr(self, *reads):
        frames = clip([reads[0]] * 10, start=0.4) + clip([reads[1]] * 10, start=3.75)
        return {"U9": {"source": "S7_REOCR", "model": olm.DEFAULT_MODEL_ID, "sample_fps": 4.0, "frames": frames}}

    def test_rare_lookalike_within_tolerance_is_accepted_and_ours_is_off(self):
        # owner 2026-12-05 (焚骨宴 E03, overrides #446's S7 rule that kept our cue on a RARE_CHAR_MISBURN line): 「礼子」
        # for the flagged rare 「褥子」 is a one-character look-alike within BURN_TOLERANCE -- an accepted burn, no
        # redo, none of our subtitles drawn (never both captions on screen); the swap stays annotated
        events, report = _rows(RARE_LINE, OTHER_LINE)
        ocr = self.ocr("可东西在她礼子里总不能没个交代", "柜子的钥匙在你手上你先说清")
        _e, rep, gone, checks = bbs.suppress_already_burned(events, report, ocr, "zh", chunk_units={"U9"})
        by = {c["shot_id"]: c for c in checks}
        self.assertEqual(by["S1"]["verdict"], stm.ACCEPT_PARTIAL)
        self.assertEqual(by["S1"]["rare_char_misburn"]["swaps"], [["褥", "礼"]])
        self.assertEqual(by["S1"]["rare_chars"], ["褥"])
        self.assertTrue(any(r.startswith(bbs.RARE_CHAR_MISBURN) for r in by["S1"]["reasons"]))
        self.assertTrue(by["S1"]["scene_chunk_captions_off"])
        self.assertIn(by["S2"]["verdict"], stm.ACCEPT_VERDICTS)
        self.assertEqual((rep, [g["shot_id"] for g in gone]), ([], ["S1", "S2"]))

    def test_two_wrong_characters_are_beyond_tolerance_and_still_never_overlaid(self):
        events, report = _rows(RARE_LINE, OTHER_LINE)
        ocr = self.ocr("可东西在地礼子里总不能没个交代", "柜子的钥匙在你手上你先说清")
        _e, rep, gone, checks = bbs.suppress_already_burned(events, report, ocr, "zh", chunk_units={"U9"})
        self.assertEqual({c["shot_id"]: c["verdict"] for c in checks}["S1"], stm.REJECT_WRONG)
        self.assertEqual((rep, {g["verdict"] for g in gone}), ([], {bbs.BURN_CAPTIONS_OFF}))

    def test_without_a_rare_character_option_a_is_unchanged(self):
        line = "可东西在她箱子里，总不能没个交代！"
        events, report = _rows(line, OTHER_LINE)
        ocr = self.ocr("可东西在她相子里总不能没个交代", "柜子的钥匙在你手上你先说清")
        _e, rep, gone, checks = bbs.suppress_already_burned(events, report, ocr, "zh", chunk_units={"U9"})
        self.assertEqual(rep, [])
        self.assertNotIn("rare_char_misburn", {c["shot_id"]: c for c in checks}["S1"])

    def test_correct_rare_burn_is_accepted_as_before(self):
        events, report = _rows(RARE_LINE, OTHER_LINE)
        ocr = self.ocr("可东西在她褥子里总不能没个交代", "柜子的钥匙在你手上你先说清")
        _e, rep, _g, checks = bbs.suppress_already_burned(events, report, ocr, "zh", chunk_units={"U9"})
        self.assertEqual({c["shot_id"]: c["verdict"] for c in checks}["S1"], stm.ACCEPT_CORRECT)
        self.assertEqual(rep, [])


class CompileAndWriterTest(unittest.TestCase):
    def test_compile_report_and_revision_note(self):
        d = Path(tempfile.mkdtemp())
        try:
            for f in FIXTURE.iterdir():
                shutil.copy(f, d / f.name)
            md = (d / "E25_SCREENPLAY.md").read_text(encoding="utf-8")
            line = "白桃（狐疑）：你笑什么？"
            self.assertEqual(md.count(line), 1)
            (d / "E25_SCREENPLAY.md").write_text(md.replace(line, "白桃（狐疑）：你笑什么？被褥都湿了。"), encoding="utf-8")
            rep = spc.compile_files(d, "E25", en_fallback=True)["report"]
        finally:
            shutil.rmtree(d, ignore_errors=True)
        rare = rep["rare_chars"]
        self.assertEqual(rare["status"], "FLAGGED")
        self.assertIn("褥", rare["chars"])
        self.assertTrue(any(w.startswith(rc.WARNING) for w in rep["warnings"]))
        self.assertFalse(any("RARE" in str(c) for c in rep["craft_feedback"]))  # never a round of its own
        self.assertEqual(rep["errors"], [])
        with mock.patch.object(osw, "_planner", return_value=None):
            note = osw.rare_chars_feedback(Path(tempfile.gettempdir()), rep)
        self.assertTrue(note and "褥" in "\n".join(note))

    def test_roan_runtime_gets_no_rewrite_request(self):
        rep = {"rare_chars": rc.scan_lines([{"shot_id": "S1", "text": "被褥都湿了"}])}
        ap = mock.Mock(SCRIPT_FAITHFUL="SCRIPT_FAITHFUL", fidelity_mode=lambda _r: "SCRIPT_FAITHFUL")
        with mock.patch.object(osw, "_planner", return_value=ap):
            self.assertEqual(osw.rare_chars_feedback(Path("/nonexistent"), rep), [])

    def test_addendum_and_docs_carry_the_rule(self):
        self.assertIn("台词用常用字", osw.OPUS_ADDENDUM)
        self.assertIn("ROAN 客户剧本的台词一字不改", osw.addendum(faithful=True))
        wc = (ROOT / "agent_factory" / "storyclaw_portable" / "WRITER_CONTRACT.md").read_text(encoding="utf-8")
        self.assertIn("DIALOGUE_RARE_CHARS", wc)
        self.assertIn("被褥 → 被子", osw.system_prompt(ROOT))  # the contract section reaches the writer

    def test_config_is_attributed(self):
        data = json.loads(rc.CONFIG.read_text(encoding="utf-8"))
        self.assertEqual(data["frequency"]["license"], "MIT")
        self.assertIn("Sun Junyi", data["frequency"]["license_text"])
        self.assertIn("MIT License", data["standard"]["transcription_license_text"])
        self.assertIn("2013", data["standard"]["issued"])


if __name__ == "__main__":
    unittest.main()
