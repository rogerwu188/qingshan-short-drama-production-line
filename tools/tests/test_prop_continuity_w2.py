"""Five general continuity fixes found in the 2026-12-15 read-only audits (offline, real strings from the audits).

* DIRECTOR_TWO_SHOT_OTS_CLEANUP -- US cartoon "Ransom of Red Chief" E01 VU-009 35.8 s / VU-017 71.5 s: the same
  person twice in frame (a TWO decision kept the over-the-shoulder residue).
* EXTERIOR_LOCATION_STILL_V1 -- same cartoon: the cave on a town street (78.7 s), Dorset Lane still drawn as a room.
* OPTIONAL_GARMENT_RESOLVED_V1 -- same cartoon 64.7-78.7 s: Sam's "软边礼帽不常戴" hat on / off / on / off.
* WARDROBE_NOT_LEDGER_PROP_V1 -- El hombre de España E01 ~60-66 s: two pens at once.
* PROP_TEXT_NOT_CAPTION_DRIFT_V1 -- El hombre de España E01 VU-003 42-43 s: the note's handwriting 「Ri315」 held the
  release as SUBTITLE_DRIFT.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import build_keyframe_manifest as bkm  # noqa: E402
import build_nalu_preproduction as bp  # noqa: E402
import director_pass as dp  # noqa: E402
import final_fix_round as ffr  # noqa: E402
import processing_artifact_check as pac  # noqa: E402
import scene_location_still as sls  # noqa: E402
from tools import h3_provider_prompt_renderer as rend  # noqa: E402
from tools import h3_scene_chunk as hsc  # noqa: E402
from tools import wardrobe_text as wt  # noqa: E402

# --------------------------------------------------------------------------- real strings (audit evidence)
SAM_ZH = "灰褐色旧西装外套，袖口磨亮，深色吊带裤，白衬衫领口发黄，软边礼帽不常戴"
SAM_EN_A = ("a worn gray-brown suit jacket with shiny cuffs, dark suspender trousers, white shirt with a yellowed "
            "collar, and a soft-brimmed fedora that he seldom wears.")
SAM_EN_B = ("an old gray-brown suit jacket with shiny worn cuffs, dark suspender trousers, a white shirt with a "
            "yellowed collar, and a soft-brimmed hat he seldom wears")
MINSU_ZH = "浅米色亚麻衬衫（下摆散着）、深灰西裤、深棕色皮鞋，胸前口袋插一支黑笔"
MINSU_EN = ("Light beige linen shirt worn untucked, dark gray suit trousers, dark brown leather shoes, and a black pen "
            "in the chest pocket.")
PEN_ROW = {"prop_id": "PROP-PEN", "name": "笔", "what_en": "A black, thin barreled ballpoint pen with a metal clip.",
           "name_en": "black, thin barreled ballpoint pen with a metal clip",
           "start": {"place": "Minsu.衬衫口袋", "place_en": "In Choi Minsu's shirt pocket."}}
NOTE_CARD = {"name": "便签", "description": "一张米白色酒店便签，只有蓝色 HOTEL 1898 印刷抬头；起初无手写内容，Seongsil落笔后才"
                                         "出现假名 Lee Tae-ri、Hotel 1898 和房号315",
             "description_en": "a cream hotel notepad sheet with a blue printed HOTEL 1898 letterhead; after Seongsil "
                               "writes, the fake name Lee Tae-ri, Hotel 1898 and room 315 appear",
             "used_in_shot_ids": ["E01-S02-06"]}
HILL_EN = "a gravel and dry-grass path climbing a wooded hill two miles outside town"


# --------------------------------------------------------------------------- 1. DIRECTOR_TWO_SHOT_OTS_CLEANUP
def ots_shot() -> dict:
    """E01-S01-09 before the director: CLOSE_UP / OTS, Bill over the shoulder, Johnny reacting in frame."""
    return {"shot_id": "E01-S01-09", "shot_size": "CLOSE_UP", "camera": "CLOSE_UP／MEDIUM，固定机位，过肩Bill Driscoll",
            "prompt_spec": {
                "dialogue": "Sam：He says he's Red Chief.",
                "role_semantic_disambiguation": {"dialogue_speaker_id": "CHAR-SAM",
                                                 "dialogue_listener_id": "CHAR-BILL"},
                "cast": [{"character_id": "CHAR-SAM", "character": "Sam", "face_visibility": "FRONT_FACE_VISIBLE"},
                         {"character_id": "CHAR-BILL", "character": "Bill Driscoll",
                          "face_visibility": "BACK_AND_SHOULDERS_ONLY"}],
                "camera_plan": {"shot_scale": "CLOSE_UP",
                                "start_framing": "Sam正面胸像，Bill Driscoll的后脑与肩在前景虚化",
                                "end_framing": "Sam抬眼，Bill Driscoll的后脑与肩在前景虚化"}}}


class DirectorTwoShotCleanupTest(unittest.TestCase):
    def test_plain_two_decision_clears_over_the_shoulder_residue(self):
        shot, applied = ots_shot(), []
        dp._set_grammar({}, shot, dp.MCU, "TWO", "the listener reacts in frame: front/back two-shot", applied)
        spec = shot["prompt_spec"]
        self.assertEqual(spec["director"]["shot_grammar"]["framing"], "TWO")
        self.assertEqual(spec["director"]["shot_grammar"]["original"]["framing"], "OTS")
        self.assertIn("SHOT_GRAMMAR:E01-S01-09:CLOSE_UP/OTS->MEDIUM_CLOSE_UP/TWO", applied)
        self.assertNotIn("过肩", shot["camera"])
        self.assertNotIn("后脑与肩", spec["camera_plan"]["start_framing"])
        self.assertNotIn("后脑与肩", spec["camera_plan"]["end_framing"])
        self.assertEqual(dp._cast_row(shot, "CHAR-BILL")["face_visibility"], dp.TWO_SHOT_LISTENER)
        self.assertEqual(dp.render_kind(shot), "TWO")
        self.assertEqual(bkm.ots_listener_lines(spec), [])

    def test_writer_chosen_listener_framing_is_kept(self):
        shot = ots_shot()
        dp._cast_row(shot, "CHAR-BILL")["face_visibility"] = "THREE_QUARTER_BUST"
        dp._set_grammar({}, shot, dp.MS, "TWO", "two-shot", [])
        self.assertEqual(dp._cast_row(shot, "CHAR-BILL")["face_visibility"], "THREE_QUARTER_BUST")

    def test_ots_decision_unchanged(self):
        shot = ots_shot()
        dp._set_grammar({}, shot, dp.MCU, "OTS", "dialogue MCU", [])
        self.assertIn("过肩Bill Driscoll", shot["camera"])
        self.assertTrue(bkm.ots_listener_lines(shot["prompt_spec"]))

    def test_keyframe_and_renderer_never_emit_ots_for_a_final_two(self):
        spec = ots_shot()["prompt_spec"]          # residue left on purpose: the defensive guards alone
        spec["director"] = {"shot_grammar": {"framing": "TWO", "original": {"framing": "OTS"}}}
        spec["cast"][1]["face_visibility"] = "OTS_LISTENER"
        self.assertEqual(bkm.ots_listener_lines(spec), [])
        self.assertTrue(rend.final_framing_two(spec))
        unit = {"ordered_prompt_specs": [spec]}
        plan = {"beats": [{"dialogue": "Sam：He says he's Red Chief."}]}
        rows = rend.beat_visibility_scopes(unit, plan)
        self.assertFalse([r for r in rows[0] if r["part"] == rend.OTS_PART])
        spec["director"]["shot_grammar"]["framing"] = "OTS_LISTENER"
        rows = rend.beat_visibility_scopes(unit, plan)
        self.assertTrue([r for r in rows[0] if r["part"] == rend.OTS_PART])


# --------------------------------------------------------------------------- 2. EXTERIOR_LOCATION_STILL_V1
VCC = {"production_design": "小镇木板人行道、砖砌店面、马车与煤气路灯"}


class ExteriorLocationStillTest(unittest.TestCase):
    def test_exterior_by_own_words_not_id_suffix(self):
        space = {"location": "LOC-HILL-PATH", "location_en": HILL_EN}
        self.assertTrue(bp.location_is_exterior("LOC-HILL-PATH", space))
        mats = bp.location_materials("LOC-HILL-PATH", VCC, ["碎石小径"], ["山坡"], space)
        self.assertEqual(mats, ["碎石小径的真实材质", "山坡的真实材质"])
        self.assertNotIn("砖砌店面", "".join(mats))

    def test_interior_and_unknown_unchanged(self):
        self.assertFalse(bp.location_is_exterior("LOC-PARLOR", {"location_en": "the Dorset parlor room"}))
        self.assertEqual(bp.location_materials("HALL-INT", VCC, ["木门"], ["大厅"]),
                         ["小镇木板人行道", "砖砌店面", "马车与煤气路灯"])
        self.assertTrue(bp.location_is_exterior("FOREST-EXT", None))
        # an authored kind decides
        self.assertFalse(bp.location_is_exterior("LOC-X", {"location_kind": "INTERIOR", "location_en": HILL_EN}))
        self.assertTrue(bp.location_is_exterior("LOC-X", {"location_kind": "EXTERIOR"}))

    def test_still_prompt_open_place_has_no_room(self):
        spec = {"space": {"location": "LOC-HILL-PATH", "location_en": HILL_EN},
                "scene_state": {"time": "黄昏", "ambient_life": {"first_frame_state": "首帧山路已在黄昏之中"}},
                "visual_design": {"material_detail": ["小镇木板人行道", "砖砌店面"]}}
        self.assertEqual(sls._open_kind([spec]), "OUTDOOR")
        zh = sls._place_zh([spec])
        self.assertNotIn("砖砌店面", zh)
        self.assertIn("场景起始状态", zh)
        prompt = sls.first_still_prompt({"location_id": "LOC-HILL-PATH", "location_words": HILL_EN,
                                         "place_zh": zh, "open_place": "OUTDOOR"})
        self.assertNotIn("whole room", prompt)
        self.assertNotIn("doors and windows", prompt)
        self.assertIn("the sky", prompt)
        self.assertIn(HILL_EN, prompt)

    def test_still_prompt_room_unchanged(self):
        spec = {"space": {"location": "LOC-PARLOR", "location_en": "the Dorset family parlor room"},
                "visual_design": {"material_detail": ["胡桃木护墙板"]}}
        self.assertEqual(sls._open_kind([spec]), "")
        self.assertIn("材质细节：胡桃木护墙板", sls._place_zh([spec]))
        prompt = sls.first_still_prompt({"location_id": "LOC-PARLOR", "location_words": "parlor"})
        self.assertIn("showing the whole room -- its walls, floor, doors and windows", prompt)

    def test_vehicle_interior_is_no_room_and_no_sky(self):
        spec = {"space": {"location": "LOC-MINSU-CAR",
                          "location_en": "interior front bench of a wine-red 1960s two-door classic car"}}
        self.assertEqual(sls._open_kind([spec]), "VEHICLE")
        prompt = sls.first_still_prompt({"location_id": "LOC-MINSU-CAR", "location_words": "car",
                                         "open_place": "VEHICLE"})
        self.assertNotIn("whole room", prompt)


# --------------------------------------------------------------------------- 3. OPTIONAL_GARMENT_RESOLVED_V1
class OptionalGarmentTest(unittest.TestCase):
    def test_zh_seldom_worn_hat_is_resolved_off(self):
        out = wt.resolve_optional_garments_zh(SAM_ZH)
        self.assertNotIn("不常戴", out)
        self.assertTrue(out.endswith("不戴软边礼帽"), out)
        self.assertIn("白衬衫领口发黄", out)
        self.assertEqual(wt.resolve_optional_garments_zh("青布长衫，偶尔戴一顶草帽"), "青布长衫，不戴草帽")

    def test_en_both_renderings_resolve_the_same(self):
        for text in (SAM_EN_A, SAM_EN_B):
            out = wt.resolve_optional_garments_en(text)
            self.assertNotIn("seldom", out)
            self.assertIn("yellowed collar", out)
            self.assertRegex(out, r"no (?:fedora|hat)$")
        self.assertEqual(wt.resolve_optional_garments_en("a gray coat, sometimes a scarf"), "a gray coat, no scarf")

    def test_kept_when_the_shot_puts_it_on(self):
        self.assertIn("软边礼帽不常戴", wt.resolve_optional_garments_zh(SAM_ZH, "Sam戴上软边礼帽走出门"))
        self.assertIn("seldom wears", wt.resolve_optional_garments_en(SAM_EN_B, "Sam puts on his hat"))

    def test_plain_wardrobe_untouched(self):
        for text in ("a hat with a ribbon, sometimes tilted", "黑色长衫，腰间麻绳"):
            self.assertEqual(wt.resolve_optional_garments_en(text) if text.isascii()
                             else wt.resolve_optional_garments_zh(text), text)

    def test_h3_subject_and_keyframe_lock_use_it(self):
        self.assertNotIn("seldom", hsc.wardrobe_without_held(SAM_EN_A))
        self.assertIn("seldom", hsc.wardrobe_without_held(SAM_EN_A, (), "Sam puts on his fedora"))
        self.assertTrue(wt.clean_costume_zh(SAM_ZH).endswith("不戴软边礼帽"))


# --------------------------------------------------------------------------- 4. WARDROBE_NOT_LEDGER_PROP_V1
class WardrobeNotLedgerPropTest(unittest.TestCase):
    def test_h3_costume_drops_the_ledger_pen(self):
        spec = {"continuity": {"props": [PEN_ROW]}}
        names = hsc.costume_prop_names([spec])
        out = hsc.wardrobe_without_held(MINSU_EN, names)
        self.assertNotIn("pen", out)
        self.assertEqual(out, "Light beige linen shirt worn untucked, dark gray suit trousers, dark brown leather shoes")
        self.assertEqual(hsc.wardrobe_without_held(MINSU_EN).rstrip("."), MINSU_EN.rstrip("."))  # no ledger: kept

    def test_keyframe_costume_drops_the_ledger_pen(self):
        spec = {"props": [{"prop": "笔", "prop_id": "PROP-PEN", "place": "Minsu.衬衫口袋"}],
                "continuity": {"props": [PEN_ROW]}}
        names = bkm.costume_prop_names_zh(spec)
        self.assertIn("笔", names)
        self.assertEqual(wt.clean_costume_zh(MINSU_ZH, prop_names=names), "浅米色亚麻衬衫（下摆散着）、深灰西裤、深棕色皮鞋")
        # a one-character name never cuts a word that merely contains it
        self.assertEqual(wt.strip_ledger_props_zh("笔挺的深灰西装，深棕色皮鞋", ["笔"]), "笔挺的深灰西装，深棕色皮鞋")

    def test_worn_prop_stays_in_the_look(self):
        mask = {"prop_id": "PROP-MASK", "name": "面具", "name_en": "bronze mask"}
        spec = {"continuity": {"props": [mask], "state": {"start": {"props": {"PROP-MASK": {"place": "Luo.脸"}}}}}}
        self.assertEqual(hsc.costume_prop_names([spec]), [])
        self.assertEqual(bkm.costume_prop_names_zh(spec), [])


# --------------------------------------------------------------------------- 5. PROP_TEXT_NOT_CAPTION_DRIFT_V1
def drifting_reads(text: str, y: float) -> list[tuple]:
    """Five 4 fps reads of one text moving 22 px sideways (720 w) -- the VU-003 note in her hand."""
    return [(42.0 + 0.25 * k, text, 0.40 + 0.0061 * k, y - 0.01, 0.52 + 0.0061 * k, y + 0.01) for k in range(5)]


class PropTextDriftTest(unittest.TestCase):
    def test_ledger_written_text_is_prop_text(self):
        props = pac.ledger_prop_texts({"props": {"reference_cards": [NOTE_CARD, {"name": "笔",
                                                                                 "description": "黑色细杆圆珠笔"}]}})
        self.assertEqual(len(props), 1)
        runs = pac.drift_runs(drifting_reads("Ri315", 0.78), prop_texts=props,
                              line_text="Seongsil：Lee Tae-ri. Hotel 1898.", caption_band=(0.655, 0.90))
        self.assertEqual(len(runs), 1)
        self.assertGreaterEqual(runs[0]["drift_px"], 7.2)
        self.assertEqual(runs[0]["prop_text"], pac.PROP_TEXT_LEDGER)

    def test_our_line_in_the_band_stays_a_caption_drift(self):
        runs = pac.drift_runs(drifting_reads("Lee Tae-ri", 0.78), prop_texts=[NOTE_CARD["description"]],
                              line_text="Seongsil：Me llamo Lee Tae-ri.", caption_band=(0.655, 0.90))
        self.assertNotIn("prop_text", runs[0])
        self.assertNotIn("prop_text", pac.drift_runs(drifting_reads("Ri315", 0.78))[0])  # no evidence: unchanged

    def test_outside_our_caption_rows_is_prop_text(self):
        runs = pac.drift_runs(drifting_reads("ZAPATERIA", 0.60), caption_band=(0.655, 0.90))
        self.assertEqual(runs[0]["prop_text"], pac.PROP_TEXT_OUTSIDE_BAND)

    def test_final_fix_records_it_instead_of_holding(self):
        rows = pac.rows({"segments": [{"unit_id": "E01-VU-003", "output_start": 40.0, "output_end": 46.0}],
                         "derived_units": []},
                        [{"start": 42.0, "end": 43.25, "text": "Ri315", "drift_px": 22.0,
                          "prop_text": pac.PROP_TEXT_LEDGER}])
        self.assertEqual(rows[0]["prop_text"], pac.PROP_TEXT_LEDGER)
        findings = ffr.processing_artifact_findings(rows)
        self.assertEqual(len(findings), 1)
        f = {**findings[0], "kind": "BURNED_TEXT"}
        self.assertFalse(f["trigger"])
        self.assertEqual(f["text_class"], ffr.PROP_TEXT)
        self.assertTrue(ffr.not_a_caption_burn(f))
        self.assertIsNone(ffr.owner_redo_reason(f, sheen_confirmed=False))
        # a caption drift (no prop evidence) keeps the owner's drift redo
        plain = ffr.processing_artifact_findings([{**rows[0], "prop_text": None}])[0]
        self.assertEqual(ffr.owner_redo_reason({**plain, "kind": "BURNED_TEXT"}, sheen_confirmed=False),
                         "DRIFTING_TEXT")

    def test_burn_sentence_is_caption_only_for_a_writing_prop(self):
        name = ffr.prop_writing_name([{"name": "笔", "description": "黑色细杆圆珠笔，金属笔夹"}, NOTE_CARD])
        self.assertEqual(name, "cream hotel notepad sheet")
        for retry in (0, 1, 2, 3):
            text = ffr.redo_sentence(["BURNED_TEXT"], burn_retry=retry, prop_writing=name)
            self.assertNotIn("Nothing is written anywhere", text)
            self.assertNotIn("of any kind", text)
            self.assertIn("cream hotel notepad sheet", text)
            self.assertNotRegex(text, r"\d")
        self.assertEqual(len({ffr.burn_retry_sentence(i, name) for i in range(4)}), 4)
        self.assertEqual(ffr.redo_sentence(["BURNED_TEXT"]), ffr.SENTENCES["BURNED_TEXT"])  # no writing prop
        self.assertEqual(ffr.prop_writing_name([{"name": "笔", "description": "黑色细杆圆珠笔"}]), "")


if __name__ == "__main__":
    unittest.main()
