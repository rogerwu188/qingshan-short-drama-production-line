"""0899 E23 S6: a 2 s MiniMax-H3 director short unit (PROVIDER_MINIMUM_PADDED to h3_limits.min_unit_seconds)
must pass the paid-submit gates, which used to apply the older 3 / 4 s floors."""

import unittest
from unittest import mock

from tools.performance_tempo_gate import evaluate_batch
from tools.video_model_adapter import validate_model_contract
from tools import production_efficiency_contract as efficiency
from tools import submit_giggle_video_manifest_v2 as submitter


def _task(duration, model="MiniMax-H3"):
    return {"task_key": "E23-VU-001", "model": model, "semantic_video_unit": True, "action_unit": True,
            "duration_seconds": duration, "prompt": "p", "resolution": "768p", "aspect_ratio": "9:16",
            "performance_tempo_contract": {
                "playback_speed": "REAL_TIME_1X", "grouped_editorial_beat_count": 1,
                "atomic_action_windows": [{"start_seconds": 0.0, "end_seconds": 1.5, "action": "look"}]}}


def _codes(task):
    return {row["code"] for row in evaluate_batch([task])["failures"]}


class H3ShortUnitPaidGatesTest(unittest.TestCase):
    def test_tempo_gate_accepts_h3_provider_minimum(self):
        with mock.patch("tools.h3_limits.min_unit_seconds", return_value=2):
            self.assertNotIn("GROUPED_VIDEO_UNIT_DURATION_INVALID", _codes(_task(2)))
            self.assertIn("GROUPED_VIDEO_UNIT_DURATION_INVALID", _codes(_task(1.5)))
            self.assertIn("GROUPED_VIDEO_UNIT_DURATION_INVALID", _codes(_task(2, model="kling")))
        with mock.patch("tools.h3_limits.min_unit_seconds", return_value=4):
            self.assertIn("GROUPED_VIDEO_UNIT_DURATION_INVALID", _codes(_task(2)))

    def test_tempo_gate_scene_chunk_h3_minimum(self):
        task = _task(2)
        task["h3_unit_model"] = "SCENE_CHUNK"
        with mock.patch("tools.h3_limits.min_unit_seconds", return_value=2):
            self.assertNotIn("GROUPED_VIDEO_UNIT_DURATION_INVALID", _codes(task))
            task["duration_seconds"] = 2.5
            self.assertIn("GROUPED_VIDEO_UNIT_DURATION_INVALID", _codes(task))

    def test_model_adapter_uses_h3_limits_minimum(self):
        with mock.patch("tools.h3_limits.min_unit_seconds", return_value=2):
            result = validate_model_contract(_task(2))
            self.assertNotIn("MODEL_DURATION_OUTSIDE_PROVIDER_LIMITS", result["failures"])
            result = validate_model_contract(_task(1))
            self.assertIn("MODEL_DURATION_OUTSIDE_PROVIDER_LIMITS", result["failures"])
        with mock.patch("tools.h3_limits.min_unit_seconds", return_value=4):
            result = validate_model_contract(_task(2))
            self.assertIn("MODEL_DURATION_OUTSIDE_PROVIDER_LIMITS", result["failures"])

    def test_submitter_and_efficiency_gate_follow_h3_limits(self):
        """a3273d8 still refused E23-VU-001 in validate_task ("duration outside 3-15 seconds")."""
        unit = {"unit_id": "E23-VU-001", "model": "MiniMax-H3", "duration_seconds": 2}
        with mock.patch("tools.h3_limits.min_unit_seconds", return_value=2):
            self.assertEqual(submitter._h3_min_seconds(), 2)
            self.assertNotIn("E23-VU-001:H3_DURATION_OUTSIDE_3_TO_15_SECONDS",
                             efficiency.evaluate_grouped_manifest({"units": [unit]})["failures"])
            unit["duration_seconds"] = 1
            self.assertIn("E23-VU-001:H3_DURATION_OUTSIDE_3_TO_15_SECONDS",
                          efficiency.evaluate_grouped_manifest({"units": [unit]})["failures"])
        with mock.patch("tools.h3_limits.min_unit_seconds", return_value=4):
            unit["duration_seconds"] = 2
            self.assertIn("E23-VU-001:H3_DURATION_OUTSIDE_3_TO_15_SECONDS",
                          efficiency.evaluate_grouped_manifest({"units": [unit]})["failures"])
            # never raised above the historical 3 s H3 floor
            unit["duration_seconds"] = 3
            self.assertNotIn("E23-VU-001:H3_DURATION_OUTSIDE_3_TO_15_SECONDS",
                             efficiency.evaluate_grouped_manifest({"units": [unit]})["failures"])


if __name__ == "__main__":
    unittest.main()
