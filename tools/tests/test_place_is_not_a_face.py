"""The chunk prompt calls an outdoor scene "the place" (OPEN_LOCATION_WORDING_V1); the cast count read it as a fourth
person and refused seven units (焚骨宴 E14, 2026-12-15)."""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import prompt_batch_qa as qa  # noqa: E402


class PlaceIsNotAFace(unittest.TestCase):
    def test_only_people_are_counted(self):
        text = ("<Subject 1> is Ashi, whose face comes from <Picture 2>.\n<Subject 2> is Judge Du.\n"
                "<Subject 3> is the place: a shipping gate.\n<Subject 4> is the room: a hall.\n"
                "<Subject 5> is the placid man from <Picture 4>.\n")
        self.assertEqual(len(re.findall(qa.OFFICIAL_FACE_LINE, text, re.M)), 3)


if __name__ == "__main__":
    unittest.main()
