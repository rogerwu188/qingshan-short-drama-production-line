"""Mac line L03 E02 (2026-12-08) follow-ups to MOVEMENT_EXCHANGE_V1 / FACE_CAP_V1.

- vp_h3_cast_count counted "<Subject 4> is the room: ..." as a fourth face (3 people + the room FAILED).
- The tight exchange setting line was cut mid-word ("with a liquor cabinet besi", "in the foreground a").
- A gun only thrown / aimed got the muzzle-flash consequence of a shot.
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import prompt_batch_qa as qa  # noqa: E402
from tools import h3_scene_chunk as hc  # noqa: E402

FIXTURE = ROOT / "tools" / "tests" / "fixtures" / "h3_movement_l03_e02" / "E02-VU-006_SUBJECTS.txt"


class RoomIsNotAFaceTest(unittest.TestCase):
    def test_real_vu006_names_three_faces(self):
        text = FIXTURE.read_text(encoding="utf-8")
        self.assertEqual(len(re.findall(r"^<Subject \d+> is ", text, flags=re.M)), 4)  # 3 people + the room
        self.assertEqual(len(re.findall(qa.OFFICIAL_FACE_LINE, text, flags=re.M)), 3)

    def test_a_person_named_like_a_room_word_still_counts(self):
        self.assertTrue(re.match(qa.OFFICIAL_FACE_LINE, "<Subject 2> is Theroom Baker, whose face ..."))
        self.assertIsNone(re.match(qa.OFFICIAL_FACE_LINE, "<Subject 4> is the room: Club conference room."))


class SettingClipTest(unittest.TestCase):
    def test_clause_boundary(self):
        text = ("The club conference room centers on a long black lacquer table, with a liquor cabinet beside "
                "the door and red light through the gap")
        out = hc._clip_clause(text, 90)
        self.assertEqual(out, "The club conference room centers on a long black lacquer table")

    def test_word_boundary_drops_dangling_article(self):
        text = "Club conference room with the fixed objects at the center of the room in the foreground and the rest"
        out = hc._clip_clause(text, 90)
        self.assertLessEqual(len(out), 90)
        self.assertFalse(out.endswith((" a", " the", " and", " in")))
        self.assertTrue(text.startswith(out))
        self.assertIn(out.split(" ")[-1], text.split(" "))  # a whole word

    def test_short_text_unchanged(self):
        self.assertEqual(hc._clip_clause("Club conference room", 90), "Club conference room")


class FiredGunOnlyFlashesTest(unittest.TestCase):
    """L03 E02 VU-001: a gun flung across the room and aimed down the table is not a shot."""

    def test_aim_and_throw_hold_the_aim(self):
        zh = "Crusher 左手把一把手枪甩向桌首，Gunnar 单手接住，抬臂把枪口顺着长桌面压向桌尾"
        self.assertEqual(hc.kind_consequence("firearm", zh), hc.CONSEQUENCE_EN["firearm_aim"])
        self.assertNotIn("flash", hc.kind_consequence("firearm", "He levels the pistol at her chest"))

    def test_a_shot_flashes(self):
        for text in ("Graziana 从桌沿后站起来连开两枪", "枪响，子弹打进他右侧肋下", "she fires twice"):
            self.assertIn("muzzle flashes", hc.kind_consequence("firearm", text))

    def test_other_kinds_unchanged(self):
        self.assertEqual(hc.kind_consequence("blade", ""), hc.CONSEQUENCE_EN["blade"])


if __name__ == "__main__":
    unittest.main()
