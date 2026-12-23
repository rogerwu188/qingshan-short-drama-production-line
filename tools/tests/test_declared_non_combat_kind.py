"""DECLARED_NON_COMBAT_V1 (ROAN E01 S01-02 / S02-06, 2026-12-23 CODE_BLOCKER): a shot whose writer declared
``action_kind: NON_COMBAT`` never gets a combat kind sentence from a word match -- 「一掌拍」 on a service bell and
「按回」 a key ring were compiled to "Close combat, in real motion ... the receiver's head or body recoils".
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import action_kinds as ak  # noqa: E402
from tools import h3_scene_chunk as hc  # noqa: E402

BELL = "Nila 把对方的手拨开，一掌拍在服务铃上。"
KEY = "她把钥匙圈按回 Elle 摊开的手心里。"


def _rows(text: str, kind: str | None) -> list[str]:
    action = {"primary_action": text}
    if kind is not None:
        action["action_kind"] = kind
    spec = {"action": action}
    return hc._action_kind_rows(spec, action, {}, "", "", [], set(), "platform", False)


class DeclaredNonCombatTest(unittest.TestCase):
    def test_word_match_alone_no_longer_reads_hand(self):
        # NONCOMBAT_HAND_BUSINESS_V1: the classifier itself keeps a bell slap / a key return out of "hand"
        self.assertNotIn("hand", ak.classify(BELL, fight=False))
        self.assertNotIn("hand", ak.classify(KEY, fight=False))

    def test_declared_non_combat_gets_no_combat_sentence(self):
        for text in (BELL, KEY):
            rows = _rows(text, "NON_COMBAT")
            self.assertNotIn(ak.VOCAB_EN["hand"], rows, text)
            self.assertFalse(any("combat" in r.lower() for r in rows), rows)

    def test_undeclared_and_combat_unchanged(self):
        blow = "她一掌拍在他胸口，他退了两步。"
        self.assertIn(ak.VOCAB_EN["hand"], _rows(blow, None))
        self.assertIn(ak.VOCAB_EN["hand"], _rows(blow, "COMBAT"))


if __name__ == "__main__":
    unittest.main()
