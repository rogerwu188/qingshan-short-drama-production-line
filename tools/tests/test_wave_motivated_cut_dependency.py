"""A motivated cut whose predecessor tail was rejected (own start) still waits for the predecessor's tail in the S6
wave scheduler: the own-start decision is re-made on every compile, and after a final-fix redo parked both clips
the wave compile bound the (missing) predecessor tail -> "E01-VU-019 anchor missing:" (ROAN test …1205, 2026-12-01)."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lines" / "nalu" / "runtime" / "tools"))
sys.path.insert(0, str(ROOT / "tools"))

import nalu_pipeline as npl  # noqa: E402


def anchor(uid, boundary, roles):
    return {"unit_id": uid, "event_boundary_decision": {"boundary_class": boundary},
            "anchor_count_decision": {"anchor_roles": roles}}


class WaveDependencyTest(unittest.TestCase):
    def test_motivated_cut_and_hard_continuation_wait_new_event_does_not(self):
        with tempfile.TemporaryDirectory() as d:
            pre = Path(d)
            ids = ["E01-VU-001", "E01-VU-002", "E01-VU-003", "E01-VU-004"]
            (pre / "E01_VIDEO_UNIT_GROUPING_PLAN_V1.json").write_text(json.dumps({"units": [{"unit_id": u} for u in ids]}))
            (pre / "E01_VIDEO_UNIT_ANCHOR_PLAN_V1.json").write_text(json.dumps({"units": [
                anchor(ids[0], "NEW_EVENT_ANCHOR", ["ADMITTED_NEW_EVENT_ENTRY_STATE"]),
                anchor(ids[1], "MOTIVATED_CUT", ["CONTINUITY_DERIVED_ENTRY_STATE"]),   # tail rejected: no PREVIOUS role
                anchor(ids[2], "HARD_CONTINUATION", ["PREVIOUS_UNIT_REAL_FINAL_FRAME"]),
                anchor(ids[3], "NEW_EVENT_ANCHOR", ["ADMITTED_NEW_EVENT_ENTRY_STATE"])]}))
            ctx = SimpleNamespace(episode="E01", p=SimpleNamespace(preprod=pre))
            self.assertEqual(npl.unit_dependency_order(ctx), [
                (ids[0], None, False), (ids[1], ids[0], True), (ids[2], ids[1], True), (ids[3], ids[2], False)])


if __name__ == "__main__":
    unittest.main()
