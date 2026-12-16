"""Character voice persona (owner 2026-12-04, cluster-2 焚骨宴 E01: 「老嬷嬷的心狠手辣声音要再狠毒一些，小女孩一开始带着
哭腔」).  The series bible's ``voice_persona`` reaches the contract (with an English twin), the H3 voice definition of
every chunk / line unit in the same words, and S4 casting (a contradicting, unlocked, not-yet-generated voice is recast
free of charge; locked voices, generated references and the ROAN host never are)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import voice_persona as vp  # noqa: E402
import screenplay_compile as sc  # noqa: E402
import adaptation_planner as ap  # noqa: E402
import opus_screenplay_writer as osw  # noqa: E402
from tools import h3_scene_chunk as hc  # noqa: E402
from tools import h3_director_prompt_v2 as v2  # noqa: E402
from tools import storyclaw_audio_provider as sap  # noqa: E402

MATRON = "低哑粗粝的中年妇人嗓，说话慢，越狠越慢，字字带冷笑，狠毒刻薄"
GIRL = "细弱稚气的小女孩嗓，胆小，一开口就带哭腔，声音发颤"
#: a slice of the Giggle catalog (name / style / provider description), 2026-12-04
CATALOG = [
    {"voice_id": "v-heroine", "voice_name": "坚毅英姿", "style": "果断干练", "gender": "female", "age": "middle-aged",
     "language": "zh", "description": "成熟女声，音色干脆利落，语气坚定有力，语速偏快。带有军人或职业女性的干练气场"},
    {"voice_id": "v-bubbly", "voice_name": "元气少女", "style": "活力甜美 & 明亮元气", "gender": "female", "age": "youth",
     "language": "zh", "description": "少女声线，音色明亮清透，语气活泼自然。语速偏快，尾音常带轻笑或上扬"},
    {"voice_id": "v-crone", "voice_name": "市井王婆", "style": "尖厉世故 & 老辣泼劲", "gender": "female", "age": "elderly",
     "language": "zh", "description": "老年女性声线，音色偏高，带明显沙哑与鼻腔共鸣。语气中含刺与势，老辣、泼劲"},
    {"voice_id": "v-queen", "voice_name": "高傲女王", "style": "高傲冷艳 & 力与柔并存", "gender": "female",
     "age": "middle-aged", "language": "zh", "description": "成熟女声，音色低沉醇厚，带冷意与压迫感。语速偏慢、语气淡漠"},
    {"voice_id": "v-lin", "voice_name": "林妹妹", "style": "柔婉清雅 & 含蓄动情", "gender": "female", "age": "youth",
     "language": "zh", "description": "年轻女性声线，音色轻柔细腻，句尾常带轻收或微颤。柔中带叹，带一丝哀怨"},
    {"voice_id": "v-cantonese", "voice_name": "雅琳港普", "style": "地方特色", "gender": "female", "age": "middle-aged",
     "language": "zh", "description": "港式普通话，音色冷感，低沉"},
    {"voice_id": "v-ad", "voice_name": "Yifan", "style": "达人口播风格", "gender": "female", "age": "youth", "language": "zh"},
    {"voice_id": "v-man", "voice_name": "暴戾狠厉反派", "style": "暴躁狠厉", "gender": "male", "age": "middle-aged",
     "language": "zh"},
]


def entities():
    return [{"character_id": "CHAR-LIUMAMA", "canonical_name": "刘嬷嬷", "gender": "女", "apparent_age_range": "45-52",
             "voice_persona": MATRON},
            {"character_id": "CHAR-CHUNXING", "canonical_name": "春杏", "gender": "女", "apparent_age_range": "12-13",
             "voice_persona": GIRL},
            {"character_id": "CHAR-ASHI", "canonical_name": "阿拾", "gender": "女", "apparent_age_range": "15-17"}]


def catalog_voices():
    return {"liumama": {"voice_id": "v-heroine", "voice_name": "坚毅英姿", "voice_gender": "female"},
            "chunxing": {"voice_id": "v-bubbly", "voice_name": "元气少女", "voice_gender": "female"},
            "ashi": {"voice_id": "v-ad", "voice_name": "Yifan", "voice_gender": "female"}}


class TraitsTest(unittest.TestCase):
    def test_traits_and_english_fallback(self):
        self.assertTrue({"hoarse", "low", "slow", "cold", "vicious"} <= vp.traits(MATRON))
        self.assertTrue({"child", "fragile"} <= vp.traits(GIRL))
        self.assertNotIn("gentle", vp.traits("说话一点也不温柔"))  # a negated word is not that trait
        en = vp.fallback_en(MATRON)
        self.assertIn("hoarse", en)
        self.assertIn("venomous", en)
        self.assertNotRegex(en, r"[㐀-鿿]")
        self.assertEqual(vp.fallback_en("普通"), "")
        self.assertEqual(vp.persona_text({"timbre": "低哑", "attitude": "冷笑", "en": "x"}), "低哑；冷笑")

    def test_prompt_words_are_clean_english(self):
        e = {"voice_persona_en": "A low, hoarse voice: slow and venomous, a sneer under every word \"x\""}
        words = vp.prompt_words(e)
        self.assertTrue(words.startswith("low, hoarse"), words)  # the "a ... voice" head is dropped
        self.assertNotIn('"', words)
        self.assertEqual(vp.prompt_words({"voice_persona_en": "低沉"}), "")
        self.assertEqual(vp.prompt_words({}), "")
        self.assertLessEqual(len(vp.prompt_words({"voice_persona_en": "rough " * 80})), 160)


class CastingTest(unittest.TestCase):
    def test_rank_prefers_persona_voices(self):
        matron = vp.rank_voices(vp.traits(MATRON), CATALOG, gender="female", language="zh", age="45-52", limit=20)
        self.assertIn(matron[0]["voice_id"], {"v-queen", "v-crone"})
        ids = [r["voice_id"] for r in matron]
        self.assertLess(ids.index("v-queen"), ids.index("v-heroine"))
        self.assertLess(ids.index("v-crone"), ids.index("v-bubbly"))
        self.assertLess(ids.index("v-crone"), ids.index("v-cantonese"))  # a dialect voice only when asked for
        self.assertNotIn("v-man", ids)  # gender
        girl = vp.rank_voices(vp.traits(GIRL), CATALOG, gender="female", language="zh", age="12-13")
        self.assertEqual(girl[0]["voice_id"], "v-lin")
        bubbly = vp.score_voice(vp.traits(GIRL), CATALOG[1], age="12-13")
        self.assertIn("bright", bubbly["against"])

    def test_plan_recasts_only_free_unlocked_contradicting_voices(self):
        plan = vp.plan_persona_casting(entities(), catalog_voices(), provider_catalog=CATALOG, language="zh")
        rows = {r["character_id"]: r for r in plan["rows"]}
        self.assertEqual(rows["CHAR-LIUMAMA"]["status"], "RECAST")
        self.assertIn(rows["CHAR-LIUMAMA"]["recast"]["to_voice_id"], {"v-queen", "v-crone"})
        self.assertEqual(rows["CHAR-CHUNXING"]["status"], "RECAST")
        self.assertEqual(rows["CHAR-CHUNXING"]["recast"]["to_voice_id"], "v-lin")
        self.assertNotIn("CHAR-ASHI", rows)  # no persona: untouched
        self.assertEqual(len({r["to_voice_id"] for r in plan["recasts"]}), 2)  # never the same voice twice
        locked = vp.plan_persona_casting(entities(), catalog_voices(), provider_catalog=CATALOG,
                                         locked_keys=["liumama"], generated_keys=["chunxing"])
        rows = {r["character_id"]: r for r in locked["rows"]}
        self.assertTrue(rows["CHAR-LIUMAMA"]["status"].endswith("KEPT_LOCKED"))
        self.assertTrue(rows["CHAR-CHUNXING"]["status"].endswith("KEPT_REFERENCE_ALREADY_GENERATED"))
        self.assertEqual(locked["recasts"], [])
        host = vp.plan_persona_casting(entities(), catalog_voices(), provider_catalog=CATALOG,
                                       host_ids=["CHAR-LIUMAMA"])
        rows = {r["character_id"]: r for r in host["rows"]}
        self.assertTrue(rows["CHAR-LIUMAMA"]["status"].endswith("KEPT_ROAN_HOST"))

    def test_a_fitting_voice_is_kept(self):
        voices = catalog_voices()
        voices["liumama"] = {"voice_id": "v-crone", "voice_name": "市井王婆", "voice_gender": "female"}
        plan = vp.plan_persona_casting(entities()[:1], voices, provider_catalog=CATALOG)
        self.assertEqual(plan["rows"][0]["status"], "OK")
        self.assertEqual(plan["recasts"], [])

    def test_provider_catalog_keeps_the_description(self):
        rows = [{"voice_id": "v1", "name": "市井王婆", "style": "尖厉", "gender": "female", "age": "elderly",
                 "language": "zh", "prompt": "老年女性声线，带明显沙哑"}, {"voice_id": "v2", "name": "x"}]
        with mock.patch.object(sap, "_get", return_value={"data": rows}):
            got = sap.list_speech_voices()["voices"]
        self.assertEqual(got[0]["description"], "老年女性声线，带明显沙哑")
        self.assertNotIn("description", got[1])


class PromptTest(unittest.TestCase):
    def unit(self):
        return {"character_entities": [
            {"character_id": "M", "gender": "女", "apparent_age_range": "45-52", "voice_persona": MATRON,
             "voice_persona_en": "low, hoarse and rasping, slow and venomous, a sneer under every word"},
            {"character_id": "G", "gender": "女", "apparent_age_range": "12-13"}]}

    def test_chunk_voice_words_carry_the_persona(self):
        with mock.patch.object(vp, "host_character_ids", return_value=set()):
            self.assertEqual(hc.voice_words(self.unit(), "M"),
                             "a 45-to-52-year-old woman's voice, low, hoarse and rasping, slow and venomous, "
                             "a sneer under every word")
            self.assertEqual(hc.voice_words(self.unit(), "G"), "a 12-to-13-year-old girl's voice")
            self.assertIn("venomous", v2.speaker_voice_persona(self.unit(), "M"))

    def test_line_delivery_led_by_the_persona_attitude(self):
        m = self.unit()["character_entities"][0]
        self.assertEqual(vp.with_attitude("Delivery: Speaks lightly and quickly.", m),
                         "Delivery: Venomous, a sneer in the voice, cold; speaks lightly and quickly.")
        # already said by the line's own direction: not repeated
        self.assertEqual(vp.with_attitude("Delivery: A cold sneer, low.", m), "Delivery: A cold sneer, low.")
        girl = {"voice_persona": GIRL}
        self.assertTrue(vp.with_attitude("", girl).startswith("Delivery: Tearful and frightened"))
        self.assertEqual(vp.with_attitude("Delivery: Calm.", {}), "Delivery: Calm.")
        unit = self.unit()
        self.assertIn("Venomous", v2.speaker_attitude_delivery(unit, "M", "Delivery: Slow."))
        self.assertEqual(v2.speaker_attitude_delivery(unit, "G", "Delivery: Slow."), "Delivery: Slow.")

    def test_roan_host_keeps_own_timbre(self):
        with mock.patch.object(vp, "host_character_ids", return_value={"M"}):
            self.assertEqual(hc.voice_words(self.unit(), "M"), "a 45-to-52-year-old woman's voice")
            self.assertEqual(v2.speaker_voice_persona(self.unit(), "M"), "")


class CompileTest(unittest.TestCase):
    def test_card_persona_reaches_the_entity_with_an_english_twin(self):
        card = {"characters": [{"id": "CHAR-LIUMAMA", "name": "刘嬷嬷", "voice": "官话硬", "verbal_habit": "按府规",
                                "voice_persona": MATRON}]}
        row = {"name": "刘嬷嬷", "gender": "女", "age": "45-52"}
        e = sc._character_entity("CHAR-LIUMAMA", row, card)
        self.assertEqual(e["voice_persona"], MATRON)
        tr = sc.Translations({}, fallback=False)
        sc.persona_en([e], tr)
        self.assertNotIn("voice_persona_en", e)  # asks the translator first
        self.assertEqual([r["field"] for r in tr.requests.values()], ["voice_persona"])
        tr = sc.Translations({"rows": {sc.en_key("voice_persona", MATRON): "low and venomous"}})
        sc.persona_en([e], tr)
        self.assertEqual(e["voice_persona_en"], "low and venomous")
        e2 = sc._character_entity("CHAR-LIUMAMA", row, card)
        sc.persona_en([e2], sc.Translations({}, fallback=True))
        self.assertIn("venomous", e2["voice_persona_en"])  # the compiler's own words when the translator is late
        # the episode's CAST_PROPS row refines the bible
        e3 = sc._character_entity("CHAR-LIUMAMA", {**row, "voice_persona_en": "icy"}, card)
        self.assertEqual(e3["voice_persona_en"], "icy")
        block = sc._series_card_block({"characters": card["characters"]})
        self.assertEqual(block["characters"][0].get("voice_persona"), MATRON)

    def test_writer_and_planner_ask_for_it(self):
        brief = osw.system_prompt(Path(osw.__file__).resolve().parents[4])
        self.assertIn("voice_persona_en", brief)
        self.assertIn("哭腔", brief)
        self.assertIn("voice_notes", ap.PLANNER_SYSTEM)
        md = ap.entry_markdown({"episode": "E01", "voice_notes": [{"who": "春杏", "persona": GIRL,
                                                                   "moment": "一开口就带哭腔"}]})
        self.assertIn("人物声音：春杏", md)


if __name__ == "__main__":
    unittest.main()
