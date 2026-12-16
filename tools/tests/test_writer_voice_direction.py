"""Owner 2026-12-03 (0899 E24 "voices have flat emotion"): every dialogue line carries an explicit vocal direction
(@演 声=, or the parenthetical's voice tokens) into delivery_en / the H3 Delivery, in a director's English; face /
body tokens (皱眉) are not vocal; a negated cue (不急) is not that emotion; a line with none gets an expressive
per-emotion voice, never "clear and natural, the voice unchanged"."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import opus_screenplay_writer as osw  # noqa: E402
import performance_timeline as ptl  # noqa: E402
import screenplay_compile as sc  # noqa: E402
from tools import h3_director_prompt_v2 as v2  # noqa: E402


class VoiceDirectionTest(unittest.TestCase):
    def test_at_yan_voice_key(self):
        got = ptl.parse_authored("要=逼他交钱 | 做=下巴抬起 | 声=声音压低、尾音发颤")
        self.assertEqual(got["voice"], "声音压低、尾音发颤")
        self.assertIn("voice", ptl.PERF_FIELDS)
        self.assertIn("voice", sc.HEAD_HALF_PERF_KEYS)

    def test_vocal_direction_sources(self):
        self.assertEqual(sc.vocal_direction("拿腔调", {"voice": "先拖长，再一字一顿"}),
                         "先拖长，再一字一顿，拿腔调")
        self.assertEqual(sc.vocal_direction("皱眉", {}), "")           # a face token is not a voice cue
        self.assertEqual(sc.vocal_direction("垂首", {}), "")
        # a 裂 clause about the voice carries, its word anchor replaced by time
        self.assertEqual(sc.vocal_direction("压低", {"crack": "说到不掺和三个字声音低下去"}), "压低，随后声音低下去")
        self.assertEqual(sc.vocal_direction("", {"crack": "到「救他」时声音发紧"}), "声音发紧")
        # a physical 漏 is not vocal
        self.assertEqual(sc.vocal_direction("嘟囔", {"leak": "笔尖在纸上顿了两下"}), "嘟囔")

    def test_negated_cue_is_not_that_emotion(self):
        emotion, basis = sc.derive_emotion("对房主，不急", "后院连前屋，一起写进去。", "")
        self.assertNotEqual(emotion, "急")

    def test_fallback_voices_are_expressive_and_survive_the_delivery_stamp(self):
        for emotion, text in sc.VOICE_FALLBACK_EN.items():
            self.assertNotIn("unchanged", text)
            stamped = v2.stamped_delivery({"delivery_en": text, "emotion": emotion, "emotion_basis": "default"})[0]
            self.assertEqual(stamped.lower().rstrip("."), ("delivery: " + text).lower(), emotion)

    def test_writer_and_translator_are_told(self):
        brief = osw.system_prompt(ROOT)
        self.assertIn("`声` 声音怎么走。这五项每句都写", brief)
        self.assertIn("同一个人每句不一样", brief)
        fmt = (ROOT / "docs" / "knowledge" / "SCREENPLAY_FORMAT_V1.md").read_text(encoding="utf-8")
        self.assertIn("声=", fmt)


if __name__ == "__main__":
    unittest.main()
