"""A transition state carries the three space ids only (焚骨宴 E14 S2, 2026-12-15)."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import build_nalu_preproduction as build  # noqa: E402
from tools import grouped_transition_contract as contract  # noqa: E402


class TransitionSpace(unittest.TestCase):
    def test_the_place_words_of_a_shot_do_not_reach_the_transition_state(self):
        space = {"global": "G", "location": "LOC-A", "subspace": "S-1", "location_name": "公堂", "location_en": "A hall",
                 "location_kind": "INTERIOR"}
        state = {"scene_id": "S01", "camera_framing": "中景固定机位", "camera_side": "AXIS_A", "blocking": "两人隔案对峙不动"}
        with self.assertRaises(ValueError):
            contract._state({**state, "space": dict(space)}, label="t")
        got = contract._state({**state, "space": build._boundary_space(space)}, label="t")
        self.assertEqual(got["space"], {"global": "G", "location": "LOC-A", "subspace": "S-1"})


if __name__ == "__main__":
    unittest.main()
