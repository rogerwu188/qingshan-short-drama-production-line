"""NEIGHBOUR_CONTEXT_MATCHES_CURRENT_GROUPING_V1: the read-only neighbour beat specs the paid submitter validates a
rolling wave against come from the CURRENT grouping (fleet .23 E01, 2026-12-29: the S2 planning manifest still held
the 10-unit grouping, so re-submitting VU-006 alone failed "source space is not bound to predecessor terminal beat"
against the OLD VU-005)."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "lines" / "nalu" / "runtime" / "tools"
for _p in (TOOLS, ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import build_nalu_preproduction as bnp  # noqa: E402


def _row(uid, shots, tag):
    return {"unit_id": uid, "editorial_shot_ids": shots, "ordered_prompt_specs": [{"tag": tag} for _ in shots]}


class NeighbourContextTests(unittest.TestCase):

    def test_context_follows_the_current_grouping(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            full = out / "E01_VIDEO_UNIT_GROUPING_PLAN_V1.json"
            full.write_text(json.dumps({"units": [
                {"unit_id": "E01-VU-004", "editorial_shot_ids": ["S03-01", "S03-02"]},
                {"unit_id": "E01-VU-005", "editorial_shot_ids": ["S03-03", "S03-04", "S03-05"]},
                {"unit_id": "E01-VU-006", "editorial_shot_ids": ["S03-06"]}]}))
            (out / "E01_GROUPED_SEEDANCE_MANIFEST_PLANNING_V1.json").write_text(json.dumps({"units": [
                _row("E01-VU-004", ["S03-01"], "old"),                       # old grouping: dropped
                _row("E01-VU-005", ["S03-02", "S03-03", "S03-04"], "old"),   # old grouping: dropped
                _row("E01-VU-006", ["S03-06"], "planning")]}))               # still matches: kept
            (out / "E01_GROUPED_SEEDANCE_MANIFEST_V1.json").write_text(json.dumps({"units": [
                _row("E01-VU-005", ["S03-03", "S03-04", "S03-05"], "strict")]}))
            path = bnp.write_neighbour_context_units(out, "E01_", full)
            rows = {r["unit_id"]: r for r in json.loads(path.read_text())["units"]}
            self.assertEqual(sorted(rows), ["E01-VU-005", "E01-VU-006"])
            self.assertEqual(rows["E01-VU-005"]["ordered_prompt_specs"][0]["tag"], "strict")
            self.assertEqual(rows["E01-VU-006"]["ordered_prompt_specs"][0]["tag"], "planning")
            self.assertNotIn("E01-VU-004", rows)   # no row of the current grouping: left out, never the old one

    def test_ready_units_rebuild_uses_the_matched_context(self):
        src = (TOOLS / "build_nalu_preproduction.py").read_text(encoding="utf-8")
        self.assertIn("planning_compile=_neighbour_planning_compile)", src)
        call = src[src.index("context_units_path=(write_neighbour_context_units("):]
        self.assertIn("if args.ready_units else", call[:400])

    def test_missing_units_come_from_a_planning_compile_of_the_current_grouping(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            full = out / "E01_VIDEO_UNIT_GROUPING_PLAN_V1.json"
            full.write_text(json.dumps({"units": [
                {"unit_id": "E01-VU-006", "editorial_shot_ids": ["S03-06", "S03-07", "S03-08"]},
                {"unit_id": "E01-VU-007", "editorial_shot_ids": ["S03-09", "S03-10", "S03-11"]}]}))
            (out / "E01_GROUPED_SEEDANCE_MANIFEST_PLANNING_V1.json").write_text(json.dumps({"units": [
                _row("E01-VU-006", ["S03-05"], "old"), _row("E01-VU-007", ["S03-06"], "old")]}))
            # a one-unit redo wave: the strict compile holds VU-007 only
            (out / "E01_GROUPED_SEEDANCE_MANIFEST_V1.json").write_text(json.dumps({"units": [
                _row("E01-VU-007", ["S03-09", "S03-10", "S03-11"], "strict")]}))
            calls = []

            def planning_compile(path):
                calls.append(path)
                path.write_text(json.dumps({"units": [_row("E01-VU-006", ["S03-06", "S03-07", "S03-08"], "plan"),
                                                      _row("E01-VU-007", ["S03-09", "S03-10", "S03-11"], "plan")]}))
                return True
            path = bnp.write_neighbour_context_units(out, "E01_", full, planning_compile=planning_compile)
            rows = {r["unit_id"]: r["ordered_prompt_specs"][0]["tag"] for r in json.loads(path.read_text())["units"]}
            self.assertEqual(rows, {"E01-VU-006": "plan", "E01-VU-007": "strict"})
            self.assertEqual(len(calls), 1)
            # every unit covered: no compile
            calls.clear()
            (out / "E01_GROUPED_SEEDANCE_MANIFEST_V1.json").write_text(json.dumps({"units": [
                _row("E01-VU-006", ["S03-06", "S03-07", "S03-08"], "strict"),
                _row("E01-VU-007", ["S03-09", "S03-10", "S03-11"], "strict")]}))
            bnp.write_neighbour_context_units(out, "E01_", full, planning_compile=planning_compile)
            self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
