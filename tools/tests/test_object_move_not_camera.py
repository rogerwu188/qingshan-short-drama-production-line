"""OBJECT_MOVE_NOT_CAMERA_V1 (焚骨宴 .11 E12, 2026-12-14).

E12-VU-001 is a static dialogue unit whose action is "The hand in the door crack first pushes in an oil-paper
medicine packet"; vp_dialogue_unit_locked_camera failed it for "pushes in" and stopped S5.  A transitive push /
pull / tilt with its object right after it is a person moving a thing, not the camera.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lines/nalu/runtime/tools"))

import camera_move_lint as lint  # noqa: E402

VU001 = ("A static medium-wide shot. The hand in the door crack first pushes in an oil-paper medicine packet, "
         "then a bowl half-filled with warm water.")


class ObjectMoveNotCameraTests(unittest.TestCase):
    def test_e12_vu001_passes(self):
        res = lint.dialogue_unit_locked_camera(VU001, has_dialogue=True, authored_camera_text="LOCKED")
        self.assertEqual(res["status"], "PASS", res)

    def test_object_and_body_actions_are_not_moves(self):
        for text in ("She pulls out a dagger.", "He tilts his head toward the door.", "Chen Qi pushes in the bolt.",
                     "Liu Mama pulls out her sleeve-paper."):
            self.assertEqual(lint.move_tokens(text), [], text)

    def test_camera_moves_still_caught(self):
        for text, tok in (("The camera pushes in on Ashi.", "pushes in"), ("Slow push in toward her face.", "push in"),
                          ("The camera tilts up to the beam.", "tilts"), ("pull out to reveal the hall", "pull out"),
                          ("Camera pans across the courtyard.", "pans")):
            self.assertIn(tok, lint.move_tokens(text), text)
        res = lint.dialogue_unit_locked_camera("The camera pushes in on Ashi as she speaks.", has_dialogue=True,
                                               authored_camera_text="LOCKED")
        self.assertEqual(res["status"], "FAIL")


if __name__ == "__main__":
    unittest.main()
