"""The video review expects the clothes of the unit's own shots (ROAN E01, device 0430, 2026-12-16).  Offline."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (str(ROOT), str(ROOT / "lines" / "nalu" / "runtime" / "tools"), str(ROOT / "tools")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import nalu_qa_common as qa  # noqa: E402

CTX = next(c for c in vars(qa).values() if isinstance(c, type) and hasattr(c, "video_unit_items"))


def unit_wardrobe(*states: str) -> list[dict]:
    ctx = CTX.__new__(CTX)
    ctx.wardrobe_by_id = {"CHAR-A": {"character_id": "CHAR-A", "authored_description": "raincoat over a shirt"}}
    ctx.shots = {f"S{i}": {"prompt_spec": {"cast": [{"character": "Ann", "character_id": "CHAR-A"}],
                                           "wardrobe_state_overrides": {"CHAR-A": s} if s else {}}}
                 for i, s in enumerate(states)}
    ctx.units, ctx.grouping_units, ctx._video_tasks_by_unit = {}, {}, {}
    ctx.character_name_to_id = lambda: {"Ann": "CHAR-A"}
    ctx.unit_plot_items = lambda: [{"unit_id": "U", "chronological_index": 1, "expectations": {"editorial_shot_ids": list(ctx.shots)}}]
    ctx.q2_role_location_period = lambda ids: {}
    return ctx.video_unit_items()[0]["expectations"]["wardrobe"]


class WardrobeNow(unittest.TestCase):
    def test_a_coat_taken_off_is_not_expected(self):
        self.assertEqual([r["authored_description"] for r in unit_wardrobe("shirt; the raincoat is off")],
                         ["shirt; the raincoat is off"])

    def test_without_a_change_the_row_is_the_bible_row(self):
        self.assertEqual(unit_wardrobe("", ""), [{"character_id": "CHAR-A", "authored_description": "raincoat over a shirt"}])

    def test_a_change_inside_the_unit_names_the_shots(self):
        rows = unit_wardrobe("", "shirt only")
        self.assertEqual([(r["authored_description"], r["shot_ids"]) for r in rows],
                         [("raincoat over a shirt", ["S0"]), ("shirt only", ["S1"])])


if __name__ == "__main__":
    unittest.main()
