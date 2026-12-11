"""AUTHORED_BUSINESS_WINS_V1 (焚骨宴 E10 on cluster-2 .11, 2026-12-11).

E10-S01-02: the writer's @演 做 ("Shen Che stops, raises his hand, and rubs the old scar on the back of his hand once
with his thumb") lived in ``performance.authored_en.visible``; PERFORMANCE_VARIETY only read ``business_en``, chose
"sets the jaw" from its vocabulary and appended "the hands staying relaxed and still" -- one H3 prompt then asked for
a hand action and for still hands.  Now the authored visible business wins, no automatic business moves a body part
the writer's performance already moves, and the hands-still note never sits beside an authored hand / object action.

Real E10 data (tools/tests/fixtures/e10_authored_business_shots.json).  Offline, free.
"""
from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import bili_carry as bili  # noqa: E402
from tools import performance_variety as pv  # noqa: E402

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "e10_authored_business_shots.json").read_text("utf-8"))


def _shots(scale: str | None = None) -> list[dict]:
    shots = copy.deepcopy(FIXTURE["shots"])
    if scale:
        for s in shots:
            s["shot_size"] = scale
            s["prompt_spec"]["camera_plan"]["shot_scale"] = scale
    return shots


def _by_id(shots: list[dict]) -> dict[str, dict]:
    return {s["shot_id"]: s["prompt_spec"]["action"] for s in shots}


class AuthoredVisibleWins(unittest.TestCase):
    def test_e10_s01_02_repro_medium(self):
        shots = _shots("MEDIUM")  # the framing of the planned E10-VU-002 prompt
        receipt = pv.assign_episode(shots)
        action = _by_id(shots)["E10-S01-02"]
        business = action["performance_business_en"]
        self.assertEqual(business, "Shen Che stops, raises his hand, and rubs the old scar on the back of his hand "
                                   "once with his thumb")
        self.assertNotIn(pv.HANDS_STILL, business)
        self.assertNotIn("sets the jaw", business)
        row = next(r for r in receipt["rows"] if r["shot_id"] == "E10-S01-02")
        self.assertEqual(row["source"], "AUTHORED_VISIBLE_EN")

    def test_every_e10_line_keeps_its_authored_business(self):
        for scale in ("MEDIUM", "MEDIUM_CLOSE_UP", "WIDE", None):
            shots = _shots(scale)
            receipt = pv.assign_episode(shots)
            for row in receipt["rows"]:
                visible = _by_id(shots)[row["shot_id"]]["performance"]["authored_en"]["visible"].rstrip(".")
                self.assertEqual(row["business_en"], visible, (scale, row))
                self.assertNotIn(pv.HANDS_STILL, row["business_en"])

    def test_label_colon_is_dropped(self):
        perf = {"authored_en": {"visible": "Shen Che: stops and rubs the scar with his thumb."}}
        self.assertEqual(pv.authored_visible_en(perf), "stops and rubs the scar with his thumb")

    def test_generic_or_untranslated_visible_is_not_business(self):
        self.assertEqual(pv.authored_visible_en({"authored_en": {"visible": "沈彻：站定"}}), "")
        self.assertEqual(pv.authored_visible_en(
            {"authored_en": {"visible": "delivers the line with a clear anime gesture and visible posture change"}}), "")


class NoContradictingAutomaticBusiness(unittest.TestCase):
    def _without_visible(self, scale: str = "MEDIUM") -> list[dict]:
        shots = _shots(scale)
        for s in shots:
            s["prompt_spec"]["action"]["performance"]["authored_en"].pop("visible", None)
            s["prompt_spec"]["action"]["performance"]["authored"].pop("visible", None)
        return shots

    def test_no_hands_still_beside_authored_hand_action(self):
        # without @演 做 the vocabulary still chooses, but the leak / end / completion move the hands
        # ("the hand pinching the paper moves behind his back"): never "the hands staying relaxed and still"
        shots = self._without_visible()
        pv.assign_episode(shots)
        for sid, action in _by_id(shots).items():
            self.assertNotIn(pv.HANDS_STILL, action["performance_business_en"], sid)

    def test_no_automatic_family_on_an_authored_body_part(self):
        shots = self._without_visible()
        receipt = pv.assign_episode(shots)
        for row in receipt["rows"]:
            action = _by_id(shots)[row["shot_id"]]
            parts = pv.authored_parts(pv.authored_body_texts(action["performance"], action))
            if row["family"]:
                self.assertFalse(pv.phrase_parts(row["family"], row["business_en"]) & parts, row)

    def test_hands_still_kept_when_nothing_authored_touches_the_hands(self):
        shot = {"shot_id": "X-1", "scene_id": "S1", "shot_size": "MEDIUM",
                "prompt_spec": {"dialogue": "Go.", "cast": [{"character_id": "A"}],
                                "role_semantic_disambiguation": {"lip_owner_id": "A"},
                                "camera_plan": {"shot_scale": "MEDIUM"},
                                "action": {"performance": {"business_en": "sets the jaw"}}}}
        pv.assign_episode([shot])
        self.assertEqual(shot["prompt_spec"]["action"]["performance_business_en"],
                         f"sets the jaw, {pv.HANDS_STILL}")

    def test_everything_authored_means_no_automatic_business(self):
        family, phrase = pv.Tracker().choose(intent="cold", scale="MEDIUM", scene="S1", seed=1,
                                             avoid_parts=("eyes", "brow", "mouth", "jaw", "head", "torso", "legs",
                                                          "breath", pv.HANDS))
        self.assertEqual((family, phrase), (None, ""))


class VisibleRowNotRepeated(unittest.TestCase):
    def test_business_sentence_and_timeline_say_it_once(self):
        shots = _shots("MEDIUM")
        pv.assign_episode(shots)
        action = _by_id(shots)["E10-S01-02"]
        rows = bili.visible_performance_rows(action, "Shen Che", "Ashi")
        self.assertNotIn("visible", [k for k, _ in rows])
        self.assertIn("end", [k for k, _ in rows])
        # without the variety layer the authored row is still rendered
        action.pop("performance_business_en")
        self.assertIn("visible", [k for k, _ in bili.visible_performance_rows(action, "Shen Che", "Ashi")])


if __name__ == "__main__":
    unittest.main()
