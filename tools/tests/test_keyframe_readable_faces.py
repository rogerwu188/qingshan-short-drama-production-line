"""焚骨宴 E09 S5 (2026-12-10): all four first keyframes failed Q1; three on IDENTITY_REFERENCE_COMPARISON_UNCERTAIN
(pure profiles / bowed heads from a body-turning entry state).  Every in-frame face not hidden on purpose stays
readable: frontal or three-quarter toward the camera."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lines/nalu/runtime/tools"))

import build_keyframe_manifest as bkm  # noqa: E402

BLOCKING = {"characters": [{"character_id": "CHAR-ASHI", "character": "阿拾"},
                           {"character_id": "CHAR-CHENQI", "character": "陈七"},
                           {"character_id": "CHAR-HOUYE", "character": "沈彻"}]}


class ReadableFacesTest(unittest.TestCase):
    def test_visible_faces_turn_to_the_camera_hidden_ones_do_not(self):
        spec = {"cast": [{"character_id": "CHAR-ASHI", "face_visibility": "FRONT_FACE_VISIBLE"},
                         {"character_id": "CHAR-CHENQI"},
                         {"character_id": "CHAR-HOUYE", "face_visibility": "OTS_LISTENER"}]}
        line = bkm.readable_faces_line(spec, BLOCKING)
        self.assertIn("阿拾、陈七的脸朝向镜头", line)
        self.assertNotIn("沈彻", line)
        self.assertIn("three-quarter", line)

    def test_profile_by_design_and_empty_frames_get_no_line(self):
        spec = {"cast": [{"character_id": "CHAR-ASHI", "face_visibility": "TWO_SHOT_LISTENER"}]}
        self.assertEqual(bkm.readable_faces_line(spec, {"characters": [BLOCKING["characters"][0]]}), "")
        self.assertEqual(bkm.readable_faces_line({"cast": []}, {"characters": []}), "")


if __name__ == "__main__":
    unittest.main()
