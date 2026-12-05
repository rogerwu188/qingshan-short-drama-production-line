"""The canonical start-frame contract (read by the action-role / start-frame review requests) binds the same image
as the wave contract the video task is compiled from (fleet device 0301 E03 VU-002, 2026-12-05: canonical bound
the predecessor tail real_final_frames/E03-VU-001.png, the task opened on its own keyframe S01-03, so the
action-role receipt never matched and preflight failed Q1_ACTION_ROLE_VERIFICATION_MISSING)."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / "lines" / "nalu" / "runtime" / "tools"
for _p in (TOOLS, ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))


def _editorial():
    spec = {"cast": [], "props": [], "space": {"location": "L", "subspace": "S"},
            "action": {"start_state": "entry"}, "visual_design": {"still_prompt_contract": "entry only"}}
    return {"shots": [{"shot_id": "E03-S01-03", "prompt_spec": spec}]}


class CanonicalStartFrameFollowsWaveTests(unittest.TestCase):

    def test_override_replaces_tail_with_wave_start_frame(self):
        import build_nalu_preproduction as bnp
        with tempfile.TemporaryDirectory() as tmp:
            tail = Path(tmp, "E03-VU-001.png"); tail.write_bytes(b"tail")
            own = Path(tmp, "E03-S01-03-keyframe-v1.png"); own.write_bytes(b"own keyframe")
            anchor = {"units": [{"unit_id": "E03-VU-002", "editorial_shot_ids": ["E03-S01-03"],
                                 "reference_image_paths": [str(tail)],
                                 "reference_image_task_keys": ["E03-VU-001:REAL_FINAL_FRAME"]}]}
            plain = bnp.build_start_frame_contracts(anchor, _editorial(), Path(tmp))
            self.assertEqual(plain[0]["reference_path"], str(tail))
            overrides = bnp.wave_start_frame_overrides([{"unit_id": "E03-VU-002", "reference_path": str(own)}])
            rows = bnp.build_start_frame_contracts(anchor, _editorial(), Path(tmp),
                                                   start_frame_overrides=overrides)
            self.assertEqual(rows[0]["reference_path"], str(own))
            self.assertEqual(rows[0]["reference_sha256"], bnp.sha256_file(own))

    def test_missing_wave_image_is_not_an_override(self):
        import build_nalu_preproduction as bnp
        with tempfile.TemporaryDirectory() as tmp:
            rows = [{"unit_id": "E03-VU-002", "reference_path": str(Path(tmp, "absent.png"))},
                    {"unit_id": "E03-VU-003", "reference_path": None}]
            self.assertEqual(bnp.wave_start_frame_overrides(rows), {})

    def test_wave_is_built_before_the_canonical_contract(self):
        src = (TOOLS / "build_nalu_preproduction.py").read_text(encoding="utf-8")
        wave = src.index('build_anchor_outputs(plan_path, "_WAVE")')
        full = src.index('build_anchor_outputs(full_plan_path, "", wave_start_frame_overrides(start_frames))')
        self.assertLess(wave, full)


if __name__ == "__main__":
    unittest.main()
