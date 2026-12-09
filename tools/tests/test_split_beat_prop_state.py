"""Split beats of one screenplay line (Mac line L03 E03 VU-002, 2026-12-09).

The line 「Crusher 拉门；Graziana 甩出飞刀，刀钉进他手边的门框，他缩手」 carries 物=knife_1@服务门框 only on its last
beat, so the flinch beat started with the knife back on the belt, and its own keyframe drew Crusher in a knife-throw
wind-up (the carried 「承上一拍：…甩出去」 set the pose)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lines" / "nalu" / "runtime" / "tools"))
sys.path.insert(0, str(ROOT / "tools"))

import continuity_plan as cp  # noqa: E402
import build_keyframe_manifest as bkm  # noqa: E402


def beat(index: int, text: str, props: str = "") -> tuple[dict, dict]:
    sh = {"actions": [{"text": text}], "flow": ({"props": props} if props else {})}
    shot = {"shot_id": f"S{index}", "prompt_spec": {"action": {"action_beat": {
        "index": index, "of": 3, "source": "engine_split", "line_no": 18}}}}
    return sh, shot


class SplitBeatPropState(unittest.TestCase):
    def setUp(self) -> None:
        self.ctx = SimpleNamespace(prop_id=lambda n: {"knife_1": "PROP-KNIFE-1", "brick": "PROP-BRICK"}.get(n, ""),
                                   resolve=lambda label: "")
        self.pairs = [beat(1, "Crusher 的左手把服务门往怀里拉"),
                      beat(2, "Graziana 的右手把飞刀甩出去，刀钉进他手边的门框"),
                      beat(3, "他猛地把手从门把上缩回来贴到胸前", "knife_1@服务门框;brick@服务门边")]

    def run_at(self, index: int) -> dict:
        props = {"PROP-KNIFE-1": {"holder": "", "hand": "", "place": "Graziana.腰带"},
                 "PROP-BRICK": {"holder": "", "hand": "", "place": "服务门边"}}
        warnings: list[str] = []
        cp._land_props_from_earlier_beats(self.ctx, self.pairs, index, props, f"S{index + 1}", 1, warnings)
        return props

    def test_a_later_beat_starts_where_an_earlier_beat_put_the_prop(self) -> None:
        self.assertEqual(self.run_at(2)["PROP-KNIFE-1"]["place"], "服务门框")

    def test_the_beat_that_moves_it_still_starts_before_the_move(self) -> None:
        self.assertEqual(self.run_at(1)["PROP-KNIFE-1"]["place"], "Graziana.腰带")
        self.assertEqual(self.run_at(0)["PROP-KNIFE-1"]["place"], "Graziana.腰带")

    def test_the_carried_previous_move_never_sets_the_pose(self) -> None:
        carried = "Crusher在Service corridor；承上一拍：Graziana 的右手把飞刀甩出去，刀钉进Crusher手边的门框"
        self.assertEqual(bkm._CARRIED_CLAUSE.sub("", carried), "Crusher在Service corridor；")


if __name__ == "__main__":
    unittest.main()
