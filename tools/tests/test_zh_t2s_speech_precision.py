"""0899 E20 2026-11-30 (焚骨宴, engine 6de3e6f): the unprimed faster-whisper transcript of a Mandarin take often comes
back in TRADITIONAL characters while the planned line is SIMPLIFIED, so the extra-speech check (S6 q2_auto_redo
``extra_speech`` and final review QA-EXTRA-SPEECH, both paid redos) counted every Traditional character as unscripted
speech: 13 of ~25 E20 lines were flagged.  Every character-level ASR-vs-plan comparison now folds BOTH sides
Traditional -> Simplified through the vendored table (lang_profile.t2s, no opencc needed), and one character heard in
place of one planned character is a near-homophone mishearing, never extra speech.  Zero credits."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from tools import lang_profile  # noqa: E402
from tools.source_video_dialogue_gate import chinese, recall, speech_precision  # noqa: E402

#: (planned, heard) -- the final-cut ASR of 0899 E20 (deepreview measure 2026-11-30)
E20_LINES = (
    ("痛才刚起头，后头可没人替你挨。", "痛才剛起頭後頭可沒人替你挨"),
    ("手是我的，你想护她，就别拦着。", "手是我的想護就別攔著"),
    ("找回来做什么，还嫌我背得不够？", "找回來做什麼還嫌我背得不夠"),
    ("佛珠还在我手里，谁也拿不走。", "符珠還在我手裡誰也拿不走"),
    ("药已经敷妥了，自己看看认不认得。", "藥已經敷妥了自己看看認不認得"),
    ("镜子递近些，别替我挡着这张脸。", "鏡子低近些別替我擋著這張臉"),
    ("脸我看够了，谈好的户籍拿来。", "臉我看夠了躺好的戶籍拿來"),
    ("灾里逃出来的孤女，没有旧亲可查。", "在裡逃出來的孤女沒有舊親可查"),
    ("纸上没有来处，就别再问我来处。", "紙上沒有來處就別再問我來處"),
    ("姑娘，镜里的人还认得你吗？", "姑娘鏡裡的人還認得你嗎"),
    ("我就是认得她，才不肯留着她。", "我就是認得他才不肯留著他"),
    ("这张脸像谁，都不必告诉我了。", "這張臉像誰都不必告訴我了"),
    ("别再提从前，往后只管叫我阿禾。", "別再提從前往後只管叫我阿和阿"),
)


class TraditionalFoldTest(unittest.TestCase):
    def test_vendored_table_folds_one_for_one(self):
        self.assertEqual(lang_profile.t2s("痛才剛起頭後頭可沒人替你挨"), "痛才刚起头后头可没人替你挨")
        self.assertEqual(lang_profile.t2s("這張臉還認得嗎"), "这张脸还认得吗")
        self.assertEqual(lang_profile.t2s("留著"), "留着")
        simplified = "痛才刚起头，后头可没人替你挨。"
        self.assertEqual(lang_profile.t2s(simplified), simplified)  # Simplified text is unchanged
        self.assertEqual(lang_profile.t2s(None), "")

    def test_shared_normalisers_fold(self):
        self.assertEqual(chinese("後頭可沒人"), "后头可没人")
        self.assertEqual(lang_profile.normalise("後頭可沒人", "zh"), "后头可没人")
        self.assertEqual(lang_profile.cjk_tokens("剛起頭"), ["刚", "起", "头"])

    def test_recall_is_script_blind(self):
        self.assertEqual(recall("痛才刚起头，后头可没人替你挨。", "痛才剛起頭後頭可沒人替你挨", "zh"), 1.0)


class E20ExtraSpeechTest(unittest.TestCase):
    def test_no_e20_line_is_extra_speech(self):
        for planned, heard in E20_LINES:
            with self.subTest(planned=planned):
                out = speech_precision(planned, heard, "zh")
                self.assertNotEqual(out["verdict"], "EXTRA_SPEECH", out)
                self.assertLessEqual(len(out["extra"]), 2, out)

    def test_first_line_is_clean(self):
        out = speech_precision(*E20_LINES[0], "zh")
        self.assertEqual((out["verdict"], out["extra"]), ("CLEAN", []))

    def test_one_for_one_homophone_is_a_mishearing(self):
        self.assertEqual(speech_precision("佛珠还在我手里。", "符珠还在我手里。", "zh")["extra"], [])
        self.assertEqual(speech_precision("谈好的户籍拿来。", "躺好的户籍拿来。", "zh")["extra"], [])

    def test_genuine_insertion_still_counts_in_traditional(self):
        out = speech_precision("别再琢磨了。先告诉我怎么救他。", "別再琢磨了她想從東陽嘴裡撬出實話先告訴我怎麼救他", "zh")
        self.assertEqual(out["verdict"], "EXTRA_SPEECH")
        self.assertIn("东", out["extra"])


if __name__ == "__main__":
    unittest.main()
