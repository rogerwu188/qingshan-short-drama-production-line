"""Coverage mix (owner 2026-12-04, 0899 E24, a film-school note: 「对话的时候正反打镜头太单调了，偶尔也可以是双人镜头」).

E24 S01 ran six one-face shots in a row (speaker + a back-of-head sliver, alternating).  On 9:16 the director now breaks
every run of more than COVERAGE_ONE_FACE_RUN_MAX one-face shots with a speaking two-shot (listener in profile, lips
closed -- lab 2026-12-04 clip b), gives each dialogue scene of >= 4 lines a two-face framing, keeps the hardest line,
the reaction cut and the push-in, and records ``coverage_variety``.  16:9 and short scenes are unchanged.  Offline.
"""
from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import director_pass as dp  # noqa: E402
from tools.tests.test_e27_prompt_round import scene_contract  # noqa: E402


def render(contract: dict) -> list[str]:
    return [dp.render_kind(s) for s in contract["shots"]]


def longest_one_face(kinds: list[str]) -> int:
    return max((n for _, n in dp._one_face_runs(kinds)), default=0)


class RenderKindTest(unittest.TestCase):
    def test_vocabulary(self):
        def shot(*faces):
            return {"prompt_spec": {"cast": [{"character_id": f"C{i}", "face_visibility": f}
                                             for i, f in enumerate(faces)]}}
        self.assertEqual(dp.render_kind(shot("FRONT_FACE_VISIBLE")), "SINGLE")
        self.assertEqual(dp.render_kind(shot("FRONT_FACE_VISIBLE", "BACK_AND_SHOULDERS_ONLY")), "OTS")
        self.assertEqual(dp.render_kind(shot("FRONT_FACE_VISIBLE", "OTS_LISTENER")), "OTS")
        self.assertEqual(dp.render_kind(shot("FRONT_FACE_VISIBLE", "SOFT_PROFILE")), "OTS")
        self.assertEqual(dp.render_kind(shot("FRONT_FACE_VISIBLE", "THREE_QUARTER_BUST")), "TWO")
        self.assertEqual(dp.render_kind(shot("FRONT_FACE_VISIBLE", dp.TWO_SHOT_LISTENER)), "TWO")
        self.assertEqual(dp.render_kind(shot("FRONT_FACE_VISIBLE", "THREE_QUARTER_BUST", "FRONT_FACE_VISIBLE")),
                         "GROUP")
        self.assertEqual(dp.render_kind(shot("HANDS_ONLY")), "INSERT")
        self.assertEqual(dp._one_face_runs(["SINGLE", "OTS", "TWO", "OTS"]), [(0, 2), (3, 1)])


class CoverageMixTest(unittest.TestCase):
    def test_runs_are_broken_with_speaking_two_shots(self):
        before, _ = dp.direct(scene_contract(8), force=True, aspect="16:9")  # 16:9: no mix -> the raw run
        self.assertGreater(longest_one_face(render(before)), dp.COVERAGE_ONE_FACE_RUN_MAX)
        out, report = dp.direct(scene_contract(8), force=True)
        self.assertEqual(report["status"], "PASS")                          # no content change, no gate
        kinds = render(out)
        self.assertLessEqual(longest_one_face(kinds), dp.COVERAGE_ONE_FACE_RUN_MAX, kinds)
        made = [a for a in report["applied"] if a.startswith("COVERAGE_TWO_SHOT:")]
        self.assertTrue(made)
        self.assertLessEqual(len(made), 8 // 3)                               # occasionally, not the default
        for shot in out["shots"]:
            director = shot["prompt_spec"].get("director") or {}
            if "coverage_two_shot" not in director:
                continue
            lid = director["coverage_two_shot"]["listener"]
            self.assertEqual(dp._cast_row(shot, lid)["face_visibility"], dp.TWO_SHOT_LISTENER)
            self.assertEqual(shot["shot_size"], "MEDIUM")
            self.assertEqual(director["shot_grammar"]["framing"], "TWO")
            self.assertEqual(director["listener_framing"], dp.TWO_SHOT_LISTENER)
            self.assertNotIn("过肩", shot.get("camera", ""))
            self.assertNotIn("后脑与肩", shot["prompt_spec"]["camera_plan"].get("start_framing", ""))
            self.assertEqual(len(dp.visible_cast(shot)), 2)
        # the hardest line (#转折, the push-in) keeps the tightest single
        hard = out["shots"][6]
        self.assertEqual((hard["shot_size"], dp.render_kind(hard)), ("CLOSE_UP", "SINGLE"))
        variety = report["metrics"]["coverage_variety"]
        self.assertEqual(variety["scenes_over_run"], [])
        self.assertEqual(variety["longest_one_face_run"], longest_one_face(kinds))
        self.assertEqual(out["director_pass"]["metrics"]["coverage_variety"], variety)
        self.assertFalse([a for a in report["advisories"] if a.startswith("COVERAGE_")])

    def test_landscape_and_short_scenes_are_unchanged(self):
        _, report = dp.direct(scene_contract(8), force=True, aspect="16:9")
        self.assertFalse([a for a in report["applied"] if a.startswith("COVERAGE_")])
        self.assertIn("coverage_variety", report["metrics"])
        _, short = dp.direct(scene_contract(3), force=True)
        self.assertFalse([a for a in short["applied"] if a.startswith("COVERAGE_")])

    def test_writer_scaled_shots_are_kept_and_recorded(self):
        contract = scene_contract(8)
        for shot in contract["shots"]:
            shot["prompt_spec"]["camera_plan"].pop("scale_source", None)
        out, report = dp.direct(contract, force=True)
        self.assertFalse([a for a in report["applied"] if a.startswith("COVERAGE_TWO_SHOT")])
        self.assertTrue([a for a in report["advisories"] if a.startswith("COVERAGE_RUN_KEPT:")])
        self.assertEqual(report["status"], "PASS")

    def test_kept_shots_are_never_the_two_shot(self):
        # ``keep``: the hardest line, the reaction cut on the reactor's face, the push-in, a mirrored opening
        def run(keep: set[int]) -> tuple[list[str], list[str]]:
            out = scene_contract(8)
            shots = out["shots"]
            people: set[str] = set()
            for s in shots:
                people |= set(dp.visible_cast(s)) | {dp.listener_id(s)}
            applied: list[str] = []
            advisories: list[str] = []
            dp._apply_coverage_mix(out, shots, list(range(8)), people, applied, advisories, keep=keep)
            return [a for a in applied if a.startswith("COVERAGE_TWO_SHOT")], advisories

        made, _ = run(set(range(8)) - {1})
        self.assertEqual([a.split(":")[1] for a in made], ["E09-S01-02"])
        made, advisories = run(set(range(8)))
        self.assertEqual(made, [])
        self.assertTrue(any(a.startswith("COVERAGE_RUN_KEPT:") for a in advisories), advisories)

if __name__ == "__main__":
    unittest.main()
