"""Persona vs locked voice reference (owner 2026-12-07, cluster-2 焚骨宴 E04-E07 / PR #463 findings).

阿拾's persona asked H3 for "low, husky, more breath than sound" on a soft 257 Hz reference; 刘嬷嬷 "thick, chesty,
heavy in the throat" on a crisp 236 Hz heroine voice; 主母 "soft, light" on an imperious one; 春杏 "small" on a bright
one.  The persona's acoustic words are rewritten to the reference's own timbre (attitude / emotion kept); locked
voices are never recast.  Plus E06 VU-004: the Marquis's 「住手。」 in a woman's voice -- every line of a chunk with
men and women names its own voice's gender and audio."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import voice_persona as vp  # noqa: E402
from tools import h3_scene_chunk as hc  # noqa: E402

ASHI = {"character_id": "CHAR-ASHI", "canonical_name": "阿拾", "gender": "女", "apparent_age_range": "18-19",
        "voice_persona": "低而细的年轻女子嗓，沙，气多声少，说话慢半拍，越狠越平，句尾收得干干净净",
        "voice_persona_en": "a low, thin young woman's voice, husky, more breath than sound, half a beat slow, "
                            "flatter the crueler it turns, every ending cut clean"}
LIUMAMA = {"character_id": "CHAR-LIUMAMA", "canonical_name": "刘嬷嬷", "gender": "女",
           "voice_persona": "粗厚的中年妇人嗓，喉音重，字字往下砸，越狠越慢，句尾常带一口鼻音",
           "voice_persona_en": "a thick, chesty middle-aged woman's voice, heavy in the throat, each word dropped like "
                               "a weight, slower the harder it turns, a nasal edge on every ending"}
ZHUMU = {"character_id": "CHAR-ZHUMU", "canonical_name": "主母", "gender": "女",
         "voice_persona": "柔缓的中年女声，轻，慢，尾音软得像在哄人，落处发凉",
         "voice_persona_en": "a soft, unhurried middle-aged woman's voice, light and slow, endings rounded like "
                             "coaxing, cold where they land"}
CHUNXING = {"character_id": "CHAR-CHUNXING", "canonical_name": "春杏", "gender": "女",
            "voice_persona": "细弱稚气的小女孩嗓，胆小，一开口就带哭腔、发颤",
            "voice_persona_en": "a small, childish girl's voice, timid, tears and a tremble from the first word"}
HOUYE = {"character_id": "CHAR-HOUYE", "canonical_name": "沈彻", "gender": "男",
         "voice_persona": "低沉的中年男嗓，压着，气足字稳，越是不悦越轻，句尾往下一收",
         "voice_persona_en": "a low middle-aged man's voice, held back and steady, quieter the more displeased it "
                             "gets, every ending dropped flat"}
CAST = {"characters": {
    "CHAR-ASHI": {"voice_id": "v-ashi", "reference_f0_hz": 256.74, "voice_gender": "female", "reference_sha256": "a"},
    "CHAR-LIUMAMA": {"voice_id": "v-heroine", "reference_f0_hz": 236.08, "voice_gender": "female",
                     "reference_sha256": "b"},
    "CHAR-ZHUMU": {"voice_id": "v-queen", "reference_f0_hz": 267.99, "voice_gender": "female", "reference_sha256": "c"},
    "CHAR-CHUNXING": {"voice_id": "v-bubbly", "reference_f0_hz": 277.52, "voice_gender": "female",
                      "reference_sha256": "d"},
    "CHAR-HOUYE": {"voice_id": "v-uncle", "reference_f0_hz": 146.55, "voice_gender": "male", "reference_sha256": "e"},
}}
#: the series voice catalog rows (cast voices) and the provider's descriptions of them (Giggle, 2026-12)
CATALOG = {"ashi": {"voice_id": "v-ashi", "voice_name": "柔软隐忍"},
           "liumama": {"voice_id": "v-heroine", "voice_name": "坚毅英姿"},
           "zhumu": {"voice_id": "v-queen", "voice_name": "威严太后"},
           "chunxing": {"voice_id": "v-bubbly", "voice_name": "元气少女"},
           "houye": {"voice_id": "v-uncle", "voice_name": "严厉大叔"}}
PROVIDER = [
    {"voice_id": "v-ashi", "style": "温柔隐忍", "description": "年轻女声，音色柔软，语气克制隐忍"},
    {"voice_id": "v-heroine", "style": "果断干练", "description": "成熟女声，音色干脆利落，语气坚定有力"},
    {"voice_id": "v-queen", "style": "威严", "description": "成熟女声，威严压迫，带温和"},
    {"voice_id": "v-bubbly", "style": "活力甜美 & 明亮元气", "description": "少女声线，音色明亮清透"},
    {"voice_id": "v-uncle", "style": "严厉", "description": "中年男声，音色低沉，语气冷硬威严"},
]


def plan(*entities):
    return vp.plan_reference_agreement(list(entities), CAST, CATALOG, provider_catalog=PROVIDER)


def row(result, cid):
    return next(r for r in result["rows"] if r["character_id"] == cid)


class ReferenceAgreementTest(unittest.TestCase):
    def setUp(self):
        self._env = mock.patch.dict(os.environ, {vp.REFERENCE_ENV: "/nonexistent/voice_persona_reference.json"})
        self._env.start()
        vp._REF_CACHE.clear()

    def tearDown(self):
        self._env.stop()
        vp._REF_CACHE.clear()

    def test_pitch_class_from_measured_f0_and_gender(self):
        self.assertEqual(vp.pitch_class(256.74, "female"), "high")
        self.assertEqual(vp.pitch_class(236.08, "female"), "mid")
        self.assertEqual(vp.pitch_class(190, "female"), "low")
        self.assertEqual(vp.pitch_class(320, "female"), "very_high")
        self.assertEqual(vp.pitch_class(146.55, "male"), "mid")
        self.assertEqual(vp.pitch_class(102, "male"), "low")
        self.assertEqual(vp.pitch_class(None, "female"), "")
        self.assertEqual(vp.pitch_class(200, ""), "")

    def test_ashi_low_husky_breathy_persona_is_rewritten_to_her_soft_high_reference(self):
        r = row(plan(ASHI), "CHAR-ASHI")
        self.assertEqual(r["status"], "REWRITTEN")
        self.assertEqual(r["conflicts"], ["LOW_VS_HIGH_REFERENCE", "ROUGH_VS_CLEAN_REFERENCE",
                                          "BREATHY_VS_FULL_REFERENCE"])
        self.assertTrue(r["en"].startswith("fairly high-pitched, soft and restrained"), r["en"])
        for word in ("low", "husky", "breath", "thin"):
            self.assertNotRegex(r["en"].lower(), rf"\b{word}\b")
        # attitude, pace and ending kept verbatim
        for kept in ("half a beat slow", "flatter the crueler it turns", "every ending cut clean"):
            self.assertIn(kept, r["en"])
        self.assertTrue(r["zh"].startswith("偏高"), r["zh"])
        self.assertIn("越狠越平", r["zh"])
        self.assertNotIn("沙", r["zh"])
        self.assertEqual(r["source_en"], ASHI["voice_persona_en"])
        self.assertIn("husky", r["dropped_en"])

    def test_liumama_chesty_throaty_persona_on_a_crisp_mid_reference(self):
        r = row(plan(LIUMAMA), "CHAR-LIUMAMA")
        self.assertEqual(r["status"], "REWRITTEN")
        self.assertIn("LOW_VS_MID_REFERENCE", r["conflicts"])
        self.assertIn("ROUGH_VS_CLEAN_REFERENCE", r["conflicts"])
        self.assertTrue(r["en"].startswith("mid-pitched, firm and crisp"), r["en"])
        self.assertIn("slower the harder it turns", r["en"])
        self.assertNotIn("nasal", r["en"])
        self.assertNotIn("throat", r["en"])

    def test_soft_personas_on_imperious_or_bright_references(self):
        out = plan(ZHUMU, CHUNXING)
        zhumu, chunxing = row(out, "CHAR-ZHUMU"), row(out, "CHAR-CHUNXING")
        self.assertEqual(zhumu["status"], "REWRITTEN")
        self.assertTrue(zhumu["conflicts"][0].startswith("SOFT_VS_"))
        self.assertIn("cold where they land", zhumu["en"])
        self.assertNotIn("woman's voice", zhumu["en"])
        self.assertEqual(chunxing["status"], "REWRITTEN")
        self.assertIn("bright and clear", chunxing["en"])
        # the emotion stays: per-line delivery and vocal texture still carry the tears
        self.assertIn("tears and a tremble from the first word", chunxing["en"])
        self.assertIn("哭腔", chunxing["zh"])

    def test_agreeing_persona_is_left_alone(self):
        r = row(plan(HOUYE), "CHAR-HOUYE")
        self.assertEqual(r["status"], "AGREES")
        self.assertNotIn("en", r)

    def test_character_without_measured_reference_is_skipped(self):
        other = {**ASHI, "character_id": "CHAR-NEW"}
        self.assertEqual([r["character_id"] for r in plan(other)["rows"]], [])

    def test_roan_host_is_never_rewritten(self):
        out = vp.plan_reference_agreement([ASHI], CAST, CATALOG, provider_catalog=PROVIDER, host_ids={"CHAR-ASHI"})
        self.assertEqual(out["rows"][0]["status"], "ROAN_HOST_SKIPPED")
        merged = vp.merge_reference_file({}, out, episode="E07", at="t")
        self.assertEqual(merged["characters"], {})

    def test_rewrite_reaches_entity_persona_prompt_words_and_attitude(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / vp.REFERENCE_FILE
            path.write_text(json.dumps(vp.merge_reference_file({}, plan(ASHI, HOUYE), episode="E07", at="t")),
                            encoding="utf-8")
            with mock.patch.dict(os.environ, {vp.REFERENCE_ENV: str(path)}):
                vp._REF_CACHE.clear()
                zh, en = vp.entity_persona(ASHI)
                self.assertTrue(en.startswith("fairly high-pitched"))
                self.assertTrue(zh.startswith("偏高"))
                self.assertEqual(vp.entity_persona(ASHI, raw=True)[1], ASHI["voice_persona_en"])
                self.assertTrue(vp.prompt_words(ASHI).startswith("fairly high-pitched"))
                # the attitude lead still comes from the kept words ("crueler")
                self.assertIn("venomous", vp.with_attitude("Delivery: Quietly.", ASHI).lower())
                # an agreeing character and a changed persona text are untouched
                self.assertEqual(vp.entity_persona(HOUYE)[1], HOUYE["voice_persona_en"])
                edited = {**ASHI, "voice_persona_en": ASHI["voice_persona_en"] + ", new words"}
                self.assertEqual(vp.entity_persona(edited)[1], edited["voice_persona_en"])

    def test_series_file_keeps_history_of_a_changed_rewrite(self):
        first = vp.merge_reference_file({}, plan(ASHI), episode="E06", at="t1")
        changed = plan(ASHI)
        changed["rows"][0]["en"] = "other words"
        second = vp.merge_reference_file(first, changed, episode="E07", at="t2")
        rowb = second["characters"]["CHAR-ASHI"]
        self.assertEqual(rowb["episode"], "E07")
        self.assertEqual(rowb["history"][0]["episode"], "E06")

    def test_cli_reference_check_writes_beside_the_voice_cast(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            (t / "contract.json").write_text(json.dumps({"character_entities": [ASHI, HOUYE]}), encoding="utf-8")
            (t / "voice_cast.json").write_text(json.dumps(CAST), encoding="utf-8")
            (t / "voice_catalog.json").write_text(json.dumps({"voices": CATALOG}), encoding="utf-8")
            (t / "voices_available.json").write_text(json.dumps({"voices": PROVIDER}), encoding="utf-8")
            with mock.patch("sys.stdout"):
                self.assertEqual(vp._cli(["reference-check", "--contract", str(t / "contract.json"),
                                          "--voice-cast", str(t / "voice_cast.json"),
                                          "--catalog", str(t / "voice_catalog.json"), "--episode", "E07"]), 0)
            data = json.loads((t / vp.REFERENCE_FILE).read_text(encoding="utf-8"))
            self.assertEqual(data["characters"]["CHAR-ASHI"]["status"], "REWRITTEN")
            self.assertEqual(data["characters"]["CHAR-HOUYE"]["status"], "AGREES")


class CrossGenderVoiceLockTest(unittest.TestCase):
    def test_a_man_among_women_names_his_own_voice(self):
        genders = {"CHAR-ASHI": "female", "CHAR-HOUYE": "male", "CHAR-LIUYINIANG": "female"}
        self.assertEqual(hc.cross_gender_lock_sentence("Shen Che", "CHAR-HOUYE", 2, genders),
                         "Shen Che's line is in a man's voice, from <Audio 2>")
        self.assertEqual(hc.cross_gender_lock_sentence("Ashi", "CHAR-ASHI", 1, genders),
                         "Ashi's line is in a woman's voice, from <Audio 1>")

    def test_same_gender_or_unknown_chunks_get_nothing(self):
        self.assertEqual(hc.cross_gender_lock_sentence("Ashi", "CHAR-ASHI", 1,
                                                       {"CHAR-ASHI": "female", "CHAR-LIUMAMA": "female"}), "")
        self.assertEqual(hc.cross_gender_lock_sentence("Ashi", "CHAR-ASHI", 1, {"CHAR-ASHI": "female"}), "")
        self.assertEqual(hc.cross_gender_lock_sentence("X", "CHAR-X", 1, {"CHAR-X": "", "CHAR-Y": "male"}), "")

    def test_production_renderer_locks_every_line_of_a_mixed_chunk(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import test_h3_scene_chunk as t  # noqa: PLC0415 -- the e20 fixture (男 Leatherworker / Chenqi, 女 Ashi)
        out = t.compiled()
        eng = out["eng"]
        cfg = t.sl.arm_config(t.FIXTURE, t.FIXTURE / "none")
        for chunk in hc.plan_chunks(out["contract"]["shots"]):
            unit, plan_row, _inputs = t.sl.lab_chunk_unit(out["contract"], chunk, cfg, eng["english_schema"])
            text, receipt = eng["renderer"].render_h3_prompt(unit, plan_row)
            self.assertEqual(receipt["status"], "PASS")
            genders = hc.chunk_speaker_genders(unit, [ln["speaker_id"] for ln in chunk["lines"]])
            if len(set(genders.values()) - {""}) > 1:
                self.assertEqual(text.count("'s line is in a "), len(chunk["lines"]))
                self.assertIn("'s line is in a man's voice, from <Audio", text)
                self.assertIn("'s line is in a woman's voice, from <Audio", text)


if __name__ == "__main__":
    unittest.main()
