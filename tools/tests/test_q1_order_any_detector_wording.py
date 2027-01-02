"""Q1_ORDER_ANY_DETECTOR_WORDING_V1: a default-terms Q1 order that binds a still's exact current sha is consumed even
when the recording agent named the still's failure in the reviewer's words instead of the engine's
"<item>:<gate>" / "<item>:<CHAR-ID>" detector (ROAN 声音的钥匙 E01 S5, 2027-01-02: 8 paid keyframe rounds)."""
from __future__ import annotations

import importlib
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lines/nalu/runtime/tools"))

SHA = "7e50a56811961e6489bf41a28588fb78b259c3c28ca500b36915170bd299e1cd"
GATE = "ACTION-SHOT-DESIGN-AND-STATE-HANDOFF"
ROW = {"item_id": "E01-S01-01", "unit_id": "E01-VU-001", "asset_sha256": SHA}


def _order(seq, detectors, by_item, gate=GATE, issuer="roan:owner"):
    return {"seq": seq, "id": f"ROAN:X-SEQ{seq:03d}", "issued_by": issuer, "status": "active", "order": "默认条款",
            "decision": {"kind": "GATE_FAIL_ACCEPTANCE", "episode": "E01", "gate_id": gate,
                         "detectors": detectors, "media_sha256_by_item": by_item}}


class Q1OrderAnyDetectorWording(unittest.TestCase):
    def setUp(self) -> None:
        self.mod = importlib.import_module("nalu_pipeline")
        self.ctx = SimpleNamespace(episode="E01")
        patcher = mock.patch.object(self.mod._rga, "_receipt_valid", return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def find(self, orders, gate=GATE, detectors=None):
        return self.mod.find_q1_gate_order(self.ctx, orders, ROW, gate, detectors or [f"E01-S01-01:{gate}"],
                                           "roan:owner")

    def test_reviewer_wording_bound_to_the_exact_sha_is_consumed(self):
        order = _order(5, ["E01-S01-01:PROP_MISSING_SEAT_MAP", "E01-S02-01:PROP_MISSING"],
                       {"E01-S01-01": SHA, "E01-S02-01": "a" * 64})
        found, key, used = self.find([order])
        self.assertEqual((found["seq"], key, used), (5, "E01-S01-01", ["E01-S01-01:PROP_MISSING_SEAT_MAP"]))

    def test_identity_gate_wording_is_consumed_too(self):
        order = _order(10, ["E01-S01-01:CAST_IDENTITY_PRESENCE"], {"E01-S01-01": SHA},
                       gate="CHARACTER-IDENTITY-ADMISSION")
        found, _key, _used = self.find([order], gate="CHARACTER-IDENTITY-ADMISSION",
                                       detectors=["E01-S01-01:CHAR-LEAD"])
        self.assertEqual(found["seq"], 10)

    def test_exact_engine_detector_still_wins(self):
        exact = _order(4, [f"E01-S01-01:{GATE}"], {"E01-S01-01": SHA})
        worded = _order(9, ["E01-S01-01:PROP_MISSING"], {"E01-S01-01": SHA})
        found, _key, used = self.find([exact, worded])
        self.assertEqual((found["seq"], used), (4, [f"E01-S01-01:{GATE}"]))

    def test_sha_gate_issuer_and_item_stay_exact(self):
        self.assertIsNone(self.find([_order(5, ["E01-S01-01:PROP_MISSING"], {"E01-S01-01": "b" * 64})])[0])
        self.assertIsNone(self.find([_order(5, ["E01-S01-01:PROP_MISSING"], {"E01-S01-01": SHA},
                                            gate="CHARACTER-IDENTITY-ADMISSION")])[0])
        self.assertIsNone(self.find([_order(5, ["E01-S01-01:PROP_MISSING"], {"E01-S01-01": SHA},
                                            issuer="someone:else")])[0])
        # an order naming ANOTHER character of this still admits that character only
        self.assertIsNone(self.find([_order(5, ["E01-S01-01:CHAR-NILA"], {"E01-S01-01": SHA},
                                            gate="CHARACTER-IDENTITY-ADMISSION")],
                                    gate="CHARACTER-IDENTITY-ADMISSION", detectors=["E01-S01-01:CHAR-LEAD"])[0])
        # another still's wording never admits this one, even with this still's sha listed
        self.assertIsNone(self.find([_order(5, ["E01-S02-01:PROP_MISSING"], {"E01-S01-01": SHA})])[0])


if __name__ == "__main__":
    unittest.main()
