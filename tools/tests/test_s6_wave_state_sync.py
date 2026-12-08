"""Mac line L02 E01 (2026-12-08): stage_s6 rewrote its in-memory wave state over the start_frame_source decisions
recorded during the loop (OWN_KEYFRAME_TAIL_REJECTED for VU-005 / VU-009), so the re-planned hard continuations
went back to the previous tail without a Q1 admission.  Every side record on disk survives the loop's write-back."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lines" / "nalu" / "runtime" / "tools"))
sys.path.insert(0, str(ROOT))

import nalu_pipeline as npl  # noqa: E402


class WaveStateSync(unittest.TestCase):
    def test_side_records_on_disk_survive_the_loop_write_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "E01_S6_WAVE_STATE.json"
            in_memory = {"schema": "nalu.s6_wave_state.v1", "waves": [{"wave": 7, "units": ["E01-VU-005"]}]}
            path.write_text(json.dumps({"schema": "nalu.s6_wave_state.v1", "waves": [],
                                        "start_frame_source": {"E01-VU-005": {
                                            "start_frame_source": npl.START_FRAME_OWN}},
                                        "redo_start_frame_switch": {"E01-VU-009": {"reason": "Q2"}}}))
            npl._s6_sync_burn_state(in_memory, path)
            npl.write_json(path, in_memory)
            state = json.loads(path.read_text())
            self.assertEqual(state["waves"], [{"wave": 7, "units": ["E01-VU-005"]}])  # the loop owns the waves
            self.assertEqual(state["start_frame_source"]["E01-VU-005"]["start_frame_source"], npl.START_FRAME_OWN)
            self.assertIn("E01-VU-009", state["redo_start_frame_switch"])


if __name__ == "__main__":
    unittest.main()
