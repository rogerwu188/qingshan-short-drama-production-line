"""S7 continuous sound + dead-frame trim (owner 2026-12-09, Mac action clips L01/L02/L03 E02).

1. music: an episode without a paid cue gets one continuous, scene-matched fallback music bed (s7_music_bed), not
   the ambient bed alone; only an explicit creative silence stays silent.
2. sound across cuts: a cut between two units without a line overlaps their action sound (ACTION_CROSSFADE_S).
3. dead frames: a unit's static head / frozen tail is trimmed on the action (s7_dead_frame_trim), measured on the
   real L03 E02 motion curves (fixture), never into speech, never below the floors.
"""
from __future__ import annotations

import copy
import json
import math
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
for _p in (ROOT / "lines" / "nalu" / "runtime" / "tools", ROOT / "tools", ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import s7_audio_smoothing as sm  # noqa: E402
import s7_dead_frame_trim as dead  # noqa: E402
import s7_music_bed as mb  # noqa: E402

FIXTURE = json.loads((ROOT / "tools/tests/fixtures/s7_dead_trim_L03E02_motion.json").read_text(encoding="utf-8"))
MOTION = FIXTURE["units"]


def _row(uid, kind="SILENT", a=0.0, b=4.458333, reasons=None, **extra):
    return {"unit_id": uid, "kind": kind, "original_seconds": 4.458333, "before_in": 0.0, "before_out": 4.458333,
            "after_in": a, "after_out": b, "reasons": list(reasons or []), **extra}


def _grouping(uids, starts=None):
    return {"units": [{"unit_id": u, "h3_unit_model": "SCENE_CHUNK",
                       "scene_chunk": {"starts": (starts or {}).get(u, [0.0])}} for u in uids]}


class DeadFrameTrimTest(unittest.TestCase):
    def test_frozen_tail_and_static_head_are_cut_on_the_action(self) -> None:
        # L03 E02 as S7 left it: VU-002 peak-window cut to 3.484, VU-003/004 whole takes; VU-006 is the dialogue unit
        report = {"before_total_seconds": 16.0, "units": [
            _row("E02-VU-002", b=3.484, reasons=["PEAK_WINDOW"]), _row("E02-VU-003"), _row("E02-VU-004"),
            _row("E02-VU-099", kind="SPEAKING")]}
        grouping = _grouping(["E02-VU-002", "E02-VU-003", "E02-VU-004", "E02-VU-099"],
                             {"E02-VU-003": [0.0, 1.4, 2.7], "E02-VU-004": [0.0, 2.0]})
        summary = dead.apply(report, grouping, MOTION, {}, runtime_floor_seconds=0.0)
        rows = {r["unit_id"]: r for r in report["units"]}
        self.assertEqual(summary["status"], "APPLIED")
        # VU-002 opens on a still frame for ~0.33 s: the in-point moves to just before the motion
        self.assertAlmostEqual(rows["E02-VU-002"]["after_in"], 0.213, places=2)
        self.assertIn(dead.TRIM_DEAD_HEAD, rows["E02-VU-002"]["reasons"])
        # VU-003 freezes after ~3.6 s; the tail never goes before its last planned cut + the minimum shot (3.9)
        self.assertAlmostEqual(rows["E02-VU-003"]["after_out"], 3.9, places=2)
        self.assertIn(dead.TRIM_DEAD_TAIL, rows["E02-VU-003"]["reasons"])
        self.assertGreater(rows["E02-VU-004"]["after_in"], 0.1)
        self.assertLess(rows["E02-VU-004"]["after_out"], 4.4)
        # the last unit (no motion fixture here) is untouched
        self.assertEqual(rows["E02-VU-099"]["reasons"], [])

    def test_never_cuts_into_speech(self) -> None:
        # VU-006: motion dies at ~3 s but the line runs to 4.24 s -> the tail stays past the line
        out = dead.plan_unit(MOTION["E02-VU-006"]["values"], 24.0, (0.0, 4.38), speech=[(1.9, 4.24)])
        self.assertEqual(out["tail"], 0.0)
        self.assertEqual(out["head"], 0.0)
        out = dead.plan_unit(MOTION["E02-VU-003"]["values"], 24.0, (0.0, 4.458), speech=[(0.5, 4.2)])
        self.assertGreaterEqual(out["after"][1], 4.2 + dead.SPEECH_TAIL_GUARD - 1e-6 if 4.2 + 0.4 < 4.458 else 4.458)

    def test_keeps_minimum_length_and_authored_beats(self) -> None:
        flat_then_move = [0.5] * 60 + [12.0] * 6 + [0.5] * 40
        out = dead.plan_unit(flat_then_move, 24.0, (0.0, 4.4))
        self.assertGreaterEqual(out["after"][1] - out["after"][0], dead.MIN_UNIT_SECONDS - 1e-6)
        self.assertLessEqual(out["head"], dead.MAX_HEAD_SECONDS + 1e-6)
        kept = dead.plan_unit(flat_then_move, 24.0, (0.0, 4.4), keep_head=True, keep_tail=True)
        self.assertEqual((kept["head"], kept["tail"]), (0.0, 0.0))

    def test_runtime_floor_scales_the_trims(self) -> None:
        report = {"units": [_row("E02-VU-003"), _row("E02-VU-004"), _row("E02-VU-099")]}
        grouping = _grouping(["E02-VU-003", "E02-VU-004", "E02-VU-099"])
        total = 3 * 4.458333
        summary = dead.apply(report, grouping, MOTION, {}, runtime_floor_seconds=total - 0.3)
        self.assertLess(summary["scale"], 1.0)
        self.assertGreaterEqual(report["after_total_seconds"], total - 0.3 - 1e-3)

    def test_switch_off(self) -> None:
        self.assertFalse(dead.enabled({}, {"NALU_S7_DEAD_TRIM": "off"}))
        self.assertFalse(dead.enabled({"s7_dead_trim": "OFF"}, {}))
        report = {"units": [_row("E02-VU-003")]}
        self.assertEqual(dead.apply(report, _grouping(["E02-VU-003", "X"]), MOTION, {}, is_enabled=False)["status"],
                         "DISABLED")
        self.assertEqual(report["units"][0]["reasons"], [])

    def test_merge_carries_the_trim_into_the_build_reports(self) -> None:
        import performance_cut as perf  # noqa: PLC0415
        self.assertIn(dead.TRIM_DEAD_HEAD, perf.REASONS)
        report = {"schema": perf.SCHEMA, "units": [_row("E02-VU-003")]}
        dead.apply(report, _grouping(["E02-VU-003", "X"], {"E02-VU-003": [0.0, 1.4, 2.7]}), MOTION, {})
        tail, head = perf.merge({"units": [{"unit_id": "E02-VU-003"}]}, {"units": [{"unit_id": "E02-VU-003"}]},
                                report)
        self.assertTrue(tail["units"][0]["trimmed"])
        self.assertAlmostEqual(tail["units"][0]["kept_seconds"], 3.9, places=2)


class MotionTailCutTest(unittest.TestCase):
    """S6 cut on action (real_final_frames/<unit>.motion_tail.json): the out-point is the successor's start frame."""

    def _tails(self, payloads):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        for uid, payload in payloads.items():
            (root / f"{uid}{dead.MOTION_TAIL_SUFFIX}").write_text(
                payload if isinstance(payload, str) else json.dumps(payload), encoding="utf-8")
        return dead.read_motion_tails(root, list(payloads) + ["E02-VU-404"])

    def test_reader_fails_open(self) -> None:
        tails = self._tails({"E02-VU-003": {"cut_at_seconds": 3.25, "frozen_seconds": 1.2,
                                            "successor_unit_id": "E02-VU-004"},
                             "E02-VU-005": "{not json", "E02-VU-006": {"frozen_seconds": 1.0}})
        self.assertEqual(list(tails), ["E02-VU-003"])
        self.assertEqual(tails["E02-VU-003"]["successor_unit_id"], "E02-VU-004")
        self.assertEqual(dead.read_motion_tails(None, ["x"]), {})

    def test_out_point_is_the_cut_and_successor_head_kept(self) -> None:
        tails = self._tails({"E02-VU-003": {"cut_at_seconds": 3.25, "frozen_seconds": 1.2,
                                            "successor_unit_id": "E02-VU-004"}})
        report = {"units": [_row("E02-VU-003"), _row("E02-VU-004"), _row("E02-VU-099")]}
        summary = dead.apply(report, _grouping(["E02-VU-003", "E02-VU-004", "E02-VU-099"]), MOTION, {},
                             runtime_floor_seconds=12.0, motion_tails=tails)
        rows = {r["unit_id"]: r for r in report["units"]}
        self.assertEqual(rows["E02-VU-003"]["after_out"], 3.25)          # exact, not scaled by the floor
        self.assertIn(dead.MOTION_TAIL_CUT, rows["E02-VU-003"]["reasons"])
        self.assertEqual(rows["E02-VU-004"]["after_in"], 0.0)            # the successor opens inside the motion
        self.assertEqual(summary["motion_tail_cuts"][0]["successor"], "E02-VU-004")

    def test_never_into_speech_or_below_min_shot(self) -> None:
        out = dead.plan_motion_tail((0.0, 4.458), 4.458, 2.0, speech=[(1.0, 3.0)])
        self.assertAlmostEqual(out["after"][1], 3.0 + dead.SPEECH_TAIL_GUARD)
        self.assertFalse(out["exact"])
        out = dead.plan_motion_tail((1.0, 4.458), 4.458, 1.5)
        self.assertGreaterEqual(out["after"][1] - 1.0, dead.MIN_UNIT_SECONDS - 1e-6)


class ActionCrossfadeTest(unittest.TestCase):
    @staticmethod
    def _clip(role, a, d):
        return {"in": a, "duration": d, "metadata": {"unit_audio_levelling": {"role": role}}}

    def test_action_cut_overlaps_longer_dialogue_cut_stays_short(self) -> None:
        clips = [self._clip("AMBIENCE", 0.0, 3.0), self._clip("AMBIENCE", 0.3, 3.0), self._clip("DIALOGUE", 0.3, 3.0)]
        plan = sm.crossfade_plan(clips, [4.0, 4.0, 4.0], sm.CUT_CROSSFADE_S)
        self.assertAlmostEqual(plan[0]["seconds"], sm.ACTION_CROSSFADE_S)
        self.assertAlmostEqual(plan[1]["seconds"], sm.CUT_CROSSFADE_S)

    def test_unknown_role_keeps_the_previous_crossfade(self) -> None:
        clips = [{"in": 0.0, "duration": 3.0}, {"in": 0.3, "duration": 3.0}]
        self.assertAlmostEqual(sm.crossfade_plan(clips, [4.0, 4.0], 0.04)[0]["seconds"], 0.04)

    def test_env_override(self) -> None:
        with mock.patch.dict(os.environ, {sm.ACTION_CROSSFADE_ENV: "0.12"}):
            self.assertAlmostEqual(sm.action_crossfade_seconds(), 0.12)


class FallbackMusicBedTest(unittest.TestCase):
    BRIEF = {"style": "Modern mafia action - a boardroom ambush erupts into a close-quarters gunfight and brawl "
                      "(guns drawn, muzzle flash, recoil, thrown knife, tackles, chokehold)", "synopsis": "",
             "episode_title": "Showdown"}

    def test_mood(self) -> None:
        self.assertEqual(mb.classify_mood({"shots": []}, self.BRIEF)["mood"], "ACTION")
        self.assertEqual(mb.classify_mood({"shots": [{"action": "两人对视，低声交谈"}]},
                                          {"style": "家庭伦理"})["mood"], "DRAMA")
        self.assertEqual(mb.classify_mood({"shots": [{"action": "他拔剑刺向对手"}, {"action": "她挡开"}]}, {})["mood"],
                         "ACTION")

    def test_negated_instruments_do_not_count(self) -> None:
        calm = "restrained underscore, low strings and soft piano; no vocals, no lyrics, no drum hits"
        drive = "driving action percussion with taiko drums and an aggressive string ostinato"
        self.assertEqual(mb.prompt_action_hits(calm), 0)
        self.assertGreater(mb.prompt_mood_score(drive, "ACTION"), mb.prompt_mood_score(calm, "ACTION"))
        bank = [{"path": "a.mp3", "prompt": calm}, {"path": "b.mp3", "prompt": drive}]
        chosen = mb.choose(bank, "ACTION")
        self.assertEqual(chosen["source"]["path"], "b.mp3")
        self.assertEqual(chosen["layers"], [])
        chosen = mb.choose(bank[:1], "ACTION")
        self.assertEqual(chosen["layers"], ["percussion"])     # a calm bank track gets the action layer
        self.assertEqual(mb.choose([], "ACTION")["basis"], "PROCEDURAL_UNDERSCORE")

    def test_creative_silence_only_when_explicit(self) -> None:
        for bgm in ("NONE", "NONE_WHOLE_EPISODE", "NO_BGM", None):
            self.assertFalse(mb.creative_silence({"audio_contract": {"bgm": bgm}}))
        self.assertTrue(mb.creative_silence({"audio_contract": {"bgm": "NONE_CREATIVE_SILENCE"}}))
        self.assertTrue(mb.creative_silence({"audio_contract": {"bgm": {"mode": "NONE", "creative_silence": True}}}))

    def test_bank_is_this_lines_paid_qa_passed_music(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "workflow" / "nalu"
            (root / "E01/preproduction/bgm/k1").mkdir(parents=True)
            (root / "E01/assembly").mkdir(parents=True)
            track = root / "E01/preproduction/bgm/k1/bgm_candidate_2.mp3"
            track.write_bytes(b"x")
            (root / "E01/preproduction/bgm/E01_BGM_SOURCE_PLAN.json").write_text(json.dumps(
                {"generations": [{"source_key": "k1", "prompt": "tense strings"}]}), encoding="utf-8")
            (root / "E01/assembly/E01_BGM_SELECTION.json").write_text(json.dumps(
                {"sources": {"k1": {"status": "PASS", "selected": str(track)},
                             "k2": {"status": "FAIL", "selected": str(track)}}}), encoding="utf-8")
            bank = mb.collect_bank(root, None, "E02")
            self.assertEqual([(b["source_key"], b["prompt"]) for b in bank], [("k1", "tense strings")])

    def test_procedural_bed_is_continuous_and_ducks_only_under_lines(self) -> None:
        import numpy as np  # noqa: PLC0415
        import final_cut_audio_bed as bed  # noqa: PLC0415
        seconds = 12.0
        n = int(seconds * mb.SR)
        plan = {"mood": "ACTION", "source": None, "layers": ["drone", "ostinato", "percussion"]}
        out, info = bed.render_fallback_bed(plan, n, 10.0, [{"start": 4.0, "end": 6.0}], -16.0, 12)
        self.assertEqual(out.shape, (n, 2))
        mono = out.mean(axis=1)
        hop = mb.SR // 10
        frames = 20 * np.log10(np.sqrt((mono[: (n // hop) * hop].reshape(-1, hop) ** 2).mean(axis=1)) + 1e-9)
        content = frames[6:100]                       # after the fade-in, before the end-card fade
        self.assertGreater(float(content.min()), -50.0)       # no gap anywhere
        self.assertEqual(info["bed_lufs"], -26.0)
        under_line = float(np.median(frames[42:58]))
        free = float(np.median(frames[10:30]))
        self.assertLess(under_line, free - 5.0)              # ducked under the line
        self.assertLess(float(frames[-1]), float(content.min()))   # faded out over the end card

    def test_loop_has_no_seam_gap(self) -> None:
        import numpy as np  # noqa: PLC0415
        t = np.arange(int(3.5 * mb.SR)) / mb.SR
        x = np.stack([np.sin(2 * math.pi * 220 * t)] * 2, axis=1).astype(np.float32)
        x[-int(0.5 * mb.SR):] = 0.0                    # a quiet outro
        y = mb.loop_bed(mb.trim_silent_edges(x), int(10 * mb.SR), xfade_s=0.5)
        hop = mb.SR // 20
        frames = np.sqrt((y[: (len(y) // hop) * hop, 0].reshape(-1, hop) ** 2).mean(axis=1))
        self.assertGreater(float(frames.min()), 0.3)


class BedMusicModeFallbackTest(unittest.TestCase):
    def test_no_paid_cue_gets_the_fallback_bed(self) -> None:
        import nalu_pipeline as npl  # noqa: PLC0415
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("NALU_S7_BED_MUSIC_MODE", None)
            os.environ.pop(mb.ENABLE_ENV, None)
            d = Path(tmp)
            self.assertEqual(npl.s7_bed_music_mode(d, "E02", {"audio_contract": {"bgm": "NONE"}}), "fallback_bed")
            self.assertEqual(npl.s7_bed_music_mode(d, "E02", {"audio_contract": {"bgm": "NONE_CREATIVE_SILENCE"}}),
                             "cues_only")
            with mock.patch.dict(os.environ, {mb.ENABLE_ENV: "off"}):
                self.assertEqual(npl.s7_bed_music_mode(d, "E02"), "cues_only")
            self.assertEqual(npl._bed_report_music_mode({"params": {"music_mode": "cues_only"}}, "fallback_bed"),
                             "cues_only")


if __name__ == "__main__":
    unittest.main()
