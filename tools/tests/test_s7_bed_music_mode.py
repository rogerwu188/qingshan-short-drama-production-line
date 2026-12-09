"""S7 audio bed music mode without a BGM plan (Mac line L02 E02, 2026-12-08).

The music provider failed three times, the episode opted out of BGM (NONE) and S7 stopped at
FINAL_CUT_AUDIO_BED_FAILED: the bed ran wall_to_wall, which is built from the paid cues and needs
--bgm-plan / --bgm-selection.  Without them the bed is the ambient bed only (cues_only).
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))


class BedMusicModeTest(unittest.TestCase):
    def setUp(self) -> None:
        import nalu_pipeline as npl  # noqa: PLC0415
        self.npl = npl
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_no_bgm_plan_is_the_fallback_music_bed(self) -> None:
        # owner 2026-12-09: no paid cue -> the free fallback music bed (s7_music_bed), not the ambient bed alone
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("NALU_S7_BED_MUSIC_MODE", None)
            os.environ.pop("NALU_S7_FALLBACK_MUSIC", None)
            self.assertEqual(self.npl.s7_bed_music_mode(self.dir, "E02"), "fallback_bed")
            with mock.patch.dict(os.environ, {"NALU_S7_FALLBACK_MUSIC": "off"}):
                self.assertEqual(self.npl.s7_bed_music_mode(self.dir, "E02"), "cues_only")
            (self.dir / "E02_BGM_PLAN.json").write_text("{}", encoding="utf-8")
            self.assertEqual(self.npl.s7_bed_music_mode(self.dir, "E02"), "fallback_bed")
            (self.dir / "E02_BGM_SELECTION.json").write_text("{}", encoding="utf-8")
            self.assertEqual(self.npl.s7_bed_music_mode(self.dir, "E02"), "wall_to_wall")

    def test_the_switch_still_wins(self) -> None:
        with mock.patch.dict(os.environ, {"NALU_S7_BED_MUSIC_MODE": "cues_only"}):
            (self.dir / "E02_BGM_PLAN.json").write_text("{}", encoding="utf-8")
            (self.dir / "E02_BGM_SELECTION.json").write_text("{}", encoding="utf-8")
            self.assertEqual(self.npl.s7_bed_music_mode(self.dir, "E02"), "cues_only")


if __name__ == "__main__":
    unittest.main()
