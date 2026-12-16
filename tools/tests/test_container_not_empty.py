"""CONTAINER_NOT_EMPTY_V1: a box that still holds something is never called empty (焚骨宴 E14 S03, 2026-12-15)."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import continuity_plan as cp  # noqa: E402


def empty(places, *props):
    return cp._snapshot({}, {f"P{i}": {"place": p} for i, p in enumerate(props)}, {}, {}, set(places))["empty_places"]


class ContainerNotEmpty(unittest.TestCase):
    def test_the_box_with_the_salt_in_it_is_not_empty(self):
        self.assertEqual(empty({"加封箱", "加封箱内"}, "加封箱内"), [])
        self.assertEqual(empty({"加封箱里"}, "加封箱里面"), [])

    def test_an_emptied_place_is_still_said_to_be_empty(self):
        self.assertEqual(empty({"加封箱内", "案上"}, "案上"), ["加封箱内"])
        self.assertEqual(empty({"箱内"}, "箱旁"), ["箱内"])
        self.assertEqual(empty({"案上"}, "木案上"), ["案上"])


if __name__ == "__main__":
    unittest.main()
