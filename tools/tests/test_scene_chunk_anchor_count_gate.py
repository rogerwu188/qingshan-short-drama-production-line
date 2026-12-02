"""0899 《焚骨宴》 E23 (2026-12-02): every SCENE_CHUNK unit opens on exactly one start frame by design, so an
all-dialogue episode had 11 chunks with the same count and action class -> the anchor-count gate's uniform-count
audit failed (UNIFORM_COUNT_MECHANICAL_RESULT) at S2 4.3b and the SCENE_CHUNK safety net re-pinned the episode to
LINE_UNIT.  SCENE_CHUNK single-start units are structural and left out of that audit; LINE_UNIT plans are judged
exactly as before."""
from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from tools.video_unit_anchor_count_gate import evaluate  # noqa: E402


def unit(i: int, *, chunk: bool) -> dict:
    first = i == 1
    return {
        "unit_id": f"E23-VU-{i:03d}", "planned_reference_image_count": 1,
        "reference_image_task_keys": [f"E23-S01-{i:02d}" if first else f"E23-VU-{i - 1:03d}:REAL_FINAL_FRAME"],
        "anchor_count_decision": {
            "planned_reference_image_count": 1,
            "reason": "this unit opens from one admitted start frame and continues the same event",
            "criteria": {"continuous_motion_from_single_start": True, "identity_or_space_reanchor": False,
                         "prop_ownership_transition": False, "non_interpolable_terminal_state": False},
            "anchor_roles": ["OPENING"], "action_design_class": "DIALOGUE_PERFORMANCE_WITH_CONTINUOUS_BLOCKING"},
        **({"h3_unit_model": "SCENE_CHUNK"} if chunk else {}),
    }


def plan(units: list[dict]) -> dict:
    return {"units": units, "planned_reference_image_count": len(units),
            "uniform_count_independence_audit": {"status": "PASS", "evaluated_individually": True,
                                                 "distinct_action_design_classes": 1}}


class SceneChunkAnchorCountTest(unittest.TestCase):
    def test_all_dialogue_chunks_pass(self):
        report = evaluate(plan([unit(i, chunk=True) for i in range(1, 12)]))
        self.assertEqual((report["status"], report["failures"]), ("PASS", []))
        self.assertEqual(len(report["scene_chunk_structural_units"]), 11)

    def test_line_unit_plan_is_unchanged(self):
        report = evaluate(plan([unit(i, chunk=False) for i in range(1, 12)]))
        self.assertEqual([f["code"] for f in report["failures"]], ["UNIFORM_COUNT_MECHANICAL_RESULT"])

    def test_line_units_beside_chunks_are_still_audited(self):
        units = [unit(i, chunk=True) for i in range(1, 4)] + [unit(i, chunk=False) for i in range(4, 9)]
        self.assertEqual([f["code"] for f in evaluate(plan(units))["failures"]], ["UNIFORM_COUNT_MECHANICAL_RESULT"])

    def test_per_unit_rules_still_apply_to_chunks(self):
        bad = copy.deepcopy(unit(1, chunk=True))
        bad["anchor_count_decision"]["reason"] = "short"
        self.assertEqual(evaluate(plan([bad]))["status"], "FAIL")


if __name__ == "__main__":
    unittest.main()
