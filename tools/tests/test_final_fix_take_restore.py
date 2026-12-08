"""Final-fix burn best-take restore never follows a stale take path (焚骨宴 E06, 2026-12-08: an earlier take recorded
at the live clip path was restored "onto itself": the live clip was parked and S6 crashed with FileNotFoundError)."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import nalu_pipeline as pipeline  # noqa: E402


class TakeRestorableTest(unittest.TestCase):
    def test_stale_live_path_missing_file_and_parked_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            video = Path(tmp) / "video"
            park = video / "_superseded_x_final_fix_burn1"
            park.mkdir(parents=True)
            clip = video / "E06-VU-010.mp4"
            clip.write_bytes(b"current")
            (park / clip.name).write_bytes(b"earlier")
            self.assertFalse(pipeline.final_fix_take_restorable({"sha256": "a", "path": str(clip)}, clip))
            self.assertFalse(pipeline.final_fix_take_restorable({"sha256": "a", "path": str(video / "gone.mp4")},
                                                                 clip))
            self.assertFalse(pipeline.final_fix_take_restorable({"sha256": "a"}, clip))
            self.assertFalse(pipeline.final_fix_take_restorable(None, clip))
            self.assertTrue(pipeline.final_fix_take_restorable({"sha256": "a", "path": str(park / clip.name)}, clip))


if __name__ == "__main__":
    unittest.main()
