import unittest

from tools.performance_tempo_gate import evaluate_batch


def _windows():
    return [
        {"start_seconds": 0.0, "end_seconds": 1.0, "action": "exchange 1"},
        {"start_seconds": 1.1, "end_seconds": 2.1, "action": "exchange 2"},
        {"start_seconds": 2.2, "end_seconds": 3.2, "action": "exchange 3"},
    ]


class PerformanceTempoCombatContractTest(unittest.TestCase):
    def test_sd2_storyboard_provider_duration_keeps_beat_limits(self):
        task = {'model': 'seedance-2.0-pro', 'semantic_video_unit': True,
                'action_unit': True, 'duration_seconds': 15,
                'ordered_prompt_specs': [{'shot_id': f'S{i}'} for i in range(5)],
                'performance_tempo_contract': {
                    'playback_speed': 'REAL_TIME_1X', 'grouped_editorial_beat_count': 5,
                    'atomic_action_windows': [
                        {'start_seconds': i * 3, 'end_seconds': (i + 1) * 3, 'action': 'dialogue'}
                        for i in range(5)]}}
        self.assertEqual(evaluate_batch([task])['status'], 'PASS')
        for duration in (3, 15.5, 16):
            task['duration_seconds'] = duration
            self.assertIn('GROUPED_VIDEO_UNIT_DURATION_INVALID',
                          {r['code'] for r in evaluate_batch([task])['failures']})
        task['duration_seconds'] = 15
        task['performance_tempo_contract']['atomic_action_windows'][0]['end_seconds'] = 4
        self.assertIn('GROUPED_EDITORIAL_BEAT_DURATION_INVALID',
                      {r['code'] for r in evaluate_batch([task])['failures']})

    def test_h3_scene_chunk_uses_provider_duration_range(self):
        task = {'task_key': 'E22-VU-011', 'semantic_video_unit': True,
                'h3_unit_model': 'SCENE_CHUNK', 'action_unit': True,
                'duration_seconds': 13,
                'performance_tempo_contract': {
                    'playback_speed': 'REAL_TIME_1X', 'grouped_editorial_beat_count': 4,
                    'atomic_action_windows': [
                        {'start_seconds': i * 3, 'end_seconds': (i + 1) * 3, 'action': 'dialogue'}
                        for i in range(4)]}}
        self.assertNotIn('GROUPED_VIDEO_UNIT_DURATION_INVALID',
                         {r['code'] for r in evaluate_batch([task])['failures']})
        for duration in (3, 13.5, 16):
            task['duration_seconds'] = duration
            self.assertIn('GROUPED_VIDEO_UNIT_DURATION_INVALID',
                          {r['code'] for r in evaluate_batch([task])['failures']})
        task.pop('h3_unit_model')
        task['duration_seconds'] = 13
        self.assertIn('GROUPED_VIDEO_UNIT_DURATION_INVALID',
                      {r['code'] for r in evaluate_batch([task])['failures']})

    def test_semantic_grouped_unit_allows_multiple_ordered_editorial_beats(self):
        task = {
            "task_key": "GROUPED-8S",
            "shot_type": "SEMANTIC_GROUPED_SCENE_PERFORMANCE",
            "semantic_video_unit": True,
            "action_unit": True,
            "duration_seconds": 8,
            "prompt": "ordered continuous action and dialogue beats",
            "performance_tempo_contract": {
                "playback_speed": "REAL_TIME_1X",
                "grouped_editorial_beat_count": 4,
                "atomic_action_windows": [
                    {"start_seconds": 0.0, "end_seconds": 1.9, "action": "beat 1"},
                    {"start_seconds": 1.9, "end_seconds": 3.4, "action": "beat 2"},
                    {"start_seconds": 3.4, "end_seconds": 5.3, "action": "beat 3"},
                    {"start_seconds": 5.3, "end_seconds": 7.7, "action": "beat 4"},
                ],
            },
        }
        self.assertEqual(evaluate_batch([task])["status"], "PASS")

    def test_semantic_grouped_unit_rejects_a_stretched_editorial_beat(self):
        task = {
            "task_key": "GROUPED-STRETCHED",
            "shot_type": "SEMANTIC_GROUPED_SCENE_PERFORMANCE",
            "semantic_video_unit": True,
            "action_unit": True,
            "duration_seconds": 8,
            "prompt": "ordered continuous action",
            "performance_tempo_contract": {
                "playback_speed": "REAL_TIME_1X",
                "grouped_editorial_beat_count": 2,
                "atomic_action_windows": [
                    {"start_seconds": 0.0, "end_seconds": 4.0, "action": "stretched beat"},
                    {"start_seconds": 4.0, "end_seconds": 8.0, "action": "stretched beat"},
                ],
            },
        }
        result = evaluate_batch([task])
        self.assertEqual(result["status"], "FAIL")
        self.assertIn("GROUPED_EDITORIAL_BEAT_DURATION_INVALID", {row["code"] for row in result["failures"]})

    def test_semantic_grouped_chinese_knife_exchange_cannot_bypass_combat_gate(self):
        task = {
            "task_key": "GROUPED-KNIFE",
            "shot_type": "SEMANTIC_GROUPED_SCENE_PERFORMANCE",
            "semantic_video_unit": True,
            "action_unit": True,
            "duration_seconds": 6,
            "prompt": "短刀直刺胸口，两指捏住刀尖后反拧手腕",
            "performance_tempo_contract": {
                "playback_speed": "REAL_TIME_1X",
                "grouped_editorial_beat_count": 2,
                "atomic_action_windows": [
                    {"start_seconds": 0.0, "end_seconds": 3.0, "action": "短刀直刺"},
                    {"start_seconds": 3.0, "end_seconds": 6.0, "action": "捏住刀尖"},
                ],
            },
        }
        result = evaluate_batch([task])
        codes = {row["code"] for row in result["failures"]}
        self.assertEqual(result["status"], "FAIL")
        self.assertIn("GROUPED_EDITORIAL_BEAT_DURATION_INVALID", codes)
        self.assertIn("GROUPED_COMBAT_CONTINUOUS_REAL_TIME_LOCK_MISSING", codes)
        self.assertIn("GROUPED_COMBAT_TABLEAU_FORBIDDEN_LOCK_MISSING", codes)

    def test_dialogue_performance_is_not_misclassified_as_atomic_action(self):
        task = {
            "task_key": "DIALOGUE-8S",
            "shot_type": "DIALOGUE_PERFORMANCE",
            "action_unit": False,
            "duration_seconds": 8,
            "prompt": "Natural dialogue performance with breathing and micro-expression action.",
            "performance_tempo_contract": {
                "playback_speed": "REAL_TIME_1X",
                "atomic_action_windows": [{"start_seconds": 0.0, "end_seconds": 1.0, "action": "begin speaking"}],
            },
        }
        self.assertEqual(evaluate_batch([task])["status"], "PASS")

    def test_explicit_noncombat_is_not_overridden_by_negative_combat_wording(self):
        task = {
            "task_key": "STRUCTURED-NONCOMBAT",
            "shot_type": "SEMANTIC_GROUPED_SCENE_PERFORMANCE",
            "semantic_video_unit": True,
            "action_unit": True,
            "fight_or_chase": False,
            "combat_or_chase": False,
            "duration_seconds": 4,
            "prompt": "人物端起茶杯，禁止战斗化表演。",
            "performance_tempo_contract": {
                "playback_speed": "REAL_TIME_1X",
                "grouped_editorial_beat_count": 2,
                "atomic_action_windows": [
                    {"start_seconds": 0.0, "end_seconds": 2.0, "action": "端杯"},
                    {"start_seconds": 2.0, "end_seconds": 4.0, "action": "放稳"},
                ],
            },
        }
        result = evaluate_batch([task])
        self.assertEqual(result["status"], "PASS", result)
        self.assertFalse(result["rows"][0]["fight_or_chase"])

    def test_structured_combat_accepts_registered_eight_second_generation_unit(self):
        task = {
        "task_key": "COMBAT-8S",
        "shot_type": "COMBAT",
        "action_unit": True,
        "duration_seconds": 8,
        "prompt": "fast combat exchange",
        "performance_tempo_contract": {
            "playback_speed": "REAL_TIME_1X",
            "primary_exchange_complete_by_seconds": 1.5,
            "aftermath_in_same_edit_shot": False,
            "atomic_action_windows": _windows(),
        },
        }
        self.assertEqual(evaluate_batch([task])["status"], "PASS")

    def test_structured_combat_classification_precedes_semantic_grouped_flag(self):
        task = {
            "task_key": "COMBAT-SEMANTIC-13S",
            "shot_type": "COMBAT",
            "semantic_video_unit": True,
            "action_unit": True,
            "duration_seconds": 13,
            "prompt": "continuous combat exchange",
            "performance_tempo_contract": {
                "playback_speed": "REAL_TIME_1X",
                "primary_exchange_complete_by_seconds": 1.5,
                "aftermath_in_same_edit_shot": False,
                "atomic_action_windows": _windows(),
            },
        }
        self.assertEqual(evaluate_batch([task])["status"], "PASS")


    def test_noncombat_atomic_action_still_rejects_duration_over_four_seconds(self):
        task = {
        "task_key": "NONCOMBAT-5S",
        "shot_type": "GENERAL",
        "action_unit": True,
        "duration_seconds": 5,
        "prompt": "a character opens the door",
        "performance_tempo_contract": {
            "playback_speed": "REAL_TIME_1X",
            "primary_action_complete_by_seconds": 1.0,
            "result_hold_seconds": 0.5,
            "atomic_action_windows": [{"start_seconds": 0.0, "end_seconds": 1.0, "action": "open"}],
        },
        }
        result = evaluate_batch([task])
        self.assertEqual(result["status"], "FAIL")
        self.assertIn("ATOMIC_ACTION_DURATION_INVITES_SLOW_MOTION", {row["code"] for row in result["failures"]})


    def test_structured_combat_rejects_generation_unit_below_eight_seconds(self):
        task = {
        "task_key": "COMBAT-4S",
        "shot_type": "COMBAT",
        "action_unit": True,
        "duration_seconds": 4,
        "prompt": "fast combat exchange",
        "performance_tempo_contract": {
            "playback_speed": "REAL_TIME_1X",
            "primary_exchange_complete_by_seconds": 1.5,
            "aftermath_in_same_edit_shot": False,
            "atomic_action_windows": _windows(),
        },
        }
        result = evaluate_batch([task])
        self.assertEqual(result["status"], "FAIL")
        self.assertIn("COMBAT_GENERATION_DURATION_INVALID", {row["code"] for row in result["failures"]})

    def test_registered_atomic_combat_coverage_allows_single_exchange_four_seconds(self):
        task = {
            "task_key": "COMBAT-RC-C01",
            "shot_type": "COMBAT",
            "combat_generation_mode": "ATOMIC_COVERAGE_REDESIGN",
            "coverage_redesign_origin": {
                "replaces_failed_unit_id": "OLD",
                "decision_ref": "qa/redesign.json",
            },
            "action_unit": True,
            "duration_seconds": 4,
            "prompt": "短刀直刺，两指横向拨开",
            "performance_tempo_contract": {
                "playback_speed": "REAL_TIME_1X",
                "action_onset_by_seconds": 0.0,
                "contact_by_seconds": 3.0,
                "primary_exchange_complete_by_seconds": 4.0,
                "aftermath_in_same_edit_shot": False,
                "result_hold_seconds": 0.2,
                "exchange_plan": [{"action": "one exchange"}],
                "atomic_action_windows": [
                    {"start_seconds": 0.0, "end_seconds": 1.0, "action": "thrust"},
                    {"start_seconds": 1.0, "end_seconds": 2.0, "action": "sidestep"},
                    {"start_seconds": 2.0, "end_seconds": 3.0, "action": "contact"},
                    {"start_seconds": 3.0, "end_seconds": 4.0, "action": "deflect"},
                ],
            },
        }
        self.assertEqual(evaluate_batch([task])["status"], "PASS")


if __name__ == "__main__":
    unittest.main()
