"""Mac line L03 E03 S5 blocker (2026-12-09): the coverage camera framed 「Crusher 弯下腰去够枪；Graziana … 连开两枪，两枪
都打在 Crusher 胸口」 "from Crusher into Graziana" -- the shooter and the man shot reversed -- and the derived 180-degree
line ignored the writer's screen side."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
for _p in (_ROOT / "lines" / "nalu" / "runtime" / "tools", _ROOT / "tools", _ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from tools import h3_scene_chunk as hc  # noqa: E402

G, C = "CHAR-GRAZIANA", "CHAR-CRUSHER"
CAST = [{"character_id": G, "character": "Graziana Nero"}, {"character_id": C, "character": "Crusher"}]


def shot(sid: str, text: str, subject: str, where: dict | None = None) -> dict:
    return {"shot_id": sid, "prompt_spec": {"cast": CAST, "action": {"primary_action": text, "subject_id": subject},
                                            "continuity": {"people": {k: {"where": v} for k, v in (where or {}).items()}}}}


class Pair(unittest.TestCase):
    def test_shooter_leads_the_pair(self) -> None:
        s13 = shot("E03-S01-13", "Crusher 弯下腰去够湿水泥地上的枪；Graziana 的右手从左小腿枪套里抽出手枪，枪口抬平连开两枪，"
                   "两枪都打在Crusher胸口，Crusher被带着往后撞上服务门", C)
        self.assertEqual(hc.exchange_pair([s13]), [G, C])

    def test_single_clause_unchanged(self) -> None:
        s10 = shot("E03-S01-10", "Crusher 张开两只手扑上来掐住Graziana Nero的喉咙，把Graziana Nero整个人往左推撞到左墙上。", C)
        self.assertEqual(hc.exchange_pair([s10]), [C, G])


class AuthoredSides(unittest.TestCase):
    def test_writer_side_wins(self) -> None:
        derived = {C: hc.SIDE_LEFT, G: hc.SIDE_RIGHT}
        shots = [shot("E03-S01-01", "x", G, {G: "画面左，走廊近端", C: "走廊最里端"})]
        self.assertEqual(hc.authored_screen_sides(derived, shots), {C: hc.SIDE_RIGHT, G: hc.SIDE_LEFT})
        self.assertEqual(hc.authored_screen_sides(derived, [shot("x", "x", G, {G: "走廊近端"})]), derived)


if __name__ == "__main__":
    unittest.main()
