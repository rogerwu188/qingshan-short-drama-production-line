"""HERO_PROP_PLATE_V1 (Mac line L02 E03, owner review 2026-12-09): the heroine's folding fan (玉骨扇) changed design four
times across the H3 units of one sword fight -- signature weapons and masks had no reference picture.  A hero prop
(a series character's held / worn weapon or mask, used in >= 2 shots, <= 2 per character) gets an OPTIONAL people-free
prop card in S3, the SCENE_CHUNK units where it is held get the card only in a free picture slot (faces, creature and
room keep priority, <= 5), and the prompt names it from its picture with its state.

Fixtures: the real L02 E02 editorial / exchange unit (tools/tests/fixtures/h3_movement_l02_e02) and the real prop
reference cards of the L02 / L01 / L03 generation contracts (copied below).
"""
from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parents[2]
for _p in (_ROOT / "lines" / "nalu" / "runtime" / "tools", _ROOT / "tools", _ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import hero_props as hp  # noqa: E402
from tools import h3_scene_chunk as hc  # noqa: E402
from tools.tests import test_h3_movement_exchange as mx  # noqa: E402


def card(pid, name, owner, hand, uses, desc_en="", **extra):
    return {"entity_id": pid, "name": name, "owner_id": owner, "hand": hand, "description_en": desc_en,
            "used_in_shot_ids": [f"E03-S01-{i:02d}" for i in range(1, uses + 1)], **extra}


# real reference cards (L02 E03 / L01 E01, E02 / L03 E02 generation contracts)
L02_E03 = [
    card("PROP-YUGUSHAN", "玉骨扇", "CHAR-SUCHANGJIN", "右手", 7,
         "A closed folding fan with white jade ribs, very fine silver threads wound between the ribs, and a concealed "
         "clasp at the fan rivet."),
    card("PROP-GUIMIAN", "鬼面", "CHAR-SUCHANGJIN", "脸", 7,
         "A silver-black fanged ghost mask exposing only both eyes, with a thin tie knotted behind the head."),
    card("PROP-JIAN-LUJINGYE", "长剑", "CHAR-LUJINGYE", "右手", 12,
         "A narrow straight sword with a black sheath, a shallow groove along the blade's spine."),
]
L01_E01 = [
    card("PROP-BANJIAN", "断剑", "CHAR-SHANGYUJIN", "右手", 2, "A broken sword with a chipped section"),
    card("PROP-WANDAO", "弯刀", "CHAR-ZHUISHA-TOUMU", "右手", 2, "a narrow bladed short curved sword"),
    card("PROP-JIUWAN", "酒碗", "CHAR-LINGYAO", "右手", 2, "A coarse pottery wine bowl with a chip in its rim"),
    card("PROP-DUANYU", "断裂旧玉", "CHAR-SHANGYUJIN", "腰带", 1, "Half of an old broken jade piece"),
    card("PROP-OPEN-LAMP", "无罩敞口油盏", "木桌", "木桌", 1, "A shallow pottery oil lamp with an open top"),
    card("PROP-CANTU", "禁地残图", "CHAR-JIUSI-MOXIU", "右手", 2, "half of an old leather map with charred edges"),
    card("PROP-BAITAO-SWORD", "白桃佩剑", "CHAR-BAITAODIJI", "右手", 1, "A celestial long sword"),
    card("PROP-BLACK-JIAOLONG", "小黑蛟龙", "CHAR-SHANGYUJIN", "地面", 3, "a small black dragon", kind="CREATURE"),
]
L03_E02 = [
    card("PROP-KNIFE", "knife", "CHAR-GRAZIANA", "腰带", 1, "A slender throwing knife"),
    card("PROP-GRAZ-GUN", "graz_gun", "CHAR-GRAZIANA", "左小腿", 1, "A compact black handgun."),
    card("PROP-CRUSHER-GUN", "crusher_gun", "CHAR-CRUSHER", "右手", 1, "A black semiautomatic handgun"),
]


def ids(cards):
    return [c["entity_id"] for c in hp.hero_prop_cards({"props": {"reference_cards": cards}})]


class Selection(unittest.TestCase):
    def test_real_lines(self) -> None:
        self.assertEqual(ids(L02_E03), ["PROP-YUGUSHAN", "PROP-GUIMIAN", "PROP-JIAN-LUJINGYE"])
        # weapons only: never the wine bowl, the map, the lamp, a belt jade, a creature, a 1-shot sword
        self.assertEqual(ids(L01_E01), ["PROP-BANJIAN", "PROP-WANDAO"])
        self.assertEqual(ids(L03_E02), [])  # every gun / knife is in one shot only

    def test_two_per_character_most_used(self) -> None:
        extra = card("PROP-SU-DAGGER", "匕首", "CHAR-SUCHANGJIN", "左手", 3, "a short dagger")
        self.assertEqual(ids(L02_E03 + [extra]), ["PROP-YUGUSHAN", "PROP-GUIMIAN", "PROP-JIAN-LUJINGYE"])
        busy = copy.deepcopy(extra)
        busy["used_in_shot_ids"] = [f"X{i}" for i in range(9)]
        self.assertEqual(ids(L02_E03 + [busy]), ["PROP-YUGUSHAN", "PROP-JIAN-LUJINGYE", "PROP-SU-DAGGER"])

    def test_english_names(self) -> None:
        gun = card("PROP-LOKI-GUN", "loki_gun", "CHAR-LOKI", "right hand", 2, "A black semi-automatic pistol")
        self.assertTrue(hp.is_hero_prop_card(gun))
        cup = card("PROP-GLASS", "glass", "CHAR-G", "左手", 4, "A thick-bottomed whiskey glass with a sword engraving")
        self.assertFalse(hp.is_hero_prop_card(cup))  # the head noun decides, not a word in the description


class ChunkRanking(unittest.TestCase):
    def test_real_editorial(self) -> None:
        shots = {s["shot_id"]: s for s in mx.editorial_shots()}
        hero = ["PROP-YUGUSHAN", "PROP-GUIMIAN", "PROP-JIAN-LUJINGYE"]
        rows = [shots["E02-S01-08"]]  # both hold their weapon in the shot
        order = hp.chunk_hero_props(rows, hero, ["CHAR-LUJINGYE", "CHAR-SUCHANGJIN"])
        self.assertEqual(order[0], "PROP-JIAN-LUJINGYE")  # the actor's weapon first
        order = hp.chunk_hero_props(rows, hero, ["CHAR-SUCHANGJIN", "CHAR-LUJINGYE"])
        self.assertEqual(order[0], "PROP-YUGUSHAN")
        self.assertEqual(hp.chunk_hero_props(rows, [], ["CHAR-SUCHANGJIN"]), [])


class ExchangePrompt(unittest.TestCase):
    def test_fan_picture_is_named_with_state(self) -> None:
        row = next(r for r in mx.rows() if r.get(hc.EXCHANGE_FIELD))
        unit, english = mx.exchange_unit(row)
        unit["reference_images"].insert(3, {"role": "PROP_REFERENCE", "entity_id": "PROP-YUGUSHAN",
                                            "path": "E03_PROP-YUGUSHAN_tsk.png"})
        unit["scene_chunk"]["prop_states"] = {"PROP-YUGUSHAN": "open"}
        text, _ = hc.render_unit(unit, {"unit_id": "E02-VU-X"}, english, [])
        self.assertRegex(text, r"The folding fan( with white jade ribs)? from <Picture 4>: the same design, colour "
                               r"and size in every frame, fully open here\.")
        self.assertIn("<Picture 5>", text)  # the room moved one slot on
        self.assertNotIn("PROP-YUGUSHAN", text)
        self.assertLessEqual(len(text), hc.EXCHANGE_PROMPT_MAX + hc.COVERAGE_CAMERA_MAX_EXTRA)

    def test_without_card_unchanged(self) -> None:
        row = next(r for r in mx.rows() if r.get(hc.EXCHANGE_FIELD))
        unit, english = mx.exchange_unit(row)
        text, _ = hc.render_unit(unit, {"unit_id": "E02-VU-X"}, english, [])
        self.assertNotIn("the same design, colour and size", text)


class AttachSlots(unittest.TestCase):
    """build_nalu_preproduction._append_hero_prop_plates on the real L02 E02 editorial: a 2-face chunk has one free
    slot (start + 2 faces + room = 4 of 5), a 3-face chunk none, a missing card attaches nothing."""

    def setUp(self) -> None:
        import build_nalu_preproduction as bp  # noqa: PLC0415
        self.bp = bp
        self.editorial = {"shots": mx.editorial_shots()}

    def run_attach(self, shot_ids, *, locked=("PROP-YUGUSHAN", "PROP-JIAN-LUJINGYE"), extra_people=(),
                   exchange=True):
        editorial = copy.deepcopy(self.editorial)
        for s in editorial["shots"]:
            if s["shot_id"] in shot_ids:
                s["prompt_spec"]["cast"] += [{"character_id": c, "character": c} for c in extra_people]
        unit = {"unit_id": "VU-1", "reference_image_paths": ["start.png", "a.png", "b.png"],
                "reference_entity_bindings": [None, {"entity_id": "CHAR-A"}, {"entity_id": "CHAR-B"}],
                "anchor_count_decision": {"anchor_roles": ["START", "ID", "ID"]}}
        plan = {"units": [{"unit_id": "VU-1", "h3_unit_model": "SCENE_CHUNK", "editorial_shot_ids": list(shot_ids),
                           "scene_chunk": {"shot_ids": list(shot_ids), "movement_exchange": exchange}}]}
        anchor = {"units": [unit]}
        hero = ["PROP-YUGUSHAN", "PROP-GUIMIAN", "PROP-JIAN-LUJINGYE"]
        plate = lambda pid, episode: Path(f"/cards/{pid}.png") if pid in locked else None  # noqa: E731
        with mock.patch.object(self.bp, "_hero_prop_ids", return_value=hero), \
                mock.patch.object(self.bp, "_hero_prop_plate", side_effect=plate), \
                mock.patch.object(self.bp, "_locked_prop_plate", side_effect=plate):
            missing = self.bp.append_h3_prop_plates(anchor, plan, editorial, episode="E02")
        return unit, missing

    def test_two_faces_one_card(self) -> None:
        unit, missing = self.run_attach(["E02-S01-08"])
        self.assertEqual(missing, [])
        self.assertEqual(len(unit.get("h3_hero_prop_cards") or []), 1)
        self.assertEqual(unit["reference_image_task_keys"][-1].split(":")[0], "PROP_PLATE")
        self.assertEqual(unit["anchor_count_decision"]["anchor_roles"][-1], self.bp.H3_PROP_PLATE_ROLE)
        self.assertEqual(unit["reference_entity_bindings"][-1]["entity_id"], unit["h3_hero_prop_cards"][0])

    def test_three_faces_no_slot(self) -> None:
        unit, _ = self.run_attach(["E02-S01-08"], extra_people=["CHAR-THIRD"])
        self.assertNotIn("h3_hero_prop_cards", unit)
        self.assertEqual(len(unit["reference_image_paths"]), 3)

    def test_no_locked_card_no_change(self) -> None:
        unit, _ = self.run_attach(["E02-S01-08"], locked=())
        self.assertNotIn("h3_hero_prop_cards", unit)
        self.assertEqual(unit["reference_image_paths"], ["start.png", "a.png", "b.png"])


class Requirements(unittest.TestCase):
    def test_card_prompt_is_people_free_product_shot(self) -> None:
        import build_episode_asset_requirements as ar  # noqa: PLC0415
        row = {"asset_id": "PROP-YUGUSHAN", "specification": {
            "canonical_name": "玉骨扇", "physical_function": hp.card_description(L02_E03[0]), hp.SPEC_FLAG: True}}
        body, _ = ar.prop_prompt(row, "STYLE")
        self.assertIn("产品图式", body)
        self.assertIn("无人物、无手", body)
        self.assertIn("white jade ribs", body)


if __name__ == "__main__":
    unittest.main()
