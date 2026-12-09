"""CREATURE_PLATE_V1 (Mac line L01 E02, 2026-12-09): a carded creature (CAST_PROPS kind CREATURE, the gate beast
"about three storeys tall") had no reference picture in its H3 units -- only CHAR-* faces were bound -- so H3
invented a different monster in every unit.  The creature card takes one picture slot (start + faces + creature +
room <= 5), it can be an exchange's actor or receiver, and the prompt names it by its English card name.

Fixture: the real L02 E02 exchange unit (tools/tests/fixtures/h3_movement_l02_e02) with the real L01 E02 creature
row (PROP-JINDI-SHOUMENSHOU) placed in its props.
"""
from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
for _p in (_ROOT / "lines" / "nalu" / "runtime" / "tools", _ROOT / "tools", _ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from tools import h3_scene_chunk as hc  # noqa: E402
from tools.tests import test_h3_movement_exchange as mx  # noqa: E402

BEAST = {"prop": "禁地守门魔物", "prop_id": "PROP-JINDI-SHOUMENSHOU", "entity_id": "PROP-JINDI-SHOUMENSHOU",
         "hand": "门楼前", "kind": "CREATURE",
         "creature_card": {"locomotion": "quadruped", "eye_color": "amber"},
         "description_en": ("a four-legged beast about three storeys tall, built like an armoured black rhinoceros "
                            "fused with a lion, its whole body plated with obsidian-hard black scales")}


def shot(sid: str, *, people=(), creature=True, actor="", target="") -> dict:
    return {"shot_id": sid, "prompt_spec": {
        "cast": [{"character_id": c, "character": c} for c in people],
        "props": [copy.deepcopy(BEAST)] if creature else [],
        "action": {"primary_action": "魔物旋身甩尾，尾端的骨锤横扫，砸在白桃帝姬胸口",
                   "initiator_entity_id": actor, "subject_id": "", "target_entity_id": target}}}


class Slot(unittest.TestCase):
    def test_creature_takes_one_face_slot(self) -> None:
        three = shot("S1", people=["CHAR-A", "CHAR-B", "CHAR-C"])
        self.assertEqual(hc.chunk_creatures([three]), ["PROP-JINDI-SHOUMENSHOU"])
        # CREATURE_FACE_SLOT_V1 (Mac line L01 E02 2026-12-09): start + 3 faces + the card = 5 pictures, no face lost
        self.assertEqual(hc.chunk_face_cap([three]), 3)
        self.assertEqual(hc.face_cap_with_creatures(2), 2)
        self.assertEqual(hc.chunk_face_cap([shot("S2", people=["CHAR-A"], creature=False)]), 3)

    def test_creature_is_actor_or_receiver(self) -> None:
        hit_by_beast = shot("S1", people=["CHAR-BAITAO"], actor="PROP-JINDI-SHOUMENSHOU", target="CHAR-BAITAO")
        self.assertEqual(hc.exchange_pair([hit_by_beast]), ["PROP-JINDI-SHOUMENSHOU", "CHAR-BAITAO"])
        whip = shot("S2", people=["CHAR-MO"], actor="CHAR-MO", target="PROP-JINDI-SHOUMENSHOU")
        whip["prompt_spec"]["action"]["subject_id"] = "CHAR-MO"
        self.assertEqual(hc.exchange_pair([whip]), ["CHAR-MO", "PROP-JINDI-SHOUMENSHOU"])

    def test_label(self) -> None:
        self.assertEqual(hc.creature_label(BEAST), "the four-legged beast")
        self.assertEqual(hc.creature_label({"english_name": "gate beast"}), "the gate beast")
        self.assertEqual(hc.creature_label({}), "the creature")


class ExchangePrompt(unittest.TestCase):
    def test_creature_picture_is_named(self) -> None:
        row = next(r for r in mx.rows() if r.get(hc.EXCHANGE_FIELD))
        unit, english = mx.exchange_unit(row)
        for spec in unit["ordered_prompt_specs"]:
            spec["props"] = list(spec.get("props") or []) + [copy.deepcopy(BEAST)]
        refs = unit["reference_images"]
        refs.insert(3, {"role": "PROP_REFERENCE", "entity_id": "PROP-JINDI-SHOUMENSHOU",
                        "path": "E02_PROP-JINDI-SHOUMENSHOU__CARD.png"})
        text, receipt = hc.render_unit(unit, {"unit_id": "E02-VU-X"}, english, [])
        self.assertIn("The four-legged beast (from <Picture 4>): one single creature", text)
        self.assertIn("<Picture 5>", text)  # the room moved one slot on
        self.assertNotIn("PROP-JINDI", text)
        self.assertLessEqual(len(text), hc.EXCHANGE_PROMPT_MAX + hc.COVERAGE_CAMERA_MAX_EXTRA)


if __name__ == "__main__":
    unittest.main()
