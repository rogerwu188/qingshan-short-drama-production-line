"""REDO_SHARE_CAP_V1 (Mac line L02 E03, 2026-12-09: 8 of 11 units of a 40 s sword clip were auto-redone)."""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lines" / "nalu" / "runtime" / "tools"))

import q2_auto_redo as q  # noqa: E402


def rows(n: int) -> dict:
    return {f"E03-VU-{i:03d}": {"face_count": {"status": "FAIL"}, "media_sha256": f"s{i}"} for i in range(1, n + 1)}


class Cap(unittest.TestCase):
    def test_eleven_unit_clip_redoes_at_most_four(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("NALU_Q2_AUTO_REDO_SHARE", None)
            out = q.plan(rows(11), {}, headroom=10_000, unit_cost=lambda u: 10)
        self.assertEqual(len(out["selected"]), 4)
        self.assertEqual(sum(1 for s in out["skipped"] if s["reason"] == "REDO_UNIT_SHARE_CAP"), 7)
        self.assertEqual([s["unit_id"] for s in out["selected"]], [f"E03-VU-{i:03d}" for i in range(1, 5)])

    def test_already_redone_units_count(self) -> None:
        attempted = {f"E03-VU-{i:03d}": {"cost": 10} for i in (1, 2, 3)}
        out = q.plan(rows(11), attempted, headroom=10_000, unit_cost=lambda u: 10)
        self.assertEqual(len(out["selected"]), 1)

    def test_floor_and_override(self) -> None:
        self.assertEqual(q.redo_unit_cap(4), 3)
        self.assertEqual(q.redo_unit_cap(30), 11)
        with mock.patch.dict(os.environ, {"NALU_Q2_AUTO_REDO_SHARE": "1"}):
            self.assertIsNone(q.redo_unit_cap(11))


if __name__ == "__main__":
    unittest.main()
