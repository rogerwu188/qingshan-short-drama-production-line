"""Distinct same-gender voices for new characters (owner 2026-12-07 「我同意」, cluster-2 焚骨宴 G023175726600301).

In multi-speaker scene chunks H3 blended women of similar voice: 柳姨娘's lines came out nearer 阿拾, 阿拾's nearer 主母,
and persona-text fixes (#464) did not move the resemblyzer similarity.  The fixtures are the real locked references:
median F0 and resemblyzer embeddings in voice_acoustics_measured.json, provider descriptions from the Giggle catalog.

    柳姨娘 ~ 阿拾   cos 0.759, 317.9 vs 256.7 Hz = 3.70 st   (confused)
    阿拾 ~ 主母     cos 0.684, 256.7 vs 268.0 Hz = 0.74 st   (confused)
"""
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

ASHI_V = "ttv-voice-2025092219263725-Wt6GohGe"
ZHUMU_V = "clone_20251016_112735_817190"
LIUYI_V = "clone_20251022_112135_878239"
#: the provider's own rows (Giggle catalog, 2026-12-07), plus a few catalog voices the new character could take
CATALOG = [
    {"voice_id": ASHI_V, "voice_name": "柔软隐忍", "style": "轻柔清透", "gender": "female", "age": "youth", "language": "zh",
     "description": "青年女声，音色清透柔和，气息轻盈，带有淡淡的忧郁感。语速适中略慢，语气温柔中带着一丝不易察觉的迟疑和深层的情感克制。"},
    {"voice_id": ZHUMU_V, "voice_name": "威严太后", "style": "威严冷厉 & 沉稳克制", "gender": "female", "age": "elderly",
     "language": "zh", "description": "年长女性声线，中低频为主，质地冷硬而不枯。吐字利落、收尾干净，断句短促，气息控制严格，整体传达强势掌控感。"
                                      "语速偏慢但带压迫感。"},
    {"voice_id": LIUYI_V, "voice_name": "奇迹少女", "style": "明亮元气 & 纯真坚定", "gender": "female", "age": "youth",
     "language": "zh", "description": "少女声线，音色明亮清脆，带轻快气息。语速偏快，语调富有弹性，句尾常上扬，表达乐观与朝气。"},
    {"voice_id": "v-bubbly", "voice_name": "元气少女", "style": "活力甜美 & 明亮元气", "gender": "female", "age": "youth",
     "language": "zh", "description": "少女声线，音色明亮清透，语气活泼自然。语速偏快，尾音常带轻笑或上扬。"},
    {"voice_id": "v-crone", "voice_name": "市井王婆", "style": "尖厉世故 & 老辣泼劲", "gender": "female", "age": "elderly",
     "language": "zh", "description": "老年女性声线，音色偏高，带明显沙哑与鼻腔共鸣。语气中含刺与势，老辣、泼劲。"},
    {"voice_id": "v-hero", "voice_name": "女少侠", "style": "清亮英气 & 干净利落", "gender": "female", "age": "youth",
     "language": "zh", "description": "年轻女性声线，音色明亮透彻，语气中带英气。吐字干净利落，收音果断。"},
    {"voice_id": "v-smoky", "voice_name": "烟嗓姐姐", "style": "沙哑慵懒", "gender": "female", "age": "middle-aged",
     "language": "zh", "description": "成熟女声，音色低沉沙哑，带烟嗓颗粒感，语速偏慢，冷淡。"},
    {"voice_id": "v-ad", "voice_name": "Yifan", "style": "达人口播风格", "gender": "female", "age": "youth", "language": "zh"},
    {"voice_id": "v-man", "voice_name": "严厉大叔", "style": "低沉威严", "gender": "male", "age": "middle-aged",
     "language": "zh", "description": "中年男性声线，音色低沉稳重。"},
]
EN_CATALOG = [
    {"voice_id": "en-bright", "voice_name": "Inspirational_Girl", "style": "Inspirational & Bright", "gender": "female",
     "age": "youth", "language": "en", "description": "Upbeat mezzo with rising cadences and confident optimism."},
    {"voice_id": "en-bright2", "voice_name": "Exuberant_Girl", "style": "Exuberant & Bubbly", "gender": "female",
     "age": "youth", "language": "en", "description": "High-energy sparkle with fast cadence, bright vowels."},
    {"voice_id": "en-matriarch", "voice_name": "Aristocratic_Matriarch", "style": "Elegant & Sharp", "gender": "female",
     "age": "middle-aged", "language": "en",
     "description": "Refined British RP accent. Elegant contralto with clipped precision and cool restraint, a cold edge."},
    {"voice_id": "zh-hero", "voice_name": "女少侠", "style": "清亮英气", "gender": "female", "age": "middle-aged",
     "language": "zh", "description": "冷硬，低沉"},
]


def acoustics():
    return vp.load_acoustics(Path(tempfile.gettempdir()) / "no-such-runtime")


def prof(voice_id, catalog=CATALOG, strip_embedding=False):
    row = next(r for r in catalog if r["voice_id"] == voice_id)
    p = vp.voice_profile(voice_id, row, gender="female", acoustics=acoustics())
    if strip_embedding:
        p["embedding"] = None
    return p


class ConfusedPairsTest(unittest.TestCase):
    def test_shipped_measurements_are_the_real_references(self):
        ac = acoustics()
        self.assertAlmostEqual(ac[ASHI_V]["f0_hz"], 256.7, delta=0.2)
        self.assertAlmostEqual(ac[ZHUMU_V]["f0_hz"], 268.0, delta=0.2)
        self.assertAlmostEqual(ac[LIUYI_V]["f0_hz"], 317.9, delta=0.2)
        self.assertEqual(len(ac[ASHI_V]["embedding"]), 256)

    def test_threshold_is_calibrated_below_the_confused_pairs(self):
        liu_ashi = vp.voice_distance(prof(LIUYI_V), prof(ASHI_V))
        ashi_zhumu = vp.voice_distance(prof(ASHI_V), prof(ZHUMU_V))
        self.assertAlmostEqual(liu_ashi["cosine"], 0.759, delta=0.002)
        self.assertAlmostEqual(liu_ashi["semitones"], 3.70, delta=0.02)
        self.assertAlmostEqual(ashi_zhumu["cosine"], 0.684, delta=0.002)
        self.assertAlmostEqual(ashi_zhumu["semitones"], 0.74, delta=0.02)
        # both confused pairs are too close; the cosine cut sits under the one the embedding has to catch
        self.assertTrue(liu_ashi["too_close"])
        self.assertIn("EMBEDDING_COS_0.759", liu_ashi["reasons"])
        self.assertLess(vp.DISTINCT_COS_MAX, liu_ashi["cosine"])
        self.assertTrue(ashi_zhumu["too_close"])  # 0.684: pitch catches it (a 0.68 cut would flag nearly every pair)
        self.assertTrue(any(r.startswith("SAME_PITCH") for r in ashi_zhumu["reasons"]))
        self.assertGreater(vp.DISTINCT_PITCH_ST, liu_ashi["semitones"])  # 3.7 st was still confused

    def test_without_embeddings_f0_and_descriptors_still_catch_both(self):
        liu_ashi = vp.voice_distance(prof(LIUYI_V, strip_embedding=True), prof(ASHI_V, strip_embedding=True))
        ashi_zhumu = vp.voice_distance(prof(ASHI_V, strip_embedding=True), prof(ZHUMU_V, strip_embedding=True))
        self.assertIsNone(liu_ashi["cosine"])
        self.assertTrue(liu_ashi["too_close"], liu_ashi)
        self.assertTrue(ashi_zhumu["too_close"], ashi_zhumu)

    def test_clearly_apart_voices_pass(self):
        a = {"voice_id": "a", "age_band": "youth", "f0_hz": 300.0, "textures": ["bright"], "pitch_class": "very_high"}
        b = {"voice_id": "b", "age_band": "adult", "f0_hz": 210.0, "textures": ["husky"], "pitch_class": "low"}
        d = vp.voice_distance(a, b)
        self.assertEqual(d["distinct_axes"], ["age", "pitch", "texture"])
        self.assertTrue(d["distinct"])
        self.assertFalse(d["too_close"])

    def test_descriptors(self):
        self.assertEqual(vp.voice_textures({"description": "音色低沉沙哑，带烟嗓颗粒感"}), {"husky"})
        # a denied quality is not a texture ("没有任何刺耳、沙哑或鼻音")
        self.assertNotIn("husky", vp.voice_textures({"description": "温暖圆润，没有任何刺耳、沙哑或鼻音"}))
        self.assertEqual(vp.described_pitch({"description": "Elegant contralto"}), "low")
        self.assertEqual(vp.described_pitch({"description": "中高频明亮"}), "high")
        self.assertEqual(vp.described_pitch({"description": "无"}), "")


def entities(new_persona="低哑粗粝的中年妇人嗓，冷淡", new_age="40-46"):
    return [{"character_id": "CHAR-ASHI", "canonical_name": "阿拾", "gender": "女", "apparent_age_range": "18-19"},
            {"character_id": "CHAR-NEW", "canonical_name": "新姨娘", "gender": "女", "apparent_age_range": new_age,
             "voice_persona": new_persona},
            {"character_id": "CHAR-HOUYE", "canonical_name": "侯爷", "gender": "男", "apparent_age_range": "45-52"}]


def voices(new_voice=ZHUMU_V):
    return {"ashi": {"voice_id": ASHI_V, "voice_name": "柔软隐忍", "voice_gender": "female"},
            "new": {"voice_id": new_voice, "voice_gender": "female"},
            "houye": {"voice_id": "v-man", "voice_gender": "male"}}


class PlanTest(unittest.TestCase):
    def plan(self, **kw):
        args = dict(provider_catalog=CATALOG, language="zh", locked_keys={"ashi", "houye"}, acoustics=acoustics())
        args.update(kw)
        ents = args.pop("entities", entities())
        cat = args.pop("voices", voices())
        return vp.plan_distinct_casting(ents, cat, **args)

    def test_new_character_too_close_to_a_locked_voice_moves_to_a_distinct_one(self):
        plan = self.plan()
        row = next(r for r in plan["rows"] if r["character_id"] == "CHAR-NEW")
        self.assertEqual(row["status"], "RECAST", row)
        self.assertEqual(row["too_close_to"], ["CHAR-ASHI"])
        self.assertEqual(row["recast"]["to_voice_id"], "v-smoky")  # adult, low, husky: apart from 阿拾 on all three
        dist = row["recast"]["to_distances"][0]
        self.assertTrue(dist["distinct"])
        self.assertEqual(dist["character_id"], "CHAR-ASHI")
        # the distances are recorded for the current voice too (the casting record)
        self.assertEqual(row["distances"][0]["reasons"][0][:10], "SAME_PITCH")
        # the persona is nudged toward what sets it apart
        self.assertIn("CHAR-NEW", plan["nudges"])
        self.assertIn("husky", plan["nudges"]["CHAR-NEW"]["en"])
        self.assertIn("沙哑", plan["nudges"]["CHAR-NEW"]["zh"])
        # locked characters never move; a man is never compared with women
        self.assertEqual([r["character_id"] for r in plan["recasts"]], ["CHAR-NEW"])
        self.assertTrue(all(n["character_id"] != "CHAR-HOUYE" for n in row["distances"]))

    def test_locked_voices_are_never_recast_only_reported(self):
        plan = self.plan(locked_keys={"ashi", "houye", "new"})
        self.assertEqual(plan["recasts"], [])
        self.assertEqual(plan["rows"], [])
        pairs = [a["pair"] for a in plan["locked_pairs_too_close"]]
        self.assertIn(["CHAR-ASHI", "CHAR-NEW"], pairs)
        # a reference generated this episode and the ROAN host are fixed the same way
        self.assertEqual(self.plan(locked_keys={"ashi"}, generated_keys={"new"})["recasts"], [])
        self.assertEqual(self.plan(locked_keys={"ashi"}, host_ids={"CHAR-NEW"})["recasts"], [])

    def test_the_real_confused_pair_as_a_new_casting(self):
        """柳姨娘 cast 奇迹少女 next to the locked 阿拾 (焚骨宴 E06): flagged too close, with the measured distances."""
        ents = [entities()[0], {"character_id": "CHAR-LIUYINIANG", "gender": "女", "apparent_age_range": "24-28",
                                "voice_persona": "尖亮拔高的少妇嗓，气足，句子又快又碎",
                                "voice_persona_en": "a shrill, high-pitched young matron's voice, quick and chopped"}]
        plan = self.plan(entities=ents, voices={"ashi": voices()["ashi"], "liuyiniang": {"voice_id": LIUYI_V}})
        row = plan["rows"][0]
        self.assertNotEqual(row["status"], "DISTINCT")
        near = row["distances"][0]
        self.assertEqual(near["character_id"], "CHAR-ASHI")
        self.assertAlmostEqual(near["cosine"], 0.759, delta=0.002)
        self.assertAlmostEqual(near["semitones"], 3.70, delta=0.02)
        # the catalog has no shrill voice of her age that is apart from 阿拾: kept (never a poorer persona fit)
        self.assertEqual(row["status"], "TOO_CLOSE_KEPT")
        self.assertTrue(row["options"])

    def test_never_a_worse_persona_or_age_fit(self):
        ents = [entities()[0], {"character_id": "CHAR-NEW", "gender": "女", "apparent_age_range": "18-20",
                                "voice_persona": "明亮活泼的少女嗓"}]
        plan = self.plan(entities=ents, voices={"ashi": voices()["ashi"], "new": {"voice_id": "v-bubbly"}})
        row = plan["rows"][0]
        if row.get("recast"):
            to = next(r for r in CATALOG if r["voice_id"] == row["recast"]["to_voice_id"])
            self.assertEqual(to["age"], "youth")
            self.assertIn("bright", row["recast"]["to_profile"]["textures"])

    def test_scene_partners_limit_the_comparison(self):
        contract = {"character_entities": entities(), "protagonist_ids": [],
                    "shots": [{"scene_id": "S1", "blocking": "CHAR-ASHI 跪着"},
                              {"scene_id": "S2", "blocking": "CHAR-NEW 与 CHAR-HOUYE 说话"}]}
        partners = vp.scene_partners(contract)
        self.assertEqual(partners["CHAR-NEW"], {"CHAR-HOUYE"})
        self.assertEqual(self.plan(partners=partners)["rows"][0]["status"], "DISTINCT")
        # the protagonist shares a scene with everyone
        contract["protagonist_ids"] = ["CHAR-ASHI"]
        partners = vp.scene_partners(contract)
        self.assertIn("CHAR-ASHI", partners["CHAR-NEW"])
        self.assertEqual(self.plan(partners=partners)["rows"][0]["status"], "RECAST")
        self.assertIsNone(vp.scene_partners({"character_entities": entities(), "shots": [{"scene_id": "S1"}]}))

    def test_english_lines_cast_from_english_voices(self):
        ents = [{"character_id": "CHAR-MAY", "gender": "female", "apparent_age_range": "18-20"},
                {"character_id": "CHAR-LADY", "gender": "female", "apparent_age_range": "45-50",
                 "voice_persona_en": "a cold, clipped matron's voice, low"}]
        cat = {"may": {"voice_id": "en-bright", "voice_gender": "female"},
               "lady": {"voice_id": "en-bright2", "voice_gender": "female"}}
        plan = vp.plan_distinct_casting(ents, cat, provider_catalog=EN_CATALOG, language="en", locked_keys={"may"},
                                        acoustics={})
        row = plan["rows"][0]
        self.assertEqual(row["status"], "RECAST", row)
        self.assertEqual(row["recast"]["to_voice_id"], "en-matriarch")  # never the zh voice
        self.assertTrue(plan["nudges"]["CHAR-LADY"]["en"])


class NudgeTest(unittest.TestCase):
    def test_persona_carries_the_distinguishing_words(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / vp.REFERENCE_FILE
            plan = {"nudges": {"CHAR-NEW": {"en": "husky, lower-pitched", "zh": "沙哑，音调偏低", "voice_id": "v-smoky"}}}
            merged = vp.merge_distinct_nudges({}, plan, {"CHAR-NEW": "v-smoky"}, episode="E08", at="t")
            path.write_text(json.dumps(merged, ensure_ascii=False), encoding="utf-8")
            entity = {"character_id": "CHAR-NEW", "voice_persona": "冷淡的中年妇人嗓", "voice_persona_en": "a cold matron"}
            with mock.patch.dict(os.environ, {vp.REFERENCE_ENV: str(path)}):
                vp._REF_CACHE.clear()
                zh, en = vp.entity_persona(entity)
                self.assertEqual(zh, "冷淡的中年妇人嗓，沙哑，音调偏低")
                self.assertEqual(en, "a cold matron, husky, lower-pitched")
                self.assertEqual(vp.entity_persona(entity, raw=True), ("冷淡的中年妇人嗓", "a cold matron"))
                # a character without a persona gets none invented
                self.assertEqual(vp.entity_persona({"character_id": "CHAR-NEW"}), ("", ""))
            # the nudge goes when the character no longer has that voice
            again = vp.merge_distinct_nudges(merged, {"nudges": {}}, {"CHAR-NEW": "other"}, episode="E09", at="t")
            self.assertEqual(again["distinct"], {})
            vp._REF_CACHE.clear()


class PipelineWiringTest(unittest.TestCase):
    def test_s4_runs_the_distinct_check_after_the_persona_check(self):
        src = (ROOT / "lines" / "nalu" / "runtime" / "tools" / "nalu_pipeline.py").read_text(encoding="utf-8")
        body = src[src.index("def s4_persona_casting_check"):src.index("def s4_distinct_casting")]
        self.assertIn("s4_distinct_casting(ctx, entities, voices", body)
        dist = src[src.index("def s4_distinct_casting"):src.index("def stage_s4")]
        self.assertIn("voice_distinct_check.json", dist)
        self.assertNotIn("BLOCKED", dist)  # advisory: never a gate


if __name__ == "__main__":
    unittest.main()
