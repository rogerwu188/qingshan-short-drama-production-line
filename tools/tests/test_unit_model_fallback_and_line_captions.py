"""0899 《焚骨宴》 E23 (2026-12-02): a BILI_V1 episode ran LINE_UNIT and nobody could see why, and its correct
model-burned subtitles held the release.

* The SCENE_CHUNK -> LINE_UNIT S2 safety net re-pinned the episode for good on ANY S2 inner failure.  Now the
  re-pin sticks only when the LINE_UNIT recompile passes the stages SCENE_CHUNK failed; a failure LINE_UNIT repeats
  (a broken input, not the chunk model) puts the pin back to SCENE_CHUNK.  Both outcomes write a STATUS.md line.
* fleet_sync reports the episode's pin (model, source, fallback) in every status, and review_upload can fetch it.
* Owner rule "correct burned subtitles -> don't add ours" per LINE_UNIT unit: S7 drops the cue of a line whose
  burn is a verbatim part of that same line; the release accepts a unit whose every OCR'd burn run is a verbatim
  part of its own lines (wherever it sits, whatever a reviewer decided), unless a strict check rejected it."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT / "skills" / "nalu-claude-code" / "scripts",
           ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import final_fix_round as ffr  # noqa: E402
import fleet_sync  # noqa: E402
import nalu_pipeline as pipeline  # noqa: E402

PASS = pipeline.PASS
CHUNK_STAGES = ("4.0_editorial_seedance_manifest", "4.1_grouping_spec", "4.2_compile_video_unit_plan",
                "4.2b_video_unit_grouping_gate")


class _Ctx:
    def __init__(self, root: Path):
        self.episode = "E23"
        pre = root / "work" / "E23" / "preproduction"
        pre.mkdir(parents=True)
        gsm = root / "gsm.json"
        gsm.write_text("{}", encoding="utf-8")
        self.p = SimpleNamespace(preprod=pre, preprod_report=pre / "E23_PREPRODUCTION_REPORT.json", gsm=gsm, gsm_own=gsm,
                                 contract=root / "missing_contract.json",
                                 machine_gate_bundle=pre / "bundle.json", keyframes=pre / "keyframes")
        self.lines: list[str] = []
        self.runs: list[str] = []

    def say(self, line: str) -> None:
        self.lines.append(line)


def _fake_compile(ctx: _Ctx, failing: dict[str, tuple[str, ...]]):
    """ctx.run stand-in for build_nalu_preproduction: reads the pin like the real compile and writes a report whose
    failing stages depend on the pinned model."""
    def run(_argv, name=""):
        pin = json.loads((ctx.p.preprod / "H3_UNIT_MODEL.json").read_text(encoding="utf-8"))
        model = pin["h3_unit_model"]
        ctx.runs.append(f"{name}:{model}")
        bad = failing.get(model, ())
        stages = [{"stage": s, "status": "FAIL" if s in bad else PASS}
                  for s in ("1.4_subspace_plan_and_space_gate", *CHUNK_STAGES)]
        ctx.p.preprod_report.write_text(json.dumps({"stages": stages}), encoding="utf-8")
        return {"name": name, "exit_code": 2 if bad else 0}
    return run


class S2FallbackTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.ctx = _Ctx(self.root)
        (self.ctx.p.preprod / "H3_UNIT_MODEL.json").write_text(json.dumps(
            {"schema": "nalu.h3_unit_model_pin.v1", "episode": "E23", "h3_unit_model": "SCENE_CHUNK",
             "source": "resolved"}), encoding="utf-8")
        self.patches = [mock.patch.object(pipeline, "RUNTIME", self.root / "runtime"),
                        mock.patch.object(pipeline, "ensure_episode_inputs", lambda ctx: {"status": PASS}),
                        mock.patch.object(pipeline, "s2_argv", lambda ctx, **kw: ["build"]),
                        mock.patch.object(pipeline, "_units_with_bound_submission", lambda ctx: set()),
                        mock.patch.object(pipeline, "timing_map", lambda ctx, **kw: {})]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self._tmp.cleanup()

    def pin(self) -> dict:
        return json.loads((self.ctx.p.preprod / "H3_UNIT_MODEL.json").read_text(encoding="utf-8"))

    def status_md(self) -> str:
        path = self.root / "runtime" / "series" / "STATUS.md"
        return path.read_text(encoding="utf-8") if path.is_file() else ""

    def test_failure_line_unit_repeats_keeps_scene_chunk(self):
        # E23-like: an input problem fails 4.0 on BOTH models -- not the chunk model's fault
        self.ctx.run = _fake_compile(self.ctx, {"SCENE_CHUNK": ("4.0_editorial_seedance_manifest",),
                                                "LINE_UNIT": ("4.0_editorial_seedance_manifest",)})
        res = pipeline.stage_s2(self.ctx, with_keyframes=True)
        self.assertEqual(res.status, pipeline.BLOCKED)
        pin = self.pin()
        self.assertEqual(pin["h3_unit_model"], "SCENE_CHUNK")
        self.assertEqual(pin["source"], "resolved")
        self.assertEqual(pin["fallback_attempts"][0]["outcome"], "REVERTED")
        self.assertEqual(pin["fallback_attempts"][0]["line_unit_failed_too"], ["4.0_editorial_seedance_manifest"])
        self.assertEqual([r.split(":")[1] for r in self.ctx.runs], ["SCENE_CHUNK", "LINE_UNIT", "SCENE_CHUNK"])
        self.assertIn("E23 H3_UNIT_MODEL_FALLBACK reverted, stays SCENE_CHUNK", self.status_md())
        self.assertIn("4.0_editorial_seedance_manifest=FAIL", " ".join(res.blockers))

    def test_chunk_only_failure_keeps_the_line_unit_fallback_loudly(self):
        self.ctx.run = _fake_compile(self.ctx, {"SCENE_CHUNK": ("4.1_grouping_spec",)})
        res = pipeline.stage_s2(self.ctx, with_keyframes=True)
        self.assertEqual(res.status, PASS)
        pin = self.pin()
        self.assertEqual((pin["h3_unit_model"], pin["source"]), ("LINE_UNIT", "SCENE_CHUNK_COMPILE_FALLBACK"))
        self.assertEqual(pin["failed_stages"], ["4.1_grouping_spec"])
        self.assertEqual(pin["source_before_fallback"], "resolved")
        self.assertIn("H3_UNIT_MODEL_FALLBACK kept", self.status_md())

    def test_failed_again_helper(self):
        stages = {"4.0_editorial_seedance_manifest": "FAIL", "4.1_grouping_spec": PASS}
        self.assertEqual(pipeline.s2_fallback_failed_again(
            ["4.0_editorial_seedance_manifest", "4.1_grouping_spec"], {"exit_code": 2}, stages, True),
            ["4.0_editorial_seedance_manifest"])
        self.assertEqual(pipeline.s2_fallback_failed_again(["S2_COMPILE_CRASHED"], {"exit_code": 1}, {}, False),
                         ["S2_COMPILE_CRASHED"])
        self.assertEqual(pipeline.s2_fallback_failed_again(["S2_COMPILE_CRASHED"], {"exit_code": 0}, {}, True), [])


class FleetUnitModelStatusTest(unittest.TestCase):
    def test_pin_and_fallback_are_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = Path(tmp)
            pre = engine / "workflow" / "nalu" / "E23" / "preproduction"
            self.assertIsNone(fleet_sync.h3_unit_model_status(engine, "E23"))
            pre.mkdir(parents=True)
            (pre / "H3_UNIT_MODEL.json").write_text(json.dumps(
                {"h3_unit_model": "LINE_UNIT", "source": "SCENE_CHUNK_COMPILE_FALLBACK",
                 "failed_stages": ["4.1_grouping_spec"], "recorded_at": "t"}), encoding="utf-8")
            with mock.patch.dict("os.environ", {}, clear=False) as env:
                env.pop("NALU_WORK_ROOT", None)
                got = fleet_sync.h3_unit_model_status(engine, "E23")
            self.assertEqual(got, {"model": "LINE_UNIT", "source": "SCENE_CHUNK_COMPILE_FALLBACK", "fallback": True,
                                   "failed_stages": ["4.1_grouping_spec"], "at": "t"})


def _sus(text, window, where="画面", decision="DISMISSED"):
    return {"id": "S", "decision": decision, "reason": "正常字幕",
            "suspect": {"kind": "burned_text", "window": window, "where": where, "text": text}}


class LineUnitCorrectBurnReleaseTest(unittest.TestCase):
    SEGMENTS = [{"unit_id": "E23-VU-019", "output_start": 67.0, "output_end": 72.6},
                {"unit_id": "E23-VU-018", "output_start": 64.3, "output_end": 67.0}]
    LINES = {"E23-VU-019": ["再备两匹衬布。明日答谢她，别碰府里的话。"], "E23-VU-018": ["那我让婆子把话捎到。"]}

    def run_rule(self, checks, verdicts=None):
        record = {"unresolved": [{"kind": "BURNED_TEXT", "unit_id": "E23-VU-019", "state": "UNRESOLVED"}]}
        obj = ffr.objective_defects(record, suspect_checks=checks, segments=self.SEGMENTS, unit_lines=self.LINES,
                                    burn_verdicts=verdicts or {})
        return obj["unresolved_burns"][0], obj

    def test_correct_parts_anywhere_are_accepted(self):
        burn, obj = self.run_rule([_sus("再备两匹衬布", [67.25, 68.5]), _sus("明日答谢她", [69.5, 70.75]),
                                   _sus("别碰府里的话", [71.25, 72.5])])
        self.assertEqual((burn["blocking"], burn.get("accepted")), (False, ffr.BURN_ACCEPTED_PARTIAL))
        self.assertNotIn("BURN_UNRESOLVED", obj["blocking_classes"])

    def test_one_wrong_run_or_a_rejected_line_keeps_the_hold(self):
        burn, _ = self.run_rule([_sus("再备两匹衬布", [67.25, 68.5]), _sus("明日答谢他", [69.5, 70.75])])
        self.assertTrue(burn["blocking"])
        burn, _ = self.run_rule([_sus("再备两匹衬布", [67.25, 68.5])], verdicts={"E23-VU-019": ["REJECT_WRONG"]})
        self.assertTrue(burn["blocking"])

    def test_misread_stacked_line_is_not_guessed_correct(self):
        # E23-VU-018: the local OCR reads the stacked pair as 销 / 捐 for 捎 -- not provably correct, stays held
        record = {"unresolved": [{"kind": "BURNED_TEXT", "unit_id": "E23-VU-018"}]}
        obj = ffr.objective_defects(record, suspect_checks=[
            _sus("那我让婆子把话销到 / 那我让婆子把话捐到。", [64.75, 66.75], where="字幕带", decision="CONFIRMED")],
            segments=self.SEGMENTS, unit_lines=self.LINES)
        self.assertIn("BURN_UNRESOLVED", obj["blocking_classes"])


if __name__ == "__main__":
    unittest.main()
