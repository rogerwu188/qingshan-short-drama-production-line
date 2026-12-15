"""RUNTIME_BAND_V1 (owner 2026-12-15): the S1 cut estimate must sit within target +/-10 %.

焚骨宴 E13 shipped a 108.1 s cut (111.1 s with the end card) for a 90 s brief: S1 estimated 109 s, but only the nominal
sum was held (<= 1.3 x target = 117 s) and the estimate only warned below 0.95 x.  Outside the band the writer's
existing revise round now gets a concrete trim / add plan; never a BLOCK gate, never a loop.

The calibration fixture holds the six measured episodes (minimised generation contracts + the real cut content
seconds from their agentcut timelines, read-only 2026-12-15).
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import nalu_pipeline as npl  # noqa: E402
import revise_router as rr  # noqa: E402
import screenplay_compile as spc  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "runtime_band" / "measured_episodes.json"
EPISODES = json.loads(FIXTURE.read_text(encoding="utf-8"))["episodes"]


def estimate(key: str, *, render_style: str | None = None) -> dict:
    ep = EPISODES[key]
    style = ep["render_style"] if render_style is None else render_style
    return spc.cut_runtime_estimate(ep["shots"], target=ep["target_seconds"], language=ep["dialogue_language"],
                                    unit_model=ep["h3_unit_model"],
                                    render_style="" if style == "live_action" else style)


class CalibrationTest(unittest.TestCase):
    """The estimator against the real cuts: E10-E13 (zh, SCENE_CHUNK), the Spanish E01 (es, SCENE_CHUNK) and the
    US cartoon E01 (en, LINE_UNIT, anime)."""

    REAL = {"fgy_E10": (93.0, 92.55), "fgy_E11": (92.5, 95.06), "fgy_E12": (95.0, 94.67),
            "fgy_E13": (109.0, 108.1), "es_E01": (89.5, 88.81), "cartoon_E01": (87.0, 86.45)}

    def test_every_measured_episode_within_three_percent(self):
        errors = []
        for key, (want_est, cut) in self.REAL.items():
            self.assertAlmostEqual(EPISODES[key]["cut_content_seconds"], cut, delta=0.01)
            got = estimate(key)["estimated_cut_seconds"]
            self.assertAlmostEqual(got, want_est, delta=0.05, msg=key)
            errors.append((got - cut) / cut)
            self.assertLess(abs(got - cut) / cut, 0.03, msg=f"{key}: {got} vs cut {cut}")
        self.assertLess(abs(sum(errors) / len(errors)), 0.01)  # no systematic bias left

    def test_cartoon_bias_was_the_live_action_speech_rate(self):
        # S1 read 76.2 s for the 86.45 s cartoon cut (-11.9 %): 17 dialogue units delivered at 2.64 words/s, not 3.1
        self.assertAlmostEqual(estimate("cartoon_E01", render_style="live_action")["estimated_cut_seconds"], 76.2,
                               delta=0.05)
        self.assertEqual(spc.CUT_ANIME_RATE_FACTOR, 0.85)
        line = "Bill Driscoll：Sam, that house is mortgaged to him twice over, and he knows it."  # 13 words
        self.assertAlmostEqual(spc._cut_dialogue_seconds(line, "en"), 4.44, delta=0.01)
        self.assertAlmostEqual(spc._cut_dialogue_seconds(line, "en", "anime"), 5.18, delta=0.01)

    def test_anime_factor_never_touches_chinese_lines(self):
        line = "阿拾：纸我拿着，你手上不用再按了。"
        self.assertEqual(spc._cut_dialogue_seconds(line, "zh"), spc._cut_dialogue_seconds(line, "zh", "anime"))


class BandTest(unittest.TestCase):
    def test_e13_is_long_with_a_concrete_trim_plan(self):
        est = estimate("fgy_E13")
        self.assertEqual(est["band_seconds"], [81.0, 99.0])
        self.assertEqual(est["warning"], "RUNTIME_ESTIMATE_LONG:109s>99s(target 90s)")
        plan = spc.runtime_band_plan(est)
        self.assertIn("至少删 10 秒", plan)
        self.assertIn("最好删约 19 秒", plan)
        self.assertIn("S02 70 秒", plan.split("按场用时")[1].split("。")[0].split("，")[0])  # longest scene first
        self.assertIn("E13-S02-06", plan)  # the longest line is named
        self.assertNotIn("加", plan.split("不删剧情事件")[0].split("最长的台词")[0])  # compress, never pad
        self.assertTrue(spc.runtime_long_fix(est).startswith(spc.RUNTIME_LONG_FIX))

    def test_in_band_episodes_get_no_warning(self):
        for key in ("fgy_E10", "fgy_E11", "fgy_E12", "es_E01", "cartoon_E01"):
            self.assertEqual(estimate(key)["warning"], "", key)
            self.assertEqual(spc.runtime_band_plan(estimate(key)), "", key)

    def test_short_edge_is_ninety_percent(self):
        shot = lambda i: {"shot_id": f"E05-S0{1 + i % 3}-{i:02d}", "prompt_spec": {"beat_role": "BEAT"}}  # noqa: E731
        short = spc.cut_runtime_estimate([shot(i) for i in range(26)], target=90)  # 26 x 3.0 = 78 s
        self.assertEqual(short["warning"], "RUNTIME_ESTIMATE_SHORT:78s<81s(target 90s)")
        plan = spc.runtime_band_plan(short)
        self.assertIn("至少补 3 秒", plan)
        self.assertIn("不加无声插入镜", plan)
        inside = spc.cut_runtime_estimate([shot(i) for i in range(28)], target=90)  # 84 s: was SHORT at 0.95
        self.assertEqual(inside["warning"], "")


class S1LengthCheckTest(unittest.TestCase):
    def check(self, key: str, *, style: str = "live_action") -> dict:
        ep = EPISODES[key]
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            contract = d / "contract.json"
            contract.write_text(json.dumps({"shots": ep["shots"], "dialogue_language": ep["dialogue_language"]},
                                           ensure_ascii=False), encoding="utf-8")
            (d / "briefs").mkdir()
            (d / "briefs" / "E13_PRODUCTION_BRIEF.json").write_text(json.dumps({"target_seconds": 90}))
            ctx = SimpleNamespace(episode="E13", p=SimpleNamespace(contract=contract), render_style=style)
            with mock.patch.object(npl, "RUNTIME", d), mock.patch.object(npl, "_camera_grammar_on", lambda _c: True), \
                    mock.patch.object(npl, "s1_unit_model", lambda _c, _k: ep["h3_unit_model"]):
                return npl.script_length_check(ctx)

    def test_e13_advisory_is_long_and_never_a_block(self):
        out = self.check("fgy_E13")
        self.assertEqual(out["status"], npl.PASS)  # authored 111.5 s <= 117 s: no hard stop, as before
        self.assertEqual(out["cut_estimate_seconds"], 109.0)
        self.assertEqual(out["band_seconds"], [81.0, 99.0])
        self.assertTrue(out["advisory"].startswith("RUNTIME_ESTIMATE_LONG:109s>99s(target 90s): "))
        self.assertIn("压缩方案（RUNTIME_BAND_V1）", out["advisory"])

    def test_cartoon_reads_its_render_style(self):
        self.assertEqual(self.check("cartoon_E01", style="anime")["cut_estimate_seconds"], 87.0)
        self.assertIn("advisory", self.check("cartoon_E01"))  # live-action rate: 76.2 s -> SHORT (the old bias)


class RuntimeFeedbackRoundsTest(unittest.TestCase):
    """Rounds of the band: routed while the estimate moves toward the band, then admitted and recorded."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = SimpleNamespace(logs=Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def run_round(self, est: float, tag: str) -> tuple[str, dict]:
        advisory = f"RUNTIME_ESTIMATE_LONG:{est:g}s>99s(target 90s): compress"
        length = {"cut_estimate_seconds": est, "advisory": advisory}
        shas = {"screenplay": tag}
        out = npl.s1_runtime_feedback(self.p, shas, length)
        if out:  # what the S1 integrity loop stores for a failing script
            npl.s1_integrity_round(self.p, shas, [out])
        return out, length

    def test_routed_while_improving_then_capped(self):
        out, length = self.run_round(109, "a")
        self.assertTrue(out.startswith("RUNTIME_ESTIMATE_LONG"))
        self.assertEqual(length["runtime_band"]["decision"], "ROUTED")
        self.assertTrue(self.run_round(109, "a")[0])  # the same bytes again stay that round
        out, length = self.run_round(102, "b")  # 10 s -> 3 s outside: progress, second round
        self.assertTrue(out)
        self.assertEqual(length["runtime_band"]["previous_gap_seconds"], 10.0)
        out, length = self.run_round(100.5, "c")  # still improving, but two rounds were sent
        self.assertEqual(out, "")
        self.assertEqual(length["runtime_band"]["code"], "RUNTIME_ESTIMATE_ADMITTED_AFTER_ROUNDS")

    def test_no_progress_is_admitted_not_looped(self):
        self.run_round(109, "a")
        out, length = self.run_round(108.8, "b")  # 0.2 s closer: not progress
        self.assertEqual(out, "")
        self.assertEqual(length["runtime_band"]["decision"], "ADMITTED_NO_PROGRESS")
        self.assertEqual(length["runtime_band"]["code"], "RUNTIME_ESTIMATE_ADMITTED_NO_PROGRESS")

    def test_in_band_is_recorded_and_owes_nothing(self):
        length = {"cut_estimate_seconds": 93.0}
        self.assertEqual(npl.s1_runtime_feedback(self.p, {"x": "1"}, length), "")
        self.assertEqual(length["runtime_band"]["decision"], "IN_BAND")

    def test_long_is_an_integrity_code_with_a_measured_gap(self):
        self.assertIn("RUNTIME_ESTIMATE_LONG", npl.S1_INTEGRITY_PREFIXES)
        rules, count = npl.s1_integrity_rule_profile(["RUNTIME_ESTIMATE_LONG:109s>99s(target 90s): compress"])
        self.assertEqual(rules, ["RUNTIME_ESTIMATE_LONG"])
        self.assertEqual(count, 10.0)

    def test_the_writer_compresses_it(self):
        self.assertEqual(rr.classify_row("- RUNTIME_ESTIMATE_LONG:109s>99s(target 90s): compress"), "opus")


if __name__ == "__main__":
    unittest.main()


class WriterFeedbackTest(unittest.TestCase):
    def test_revision_request_carries_the_full_plan(self):
        import opus_screenplay_writer as osw
        est = estimate("fgy_E13")
        advisory = f"{est['warning']}: {spc.runtime_long_fix(est)}"
        length = {"cut_estimate_seconds": 109.0, "advisory": advisory, "status": "PASS",
                  "runtime_band": {"decision": "ROUTED"}}
        with tempfile.TemporaryDirectory() as d:
            runtime = Path(d) / "runtime"
            (runtime / "runtime" / "pipeline_state").mkdir(parents=True)
            (runtime / "runtime" / "pipeline_state" / "E13.json").write_text(json.dumps(
                {"stages": {"S1": {"blockers": [advisory], "details": {"script_length": length}}}},
                ensure_ascii=False), encoding="utf-8")
            text = osw.s1_feedback(Path(d) / "engine", runtime, "E13")
        self.assertIn("成片时长压缩方案（RUNTIME_BAND_V1）", text)
        self.assertIn("E13-S02-06", text)  # beyond the 300-character blocker row
        self.assertIn("不删剧情事件", text)
