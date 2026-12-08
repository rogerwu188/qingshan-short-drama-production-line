"""焚骨宴 E07 on .11 (2026-12-07): the Opus adaptation plan (26.35 cr) was discarded as NOT_JSON and gpt-6.1-sol
re-planned.  The response was a full 10-episode plan whose Chinese text quoted words with ASCII double quotes
(「从"通房"到"首告脱籍"」) and once closed an array with ``""}`` before the real ``]``.  parse_json_object now repairs
both.  Offline."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import adaptation_planner as ap  # noqa: E402

# verbatim shape of the E07 response (shortened)
E07 = '''{
 "arc": "E07–E16 是阿拾从"通房"到"首告脱籍"的整段翻身",
 "episodes": [
  {
   "episode": "E16",
   "main_event": "最后蹲在侯爷面前，把"玩物"那句还给他，出门燃纸。",
   "reversals": [
    "侯爷以为还能谈条件、许她名分，她把"账是谁记的"反问他，问完不接话",
    "赵六以为她要做一场大清算，她只烧了一叠纸、说了一句"这纸只烧给三少爷""}
   ],
   "payoff_beats": [
    {"at_s": 4, "type": "CONFRONTATION", "beat": "先问一句"那本账，是你的印，还是她的""},
    {"at_s": 96, "type": "REVERSAL", "beat": "她没回头"}
   ],
   "voice_notes": [{"who": "侯爷", "moment": ""你是魔鬼"四个字破了音"}]
  }
 ]
}'''


class PlannerJsonRepairTest(unittest.TestCase):
    def test_e07_response_parses(self):
        d = ap.parse_json_object(E07)
        self.assertIsNotNone(d)
        ep = d["episodes"][0]
        self.assertEqual(d["arc"], 'E07–E16 是阿拾从"通房"到"首告脱籍"的整段翻身')
        self.assertEqual(ep["reversals"][1], '赵六以为她要做一场大清算，她只烧了一叠纸、说了一句"这纸只烧给三少爷"')
        self.assertEqual([b["at_s"] for b in ep["payoff_beats"]], [4, 96])
        self.assertEqual(ep["voice_notes"][0]["moment"], '"你是魔鬼"四个字破了音')

    def test_valid_json_and_garbage_unchanged(self):
        self.assertEqual(ap.parse_json_object('```json\n{"a": "x \\"y\\"", "b": [1, {"c": 2}]}\n```'),
                         {"a": 'x "y"', "b": [1, {"c": 2}]})
        self.assertIsNone(ap.parse_json_object("no json here"))
        self.assertIsNone(ap.parse_json_object("[1, 2]"))


if __name__ == "__main__":
    unittest.main()
