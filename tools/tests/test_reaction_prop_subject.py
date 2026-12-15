"""REACTION_PROP_SUBJECT_V1 (The Ransom of Red Chief E01 S01-07, 2026-12-15): a reaction clause whose subject is an
object moving by itself (the hat slides to the ground) is never the reactor's new place / pose."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import continuity_plan as cp  # noqa: E402


class ReactionPropSubjectTests(unittest.TestCase):
    def test_the_hat_slides_not_bill(self):
        for text in ("把手从萨姆手腕上抽回，帽子从膝头滑到地上", "把手从萨姆手腕上抽回，帽子从手里滑到地上"):
            self.assertEqual(cp.reaction_pose(text, ("Bill Driscoll",)), "")
        self.assertEqual(cp.reaction_pose("扇子掉在地上，后退半步", ("Bill Driscoll",)), "后退半步")

    def test_body_or_reactor_subject_still_moves(self):
        self.assertEqual(cp.reaction_pose("整个人从椅子上滑到地上", ("Bill Driscoll",)), "整个人从椅子上滑到地上")
        self.assertEqual(cp.reaction_pose("剑尖垂下压住石阶上的玉骨扇，抬头盯住豁口上的她", ("陆惊野",)),
                         "剑尖垂下压住石阶上的玉骨扇")
        self.assertTrue(cp.prop_moves_itself("帽子从膝头滑到地上"))
        self.assertFalse(cp.prop_moves_itself("身子从墙上滑到地上"))
        self.assertFalse(cp.prop_moves_itself("把帽子扔到地上"))


if __name__ == "__main__":
    unittest.main()
