"""Mac line L03 E02 (2026-12-08) Q1 keyframe review expectations on the movement-exchange engine.

- Q1 asked for the writer's mid-action cut-in while the keyframe was built for the moment before the move.
- The scripted guns were UNDECLARED_STORY_PROP (editorial props empty on a SCREENPLAY_V1 contract).
- A contemporary mafia world was held to the Northern-Song period set (a leather-vest zipper failed as P0).
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import nalu_qa_common as q  # noqa: E402


class ModernWorldTest(unittest.TestCase):
    def test_contemporary_mafia_is_modern(self):
        vcc = {"era_lock": "CONTEMPORARY", "profile_id": "MAFIA-NOIR-MODERN", "story_world": "当代纽约地下世界，夜店包间与会议室",
               "production_design": "现代夜店、皮沙发、玻璃桌、威士忌、手枪与飞刀，无古装与奇幻物件"}
        self.assertTrue(q._modern_world(vcc))

    def test_period_world_is_not(self):
        self.assertFalse(q._modern_world({"story_world": "北宋汴京，驿馆西墙", "production_design": "无现代物件"}))
        self.assertFalse(q._modern_world({}))


class ExpectationSourcesTest(unittest.TestCase):
    def test_keyframe_items_read_the_built_entry_and_contract_props(self):
        src = Path(q.__file__).read_text(encoding="utf-8")
        self.assertIn('"entry_state": self.keyframe_entry.get(shot_id) or', src)
        self.assertIn('shot_props = list(spec.get("props") or []) or self.contract_props.get(shot_id) or []', src)


if __name__ == "__main__":
    unittest.main()
