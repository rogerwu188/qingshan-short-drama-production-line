import unittest

from tools.pose_transition_anchor_gate import evaluate


class PoseTransitionAnchorGateTest(unittest.TestCase):
    def test_standing_to_squat_without_result_anchor_fails(self):
        unit = {
            "unit_id": "VU010",
            "ordered_prompt_specs": [{"action": {
                "start_state": "陈迹直立抹墙", "completion_state": "陈迹半蹲马步停住",
            }}],
            "reference_images": [{"role": "ADMITTED_SCENE_START_STATE"}],
        }
        self.assertEqual(evaluate(unit)["status"], "FAIL")

    def test_pose_change_with_terminal_anchor_passes(self):
        unit = {
            "unit_id": "VU010",
            "ordered_prompt_specs": [{"action": {
                "start_state": "陈迹直立抹墙", "completion_state": "陈迹半蹲马步停住",
            }}],
            "reference_images": [
                {"role": "ADMITTED_SCENE_START_STATE"},
                {"role": "NON_INTERPOLABLE_RESULT_STATE"},
            ],
        }
        self.assertEqual(evaluate(unit)["status"], "PASS")

    def test_scene_chunk_plays_the_pose_change_continuously(self):
        # El hombre de España E01 VU-003 (2026-12-15): a SCENE_CHUNK unit has one start frame by design
        unit = {
            "unit_id": "E01-VU-003", "h3_unit_model": "SCENE_CHUNK",
            "ordered_prompt_specs": [{"action": {
                "start_state": "动作进行中：他正弯腰把石头放到地上", "completion_state": "收在动作中：他直起身，手还悬在半空",
            }}],
            "reference_images": [{"role": "PREVIOUS_UNIT_REAL_FINAL_FRAME"}, {"role": "CHARACTER_IDENTITY_REFERENCE"},
                                 {"role": "CHARACTER_IDENTITY_REFERENCE"}],
        }
        report = evaluate(unit)
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(report["failures"], [])
        self.assertEqual(report["advisories"], ["E01-VU-003:POSE_STATE_CHANGE_PLAYED_CONTINUOUS_IN_SCENE_CHUNK"])
        unit.pop("h3_unit_model")
        self.assertEqual(evaluate(unit)["status"], "FAIL")   # other unit models keep the anchor requirement


if __name__ == "__main__":
    unittest.main()
