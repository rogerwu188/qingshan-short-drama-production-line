"""S6 start_frame request finds a tail-sourced unit's materialised frame (fleet …0899 E22, 2026-12-01).

The canonical START_FRAME_SEMANTIC_CONTRACTS set was built before the predecessor tails existed, so
VU-007/012 kept ``reference_path: null`` although S6 had already written their derived start frames at
<keyframes>/<first shot>-keyframe-v1.png and asked for exactly those reviews: the request matched nothing
and S6 stopped for good.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "lines" / "nalu" / "runtime" / "tools"
for _p in (TOOLS, ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import nalu_qa_common as qc  # noqa: E402


def _expectations(tmp: Path) -> qc.Expectations:
    keyframes = tmp / "keyframes"
    keyframes.mkdir()
    anchor = tmp / "anchor.json"
    anchor.write_text(json.dumps({"units": [
        {"unit_id": "E22-VU-007", "opening_anchor_contract": {"source": "CONTINUITY_DERIVED_KEYFRAME"}},
        {"unit_id": "E22-VU-012", "opening_anchor_contract": {"source": "PREVIOUS_UNIT_REAL_FINAL_FRAME"}},
        {"unit_id": "E22-VU-013", "opening_anchor_contract": {"source": "CONTINUITY_DERIVED_KEYFRAME"}},
    ]}), encoding="utf-8")
    exp = qc.Expectations.__new__(qc.Expectations)
    exp.p = SimpleNamespace(anchor_plan=anchor, keyframes=keyframes)
    exp.grouping_units = {
        "E22-VU-007": {"editorial_shot_ids": ["E22-S02-01", "E22-S02-02"]},
        "E22-VU-012": {"editorial_shot_ids": ["E22-S04-01"]},
        "E22-VU-013": {"editorial_shot_ids": ["E22-S05-01"]},
    }
    exp.start_frame_units = {uid: {"reference_path": None, "derived_from": {"shot_id": "x"}}
                             for uid in exp.grouping_units}
    return exp


class StartFrameItemsDerivedFallbackTest(unittest.TestCase):
    def test_materialised_derived_frame_becomes_the_item_media(self):
        with tempfile.TemporaryDirectory() as tmp:
            exp = _expectations(Path(tmp))
            for shot in ("E22-S02-01", "E22-S04-01"):
                (exp.p.keyframes / f"{shot}-keyframe-v1.png").write_bytes(b"png")
            rows = exp.start_frame_items()
            by_unit = {r["unit_id"]: r for r in rows}
            self.assertEqual(sorted(by_unit), ["E22-VU-007", "E22-VU-012"])
            self.assertEqual(by_unit["E22-VU-007"]["media_path"],
                             str(exp.p.keyframes / "E22-S02-01-keyframe-v1.png"))
            # a unit whose tail is not materialised yet is still deferred, never asked about missing media
            self.assertEqual(exp.start_frame_items_skipped_continuity_derived, ["E22-VU-013"])


if __name__ == "__main__":
    unittest.main()
