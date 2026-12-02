"""R5A reads a speaking shot without the director's lead-in seconds (E24 2026-12-02 CODE_BLOCKER).

director_pass adds +1.5 s to a speaking shot that opens on an authored lead-in reaction; the writer selfcheck then
rejected the 5.5 s result as a template duration.  The director's own addition is not writer padding.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lines/nalu/runtime/tools"))
import director_pass as dp  # noqa: E402
import nalu_writer_selfcheck_seq29 as sc  # noqa: E402


def _contract(target: float, lead_in_added: float | None) -> dict:
    spec = {"dialogue": "林晚：你以为我会信吗",
            "action": {"lead_in_reaction": "前1.5秒，林晚不说话，盯着他",
                       "performance": {"emotion": "冷笑", "body_action": "攥紧茶杯", "delivery": "低声"}}}
    if lead_in_added is not None:
        spec["director"] = {"lead_in_seconds_added": lead_in_added}
    return {"episode": "E99", "shots": [{"shot_id": "E99-S01-01", "scene_id": "S01", "target_seconds": target,
                                         "prompt_spec": spec}]}


def _r5a(report: dict) -> list[str]:
    return [f for f in report.get("failures") or [] if str(f).startswith("R5A_")]


class DirectorLeadInTests(unittest.TestCase):
    def setUp(self) -> None:
        self.derived = sc.derived_dialogue_seconds("林晚：你以为我会信吗", None, None, None)
        self.written = self.derived + sc.TEMPLATE_TOLERANCE_S  # the longest the writer may author

    def test_director_lead_in_on_top_of_max_written_passes(self) -> None:
        report = sc.evaluate(_contract(self.written + dp.LEAD_IN_SECONDS, dp.LEAD_IN_SECONDS))
        self.assertEqual(_r5a(report), [])

    def test_same_length_without_director_stamp_still_fails(self) -> None:
        report = sc.evaluate(_contract(self.written + dp.LEAD_IN_SECONDS, None))
        self.assertTrue(any(f.startswith("R5A_DIALOGUE_SHOT_TEMPLATE_DURATION") for f in _r5a(report)))

    def test_lead_in_allowance_is_capped(self) -> None:
        report = sc.evaluate(_contract(self.written + 5.0, 5.0))
        self.assertTrue(any(f.startswith("R5A_DIALOGUE_SHOT_TEMPLATE_DURATION") for f in _r5a(report)))

    def test_director_cannot_exceed_the_selfcheck_allowance(self) -> None:
        self.assertLessEqual(dp.LEAD_IN_SECONDS, sc.DIRECTOR_LEAD_IN_MAX_S)


if __name__ == "__main__":
    unittest.main()
