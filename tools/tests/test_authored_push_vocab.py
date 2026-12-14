"""AUTHORED_PUSH_VOCAB_V1 (焚骨宴 .11 E12, 2026-12-14).

screenplay_compile (BILI_V1) writes every turn shot's camera as 「<scale>，缓推约一成，「动机：本场转折」…」.
Under LOCKED_DIALOGUE_CAMERA_V1 (E12) a moving dialogue shot needs an authored move in that text; 缓推 was not a
recognised word, so static_design_gate flagged the engine's own push R9 and S1 billed three writer rounds for it,
and the S5 lint (vp_dialogue_unit_locked_camera) would have failed the same units.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lines/nalu/runtime/tools"))
sys.path.insert(0, str(ROOT / "tools"))

import camera_move_lint as lint  # noqa: E402
import static_design_gate as sdg  # noqa: E402

COMPILED_TURN = "MEDIUM_CLOSE_UP，缓推约一成，「动机：本场转折」，过肩陈七"   # E12-S01-05 verbatim


def _shot(sid: str, camera: str, family: str, direction: str) -> dict:
    return {"shot_id": sid, "scene_id": "S01", "target_seconds": 4.0, "camera": camera,
            "prompt_spec": {"dialogue": "那就不开府门。", "camera_plan": {"motion_family": family,
                                                                     "motion_direction": direction}}}


class AuthoredPushVocabTests(unittest.TestCase):
    def test_compiler_turn_push_is_authored(self):
        self.assertTrue(lint.authored_move(COMPILED_TURN))
        for word in ("慢推", "微推", "轻推", "缓拉", "慢拉", "微拉"):
            self.assertTrue(lint.authored_move(f"近景，{word}，「动机：反转」"), word)
        self.assertFalse(lint.move_without_motive(COMPILED_TURN))

    def test_locked_slugs_stay_locked(self):
        for text in ("MEDIUM_CLOSE_UP，固定机位，过肩阿拾", "特写固定机位秦铭", ""):
            self.assertFalse(lint.authored_move(text), text)

    def test_s5_lint_passes_compiled_push(self):
        res = lint.dialogue_unit_locked_camera("Slow push in on Chen Qi as he answers.", has_dialogue=True,
                                               authored_camera_text=COMPILED_TURN)
        self.assertEqual(res["status"], "PASS")
        res = lint.dialogue_unit_locked_camera("Slow push in on Chen Qi as he answers.", has_dialogue=True,
                                               authored_camera_text="MEDIUM_CLOSE_UP，固定机位，过肩阿拾")
        self.assertEqual(res["status"], "FAIL")

    def test_static_gate_no_r9_for_compiled_push(self):
        contract = {"episode": "E12", "shots": [
            _shot("E12-S01-04", "MEDIUM_CLOSE_UP，固定机位，过肩阿拾", "LOCKED", "NONE"),
            _shot("E12-S01-05", COMPILED_TURN, "DOLLY", "PUSH_IN"),
            _shot("E12-S01-06", "MEDIUM_CLOSE_UP，缓推进，过肩阿拾", "STATIC", "NONE"),
        ]}
        ev = sdg.evaluate(contract, dict(sdg.POLICY))
        flags = [f for row in ev.get("shots") or ev.get("rows") or [] for f in row.get("flags", [])]
        self.assertNotIn("R9_DIALOGUE_SHOT_MOVING_CAMERA_UNAUTHORED", flags)
        self.assertFalse([f for f in ev.get("failures", []) if "R9_" in f])
        # an unauthored move on a dialogue shot still fails
        contract["shots"][0]["prompt_spec"]["camera_plan"]["motion_family"] = "DOLLY"
        ev = sdg.evaluate(contract, dict(sdg.POLICY))
        self.assertIn("E12-S01-04:R9_DIALOGUE_SHOT_MOVING_CAMERA_UNAUTHORED", ev.get("failures", []))


if __name__ == "__main__":
    unittest.main()
