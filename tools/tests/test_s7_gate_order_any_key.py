"""S7_GATE_ORDER_ANY_KEY_V1: an S7 gate order bound to the exact final-cut sha under a failing detector's key (as the
gate's own order_needed lists it) is found, not only one bound under the engine key (fleet .23 E01, 2026-12-29:
S7 re-ran three times on FINAL-CUT-CAMERA-MOTION "without an order" with seq 89/91 on file for the same sha)."""
from __future__ import annotations

import importlib
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lines/nalu/runtime/tools"))

SHA = "8bed804e8e1ad3770e6b71d550e0f9596d96fad6d15205fc9bdd7ac4083932b2"
DET = "CAMERA_LOCKED_OFF_SHARE_BELOW_55PCT:0.0"


def _order(by_item):
    return {"seq": 89, "id": "ROAN:X-SEQ089", "issued_by": "roan:owner", "status": "active", "order": "默认条款",
            "decision": {"kind": "GATE_FAIL_ACCEPTANCE", "episode": "E01", "gate_id": "FINAL-CUT-CAMERA-MOTION",
                         "detectors": [DET], "media_sha256_by_item": by_item}}


class S7GateOrderAnyKeyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.mod = importlib.import_module("nalu_pipeline")
        self.ctx = SimpleNamespace(episode="E01", authority={"line_owner_id": "roan:owner"})
        patcher = mock.patch.object(self.mod._rga, "_receipt_valid", return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def lookup(self, order, sha=SHA):
        return self.mod.s7_gate_order(self.ctx, [order], gate_id="FINAL-CUT-CAMERA-MOTION", failing=[DET],
                                      media_sha256=sha, primary_item="camera_motion")

    def test_order_bound_under_the_detector_key_is_found(self):
        order, key = self.lookup(_order({"CAMERA_LOCKED_OFF_SHARE_BELOW_55PCT": SHA}))
        self.assertEqual(order["seq"], 89)
        self.assertEqual(key, "CAMERA_LOCKED_OFF_SHARE_BELOW_55PCT")

    def test_engine_key_still_wins_and_the_sha_stays_exact(self):
        order, key = self.lookup(_order({"camera_motion": SHA, "CAMERA_LOCKED_OFF_SHARE_BELOW_55PCT": SHA}))
        self.assertEqual(key, "camera_motion")
        self.assertEqual(self.lookup(_order({"CAMERA_LOCKED_OFF_SHARE_BELOW_55PCT": SHA}), sha="0" * 64), (None, None))

    def test_runner_uses_the_any_key_lookup_for_camera_and_audience_gates(self):
        src = (ROOT / "lines/nalu/runtime/tools/nalu_pipeline.py").read_text(encoding="utf-8")
        self.assertNotIn('media_item_id="camera_motion"', src)
        self.assertNotIn('media_item_id="loudness"', src)
        self.assertEqual(src.count('primary_item="camera_motion"'), 1)
        self.assertEqual(src.count('primary_item="loudness"'), 2)


if __name__ == "__main__":
    unittest.main()
