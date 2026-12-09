"""FIGHT_UNIT_LOUDNESS_ROLE_V1 (Mac lines L03 E02/E03 + L02 E04 S7, 2026-12-09): silent fight units are levelled as
ACTION (staged level with the dialogue, accepted up to -11 LUFS in the release), not AMBIENCE; every fight unit of
an action episode used to fail its -16 AMBIENCE ceiling (RELEASE_AUDIO_LEVELLING_FAILED)."""

from __future__ import annotations

import unittest

from tools.level_native_release_audio import fight_unit, unit_role
from tools.native_audio_loudness_contract import (
    ROLE_ACCEPTANCE_RANGES_LUFS,
    ROLE_TARGETS_LUFS,
    evaluate_unit_loudness,
    plan_static_gain,
)


def unit(*actions, beat="", dialogue=""):
    return {"narrative_beat": beat, "action_classification": "GENERAL_PERFORMANCE",
            "ordered_prompt_specs": [{"action": a, "dialogue": dialogue} for a in actions]}


class FightUnitRoleTest(unittest.TestCase):
    def test_action_beat_shot_is_action(self) -> None:
        u = unit({"primary_action": "Graziana 顺着蹲势把右肘往上砸，肘尖砸在 Crusher 下巴上",
                  "action_beat": {"index": 1, "of": 1, "seconds": 3.0, "source": "writer"}})
        self.assertTrue(fight_unit(u))
        self.assertEqual(unit_role(u), "ACTION")

    def test_gunfight_text_is_action(self) -> None:
        # L03 E03 VU-004: no action_beat, GENERAL_PERFORMANCE, the old token list missed it
        u = unit({"primary_action": "Crusher 转身，右手抬枪对准走廊这一头扣下扳机；子弹擦过酒箱顶端，最上面那只酒瓶炸开"})
        self.assertEqual(unit_role(u), "ACTION")

    def test_english_business_and_legacy_string_action(self) -> None:
        self.assertEqual(unit_role(unit({"business_en": "He punches Crusher in the jaw."})), "ACTION")
        self.assertEqual(unit_role(unit("苏长今一脚踹在陆惊野胸口")), "ACTION")

    def test_quiet_and_fall_only_units_stay_ambience(self) -> None:
        self.assertEqual(unit_role(unit({"primary_action": "酒肆魔修把半张旧图往袖里一收"})), "AMBIENCE")
        # a bare collapse is not a fight (L01 E01 VU-017: a body sinks and changes form)
        self.assertEqual(unit_role(unit({"primary_action": "商余烬双膝弯曲，身体继续下沉，瘫倒在碎石上"})), "AMBIENCE")
        self.assertEqual(unit_role(unit()), "AMBIENCE")

    def test_dialogue_wins_over_fight(self) -> None:
        u = unit({"primary_action": "她抬枪连开两枪", "action_beat": {"index": 1}}, dialogue="她：Down.")
        self.assertEqual(unit_role(u), "DIALOGUE")


class ActionLoudnessContractTest(unittest.TestCase):
    def test_action_is_staged_level_with_dialogue(self) -> None:
        self.assertEqual(ROLE_TARGETS_LUFS["ACTION"], ROLE_TARGETS_LUFS["DIALOGUE"])
        self.assertEqual(plan_static_gain(-11.0, -6.0, "ACTION")["gain_db"], -7.0)

    def test_fight_episode_units_at_program_level_pass(self) -> None:
        # L03 E03 replay with fight units staged at -18: program gain ~+4.9, units scatter around -14
        rows = [{"unit_id": f"U{i}", "role": "ACTION", "integrated_loudness_lufs": v}
                for i, v in enumerate((-15.4, -15.4, -12.3, -13.0, -14.3, -14.6, -16.9, -12.6, -12.4))]
        rows.insert(2, {"unit_id": "D1", "role": "DIALOGUE", "integrated_loudness_lufs": -13.9})
        self.assertEqual(evaluate_unit_loudness(rows), [])

    def test_real_action_failures_still_fail(self) -> None:
        lo, hi = ROLE_ACCEPTANCE_RANGES_LUFS["ACTION"]
        self.assertEqual((lo, hi), (-23.0, -11.0))
        failures = evaluate_unit_loudness([
            {"unit_id": "HOT", "role": "ACTION", "integrated_loudness_lufs": -10.2},
            {"unit_id": "OK", "role": "ACTION", "integrated_loudness_lufs": -14.0},
            {"unit_id": "MUTE", "role": "ACTION", "integrated_loudness_lufs": -24.5},
        ])
        self.assertIn("UNIT_LOUDNESS_OUT_OF_ROLE_RANGE:HOT:-10.2:ACTION", failures)
        self.assertIn("UNIT_LOUDNESS_OUT_OF_ROLE_RANGE:MUTE:-24.5:ACTION", failures)
        self.assertTrue(any(f.startswith("ADJACENT_UNIT_LOUDNESS_DELTA_EXCEEDED:OK->MUTE") for f in failures))


if __name__ == "__main__":
    unittest.main()
